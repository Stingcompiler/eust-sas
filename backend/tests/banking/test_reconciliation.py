"""مطابقة البنك والعمولة البنكية (القسم 14.1، D29): R41 و R51 وحالات قبول المرحلة 9."""

import pytest

from accounts import fiscal_service
from accounts.models import Period, PeriodStatus
from banking import services as banking
from banking.models import BankReconciliation, ReconciliationStatus
from banking.services import MonthStatus
from core.errors import AppError
from core.models import AuditLog, Notification
from ledger import balances
from ledger.models import JournalEntry
from reports import settlement
from tests.banking import helpers
from tests.banking.helpers import D, day
from tests.budgets.helpers import approved_budget, available, item, item_of, transfer
from tests.factories import account
from tests.vouchers import flow
from vouchers import services
from vouchers.models import VoucherStatus, VoucherType
from workflow.paths import Path, Station

BANK = "11104"


def _refused(code: str):
    return pytest.raises(AppError, check=lambda error: error.app_code == code)


def test_outstanding_cheque_moves_to_the_next_month_and_both_differences_are_zero(
    office, invariants_hold
):
    """شيك لم يُصرف في شهره يُنقل معلَّقاً، فيُعلَّم في كشف الشهر التالي والفرق صفر في الشهرين."""
    office.clock.to(day(5, 20))
    helpers.deposit(office, BANK, 1000000, day(5, 20))
    flow.paid_payment(office, [flow.row("54201", 300000)], cash=BANK, method="CHEQUE")
    assert balances.balance(account(BANK)) == D("700000")
    deposit_line, cheque_line = helpers.bank_lines(BANK)

    office.clock.to(day(6, 2))
    may = helpers.open_month(office, BANK, 5)
    # الكشف بلا الشيك: رصيده 1,000,000 والدفاتر 700,000.
    may = helpers.fill(office, may, 1000000, cleared=[deposit_line])
    found = banking.standing(may)
    assert (found.book_balance, found.payments_outstanding) == (D("700000"), D("300000"))
    assert found.deposits_outstanding == D("0")
    assert found.unexplained == D("0")
    may = helpers.approve(office, may)
    assert (may.status, may.approved_by) == (ReconciliationStatus.APPROVED, office.fm)

    # يونيو بلا حركة، لكنه مطلوب: بند معلَّق منقول إليه.
    office.clock.to(day(7, 1))
    assert helpers.status_of(BANK, 6) == MonthStatus.REQUIRED
    june = helpers.open_month(office, BANK, 6)
    carried = banking.standing(june).lines
    assert [line.pk for line in carried] == [cheque_line.pk]
    june = helpers.fill(office, june, 700000, cleared=[cheque_line])
    assert banking.standing(june).unexplained == D("0")
    helpers.approve(office, june)
    # ومطابقة مايو ما زالت بلا فرق: الشيك ظهر في كشف شهر بعدها.
    may.refresh_from_db()
    assert may.status == ReconciliationStatus.APPROVED
    assert banking.standing(may).unexplained == D("0")
    assert banking.standing(may).payments_outstanding == D("300000")
    # لا شيء معلَّق بعد يونيو: يوليو يُطابَق برصيده وحده.
    assert not banking.overdue(account(BANK))


def test_reconciliation_shows_its_difference_until_it_is_explained(office):
    office.clock.to(day(5, 20))
    helpers.deposit(office, BANK, 1000000, day(5, 20))
    office.clock.to(day(6, 2))
    rec = helpers.open_month(office, BANK, 5)
    assert banking.standing(rec).unexplained is None
    codes = [row.code for row in banking.blockers(rec)]
    assert codes == ["STATEMENT_BALANCE_REQUIRED", "STATEMENT_FILE_REQUIRED"]
    rec = helpers.fill(office, rec, 994500)
    # رصيد الكشف أقل بعمولة لم تُسجَّل.
    assert banking.standing(rec).unexplained == D("-5500")
    with _refused("RECONCILIATION_DIFFERENCE"):
        helpers.approve(office, rec)
    helpers.charge(office, rec, 5500, day(5, 31))
    rec.refresh_from_db()
    found = banking.standing(rec)
    # سطر العمولة ظاهر في الكشف من غير تعليم: سُجّل منه.
    assert (found.book_balance, found.unexplained) == (D("994500"), D("0"))
    assert helpers.approve(office, rec).status == ReconciliationStatus.APPROVED


