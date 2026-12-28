"""انتقال السندات إلى السنة الجديدة (القسم 15.5): R39 للسند العادي وتسوية العهدة والإدخال المتأخر."""

from decimal import Decimal

import pytest

from accounts import chart_service, fiscal_service
from budgets.models import Commitment, CommitmentKind, CommitmentStatus
from core import time
from core.errors import AppError
from core.invariants import check_all
from core.models import AuditLog, FinancialPolicy, OfflinePaymentPolicy, Permission
from ledger.models import JournalEntry
from tests.banking.helpers import day
from tests.budgets.helpers import approved_budget, available, item_of, position
from tests.closing import helpers
from tests.custody.helpers import (
    ELECTRICITY,
    FUEL,
    custodian,
    issue,
    settlement_body,
    submitted_settlement,
)
from tests.factories import account, client_for, grant
from tests.vouchers.flow import (
    advance,
    attach,
    payment_body,
    refused,
    revise,
    row,
    submitted_payment,
)
from vouchers import present, rollover, services
from vouchers.models import VoucherStatus
from workflow.models import Action
from workflow.paths import Station

D = Decimal
pytestmark = pytest.mark.usefixtures("invariants_hold")
HELD = (CommitmentStatus.ACTIVE, CommitmentStatus.PENDING_BUDGET)
STAMP_ITEM = "2-40"


def _relink(people, code: str, to: str) -> None:
    """ربط الحساب يتغير: الموازنة المعتمدة تبقى بخريطتها، والتي لم تُعتمد تتبع الربط الجديد (R49)."""
    if Permission.MANAGE_CHART not in {
        row_.permission for row_ in people.fm.permission_grants.all()
    }:
        grant(people.fm, Permission.MANAGE_CHART)
    target = account(code)
    chart_service.update_account(
        people.fm,
        target.pk,
        name=target.name,
        payment_class=target.payment_class,
        requires_payee=target.requires_payee,
        requires_attachment=target.requires_attachment,
        budget_item_id=item_of(to).pk,
        budget_exempt=False,
    )


def _next_budget(people, ceilings=None, **amounts):
    """موازنة السنة القادمة معتمدة قبل أن تبدأ."""
    year = time.today().year + 1
    return approved_budget(people, ceilings, year=year, **amounts)


def _held(voucher) -> set[tuple]:
    """حجوزات السند القائمة: (السنة، رمز البند، المبلغ، النوع، الحالة، النسخة)."""
    rows = Commitment.objects.filter(voucher=voucher, status__in=HELD).select_related(
        "item", "fiscal_year"
    )
    return {(c.fiscal_year.year, c.item.code, c.amount, c.kind, c.status, c.version) for c in rows}


def _one_per_item(voucher) -> bool:
    keys = [(year, code) for year, code, *_ in _held(voucher)]
    return len(keys) == len(set(keys))


def _cash_payment(people, code: str, amount):
    lines = [row(code, amount)]
    return advance(people, submitted_payment(people.clerk, lines, cash="11101", method="CASH"))


def _audit_step(voucher):
    return voucher.steps.filter(station=Station.INTERNAL_AUDITOR).order_by("id").last()


def _items(step) -> dict[str, Decimal]:
    return {row_["item"]["code"]: D(row_["amount"]) for row_ in step.budget_distribution}


# ---------- السند العادي ----------


