"""الموازنة السنوية: إدخال الوكيل، تأكيد العميد، خريطة الحسابات، وما قبل بدء التشغيل (القسم 12.1)."""

import importlib
from decimal import Decimal
from types import SimpleNamespace

import pytest
from django.core.management import call_command
from django.db import connection

from accounts import chart_service, fiscal_service
from accounts.models import Account
from budgets import budget_service, mapping
from budgets.models import BudgetAccountMap, BudgetStatus, Commitment, CommitmentStatus
from core import time
from core.errors import AppError
from core.invariants import check_all
from core.roles import Permission, Role
from ledger import balances
from ledger.models import JournalEntry
from tests.budgets.helpers import (
    approved_budget,
    available,
    document,
    draft_budget,
    item,
    item_of,
    lines,
    position,
    reserve_available,
    reserve_item,
)
from tests.factories import UserFactory, account, entry, grant, line
from tests.vouchers.flow import (
    advance,
    attach,
    paid_payment,
    receipt,
    refused,
    row,
    submitted_payment,
)
from vouchers import opening, services
from vouchers.models import VoucherStatus
from workflow.paths import Action, Station

D = Decimal


def _year() -> int:
    return time.today().year


def _unlink(code: str) -> None:
    Account.objects.filter(code=code).update(budget_item=None)


# ---------- الإدخال والتأكيد ----------


def test_budget_is_entered_by_the_vice_dean_and_confirmed_by_the_dean(desk):
    for other in (desk.dean, desk.fm, desk.auditor, desk.clerk, desk.admin):
        with pytest.raises(AppError) as caught:
            budget_service.create_budget(other, _year())
        assert caught.value.status_code == 403
    budget = draft_budget(desk, {"2-17": 5000})
    assert budget.status == BudgetStatus.DRAFT
    assert budget.lines.get(item=item("2-17")).ceiling == D("5000")

    budget_service.submit_budget(desk.vice, _year())
    # عند العميد: لا يعدّلها الوكيل، ولا يؤكدها غير العميد.
    with refused("BUDGET_LOCKED", 409):
        budget_service.save_budget(desk.vice, _year(), lines=lines({"2-17": 9000}))
    for other in (desk.vice, desk.fm, desk.auditor):
        with pytest.raises(AppError) as caught:
            budget_service.decide_budget(other, _year(), confirm=True)
        assert caught.value.status_code == 403

    # العميد يعيدها بملاحظة، فتعود مسودة يصحّحها الوكيل.
    with refused("NOTE_REQUIRED"):
        budget_service.decide_budget(desk.dean, _year(), confirm=False)
    returned = budget_service.decide_budget(
        desk.dean, _year(), confirm=False, note="سقف المطبوعات أقل من المقرر"
    )
    assert (returned.status, returned.note) == (BudgetStatus.DRAFT, "سقف المطبوعات أقل من المقرر")
    budget_service.save_budget(desk.vice, _year(), lines=lines({"2-17": 9000}))
    budget_service.submit_budget(desk.vice, _year())
    approved = budget_service.decide_budget(desk.dean, _year(), confirm=True)
    assert (approved.status, approved.confirmed_by) == (BudgetStatus.APPROVED, desk.dean)
    assert available("2-17") == D("9000")
    with refused("REQUEST_NOT_PENDING", 409):
        budget_service.decide_budget(desk.dean, _year(), confirm=True)


def test_budget_needs_its_document_and_one_budget_per_year(desk):
    budget_service.create_budget(desk.vice, _year())
    with refused("BUDGET_EXISTS", 409):
        budget_service.create_budget(desk.vice, _year())
    budget_service.save_budget(desk.vice, _year(), lines=lines())
    with refused("BUDGET_DOCUMENT_REQUIRED", 409):
        budget_service.submit_budget(desk.vice, _year())
    budget_service.save_budget(desk.vice, _year(), document_id=document(desk.vice))
    assert budget_service.submit_budget(desk.vice, _year()).status == BudgetStatus.PENDING_DEAN