def test_R41_month_is_not_approved_while_an_earlier_required_month_is_draft(office):
    office.clock.to(day(5, 20))
    helpers.deposit(office, BANK, 1000000, day(5, 20))
    office.clock.to(day(6, 20))
    helpers.deposit(office, BANK, 500000, day(6, 20))
    office.clock.to(day(7, 2))
    may = helpers.fill(office, helpers.open_month(office, BANK, 5), 1000000)
    june = helpers.fill(office, helpers.open_month(office, BANK, 6), 1500000)
    assert banking.standing(june).unexplained == D("0")
    with _refused("RECONCILIATION_EARLIER_PENDING") as caught:
        helpers.approve(office, june)
    assert caught.value.details["months"] == [banking.month_label(may.period)]
    june.refresh_from_db()
    assert june.status == ReconciliationStatus.DRAFT
    # بالترتيب من الأقدم.
    helpers.approve(office, may)
    assert helpers.approve(office, june).status == ReconciliationStatus.APPROVED


def test_R41_a_required_month_that_was_never_started_blocks_the_following_one(office):
    office.clock.to(day(5, 20))
    helpers.deposit(office, BANK, 1000000, day(5, 20))
    office.clock.to(day(7, 2))
    # يونيو بلا حركة، لكن رصيده ليس صفراً: مطلوب.
    assert helpers.status_of(BANK, 6) == MonthStatus.REQUIRED
    helpers.reconciled(office, BANK, 5, 1000000)
    office.clock.to(day(8, 1))
    july = helpers.fill(office, helpers.open_month(office, BANK, 7), 1000000)
    with _refused("RECONCILIATION_EARLIER_PENDING"):
        helpers.approve(office, july)


def test_R41_bank_idle_for_eleven_months_is_reconciled_in_the_twelfth_directly(
    office, invariants_hold
):
    """حساب بلا رصيد ولا حركة أحد عشر شهراً ثم تحرك في الثاني عشر: الشهور المعفاة لا تُنتظر."""
    other = "11102"
    office.clock.to(day(12, 20))
    helpers.deposit(office, other, 250000, day(12, 20))
    office.clock.to(day(12, 31))
    states = banking.months(account(other))
    assert [row.status for row in states[:-1]] == [MonthStatus.EXEMPT] * 11
    assert all(row.reconciliation is None for row in states)
    # شهر معفى لا تُفتح له مطابقة.
    with _refused("RECONCILIATION_EXEMPT"):
        helpers.open_month(office, other, 11)
    rec = helpers.reconciled(office, other, 12, 250000)
    assert rec.status == ReconciliationStatus.APPROVED
    assert not BankReconciliation.objects.exclude(pk=rec.pk).exists()
    assert not banking.overdue(account(other))


def test_reconciliation_is_approved_from_the_last_day_of_its_month(office):
    office.clock.to(day(5, 20))
    helpers.deposit(office, BANK, 1000000, day(5, 20))
    rec = helpers.fill(office, helpers.open_month(office, BANK, 5), 1000000)
    with _refused("RECONCILIATION_MONTH_NOT_ENDED"):
        helpers.approve(office, rec)
    office.clock.to(day(5, 31))
    assert helpers.approve(office, rec).status == ReconciliationStatus.APPROVED


def test_R51_deposit_dated_in_an_exempt_month_makes_it_required_and_reopens_the_next(
    office, invariants_hold
):
    """إيداع بتاريخ في شهر معفى بعد اعتماد الشهر الذي يليه: المعفى يصير مطلوباً واللاحق يعود مسودة."""
    office.clock.to(day(5, 20))
    helpers.deposit(office, BANK, 1000000, day(5, 20))
    office.clock.to(day(6, 2))
    may = helpers.reconciled(office, BANK, 5, 1000000)
    assert helpers.status_of(BANK, 4) == MonthStatus.EXEMPT

    seen = Notification.objects.filter(kind="RECONCILIATION_REOPENED").count()
    late = helpers.deposit(office, BANK, 40000, day(4, 12))
    assert late.journal_entry.date == day(4, 12)
    assert helpers.status_of(BANK, 4) == MonthStatus.REQUIRED
    may.refresh_from_db()
    assert (may.status, may.approved_by, may.approved_at) == ("DRAFT", None, None)
    assert (
        Notification.objects.filter(kind="RECONCILIATION_REOPENED", user=office.fm).count()
        == seen + 1
    )
    log = AuditLog.objects.filter(action="RECONCILIATION_REOPENED").latest("id")
    assert (log.object_id, log.after["entry"]) == (str(may.pk), late.journal_entry_id)

    # تُراجَع وتُعتمد بالترتيب من الأقدم: مايو ينتظر أبريل، وإيداع أبريل معلَّق فيه حتى يُعلَّم.
    found = banking.standing(may)
    assert (found.deposits_outstanding, found.unexplained) == (D("40000"), D("0"))
    with _refused("RECONCILIATION_EARLIER_PENDING"):
        helpers.approve(office, may)
    helpers.reconciled(office, BANK, 4, 40000)
    # ظهر في كشف أبريل، فلم يعد معلَّقاً في مايو، ورصيد كشف مايو يُصحَّح.
    assert banking.standing(may).unexplained == D("-40000")
    may = helpers.fill(office, may, 1040000)
    assert helpers.approve(office, may).status == ReconciliationStatus.APPROVED