def test_R39_two_ready_vouchers_one_returns_to_the_auditor_and_one_restarts_from_the_fm(office):
    helpers.fund(office)
    office.clock.to(day(12, 20))
    prints, tools = item_of("54201").code, item_of("54202").code
    same = _cash_payment(office, "54201", 1000)
    changed = _cash_payment(office, "54202", 2000)
    assert {same.status, changed.status} == {VoucherStatus.READY_TO_PAY}
    old = time.today().year
    assert _held(same) == {
        (old, STAMP_ITEM, D("1"), "NORMAL", "ACTIVE", 1),
        (old, prints, D("1000"), "NORMAL", "ACTIVE", 1),
    }
    # الأدوات المكتبية تنتقل إلى بند الوقود في موازنة السنة الجديدة.
    fiscal_service.create_next_year(office.fm)
    _relink(office, "54202", FUEL)
    fuel = item_of(FUEL).code
    assert fuel != tools
    _next_budget(office)
    helpers.into_next_year(office, day=1)
    new = old + 1

    assert rollover.roll_over() == 2
    same.refresh_from_db()
    changed.refresh_from_db()
    # الحجزان القديمان تحررا، ولا حجز قبل فحص المراجع.
    assert _held(same) == _held(changed) == set()
    assert (same.status, same.current_station, same.version) == (
        VoucherStatus.IN_APPROVAL,
        Station.INTERNAL_AUDITOR,
        1,
    )
    assert (changed.status, changed.current_station, changed.version) == (
        VoucherStatus.IN_APPROVAL,
        Station.FINANCE_MANAGER,
        2,
    )
    assert services.recheck_changes(changed)["from_version"] == 1
    logged = AuditLog.objects.filter(action="VOUCHER_YEAR_ROLLED").order_by("id")
    assert [(log.user_id, log.after["outcome"], log.after["to_year"]) for log in logged] == [
        (None, "RECHECK", new),
        (None, "NEW_VERSION", new),
    ]
    # المسار يعرضه واقفاً عند المراجع، لا موقَّعاً منه: توقيعه كان على سنة انتهت.
    stations = services.current_snapshot(same)["route"]
    states = {row_["station"]: row_["state"] for row_ in present.route_of(same, stations, 1)}
    assert (states[Station.INTERNAL_AUDITOR], states[Station.TREASURER]) == ("CURRENT", "PENDING")
    # المهمة تُعاد دون ضرر.
    assert rollover.roll_over() == 0
    for voucher in (same, changed):
        with refused("VOUCHER_STATE", 409):
            services.pay(office.treasurer, voucher.pk, version=voucher.version)

    # لم يتغير غير السنة: موافقة المراجع خطوة RECHECK على النسخة نفسها، بسنتها وتوزيعها.
    same = services.approve(office.auditor, same.pk, version=1)
    step = _audit_step(same)
    assert (step.action, step.version, step.fiscal_year.year) == (Action.RECHECK, 1, new)
    assert _items(step) == {prints: D("1000"), STAMP_ITEM: D("1")}
    assert same.status == VoucherStatus.READY_TO_PAY
    shown = [row_ for row_ in present.steps_of(same) if row_["station"] == Station.INTERNAL_AUDITOR]
    assert [(row_["action"], row_["budget_year"]) for row_ in shown] == [
        (Action.APPROVE, old),
        (Action.RECHECK, new),
    ]
    states = {row_["station"]: row_["state"] for row_ in present.route_of(same, stations, 1)}
    assert (states[Station.INTERNAL_AUDITOR], states[Station.TREASURER]) == ("DONE", "CURRENT")
    assert _held(same) == {
        (new, STAMP_ITEM, D("1"), "NORMAL", "ACTIVE", 1),
        (new, prints, D("1000"), "NORMAL", "ACTIVE", 1),
    }
    # تغيّر توزيعه: نسخة جديدة يعتمدها المدير المالي ثم المراجع.
    changed = advance(office, changed)
    step = _audit_step(changed)
    assert (step.action, step.version, step.fiscal_year.year) == (Action.APPROVE, 2, new)
    assert _items(step) == {fuel: D("2000"), STAMP_ITEM: D("1")}
    assert _held(changed) == {
        (new, STAMP_ITEM, D("1"), "NORMAL", "ACTIVE", 2),
        (new, fuel, D("2000"), "NORMAL", "ACTIVE", 2),
    }
    assert _one_per_item(same) and _one_per_item(changed)

    for voucher in (same, changed):
        paid = services.pay(office.treasurer, voucher.pk, version=voucher.version)
        assert (paid.status, paid.fiscal_year.year) == (VoucherStatus.PAID, new)
        assert _held(paid) == set()
    assert position(prints, year=new).spent == D("1000")
    assert position(fuel, year=new).spent == D("2000")
    assert position(prints, year=old).spent == position(tools, year=old).spent == D("0")