def test_R23_no_ceiling_changes_after_approval(desk):
    """بعد الاعتماد لا يُعدَّل سقف: الطريق الوحيد لزيادة بند مناقلة من الاحتياط."""
    approved_budget(desk, {"2-17": 5000}, reserve=1000)
    with refused("BUDGET_LOCKED", 409):
        budget_service.save_budget(desk.vice, _year(), lines=lines({"2-17": 6000}))
    with refused("BUDGET_LOCKED", 409):
        budget_service.submit_budget(desk.vice, _year())
    assert available("2-17") == D("5000")


def test_R25_budget_is_not_approved_while_an_account_is_unlinked(desk):
    draft_budget(desk)
    _unlink("54202")
    with refused("BUDGET_UNLINKED_ACCOUNTS", 409) as caught:
        budget_service.submit_budget(desk.vice, _year())
    assert caught.value.details["blockers"][0]["accounts"] == ["54202"]

    # الإعفاء يكمل الربط: الحساب المعفى لا يدخل الخريطة.
    Account.objects.filter(code="54202").update(budget_exempt=True)
    budget_service.submit_budget(desk.vice, _year())
    # حساب فُكّ ربطه بعد الإرسال: العميد لا يعتمد حتى يُربط.
    linked = item_of("54203")
    _unlink("54203")
    with refused("BUDGET_UNLINKED_ACCOUNTS", 409):
        budget_service.decide_budget(desk.dean, _year(), confirm=True)
    Account.objects.filter(code="54203").update(budget_item=linked)
    budget = budget_service.decide_budget(desk.dean, _year(), confirm=True)
    assert budget.status == BudgetStatus.APPROVED
    mapped = dict(budget.account_map.values_list("account__code", "item__code"))
    assert "54202" not in mapped and mapped["54203"] == linked.code


def test_R45_no_reservation_or_payment_before_the_years_budget_is_approved(desk):
    voucher = advance(desk, submitted_payment(desk.clerk), until=Station.INTERNAL_AUDITOR)
    with refused("BUDGET_NOT_APPROVED", 409):
        services.approve(desk.auditor, voucher.pk, version=voucher.version)
    voucher.refresh_from_db()
    # السند ينتظر عند المراجع بلا حجز ولا تعليق.
    assert (voucher.status, voucher.current_station) == (
        VoucherStatus.IN_APPROVAL,
        Station.INTERNAL_AUDITOR,
    )
    assert not Commitment.objects.exists()
    assert not voucher.steps.filter(action=Action.HOLD).exists()
    # سند لا يمس بنداً يمر بلا موازنة.
    assert receipt(desk).status == VoucherStatus.PAID

    # موازنة أُدخلت ولم يؤكدها العميد ليست معتمدة.
    draft_budget(desk)
    budget_service.submit_budget(desk.vice, _year())
    with refused("BUDGET_NOT_APPROVED", 409):
        services.approve(desk.auditor, voucher.pk, version=voucher.version)
    budget_service.decide_budget(desk.dean, _year(), confirm=True)
    voucher = services.approve(desk.auditor, voucher.pk, version=voucher.version)
    assert voucher.status == VoucherStatus.READY_TO_PAY
    assert Commitment.objects.filter(voucher=voucher, status=CommitmentStatus.ACTIVE).exists()
    assert services.pay(desk.treasurer, voucher.pk, version=voucher.version).status == "PAID"


# ---------- قيد تخصيص الاحتياط ----------


def test_R53_zero_reserve_generates_no_earmark_entry(desk, invariants_hold):
    budget = approved_budget(desk, reserve=0)
    assert budget.earmark_entry is None
    assert not JournalEntry.objects.exists()
    assert reserve_available() == D("0")


def test_reserve_earmark_entry_is_posted_when_the_budget_is_approved(desk, invariants_hold):
    budget = approved_budget(desk, reserve=250000)
    entry = budget.earmark_entry
    assert (entry.source, entry.date) == ("RESERVE_EARMARK", time.today())
    assert [
        (line.account.code, line.debit, line.credit, line.budget_item_id)
        for line in entry.lines.select_related("account").order_by("line_no")
    ] == [("31102", D("250000"), D("0"), None), ("31103", D("0"), D("250000"), None)]
    assert balances.balance(account("31103")) == reserve_available() == D("250000")
    # الاحتياط لا يُصرف منه: لا يُحسب له فعلي ولا يُربط به حساب.
    assert position(reserve_item().code).spent == D("0")
    assert not Account.objects.filter(budget_item=reserve_item()).exists()