def test_R51_charge_dated_in_the_first_of_two_approved_months_reopens_both(office, invariants_hold):
    office.clock.to(day(5, 20))
    helpers.deposit(office, BANK, 1000000, day(5, 20))
    office.clock.to(day(6, 20))
    helpers.deposit(office, BANK, 500000, day(6, 20))
    office.clock.to(day(7, 2))
    may = helpers.reconciled(office, BANK, 5, 1000000)
    june = helpers.reconciled(office, BANK, 6, 1500000)
    assert not banking.overdue(account(BANK))

    paid = helpers.charge(office, may, 5500, day(5, 30))
    assert (paid.status, paid.journal_entry.date) == (VoucherStatus.PAID, day(5, 30))
    for rec in (may, june):
        rec.refresh_from_db()
        assert rec.status == ReconciliationStatus.DRAFT
    assert [row.period.month for row in banking.overdue(account(BANK))] == [5, 6]
    # أرصدتهما تغيّرت: الفرق يظهر حتى يُعدَّل رصيد الكشف المدخل.
    assert banking.standing(may).unexplained == D("5500")
    may = helpers.fill(office, may, 994500)
    june = helpers.fill(office, june, 1494500)
    helpers.approve(office, may)
    helpers.approve(office, june)
    assert not banking.overdue(account(BANK))


def test_R51_entry_in_a_later_month_leaves_earlier_reconciliations_approved(office):
    office.clock.to(day(5, 20))
    helpers.deposit(office, BANK, 1000000, day(5, 20))
    office.clock.to(day(6, 2))
    may = helpers.reconciled(office, BANK, 5, 1000000)
    helpers.deposit(office, BANK, 500000, day(6, 2))
    flow.paid_payment(office, [flow.row("54201", 1000)], cash="11101", method="CASH")
    may.refresh_from_db()
    assert may.status == ReconciliationStatus.APPROVED


def test_deposit_and_charge_confirmed_next_month_are_dated_in_their_own_month(
    office, invariants_hold
):
    """إيداع وعمولة بتاريخ فعلي في شهر يؤكدهما المدير المالي في الشهر التالي، بعد إعادة فتح فترته."""
    office.clock.to(day(6, 20))
    helpers.deposit(office, BANK, 1000000, day(6, 20))
    office.clock.to(day(7, 3))
    period = Period.objects.get(fiscal_year__year=day(6).year, month=6)
    fiscal_service.set_period_status(office.fm, period.pk, close=True)
    rec = helpers.open_month(office, BANK, 6)

    taken = helpers.submitted_charge(office, rec, 5500, day(6, 30))
    received = services.create_voucher(
        office.revenue,
        flow.receipt_body([flow.row("41101", 100000)], cash=BANK, effective_date=day(6, 29)),
    )
    received = services.submit(office.revenue, received.pk)
    for voucher in (taken, received):
        with flow.refused("PERIOD_CLOSED", 409):
            services.confirm(office.fm, voucher.pk, version=voucher.version)

    fiscal_service.set_period_status(office.fm, period.pk, close=False)
    actions = list(
        AuditLog.objects.filter(object_type="Period")
        .order_by("id")
        .values_list("action", flat=True)
    )
    assert actions == ["PERIOD_CLOSED", "PERIOD_REOPENED"]
    taken = services.confirm(office.fm, taken.pk, version=taken.version)
    received = services.confirm(office.fm, received.pk, version=received.version)
    for voucher, date in ((taken, day(6, 30)), (received, day(6, 29))):
        entry = voucher.journal_entry
        # يُقيَّد في شهره، ووقت التأكيد يبقى كما وقع.
        assert (entry.date, entry.period.month) == (date, 6)
        assert voucher.effective_date == date
        assert voucher.confirmed_at.date() == day(7, 3)
        assert entry.posted_at.date() == day(7, 3)
    assert banking.standing(rec).book_balance == D("1094500")