def test_R39_ordinary_voucher_waits_at_the_auditor_with_no_commitment_until_the_budget(office):
    helpers.fund(office)
    office.clock.to(day(12, 20))
    voucher = _cash_payment(office, "54201", 1000)
    helpers.into_next_year(office, day=1)
    assert rollover.roll_over() == 1
    voucher.refresh_from_db()
    assert (voucher.status, voucher.current_station) == ("IN_APPROVAL", Station.INTERNAL_AUDITOR)
    # R45: سنة بلا موازنة معتمدة. ينتظر عند المراجع بلا حجز.
    with refused("BUDGET_NOT_APPROVED", 409):
        services.approve(office.auditor, voucher.pk, version=1)
    assert not Commitment.objects.filter(voucher=voucher, status__in=HELD).exists()
    approved_budget(office)
    voucher = services.approve(office.auditor, voucher.pk, version=1)
    assert _audit_step(voucher).action == Action.RECHECK
    assert services.pay(office.treasurer, voucher.pk, version=1).status == VoucherStatus.PAID


def test_R39_voucher_before_the_auditor_keeps_its_station_and_is_checked_on_the_new_year(office):
    """سند لم يصل المراجع لا حجز له: المهمة لا تمسه، وفحصه الأول يقع على سنة يومه."""
    office.clock.to(day(12, 20))
    lines = [row("54201", 1000)]
    voucher = submitted_payment(office.clerk, lines, cash="11101", method="CASH")
    fiscal_service.create_next_year(office.fm)
    _next_budget(office)
    helpers.into_next_year(office, day=1)
    assert rollover.roll_over() == 0
    voucher = advance(office, voucher)
    step = _audit_step(voucher)
    assert (step.action, step.fiscal_year.year) == (Action.APPROVE, time.today().year)


def test_R39_late_entry_paid_on_paper_in_december_is_checked_and_posted_once_on_its_year(office):
    helpers.fund(office)
    policy = FinancialPolicy.load()
    policy.offline_payment_policy = OfflinePaymentPolicy.PAPER_THEN_ENTER
    policy.save()
    office.clock.to(day(12, 20))
    paid_on = time.today()
    prints = item_of("54201").code
    # موازنة السنة الجديدة لا تتسع له: لو فُحص عليها لعُلِّق.
    fiscal_service.create_next_year(office.fm)
    _next_budget(office, {prints: 0})
    helpers.into_next_year(office, day=5)

    body = payment_body(
        [row("54201", 1000)],
        cash="11101",
        method="CASH",
        late_entry=True,
        late_entry_reason="انقطع الاتصال يوم الصرف",
        paper_ref="ورقي-17",
    )
    voucher = services.create_voucher(office.clerk, body)
    attach(office.clerk, voucher)
    voucher = advance(office, services.submit(office.clerk, voucher.pk), paper_signed_on=paid_on)
    assert voucher.status == VoucherStatus.READY_TO_PAY
    step = _audit_step(voucher)
    assert (step.action, step.fiscal_year.year) == (Action.APPROVE, paid_on.year)
    assert {(year, code) for year, code, *_ in _held(voucher)} == {
        (paid_on.year, STAMP_ITEM),
        (paid_on.year, prints),
    }
    # R39 لا تنطبق عليه: سنته سنة صرفه الفعلي.
    assert rollover.roll_over() == 0
    voucher.refresh_from_db()
    assert (voucher.status, voucher.version) == (VoucherStatus.READY_TO_PAY, 1)

    entries = JournalEntry.objects.count()
    voucher = services.pay(office.treasurer, voucher.pk, version=1, effective_date=paid_on)
    assert (voucher.status, voucher.fiscal_year.year) == (VoucherStatus.PAID, paid_on.year)
    assert voucher.journal_entry.date == paid_on
    assert JournalEntry.objects.count() == entries + 1
    auditor_steps = voucher.steps.filter(station=Station.INTERNAL_AUDITOR)
    assert [row_.action for row_ in auditor_steps] == [Action.APPROVE]
    assert position(prints, year=paid_on.year).spent == D("1000")
    assert position(prints, year=paid_on.year + 1).spent == D("0")
    assert _held(voucher) == set()


# ---------- تسوية العهدة ----------