# ---------- الخريطة (R49) ----------


def test_R49_remapping_an_account_takes_effect_in_next_years_budget_only(desk, invariants_hold):
    budget = approved_budget(desk)
    old, new = item_of("54202"), item_of("54201")
    assert old != new
    paid_payment(desk, [row("54202", 700)])
    waiting = advance(desk, submitted_payment(desk.clerk, [row("54202", 300)]))
    assert waiting.status == VoucherStatus.READY_TO_PAY
    held = Commitment.objects.get(voucher=waiting, item=old)
    spent = position(old.code).spent
    assert (spent, position(old.code).committed) == (D("700"), D("300"))

    # الوكيل يغيّر ربط الحساب: خريطة السنة الجارية المعتمدة لا تتغير.
    target = account("54202")
    target.budget_item = new
    target.save()
    mapping.account_changed(target)
    assert BudgetAccountMap.objects.get(budget=budget, account=target).item == old
    assert mapping.item_for(target, budget.fiscal_year) == old
    assert (position(old.code).spent, position(old.code).committed) == (D("700"), D("300"))
    held.refresh_from_db()
    assert (held.item, held.status) == (old, CommitmentStatus.ACTIVE)
    # سند جديد في السنة نفسها يُحمَّل على البند القديم، والسند المنتظر يُصرف عليه بحجزه.
    paid_payment(desk, [row("54202", 50)])
    waiting = services.pay(desk.treasurer, waiting.pk, version=waiting.version)
    assert position(old.code).spent == D("1050")
    lines_items = set(
        waiting.journal_entry.lines.filter(account=target).values_list("budget_item", flat=True)
    )
    assert lines_items == {old.pk}

    # موازنة السنة التالية تُنسخ خريطتها من الربط الحالي.
    following = fiscal_service.create_next_year(desk.fm)
    next_budget = draft_budget(desk, year=following.year)
    assert BudgetAccountMap.objects.get(budget=next_budget, account=target).item == new
    # وتتبع الربط حتى اعتمادها.
    target.budget_item = old
    target.save()
    mapping.account_changed(target)
    assert BudgetAccountMap.objects.get(budget=next_budget, account=target).item == old
    assert BudgetAccountMap.objects.get(budget=budget, account=target).item == old


def _chart(people):
    if not people.fm.permission_grants.filter(permission=Permission.MANAGE_CHART).exists():
        grant(people.fm, Permission.MANAGE_CHART)
    return people.fm


def _set_link(people, target, *, to=None, exempt=False):
    """الربط كما يغيّره حامل الصلاحية من شاشة الشجرة."""
    return chart_service.update_account(
        _chart(people),
        target.pk,
        name=target.name,
        payment_class=target.payment_class,
        requires_payee=target.requires_payee,
        requires_attachment=target.requires_attachment,
        budget_item_id=to.pk if to is not None else None,
        budget_exempt=exempt,
    )


def _mapped(budget, target):
    row_ = BudgetAccountMap.objects.filter(budget=budget, account=target).first()
    return row_.item if row_ is not None else None


def test_R49_account_exempt_at_approval_stays_exempt_until_the_next_budget(desk, invariants_hold):
    """قرار المالك في المراجعة 10: بعد الاعتماد يُضاف حساب جديد فقط (القسم 12.1)."""
    exempt, linked = account("54211"), account("54202")
    assert exempt.budget_exempt
    budget = approved_budget(desk)
    year = budget.fiscal_year
    kept, other = item_of("54202"), item_of("54201")
    assert (_mapped(budget, exempt), _mapped(budget, linked)) == (None, kept)

    # المعفى عند الاعتماد يُربط بعده: الربط يُحفظ على الحساب، وسنته المعتمدة لا تأخذه.
    exempt = _set_link(desk, exempt, to=other)
    assert (exempt.budget_exempt, exempt.budget_item) == (False, other)
    assert _mapped(budget, exempt) is None
    assert mapping.item_for(exempt, year) is None
    posted = entry(desk.fm, [line("54211", 400, 0), line("11104", 0, 400)], source="PAYMENT")
    assert posted.lines.get(account=exempt).budget_item_id is None
    assert position(other.code).spent == D("0")
    # ولو عُدّل ربطه مرة أخرى أو أُعيد إعفاؤه.
    _set_link(desk, exempt, exempt=True)
    exempt = _set_link(desk, exempt, to=kept)
    assert _mapped(budget, exempt) is None

    # القائم المربوط يحتفظ بربطه.
    linked = _set_link(desk, linked, to=other)
    assert (_mapped(budget, linked), mapping.item_for(linked, year)) == (kept, kept)

    # موازنة السنة التالية تأخذ الربطين الجديدين.
    following = fiscal_service.create_next_year(desk.fm)
    next_budget = draft_budget(desk, year=following.year)
    assert (_mapped(next_budget, exempt), _mapped(next_budget, linked)) == (kept, other)
    # وإن أُعفي قبل اعتمادها ثم اعتُمدت، ثبت إعفاؤه فيها هي.
    _set_link(desk, exempt, exempt=True)
    budget_service.submit_budget(desk.vice, following.year)
    next_budget = budget_service.decide_budget(desk.dean, following.year, confirm=True)
    exempt = _set_link(desk, exempt, to=kept)
    assert _mapped(next_budget, exempt) is None


