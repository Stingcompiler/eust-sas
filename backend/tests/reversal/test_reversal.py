"""العكس بعد الصرف (القسم 14.3، D26، D39): R35 و R56 و R59 وحالات قبول المرحلة 9."""

from decimal import Decimal

import pytest
from django.db import IntegrityError, transaction

from accounts import fiscal_service
from accounts.models import FiscalYear, YearStatus
from budgets.models import BudgetAccountMap
from core.errors import AppError
from core.invariants import check_all
from core.models import Notification
from ledger import balances
from ledger.models import EntrySource, JournalEntry
from reports import settlement
from tests.budgets.helpers import approved_budget, available, item, item_of, position
from tests.factories import account, entry, line
from tests.reversal import helpers
from tests.reversal.helpers import BANK, D, line_of
from tests.vouchers import flow
from vouchers import reversal, services
from vouchers.models import (
    Recovery,
    ReversalCase,
    ReversalRequest,
    ReversalStatus,
    VoucherStatus,
)

PRINTS, STATIONERY = "54201", "54202"
RECLASSIFY, RECOVERED, NOT_RECOVERED = (
    ReversalCase.RECLASSIFY,
    ReversalCase.RECOVERED,
    ReversalCase.NOT_RECOVERED,
)


def _refused(code: str):
    return pytest.raises(AppError, check=lambda error: error.app_code == code)


def _purchase(people, *amounts, cash=BANK):
    codes = (PRINTS, STATIONERY)
    rows = [flow.row(code, amount) for code, amount in zip(codes, amounts, strict=False)]
    return flow.paid_payment(people, rows, cash=cash)


def _actual(code: str) -> Decimal:
    return position(item_of(code).code).spent


# ---------- مثال القسم 14.3: 2-17 ثم 2-16 ثم الاسترداد ----------


def test_R56_reclassify_then_full_recovery_follows_the_bearing_line(office, invariants_hold):
    """صرف 100,000 على 2-17، إعادة تصنيف إلى 2-16، استرداد كامل: فعلي البندين يطابق الجدول."""
    prints, stationery = item_of(PRINTS), item_of(STATIONERY)
    assert (prints.code, stationery.code) == ("2-17", "2-16")
    ceiling = position(prints.code).ceiling
    voucher = _purchase(office, 100000)
    paid_line = line_of(voucher, PRINTS)
    assert paid_line.origin_line == paid_line.bearing_line
    assert (_actual(PRINTS), _actual(STATIONERY)) == (D("100000"), D("0"))

    moved = helpers.reclassify(office, voucher, PRINTS, STATIONERY)
    assert helpers.entry_of(moved) == [
        (STATIONERY, D("100000"), D("0")),
        (PRINTS, D("0"), D("100000")),
    ]
    assert (_actual(PRINTS), _actual(STATIONERY)) == (D("0"), D("100000"))
    paid_line.refresh_from_db()
    # سطر المدين صار الحامل، والأصل لا يتغير. لا أثر على النقد ولا الدمغة.
    bearing = moved.journal_entry.lines.get(debit__gt=0)
    assert (paid_line.bearing_line, paid_line.reclassified) == (bearing, True)
    assert paid_line.origin_line.account.code == PRINTS
    assert bearing.budget_item == stationery
    assert balances.balance(account(BANK)) == D("-100000")
    assert balances.balance(account("21105")) == D("1")
    voucher.refresh_from_db()
    assert voucher.status == VoucherStatus.PAID

    back = helpers.recover(office, voucher)
    # دائنه 54202 ببند 2-16: هو من يحمل المبلغ. والدمغة تُعكس مع آخر سطر.
    assert helpers.entry_of(back) == [
        (STATIONERY, D("0"), D("100000")),
        ("54210", D("0"), D("1")),
        ("21105", D("1"), D("0")),
        (BANK, D("100000"), D("0")),
    ]
    credit = back.journal_entry.lines.get(account__code=STATIONERY)
    assert (credit.budget_item, credit.reverses_line) == (stationery, bearing)
    assert (_actual(PRINTS), _actual(STATIONERY)) == (D("0"), D("0"))
    # المتاح في 2-17 لا يتجاوز سقفه، والسند معكوس.
    assert available(prints.code) == ceiling
    assert available(stationery.code) == position(stationery.code).ceiling
    voucher.refresh_from_db()
    assert voucher.status == VoucherStatus.REVERSED
    assert (back.net_amount, back.status) == (D("100000"), ReversalStatus.POSTED)
    assert balances.balance(account(BANK)) == D("0")
    assert balances.balance(account("21105")) == D("0")