def _custody(people):
    """عهدة 1,000,000 من الخزينة الرئيسية، مسموح لها بندا الكهرباء والوقود."""
    helpers.fund(people)
    people.cashier = custodian(people)
    issue(people, people.cashier, 1000000, ceiling=1000000, cash="11101", payment_method="CASH")
    return people.cashier


def test_R39_settlement_at_the_fm_without_a_new_budget_waits_as_pending_and_shows_its_deficit(
    desk,
):
    power = item_of(ELECTRICITY).code
    approved_budget(desk, {power: 100000}, reserve=500000)
    holder = _custody(desk)
    desk.clock.to(day(12, 31))
    settlement = submitted_settlement(desk, holder, [(ELECTRICITY, 80000)])
    settlement = advance(desk, settlement, until=Station.FINANCE_MANAGER)
    old = time.today().year
    assert _held(settlement) == {
        (old, STAMP_ITEM, D("1"), "POST_FACT", "ACTIVE", 1),
        (old, power, D("80000"), "POST_FACT", "ACTIVE", 1),
    }
    helpers.into_next_year(desk, day=1)
    new = old + 1

    assert rollover.roll_over() == 1
    settlement.refresh_from_db()
    # حجز السنة المنتهية تحرر، وحجز واحد ينتظر موازنة السنة الجديدة. لا ضاع ولا تكرر.
    assert _held(settlement) == {
        (new, STAMP_ITEM, D("1"), "POST_FACT", "PENDING_BUDGET", 1),
        (new, power, D("80000"), "POST_FACT", "PENDING_BUDGET", 1),
    }
    assert (settlement.status, settlement.current_station, settlement.version) == (
        VoucherStatus.IN_APPROVAL,
        Station.FINANCE_MANAGER,
        1,
    )
    assert AuditLog.objects.get(action="VOUCHER_YEAR_ROLLED").after["outcome"] == "WAITS_BUDGET"
    assert rollover.roll_over() == 0
    assert {row_[4] for row_ in _held(settlement)} == {CommitmentStatus.PENDING_BUDGET}

    # التسوية لا تمنع إقفال السنة المنتهية: لا حجز لها عليها.
    closed = helpers.close(desk, old)
    assert available(power, year=old) == D("100000")
    # العهدة القائمة في آخر يوم عُرضت على المدير المالي بعمرها وحُفظت مع طلبه. لا تمنع (D27).
    [seen] = closed.acknowledged["custody"]
    assert (seen["custodian"]["name"], seen["balance"]) == ("أمين العهدة", "1000000.00")
    assert sum(D(age["amount"]) for age in seen["ages"]) == D("1000000")
    assert closed.acknowledged["vouchers"] == []
    shown = client_for(desk.fm).get(f"/api/closing/years/{old}/").json()
    assert shown["requests"][0]["acknowledged"]["custody"] == [seen]
    assert shown["notes"]["custody"] == [seen]

    # عند اعتماد الموازنة يصير الحجز نشطاً بخريطتها، ويظهر العجز من أول لحظة.
    approved_budget(desk, {power: 50000}, reserve=500000)
    assert _held(settlement) == {
        (new, STAMP_ITEM, D("1"), "POST_FACT", "ACTIVE", 1),
        (new, power, D("80000"), "POST_FACT", "ACTIVE", 1),
    }
    assert available(power, year=new) == D("-30000")
    settlement.refresh_from_db()
    assert (settlement.status, settlement.current_station) == (
        VoucherStatus.IN_APPROVAL,
        Station.FINANCE_MANAGER,
    )
    total = Commitment.objects.filter(voucher=settlement, kind=CommitmentKind.POST_FACT)
    assert total.filter(status__in=HELD).count() == 2