def test_R41_approval_is_refused_when_an_entry_was_posted_after_the_approver_read_it(
    office, invariants_hold
):
    """مطابقة بلا فرق أمام المدير المالي، ثم رُحّل إيداع بتاريخ في شهرها: سطر معلَّق لم يره.

    الإيداع يزيد الدفاتر والمعلَّق معاً، فالفرق يبقى صفراً ونسخة المطابقة كما هي.
    """
    office.clock.to(day(5, 20))
    helpers.deposit(office, BANK, 5000, day(5, 20))
    office.clock.to(day(6, 2))
    rec = helpers.fill(office, helpers.open_month(office, BANK, 5), 5000)
    (first_line,) = helpers.bank_lines(BANK)
    version, seen = rec.version, banking.lines_key(banking.standing(rec))

    helpers.deposit(office, BANK, 700, day(5, 30))
    rec.refresh_from_db()
    found = banking.standing(rec)
    assert (rec.version, found.unexplained, found.deposits_outstanding) == (
        version,
        D("0"),
        D("700"),
    )
    assert banking.blockers(rec, found) == []
    with _refused("RECONCILIATION_CHANGED"):
        banking.approve(office.fm, rec.pk, version=version, shown=seen)
    rec.refresh_from_db()
    assert (rec.status, rec.approved_by) == (ReconciliationStatus.DRAFT, None)

    # المحاسب لا يُمنع: ما لم يعلّمه يبقى معلَّقاً، ويراه في رد الحفظ.
    saved = banking.update_reconciliation(
        office.clerk,
        rec.pk,
        version=version,
        statement_balance=D("5000"),
        statement_file=rec.statement_file_id,
        cleared=[first_line.pk],
    )
    again = banking.standing(saved)
    assert again.deposits_outstanding == D("700")
    assert banking.lines_key(again) != seen
    # قرأها من جديد بسطرها المعلَّق، فيعتمدها.
    done = banking.approve(office.fm, rec.pk, version=saved.version, shown=banking.lines_key(again))
    assert done.status == ReconciliationStatus.APPROVED


def test_R41_stale_save_cannot_erase_the_mark_of_a_charge_posted_meanwhile(office, invariants_hold):
    """المراجعة 05: كشف رصيده 1,000، ثم عمولة 100 جعلت الدفاتر 900. الفرق 100 يبقى ظاهراً."""
    office.clock.to(day(5, 20))
    helpers.deposit(office, BANK, 1000, day(5, 20))
    office.clock.to(day(6, 2))
    rec = helpers.open_month(office, BANK, 5)
    (deposit_line,) = helpers.bank_lines(BANK)
    rec = helpers.fill(office, rec, 1000, cleared=[deposit_line])
    seen = rec.version
    assert banking.standing(rec).unexplained == D("0")

    helpers.charge(office, rec, 100, day(5, 31))
    charge_line = helpers.bank_lines(BANK).last()
    rec.refresh_from_db()
    # العلامة التلقائية تغيير في المطابقة: نسختها تزيد.
    assert rec.version > seen
    assert charge_line.reconciled.reconciliation_id == rec.pk

    def stale(version):
        return banking.update_reconciliation(
            office.clerk,
            rec.pk,
            version=version,
            statement_balance=D("1000"),
            statement_file=rec.statement_file_id,
            cleared=[deposit_line.pk],
        )

    # النافذة التي فُتحت قبل العمولة لا تحفظ ولا تعتمد.
    with _refused("RECONCILIATION_CHANGED"):
        stale(seen)
    with _refused("RECONCILIATION_CHANGED"):
        banking.approve(office.fm, rec.pk, version=seen)
    # وقائمة لا تذكر سطر العمولة لا تمحو علامته ولو حُفظت على النسخة الحالية.
    saved = stale(rec.version)
    charge_line.refresh_from_db()
    assert charge_line.reconciled.reconciliation_id == rec.pk
    found = banking.standing(saved)
    assert (found.book_balance, found.payments_outstanding) == (D("900"), D("0"))
    assert found.unexplained == D("100")
    with _refused("RECONCILIATION_DIFFERENCE"):
        helpers.approve(office, saved)
    saved.refresh_from_db()
    assert saved.status == ReconciliationStatus.DRAFT

    # يُحسم الفرق برصيد الكشف الصحيح، ثم تُعتمد.
    fixed = helpers.fill(office, saved, 900)
    assert banking.standing(fixed).unexplained == D("0")
    assert helpers.approve(office, fixed).status == ReconciliationStatus.APPROVED