def test_R49_account_created_after_approval_joins_the_approved_map(desk):
    budget = approved_budget(desk)
    category = account("54201").parent
    target = chart_service.create_account(
        _chart(desk),
        category_id=category.pk,
        name="حساب استُحدث بعد الاعتماد",
        payment_class=account("54201").payment_class,
        budget_item_id=item_of("54201").pk,
    )
    assert _mapped(budget, target) == item_of("54201")
    # صار حساباً قائماً في الخريطة: ربطه لا يتغير في هذه السنة.
    target = _set_link(desk, target, to=item_of("54202"))
    assert _mapped(budget, target) == item_of("54201")


def test_R49_reserved_account_first_activated_after_approval_counts_as_new(desk):
    """حساب محجوز: معطَّل بلا ربط ولا إعفاء عند الاعتماد. لا ربط قائماً له يتغير."""
    reserved = account("54203")
    Account.objects.filter(pk=reserved.pk).update(is_active=False, budget_item=None)
    budget = approved_budget(desk)
    assert _mapped(budget, reserved) is None

    reserved = _set_link(desk, reserved, to=item_of("54201"))
    chart_service.set_active(_chart(desk), reserved.pk, active=True)
    assert _mapped(budget, reserved) == item_of("54201")


def _by_migration(budget):
    """خطوة البيانات في ترحيل القاعدة، كما تعمل على قاعدة فيها موازنة معتمدة."""
    from django.apps import apps

    step = importlib.import_module("budgets.migrations.0003_budget_exempt_accounts")
    step.record_standing_exemptions(apps, SimpleNamespace(connection=connection))


@pytest.mark.parametrize(
    "record", [mapping.record_exemptions, _by_migration], ids=["service", "migration"]
)
def test_R49_exemptions_of_a_budget_approved_before_the_rule_are_recorded_as_they_stand(
    desk, record
):
    """موازنة اعتُمدت قبل القاعدة: يُسجَّل إعفاء ما هو معفى اليوم، وما أُعيد ربطه قبلها يبقى بربطه."""
    budget = approved_budget(desk)
    still, relinked = account("54211"), account("54202")
    assert still.budget_exempt and not relinked.budget_exempt
    # حالها قبل القاعدة: لا إعفاء مسجَّل. وحساب في الخريطة غير معفى اليوم، أياً كان حاله عند الاعتماد.
    mapping.forget_exemptions(budget)
    was = _mapped(budget, relinked)
    assert was is not None

    record(budget)
    assert _mapped(budget, relinked) == was
    still = _set_link(desk, still, to=item_of("54201"))
    assert _mapped(budget, still) is None