def test_R56_recovery_restores_the_original_item_once_even_if_the_mapping_changed(
    office, invariants_hold
):
    prints = item_of(PRINTS)
    voucher = _purchase(office, 100000)
    assert _actual(PRINTS) == D("100000")
    # تغيّر ربط الحساب بعد الصرف: العكس يأخذ بند السطر الحامل، لا الربط الحالي.
    other = item("2-16")
    BudgetAccountMap.objects.filter(account=account(PRINTS)).update(item=other)
    back = helpers.recover(office, voucher)
    credit = back.journal_entry.lines.get(account__code=PRINTS)
    assert credit.budget_item == prints
    assert (position(prints.code).spent, position(other.code).spent) == (D("0"), D("0"))
    assert available(prints.code) == position(prints.code).ceiling


# ---------- الدمغة عند العكس الجزئي ----------


def test_shared_stamp_is_reversed_with_the_last_fully_recovered_line(office, invariants_hold):
    """سند شراء بسطرين: عكس سطر لا يعكس الدمغة، وعكس الثاني بعده يعكسها."""
    voucher = _purchase(office, 60000, 40000)
    first = helpers.recover(office, voucher, [(line_of(voucher, PRINTS), None)])
    assert helpers.entry_of(first) == [(PRINTS, D("0"), D("60000")), (BANK, D("60000"), D("0"))]
    assert balances.balance(account("21105")) == D("1")
    voucher.refresh_from_db()
    assert voucher.status == VoucherStatus.PAID
    assert line_of(voucher, PRINTS).recovery == Recovery.RECOVERED
    assert line_of(voucher, STATIONERY).recovery == Recovery.NONE

    second = helpers.recover(office, voucher, [(line_of(voucher, STATIONERY), None)])
    assert helpers.entry_of(second) == [
        (STATIONERY, D("0"), D("40000")),
        ("54210", D("0"), D("1")),
        ("21105", D("1"), D("0")),
        (BANK, D("40000"), D("0")),
    ]
    assert balances.balance(account("21105")) == D("0")
    assert balances.balance(account("54210")) == D("0")
    voucher.refresh_from_db()
    assert voucher.status == VoucherStatus.REVERSED


def test_reclassified_line_still_stands_so_the_stamp_is_kept(office, invariants_hold):
    """إعادة تصنيف سطر واسترداد الآخر: السطر المعاد تصنيفه قائم، فلا تُعكس الدمغة."""
    voucher = _purchase(office, 60000, 40000)
    helpers.reclassify(office, voucher, PRINTS, "54203")
    back = helpers.recover(office, voucher, [(line_of(voucher, STATIONERY), None)])
    assert helpers.entry_of(back) == [
        (STATIONERY, D("0"), D("40000")),
        (BANK, D("40000"), D("0")),
    ]
    assert balances.balance(account("21105")) == D("1")
    voucher.refresh_from_db()
    assert voucher.status == VoucherStatus.PAID