@pytest.mark.parametrize("late_budget", [False, True], ids=["approved-budget", "late-budget"])
def test_R39_ready_settlement_with_a_changed_link_restarts_from_the_fm_and_is_spent_once(
    office, late_budget
):
    holder = _custody(office)
    office.clock.to(day(12, 20))
    power, fuel = item_of(ELECTRICITY).code, item_of(FUEL).code
    settlement = advance(office, submitted_settlement(office, holder, [(ELECTRICITY, 80000)]))
    assert settlement.status == VoucherStatus.READY_TO_PAY
    old = time.today().year
    new = old + 1
    fiscal_service.create_next_year(office.fm)
    # الكهرباء تنتقل إلى بند الوقود في السنة الجديدة.
    _relink(office, ELECTRICITY, FUEL)
    if not late_budget:
        _next_budget(office)
    helpers.into_next_year(office, day=1)
    assert rollover.roll_over() == 1
    settlement.refresh_from_db()

    if late_budget:
        # الحجز ينتظر الموازنة ببنود الربط الحالي، والتسوية لا تُصرف قبل اعتمادها.
        assert _held(settlement) == {
            (new, STAMP_ITEM, D("1"), "POST_FACT", "PENDING_BUDGET", 1),
            (new, fuel, D("80000"), "POST_FACT", "PENDING_BUDGET", 1),
        }
        assert (settlement.status, settlement.version) == (VoucherStatus.READY_TO_PAY, 1)
        with refused("BUDGET_YEAR_CHANGED", 409):
            services.pay(office.treasurer, settlement.pk, version=1)
        approved_budget(office)
        settlement.refresh_from_db()

    # نسخة جديدة بالتوزيع الجديد من المدير المالي، والحجز المنقول صار حجزها وحدها.
    assert (settlement.status, settlement.current_station, settlement.version) == (
        VoucherStatus.IN_APPROVAL,
        Station.FINANCE_MANAGER,
        2,
    )
    assert _held(settlement) == {
        (new, STAMP_ITEM, D("1"), "POST_FACT", "ACTIVE", 2),
        (new, fuel, D("80000"), "POST_FACT", "ACTIVE", 2),
    }
    assert services.recheck_changes(settlement)["from_version"] == 1
    # الصرف بالنسخة القديمة مرفوض (R48).
    with refused("VOUCHER_CHANGED", 409):
        services.pay(office.treasurer, settlement.pk, version=1)
    assert position(fuel, year=new).spent == D("0")

    settlement = advance(office, settlement)
    assert _held(settlement) == {
        (new, STAMP_ITEM, D("1"), "POST_FACT", "ACTIVE", 2),
        (new, fuel, D("80000"), "POST_FACT", "ACTIVE", 2),
    }
    paid = services.pay(office.treasurer, settlement.pk, version=2)
    assert (paid.status, paid.fiscal_year.year) == (VoucherStatus.PAID, new)
    # يدخل الفعلي مرة واحدة، بعد إعادة الاعتماد، وعلى بند السنة الجديدة.
    assert position(fuel, year=new).spent == D("80000")
    assert position(power, year=old).spent == D("0")
    assert _held(paid) == set()
    consumed = Commitment.objects.filter(voucher=paid, status=CommitmentStatus.CONSUMED)
    assert {(c.fiscal_year.year, c.item.code, c.version) for c in consumed} == {
        (new, STAMP_ITEM, 2),
        (new, fuel, 2),
    }


def _settlement_at_the_fm(office):
    """تسوية عند المدير المالي في آخر يوم، والكهرباء تنتقل إلى بند الوقود في السنة الجديدة."""
    holder = _custody(office)
    office.clock.to(day(12, 31))
    settlement = submitted_settlement(office, holder, [(ELECTRICITY, 80000)])
    settlement = advance(office, settlement, until=Station.FINANCE_MANAGER)
    fiscal_service.create_next_year(office.fm)
    _relink(office, ELECTRICITY, FUEL)
    _next_budget(office)
    helpers.into_next_year(office, day=1)
    assert rollover.roll_over() == 1
    settlement.refresh_from_db()
    return settlement