def test_R11_only_the_finance_manager_closes_and_reopens_a_period(office):
    period = Period.objects.get(fiscal_year__year=day(3).year, month=3)
    for user in (office.auditor, office.dean, office.clerk, office.fm_deputy):
        # نائب المدير المالي بلا إنابة مفعَّلة لا يقفل.
        with pytest.raises(AppError, check=lambda error: error.status_code == 403):
            fiscal_service.set_period_status(user, period.pk, close=True)
    closed = fiscal_service.set_period_status(office.fm, period.pk, close=True)
    assert closed.status == PeriodStatus.CLOSED
    with _refused("PERIOD_STATE"):
        fiscal_service.set_period_status(office.fm, period.pk, close=True)
    assert fiscal_service.set_period_status(office.fm, period.pk, close=False).status == "OPEN"


def test_bank_charge_takes_its_own_path_account_and_date(office):
    office.clock.to(day(5, 20))
    helpers.deposit(office, BANK, 1000000, day(5, 20))
    office.clock.to(day(6, 2))
    rec = helpers.open_month(office, BANK, 5)
    entries = JournalEntry.objects.count()

    voucher = helpers.submitted_charge(office, rec, 5500, day(5, 31))
    # R20: لا رقم ولا قيد قبل تأكيد المدير المالي.
    assert (voucher.number, JournalEntry.objects.count()) == (None, entries)
    assert (voucher.path, voucher.current_station) == (Path.BANK_CHARGE, Station.FINANCE_MANAGER)
    with _refused("PERMISSION_DENIED"):
        services.confirm(office.auditor, voucher.pk, version=voucher.version)
    voucher = services.confirm(office.fm, voucher.pk, version=voucher.version)
    # بلا دمغة ولا استقطاع.
    assert flow.entry_lines(voucher) == [
        ("54208", D("5500"), D("0"), None),
        (BANK, D("0"), D("5500"), None),
    ]
    assert voucher.journal_entry.source == VoucherType.BANK_CHARGE

    def body(**changes):
        data = helpers.charge_body(rec, 100, day(5, 31))
        data.update(changes)
        return data

    wrong_account = body(lines=[flow.row("54201", 100)])
    with _refused("ACCOUNT_NOT_ALLOWED"):
        services.create_voucher(office.clerk, wrong_account)
    with _refused("CASH_ACCOUNT_INVALID"):
        services.create_voucher(office.clerk, body(cash_account=account("11101").pk))
    with _refused("RECONCILIATION_DATE_MISMATCH"):
        services.create_voucher(office.clerk, body(effective_date=day(6, 1)))
    # ما ينقص المسودة يُحفظ، ويُرفض عند الإرسال.
    for code, changes in (
        ("RECONCILIATION_REQUIRED", {"reconciliation": None}),
        ("EFFECTIVE_DATE_REQUIRED", {"effective_date": None}),
    ):
        draft = services.create_voucher(office.clerk, body(**changes))
        flow.attach(office.clerk, draft)
        with _refused(code):
            services.submit(office.clerk, draft.pk)
    other = helpers.deposit(office, "11102", 1000, day(5, 25))
    assert other.status == VoucherStatus.PAID
    mismatched = body(cash_account=account("11102").pk)
    with _refused("RECONCILIATION_ACCOUNT_MISMATCH"):
        services.create_voucher(office.clerk, mismatched)
    # موظف الإيرادات لا يُعدّ عمولة.
    with _refused("PERMISSION_DENIED"):
        services.create_voucher(office.revenue, body())