def test_payee_stamp_is_reversed_with_the_last_line_of_that_payee(office, invariants_hold):
    """مستفيد له سطران ودمغة واحدة في سند حوافز: عكس سطر لا يعكسها، وعكس الثاني يعكسها."""
    person = flow.payee(office.clerk, "موظف الحافز", "STAFF")
    voucher = flow.paid_payment(
        office,
        [flow.row("52201", 30000, payee=person), flow.row("52201", 20000, payee=person)],
        cash="11101",
        method="CASH",
    )
    assert flow.entry_lines(voucher)[-2:] == [
        ("11101", D("0"), D("49999"), None),
        ("21105", D("0"), D("1"), person.pk),
    ]
    one, two = voucher.lines.filter(kind="NORMAL").order_by("line_no")
    first = helpers.recover(office, voucher, [(one, None)], recovered_to_account="11101")
    assert helpers.entry_of(first) == [
        ("52201", D("0"), D("30000")),
        ("11101", D("30000"), D("0")),
    ]
    second = helpers.recover(office, voucher, [(two, None)], recovered_to_account="11101")
    # الدمغة لم يستلمها: يسقط التزامها وينقص ما يُسترد منه.
    assert helpers.entry_of(second) == [
        ("52201", D("0"), D("20000")),
        ("21105", D("1"), D("0")),
        ("11101", D("19999"), D("0")),
    ]
    assert second.net_amount == D("19999")
    assert balances.balance(account("11101")) == D("0")
    assert balances.balance(account("21105")) == D("0")
    # R59: سطر العكس يحمل مستفيد سطره الأصلي.
    payees = set(second.journal_entry.lines.filter(account__code="52201").values_list("payee"))
    assert payees == {(person.pk,)}
    voucher.refresh_from_db()
    assert voucher.status == VoucherStatus.REVERSED


def test_partial_recovery_uses_up_the_right_and_keeps_the_line_and_the_stamp(
    office, invariants_hold
):
    """استرداد 30,000 من سطر 100,000: السطر قائم بـ 70,000، الدمغة لا تُعكس، وطلب آخر يُرفض."""
    voucher = _purchase(office, 100000)
    target = line_of(voucher, PRINTS)
    back = helpers.recover(office, voucher, [(target, 30000)])
    assert helpers.entry_of(back) == [(PRINTS, D("0"), D("30000")), (BANK, D("30000"), D("0"))]
    target.refresh_from_db()
    assert (target.recovery, target.recovered_amount, target.amount) == (
        Recovery.RECOVERED,
        D("30000"),
        D("100000"),
    )
    assert _actual(PRINTS) == D("70000")
    assert balances.balance(account("21105")) == D("1")
    voucher.refresh_from_db()
    assert voucher.status == VoucherStatus.PAID
    for case in (RECOVERED, NOT_RECOVERED):
        with _refused("LINE_ALREADY_RECOVERED"):
            helpers.ask(office.clerk, voucher, case, [(target, 70000)])
    with _refused("RECLASSIFY_AFTER_RECOVERY"):
        helpers.ask(office.clerk, voucher, RECLASSIFY, [(target, None)], target_account=STATIONERY)
    for amount in (0, 100001):
        other = _purchase(office, 100000)
        with _refused("RECOVERY_AMOUNT_INVALID"):
            helpers.ask(office.clerk, other, RECOVERED, [(line_of(other, PRINTS), amount)])


# ---------- R35: الحقّان مرة واحدة، والفصل بين المهام ----------


def test_R35_each_right_of_a_line_is_used_once(office, invariants_hold):
    voucher = _purchase(office, 100000)
    target = line_of(voucher, PRINTS)
    helpers.reclassify(office, voucher, PRINTS, STATIONERY)
    # إعادة تصنيف ثانية تُرفض، ولو إلى حساب آخر.
    with _refused("LINE_ALREADY_RECLASSIFIED"):
        helpers.ask(office.clerk, voucher, RECLASSIFY, [(target, None)], target_account="54203")
    # إعادة التصنيف لا تستنفد حق الاسترداد.
    helpers.recover(office, voucher)
    # استرداد ثانٍ يُرفض ولو اختلف نوعه، وإعادة التصنيف لا تُقبل بعد الاسترداد.
    again = _purchase(office, 5000)
    helpers.recover(office, again)
    for case in (RECOVERED, NOT_RECOVERED, RECLASSIFY):
        with _refused("VOUCHER_REVERSED"):
            helpers.ask(office.clerk, again, case)
    partly = _purchase(office, 5000, 4000)
    first = line_of(partly, PRINTS)
    helpers.charge_debtor(
        office, partly, [(first, None)], debtor=flow.payee(office.clerk, "مورّد المطبوعات").pk
    )
    for case in (RECOVERED, NOT_RECOVERED):
        with _refused("LINE_ALREADY_RECOVERED"):
            helpers.ask(office.clerk, partly, case, [(first, None)])
    with _refused("RECLASSIFY_AFTER_RECOVERY"):
        helpers.ask(office.clerk, partly, RECLASSIFY, [(first, None)], target_account="54203")