def test_R39_settlement_at_the_fm_is_checked_on_the_new_distribution_and_posted_once(office):
    power, fuel = item_of(ELECTRICITY).code, item_of(FUEL).code
    settlement = _settlement_at_the_fm(office)
    new = time.today().year
    # تبقى في محطتها على نسختها، وحجزها انتقل بتوزيع السنة الجديدة في معاملة واحدة.
    assert (settlement.status, settlement.current_station, settlement.version) == (
        VoucherStatus.IN_APPROVAL,
        Station.FINANCE_MANAGER,
        1,
    )
    assert _held(settlement) == {
        (new, STAMP_ITEM, D("1"), "POST_FACT", "ACTIVE", 1),
        (new, fuel, D("80000"), "POST_FACT", "ACTIVE", 1),
    }
    assert AuditLog.objects.get(action="VOUCHER_YEAR_ROLLED").after["outcome"] == "STAYS"
    # نسخة الإرسال تحتفظ بتوزيع السنة المنتهية للتدقيق.
    sent = services.current_snapshot(settlement)["budget_distribution"]
    assert {row_["item"]["code"] for row_ in sent} == {power, STAMP_ITEM}

    settlement = advance(office, settlement)
    step = _audit_step(settlement)
    assert (step.action, step.version, step.fiscal_year.year) == (Action.APPROVE, 1, new)
    assert _items(step) == {fuel: D("80000"), STAMP_ITEM: D("1")}
    entries = JournalEntry.objects.count()
    paid = services.pay(office.treasurer, settlement.pk, version=1)
    # تُرحَّل مرة واحدة دون اعتماد إضافي.
    assert (paid.status, paid.version, paid.fiscal_year.year) == (VoucherStatus.PAID, 1, new)
    assert JournalEntry.objects.count() == entries + 1
    assert not paid.steps.filter(action=Action.RECHECK).exists()
    assert position(fuel, year=new).spent == D("80000")
    assert _held(paid) == set()


def test_R39_settlement_whose_cost_changes_after_the_auditor_takes_the_recheck_path(office):
    fuel = item_of(FUEL).code
    settlement = advance(office, _settlement_at_the_fm(office))
    new = time.today().year
    assert settlement.status == VoucherStatus.READY_TO_PAY
    revise(office, "STAMP_CUSTODY_SETTLEMENT", amount=D("2"))
    settlement = services.pay(office.treasurer, settlement.pk, version=1)
    assert (settlement.status, settlement.current_station, settlement.version) == (
        VoucherStatus.IN_APPROVAL,
        Station.FINANCE_MANAGER,
        2,
    )
    assert _held(settlement) == {
        (new, STAMP_ITEM, D("2"), "POST_FACT", "ACTIVE", 2),
        (new, fuel, D("80000"), "POST_FACT", "ACTIVE", 2),
    }
    paid = services.pay(office.treasurer, advance(office, settlement).pk, version=2)
    assert paid.status == VoucherStatus.PAID
    assert position(fuel, year=new).spent == D("80000")


# ---------- إدخال متأخر: سنة الصرف الفعلي عند المراجع وعند الترحيل معاً (المراجعة 04) ----------


def _paper_policy() -> None:
    policy = FinancialPolicy.load()
    policy.offline_payment_policy = OfflinePaymentPolicy.PAPER_THEN_ENTER
    policy.save()


def _late_payment(people, signed_on):
    """سند 1,000 على المطبوعات وُقّع على الورق في `signed_on` وأُدخل بعده، ومرّ محطاته."""
    body = payment_body(
        [row("54201", 1000)],
        cash="11101",
        method="CASH",
        late_entry=True,
        late_entry_reason="انقطع الاتصال يوم الصرف",
        paper_ref="ورقي-31",
    )
    voucher = services.create_voucher(people.clerk, body)
    attach(people.clerk, voucher)
    return advance(people, services.submit(people.clerk, voucher.pk), paper_signed_on=signed_on)