def test_R57_bank_charge_on_an_exhausted_item_posts_and_holds_later_spending(desk, invariants_hold):
    """عمولة على بند متاحه صفر تُرحَّل، ويظهر البند في «تجاوزات بعد الصرف»، وأي صرف عليه يتعلق."""
    charges = item_of("54208")
    # حساب صرف آخر على البند نفسه، قبل اعتماد الموازنة.
    sibling = account("54203")
    sibling.budget_item = charges
    sibling.save()
    approved_budget(desk, {charges.code: 0}, reserve=100000)
    desk.clock.to(day(5, 20))
    helpers.deposit(desk, BANK, 1000000, day(5, 20))
    desk.clock.to(day(6, 2))
    rec = helpers.open_month(desk, BANK, 5)
    assert available(charges.code) == D("0")

    paid = helpers.charge(desk, rec, 5500, day(5, 31))
    assert paid.status == VoucherStatus.PAID
    assert available(charges.code) == D("-5500")
    assert not paid.commitments.exists()

    report = settlement.overruns(desk.fm)
    (year,) = report["years"]
    (row,) = year["items"]
    assert (row["item"]["code"], row["deficit"], year["deficit"]) == (
        charges.code,
        D("5500"),
        D("5500"),
    )
    assert [(ref["id"], ref["amount"]) for ref in row["bank_charges"]] == [(paid.pk, D("5500"))]
    assert row["held_settlements"] == []

    # صرف جديد على البند العاجز يتعلق عند المراجع، أياً كان مبلغه.
    waiting = flow.advance(
        desk,
        flow.submitted_payment(desk.clerk, [flow.row("54203", 10)], cash=BANK),
        until=Station.INTERNAL_AUDITOR,
    )
    with _refused("BUDGET_EXCEEDED"):
        services.approve(desk.auditor, waiting.pk, version=waiting.version)
    waiting.refresh_from_db()
    assert waiting.status == VoucherStatus.ON_HOLD_BUDGET
    # عمولة ثانية تُرحَّل كذلك: لا حجز لها ولا فحص.
    helpers.charge(desk, rec, 500, day(5, 31))
    assert available(charges.code) == D("-6000")

    # يُغطّى العجز بمناقلة من الاحتياط، فيمر السند.
    transfer(desk, charges.code, 6010)
    assert available(charges.code) == D("10")
    waiting.refresh_from_db()
    waiting = services.approve(desk.auditor, waiting.pk, version=waiting.version)
    assert waiting.status == VoucherStatus.READY_TO_PAY
    assert settlement.overruns(desk.fm)["years"][0]["items"] == []
    assert item(charges.code) == charges


def test_reconciliation_is_prepared_by_the_clerk_and_approved_by_another(office):
    office.clock.to(day(5, 20))
    helpers.deposit(office, BANK, 1000000, day(5, 20))
    office.clock.to(day(6, 2))
    for user in (office.fm, office.treasurer, office.revenue):
        with _refused("PERMISSION_DENIED"):
            banking.open_reconciliation(
                user, account_id=account(BANK).pk, year=day(5).year, month=5
            )
    rec = helpers.open_month(office, BANK, 5)
    # فتح الشهر نفسه مرة أخرى يعيد مطابقته.
    assert helpers.open_month(office, BANK, 5).pk == rec.pk
    with _refused("RECONCILIATION_MONTH_INVALID"):
        helpers.open_month(office, BANK, 7)
    with _refused("NOT_FOUND"):
        banking.open_reconciliation(
            office.clerk, account_id=account("11101").pk, year=day(5).year, month=5
        )
    rec = helpers.fill(office, rec, 1000000)
    for user in (office.clerk, office.auditor, office.dean):
        with _refused("PERMISSION_DENIED"):
            banking.approve(user, rec.pk, version=rec.version)
    with _refused("RECONCILIATION_CHANGED"):
        banking.approve(office.fm, rec.pk, version=rec.version - 1)
    foreign = helpers.deposit(office, "11102", 1000, day(5, 25)).journal_entry.lines.first()
    with _refused("RECONCILED_LINE_INVALID"):
        helpers.fill(office, rec, 1000000, cleared=[foreign])
    rec = helpers.approve(office, rec)
    # المعتمدة لا تُعدَّل ولا تُعتمد مرتين.
    with _refused("RECONCILIATION_STATE"):
        helpers.fill(office, rec, 1)
    with _refused("RECONCILIATION_STATE"):
        helpers.approve(office, rec)