def test_R35_a_line_takes_one_open_request_at_a_time(office):
    voucher = _purchase(office, 60000, 40000)
    first = line_of(voucher, PRINTS)
    pending = helpers.ask(office.clerk, voucher, RECOVERED, [(first, None)])
    with _refused("REVERSAL_PENDING") as caught:
        helpers.ask(office.clerk2, voucher, NOT_RECOVERED, [(first, None)], debtor=None)
    assert caught.value.details["request"] == pending.pk
    with _refused("REVERSAL_PENDING"):
        helpers.ask(office.clerk, voucher, RECOVERED)
    # السطر الآخر حر.
    helpers.ask(office.clerk, voucher, RECOVERED, [(line_of(voucher, STATIONERY), None)])
    # رفض الطلب يحرر حق سطره.
    reversal.reject(office.fm, pending.pk, reason="المبلغ لم يُسترد بعد", version=pending.version)
    helpers.recover(office, voucher, [(first, None)])
    assert JournalEntry.objects.filter(source=EntrySource.REVERSAL).count() == 1


def test_R35_requester_never_approves_his_own_request(office):
    voucher = _purchase(office, 100000)
    request = helpers.ask(office.clerk, voucher, RECOVERED)
    # الطلب يطلبه مُعدّ السند أو محاسب بدوره، لا غيرهما.
    for user in (office.fm, office.auditor, office.treasurer, office.revenue, office.payroll):
        with _refused("PERMISSION_DENIED"):
            helpers.ask(user, _purchase(office, 10), RECOVERED)
    # المحطات بترتيبها: المدير المالي ثم المراجع الداخلي.
    with _refused("PERMISSION_DENIED"):
        reversal.approve(office.auditor, request.pk, version=request.version)
    # من قدّم الطلب صار مديراً مالياً: لا يوافق على طلبه.
    flow.swap_roles(office.clerk, office.fm)
    with pytest.raises(AppError) as caught:
        reversal.approve(office.clerk, request.pk, version=request.version)
    assert (caught.value.app_code, caught.value.status_code) == ("SEGREGATION_VIOLATION", 403)
    flow.swap_roles(office.clerk, office.fm)
    request = reversal.approve(office.fm, request.pk, version=request.version)
    assert (request.status, request.fm_approved_by) == (ReversalStatus.FM_APPROVED, office.fm)
    with _refused("PERMISSION_DENIED"):
        reversal.approve(office.fm, request.pk, version=request.version)
    request = reversal.approve(office.auditor, request.pk, version=request.version)
    # استرداد نقدي: لا قيد حتى يؤكد أمين الخزينة الاستلام.
    assert (request.status, request.journal_entry) == (ReversalStatus.AUDITOR_APPROVED, None)
    assert Notification.objects.filter(kind="REVERSAL_AWAITING_CASH", user=office.treasurer)
    with _refused("PERMISSION_DENIED"):
        reversal.receive(office.fm, request.pk, version=request.version)
    with _refused("REVERSAL_CHANGED"):
        reversal.receive(office.treasurer, request.pk, version=request.version - 1)
    request = reversal.receive(office.treasurer, request.pk, version=request.version)
    assert (request.status, request.received_by) == (ReversalStatus.POSTED, office.treasurer)
    # والقاعدة نفسها قيد في قاعدة البيانات.
    with pytest.raises(IntegrityError), transaction.atomic():
        ReversalRequest.objects.filter(pk=request.pk).update(fm_approved_by=office.clerk)