@pytest.mark.parametrize("relinked", [True, False], ids=["another-item", "same-item"])
def test_R48_late_entry_signed_in_december_and_paid_in_january_returns_for_the_january_check(
    office, relinked
):
    helpers.fund(office)
    _paper_policy()
    office.clock.to(day(12, 31))
    signed_on = time.today()
    prints, fuel = item_of("54201").code, item_of(FUEL).code
    fiscal_service.create_next_year(office.fm)
    if relinked:
        # المطبوعات تنتقل إلى بند الوقود في موازنة يناير.
        _relink(office, "54201", FUEL)
    _next_budget(office)
    helpers.into_next_year(office, day=5)
    old, new = signed_on.year, time.today().year
    paid_on = day(1, 3).replace(year=new)
    january = fuel if relinked else prints

    voucher = _late_payment(office, signed_on)
    step = _audit_step(voucher)
    # وُقّع في ديسمبر، ففُحص على موازنته.
    assert (step.fiscal_year.year, _items(step)) == (old, {prints: D("1000"), STAMP_ITEM: D("1")})

    # الصرف وقع في يناير: لا يُرحَّل على سنة لم يفحصها المراجع، ولا يُستهلك رقم ولا قيد.
    entries = JournalEntry.objects.count()
    voucher = services.pay(office.treasurer, voucher.pk, version=1, effective_date=paid_on)
    assert (voucher.status, voucher.current_station, voucher.version) == (
        VoucherStatus.IN_APPROVAL,
        Station.FINANCE_MANAGER,
        2,
    )
    assert (voucher.number, voucher.effective_date) == (None, paid_on)
    assert (JournalEntry.objects.count(), _held(voucher)) == (entries, set())
    logged = AuditLog.objects.filter(action="VOUCHER_RECHECK").latest("id")
    assert (logged.after["paid_on"], logged.after["checked_year"], logged.after["pay_year"]) == (
        paid_on.isoformat(),
        old,
        new,
    )
    with refused("VOUCHER_CHANGED", 409):
        services.pay(office.treasurer, voucher.pk, version=1, effective_date=paid_on)

    # المراجع يفحص بند يناير، ثم يُرحَّل مرة واحدة على ما فحصه.
    voucher = advance(office, voucher, paper_signed_on=signed_on)
    step = _audit_step(voucher)
    assert (step.version, step.fiscal_year.year) == (2, new)
    assert _items(step) == {january: D("1000"), STAMP_ITEM: D("1")}
    assert {(year, code) for year, code, *_ in _held(voucher)} == {
        (new, STAMP_ITEM),
        (new, january),
    }
    paid = services.pay(office.treasurer, voucher.pk, version=2, effective_date=paid_on)
    assert (paid.status, paid.fiscal_year.year, paid.journal_entry.date) == (
        VoucherStatus.PAID,
        new,
        paid_on,
    )
    assert JournalEntry.objects.count() == entries + 1
    assert position(january, year=new).spent == D("1000")
    assert position(prints, year=old).spent == D("0")
    assert _held(paid) == set()


def test_R48_late_entry_paid_in_a_soft_closed_december_posts_nothing(office):
    """القسم 8.5: يُقبل ما دامت سنة الصرف الفعلي مفتوحة. بعد إقفالها المبدئي لا يُدخل."""
    helpers.fund(office)
    _paper_policy()
    office.clock.to(day(12, 20))
    paid_on = time.today()
    ended = helpers.into_next_year(office, day=5)
    helpers.close(office, ended.year)

    voucher = _late_payment(office, paid_on)
    entries = JournalEntry.objects.count()
    with refused("YEAR_SOFT_CLOSED", 409):
        services.pay(office.treasurer, voucher.pk, version=1, effective_date=paid_on)
    voucher.refresh_from_db()
    assert (voucher.status, voucher.number) == (VoucherStatus.READY_TO_PAY, None)
    assert JournalEntry.objects.count() == entries


# ---------- تسوية أُرجعت: حجزها يتبع ما أُرسل، لا ما في المسودة (المراجعة 01) ----------


def _returned_settlement(desk, holder):
    """تسوية كهرباء 80,000 أُرسلت في آخر يوم ثم أعادها المدير المالي لاستكمال مرفق."""
    desk.clock.to(day(12, 31))
    settlement = submitted_settlement(desk, holder, [(ELECTRICITY, 80000)])
    settlement = advance(desk, settlement, until=Station.FINANCE_MANAGER)
    return services.return_voucher(desk.fm, settlement.pk, reason="يُستكمل مرفق الفاتورة", version=1)