def test_R49_upgrade_of_a_database_with_an_approved_budget_records_its_exemptions(
    committed_db, django_db_blocker
):
    """الترحيل بأمره، لا خطوته وحدها: جدول الإعفاء يُنشأ ويُملأ في معاملة واحدة باتصال المالك.

    اتصال آخر لا يرى الجدول قبل تثبيته، فكان تحديث قاعدة فيها موازنة معتمدة يتوقف هنا.
    """
    with django_db_blocker.unblock():
        people = SimpleNamespace(
            dean=UserFactory(username="dean", role=Role.DEAN),
            vice=UserFactory(username="vice", role=Role.VICE_DEAN),
            fm=UserFactory(username="fm", role=Role.FINANCE_MANAGER),
        )
        call_command("seed_deduction_rules", verbosity=0)
        fiscal_service.set_go_live(people.fm, time.today().replace(month=1, day=1))
        budget = approved_budget(people)
        exempt, linked = account("54211"), account("54202")
        assert exempt.budget_exempt and _mapped(budget, linked) is not None

        # القاعدة كما كانت قبل القاعدة الجديدة: موازنة معتمدة ولا جدول إعفاء.
        call_command("migrate", "budgets", "0002_budget_commitments_reserve", verbosity=0)
        call_command("migrate", verbosity=0)

        recorded = set(budget.exempt_accounts.values_list("account__code", flat=True))
        assert exempt.code in recorded and linked.code not in recorded
        exempt = _set_link(people, exempt, to=item_of("54201"))
        assert _mapped(budget, exempt) is None


# ---------- البدء وسط السنة ----------


@pytest.fixture
def midyear(clock, staff, chart):
    """بدء التشغيل أول الشهر الجاري، وسط السنة."""
    fiscal_service.set_go_live(staff.fm, time.today().replace(day=1))
    return staff


def _opening_asset(code: str, amount: str) -> dict:
    card = {"description": "أجهزة قائمة", "cost": D(amount)}
    return {"account": account(code).pk, "amount": D(amount), "assets": [card]}


def test_pre_golive_actual_reduces_available_and_opening_assets_do_not(midyear, invariants_hold):
    """افتتاح 12101 بـ 1,000,000، وما صُرف قبل البدء على بنده 100,000 من سقف 300,000."""
    voucher = opening.save(midyear.fm, [_opening_asset("12101", "1000000")])
    attach(midyear.fm, voucher)
    voucher = services.submit(midyear.fm, voucher.pk)
    services.confirm(midyear.auditor, voucher.pk, version=voucher.version)
    code = item_of("12101").code
    approved_budget(midyear, {code: 300000}, before={code: 100000})
    assert available(code) == D("200000")
    assert position(code).spent == D("100000")
    assert balances.balance(account("12101")) == D("1000000")


def test_pre_golive_transfer_moves_from_reserve_to_item_once(midyear, invariants_hold):
    """مناقلة 50,000 سبقت البدء: الاحتياط ينقص 50,000 والبند يزيد 50,000، مرة واحدة."""
    reserve = reserve_item().code
    budget = approved_budget(
        midyear, {"2-17": 200000}, reserve=80000, moved={"2-17": 50000, reserve: 50000}
    )
    assert available("2-17") == D("250000")
    assert reserve_available() == D("30000")
    # قيد التخصيص بما بقي في الاحتياط، فرصيد 31103 يطابق متاحه (I4).
    assert budget.earmark_entry.lines.get(account__code="31103").credit == D("30000")
    assert balances.balance(account("31103")) == D("30000")
    assert check_all() == []


def test_pre_golive_amounts_must_be_consistent(midyear):
    reserve = reserve_item().code
    draft_budget(midyear, {"2-17": 200000}, reserve=80000, moved={"2-17": 50000})
    with refused("PRE_GOLIVE_TRANSFER_MISMATCH", 409):
        budget_service.submit_budget(midyear.vice, _year())
    rows = lines({"2-17": 200000}, reserve=40000, moved={"2-17": 50000, reserve: 50000})
    budget_service.save_budget(midyear.vice, _year(), lines=rows)
    with refused("RESERVE_OVERDRAWN", 409):
        budget_service.submit_budget(midyear.vice, _year())
    with refused("RESERVE_NOT_SPENDABLE"):
        budget_service.save_budget(
            midyear.vice, _year(), lines=lines(reserve=40000, before={reserve: 10})
        )


def test_pre_golive_amounts_are_refused_when_the_system_started_with_the_year(desk):
    budget_service.create_budget(desk.vice, _year())
    with refused("PRE_GOLIVE_NOT_ALLOWED"):
        budget_service.save_budget(desk.vice, _year(), lines=lines(before={"2-17": 100}))