def test_reversal_needs_a_reason_a_posted_voucher_and_a_reversible_type(office):
    voucher = _purchase(office, 1000)
    with _refused("REVERSAL_REASON_REQUIRED"):
        helpers.ask(office.clerk, voucher, RECOVERED, reason="  ")
    with _refused("VOUCHER_NOT_POSTED"):
        helpers.ask(office.clerk, flow.submitted_payment(office.clerk), RECOVERED)
    with _refused("CASH_ACCOUNT_REQUIRED"):
        helpers.ask(office.clerk, voucher, RECOVERED, recovered_to_account="54201")
    with _refused("TARGET_ACCOUNT_REQUIRED"):
        helpers.ask(office.clerk, voucher, RECLASSIFY)
    with _refused("RECLASSIFY_SAME_ACCOUNT"):
        helpers.ask(office.clerk, voucher, RECLASSIFY, target_account=PRINTS)
    # حساب لا يُكتب عليه في سند صرف لا يُعاد التصنيف إليه.
    for code in ("54208", "41101", "11101"):
        with _refused("ACCOUNT_NOT_ALLOWED"):
            helpers.ask(office.clerk, voucher, RECLASSIFY, target_account=code)
    with _refused("DEBTOR_REQUIRED"):
        helpers.ask(office.clerk, voucher, NOT_RECOVERED)
    stranger = _purchase(office, 500)
    with _refused("REVERSAL_LINE_INVALID"):
        helpers.ask(office.clerk, voucher, RECOVERED, [(line_of(stranger, PRINTS), None)])
    # سند القبض لا يُعكس بطلب عكس.
    received = flow.receipt(office)
    with _refused("PERMISSION_DENIED"):
        helpers.ask(office.clerk, received, RECOVERED)
    with _refused("REVERSAL_TYPE_NOT_ALLOWED"):
        helpers.ask(office.revenue, received, RECOVERED)
    # سطر أصل ثابت يُسترد ببطاقاته، لا بمبلغ يُكتب عليه (tests/registers/test_recovery.py).
    card = {"description": "مراجع المكتبة", "cost": D("90000")}
    asset = flow.paid_payment(office, [flow.row("12104", 90000, assets=[card])])
    with _refused("ASSET_CARDS_REQUIRED"):
        helpers.ask(office.clerk, asset, RECOVERED, [(line_of(asset, "12104"), 5000)])


# ---------- NOT_RECOVERED والذمة ----------


def test_not_recovered_charges_the_recipient_who_repays_by_a_receipt(office, invariants_hold):
    supplier = flow.payee(office.clerk, "مورّد الأدوات")
    voucher = flow.paid_payment(office, [flow.row(PRINTS, 80000, payee=supplier)])
    request = helpers.ask(office.clerk, voucher, NOT_RECOVERED)
    request = helpers.approved(office, request)
    # لا نقد يُنتظر: يُرحَّل عند موافقة المراجع.
    assert request.status == ReversalStatus.POSTED
    assert helpers.entry_of(request) == [
        (PRINTS, D("0"), D("80000")),
        ("54210", D("0"), D("1")),
        ("21105", D("1"), D("0")),
        ("11303", D("80000"), D("0")),
    ]
    receivable = account("11303")
    assert balances.balance(receivable, payee=supplier) == D("80000")
    assert line_of(voucher, PRINTS).recovery == Recovery.RECEIVABLE
    voucher.refresh_from_db()
    assert voucher.status == VoucherStatus.REVERSED

    report = settlement.receivables(office.fm)
    section = next(row for row in report["sections"] if row["account"]["code"] == "11303")
    (row,) = section["rows"]
    assert (row["payee"]["id"], row["balance"], row["age_days"]) == (supplier.pk, D("80000"), 0)
    office.clock.days(40)
    # سداده بسند قبض سطره على 11303.
    flow.receipt(office, [flow.row("11303", 50000, payee=supplier)])
    assert balances.balance(receivable, payee=supplier) == D("30000")
    row = settlement.receivables(office.fm)["sections"][0]["rows"][0]
    assert (row["balance"], row["age_days"]) == (D("30000"), 40)
    # R60: السداد لا يتجاوز ذمته.
    with flow.refused("BALANCE_EXCEEDED"):
        flow.receipt(office, [flow.row("11303", 30001, payee=supplier)])