@pytest.mark.parametrize("late_budget", [False, True], ids=["approved-budget", "late-budget"])
@pytest.mark.parametrize("edited", [False, True], ids=["untouched", "edited-unsent"])
def test_R57_returned_settlement_keeps_the_sent_amount_held_across_the_year(
    desk, late_budget, edited
):
    power = item_of(ELECTRICITY).code
    approved_budget(desk, {power: 100000}, reserve=500000)
    holder = _custody(desk)
    settlement = _returned_settlement(desk, holder)
    if edited:
        # المُعدّ يعدّل المسودة إلى 100 ويحفظها، ولا يعيد تقديمها.
        services.update_voucher(
            desk.clerk, settlement.pk, settlement_body(holder, [(ELECTRICITY, 100)])
        )
    old = time.today().year
    new = old + 1
    sent = {
        (old, STAMP_ITEM, D("1"), "POST_FACT", "ACTIVE", 1),
        (old, power, D("80000"), "POST_FACT", "ACTIVE", 1),
    }
    assert _held(settlement) == sent
    fiscal_service.create_next_year(desk.fm)
    if not late_budget:
        _next_budget(desk, {power: 50000}, reserve=500000)
    helpers.into_next_year(desk, day=1)

    assert rollover.roll_over() == 1
    if late_budget:
        assert _held(settlement) == {
            (new, STAMP_ITEM, D("1"), "POST_FACT", "PENDING_BUDGET", 1),
            (new, power, D("80000"), "POST_FACT", "PENDING_BUDGET", 1),
        }
        approved_budget(desk, {power: 50000}, reserve=500000)
    # المال خرج بما أُرسل: الحجز 80,000 والعجز 30,000 سواء عُدّلت المسودة أم لا.
    assert _held(settlement) == {
        (new, STAMP_ITEM, D("1"), "POST_FACT", "ACTIVE", 1),
        (new, power, D("80000"), "POST_FACT", "ACTIVE", 1),
    }
    assert available(power, year=new) == D("-30000")
    assert rollover.roll_over() == 0
    settlement.refresh_from_db()
    assert (settlement.status, settlement.version) == (VoucherStatus.RETURNED, 1)


def test_R57_resubmitting_the_edited_settlement_replaces_the_hold_once(desk):
    power = item_of(ELECTRICITY).code
    approved_budget(desk, {power: 100000}, reserve=500000)
    holder = _custody(desk)
    settlement = _returned_settlement(desk, holder)
    fiscal_service.create_next_year(desk.fm)
    _next_budget(desk, {power: 50000}, reserve=500000)
    helpers.into_next_year(desk, day=1)
    assert rollover.roll_over() == 1
    new = time.today().year
    moved = {
        (new, STAMP_ITEM, D("1"), "POST_FACT", "ACTIVE", 1),
        (new, power, D("80000"), "POST_FACT", "ACTIVE", 1),
    }

    # إعادة تقديم تفشل لا تمس الحجز القائم: المسودة بلا مرفقها.
    services.update_voucher(
        desk.clerk, settlement.pk, settlement_body(holder, [(ELECTRICITY, 100)])
    )
    attachment = settlement.attachment_links.get().attachment_id
    services.remove_attachment(desk.clerk, settlement.pk, attachment)
    with pytest.raises(AppError):
        services.submit(desk.clerk, settlement.pk)
    assert _held(settlement) == moved

    attach(desk.clerk, settlement)
    sent = services.submit(desk.clerk, settlement.pk)
    assert sent.version == 2
    assert _held(sent) == {
        (new, STAMP_ITEM, D("1"), "POST_FACT", "ACTIVE", 2),
        (new, power, D("100"), "POST_FACT", "ACTIVE", 2),
    }
    assert available(power, year=new) == D("49900")


def test_I5_a_hold_that_differs_from_the_version_it_was_made_for_is_reported(desk):
    power = item_of(ELECTRICITY).code
    approved_budget(desk, {power: 100000}, reserve=500000)
    holder = _custody(desk)
    settlement = _returned_settlement(desk, holder)
    assert check_all() == []
    hold = Commitment.objects.get(voucher=settlement, item=item_of(ELECTRICITY), status="ACTIVE")
    Commitment.objects.filter(pk=hold.pk).update(amount=D("100"))
    [found] = check_all()
    assert found.invariant == "I5" and found.subject == f"Voucher#{settlement.pk}"
    assert "80,000.00" in found.message and "100.00" in found.message
    Commitment.objects.filter(pk=hold.pk).update(amount=D("80000"))
    assert check_all() == []