def test_receivable_is_written_off_by_a_journal_the_dean_confirms(office, invariants_hold):
    """القسم 14.4: مدين 54211، دائن 11303، بقرار مرفق وتأكيد العميد."""
    supplier = flow.payee(office.clerk, "مورّد تعذّر تحصيله")
    voucher = flow.paid_payment(office, [flow.row(PRINTS, 80000, payee=supplier)])
    helpers.charge_debtor(office, voucher)
    journal = services.create_voucher(
        office.fm,
        flow.journal_body(
            "WRITE_OFF",
            [flow.row("54211", debit=80000), flow.row("11303", credit=80000, payee=supplier)],
            effective_date=voucher.effective_date,
        ),
    )
    flow.attach(office.fm, journal)
    journal = services.submit(office.fm, journal.pk)
    journal = services.approve(office.auditor, journal.pk, version=journal.version)
    journal = services.confirm(office.dean, journal.pk, version=journal.version)
    assert journal.status == VoucherStatus.PAID
    assert balances.balance(account("11303"), payee=supplier) == D("0")
    assert balances.balance(account("54211")) == D("80000")
    assert settlement.receivables(office.fm)["sections"][0]["rows"] == []


def test_cash_correction_of_a_recovered_voucher_is_refused(office):
    """تصحيح نقد لسند استُرد كله يُرفض، ولما استُرد بعضه في حدود الباقي."""
    whole = _purchase(office, 1000)
    helpers.recover(office, whole)
    correction = [flow.row(BANK, debit=1000), flow.row("11102", credit=1000)]

    def correct(original, lines):
        body = flow.journal_body(
            "CASH_CORRECTION", lines, corrects_voucher=original, effective_date=original.date
        )
        return services.create_voucher(office.fm, body)

    with flow.refused("CORRECTION_ORIGINAL_INVALID"):
        correct(whole, correction)
    partly = _purchase(office, 1000)
    helpers.recover(office, partly, [(line_of(partly, PRINTS), 400)])
    with flow.refused("CORRECTION_EXCEEDS_ORIGINAL") as caught:
        correct(partly, correction)
    assert caught.value.details == {"remaining": "600.00", "requested": "1000.00"}
    correct(partly, [flow.row(BANK, debit=600), flow.row("11102", credit=600)])


# ---------- السنوات ----------


def _next_year(people):
    """أول السنة التالية، وموازنتها معتمدة."""
    following = fiscal_service.create_next_year(people.fm)
    people.clock.to(following.start_date.replace(day=10))
    approved_budget(people, year=following.year)
    return following


def test_R56_recovery_from_a_prior_year_credits_41204_and_touches_no_item(office, invariants_hold):
    voucher = _purchase(office, 100000)
    year = voucher.fiscal_year
    spent = position(item_of(PRINTS).code, year=year.year).spent
    following = _next_year(office)
    # السنة السابقة أُقفلت نهائياً، وبند السنة الجديدة بلا حركة.
    FiscalYear.objects.filter(pk=year.pk).update(status=YearStatus.CLOSED)
    ceiling = position(item_of(PRINTS).code, year=following.year).ceiling
    cash = balances.balance(account(BANK))

    back = helpers.recover(office, voucher)
    assert back.journal_entry.fiscal_year == following
    # النقد يزيد 100,000 والمتاح يبقى سقفه.
    assert balances.balance(account(BANK)) - cash == D("100000")
    assert available(item_of(PRINTS).code, year=following.year) == ceiling
    # كل دائن كان سيقع على مصروف يقع على 41204، ومنه مصروف الدمغة.
    assert helpers.entry_of(back) == [
        ("41204", D("0"), D("100000")),
        ("41204", D("0"), D("1")),
        ("21105", D("1"), D("0")),
        (BANK, D("100000"), D("0")),
    ]
    lines = back.journal_entry.lines
    assert set(lines.values_list("budget_item", flat=True)) == {None}
    assert lines.filter(account__code="41204", reverses_line__isnull=False).count() == 2
    # السنة السابقة لا تتغير، ولا يزيد متاح أي بند في أي سنة.
    assert position(item_of(PRINTS).code, year=year.year).spent == spent
    assert position(item_of(PRINTS).code, year=following.year).spent == D("0")
    assert balances.balance(account("41204")) == D("100001")
    voucher.refresh_from_db()
    assert voucher.status == VoucherStatus.REVERSED
    # I10 يُفحص على سلسلة السطر، فيصح للاسترداد على حساب الإيراد.
    assert line_of(voucher, PRINTS).recovered_amount == D("100000")


def test_reclassify_stays_inside_the_voucher_year(office, invariants_hold):
    voucher, soft, final = (_purchase(office, amount) for amount in (100000, 700, 500))
    year = voucher.fiscal_year
    _next_year(office)
    # سنة السند انتهت ولم تُقفل: القيد بتاريخ آخر يوم فيها، وأثره على بنودها.
    moved = helpers.reclassify(office, voucher, PRINTS, STATIONERY)
    assert (moved.journal_entry.date, moved.journal_entry.fiscal_year) == (year.end_date, year)
    assert position(item_of(STATIONERY).code, year=year.year).spent == D("100000")

    # سنة أُقفلت مبدئياً: بقيد تسوية نهاية السنة.
    FiscalYear.objects.filter(pk=year.pk).update(status=YearStatus.SOFT_CLOSED)
    adjusted = helpers.reclassify(office, soft, PRINTS, STATIONERY)
    assert adjusted.journal_entry.fiscal_year == year
    assert position(item_of(STATIONERY).code, year=year.year).spent == D("100700")
    # ومن سنة مقفلة نهائياً لا تُقبل.
    FiscalYear.objects.filter(pk=year.pk).update(status=YearStatus.CLOSED)
    with _refused("YEAR_CLOSED"):
        helpers.ask(office.clerk, final, RECLASSIFY, target_account=STATIONERY)


# ---------- R59 ----------


def test_R59_reversal_posts_on_a_deactivated_account_with_the_original_payee(
    office, invariants_hold
):
    person = flow.payee(office.clerk, "موظف الحافز", "STAFF")
    voucher = flow.paid_payment(
        office, [flow.row("52201", 30000, payee=person)], cash="11101", method="CASH"
    )
    target = account("52201")
    target.is_active = False
    target.save(update_fields=["is_active"])
    # حساب معطَّل لا يقبل سطراً يدوياً.
    with pytest.raises(AppError):
        entry(office.fm, [line(target, 10, 0, payee=person), line("11101", 0, 10)])
    back = helpers.recover(office, voucher, recovered_to_account="11101")
    credit = back.journal_entry.lines.get(account=target)
    assert (credit.credit, credit.payee_id) == (D("30000"), person.pk)
    assert back.journal_entry.source == EntrySource.REVERSAL
    assert back.journal_entry.reverses == voucher.journal_entry
    # القيد العكسي لا يُعكس.
    with pytest.raises(AppError, check=lambda error: error.app_code == "REVERSAL_OF_REVERSAL"):
        entry(
            office.fm,
            [line("11101", 0, 10), line(target, 10, 0, payee=person)],
            source=EntrySource.REVERSAL,
            reverses=back.journal_entry,
        )


def test_reversal_date_is_the_day_cash_came_back(office, invariants_hold):
    voucher = _purchase(office, 1000)
    office.clock.days(20)
    request = helpers.approved(office, helpers.ask(office.clerk, voucher, RECOVERED))
    came = voucher.effective_date.replace(day=voucher.effective_date.day + 5)
    for wrong, code in (
        (came.replace(month=came.month + 2), "DATE_FUTURE"),
        (voucher.effective_date.replace(day=1), "REVERSAL_DATE_BEFORE_VOUCHER"),
    ):
        with _refused(code):
            reversal.receive(
                office.treasurer, request.pk, version=request.version, received_on=wrong
            )
    request = reversal.receive(
        office.treasurer, request.pk, version=request.version, received_on=came
    )
    assert (request.entry_date, request.journal_entry.date) == (came, came)
    assert check_all() == []


def test_stamp_remitted_before_the_reversal_stays_as_a_debit_to_offset(office, invariants_hold):
    """دمغة وُرِّدت ثم عُكس سندها: رصيد 21105 مدين بها حتى يقابلها توريد لاحق، ولا زر توريد."""
    voucher = _purchase(office, 1000)
    flow.paid_payment(office, [flow.row("21105", 1)], cash=BANK)
    assert balances.balance(account("21105")) == D("0")
    helpers.recover(office, voucher)
    assert balances.balance(account("21105")) == D("-1")
    report = settlement.deductions_due(office.clerk)
    stamp = next(row for row in report["sections"] if row["account"]["code"] == "21105")
    assert (stamp["balance"], stamp["can_remit"]) == (D("-1"), False)
    with _refused("NOTHING_TO_REMIT"):
        settlement.remit_draft(office.clerk, account("21105").pk)
