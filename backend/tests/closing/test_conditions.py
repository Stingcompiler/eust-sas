"""شروط الإقفال (القسم 15.1): R37 و R57، وترتيب السنوات، وما يُعرض ولا يمنع."""

from decimal import Decimal

from accounts import fiscal_service
from accounts.models import FiscalYear, Period, PeriodStatus, YearStatus
from banking import services as banking
from banking.models import ReconciliationStatus
from banking.services import MonthStatus
from budgets import reserve_service
from closing import conditions
from closing import services as closing
from closing.models import ClosingEntryKind, ClosingStage, ClosingStatus
from core import time
from core.models import FinancialPolicy, OfflinePaymentPolicy
from ledger import balances
from ledger.models import EntrySource, JournalEntry
from tests.banking import helpers as bank
from tests.banking.test_fc import conversion_body, fc_conversion, fc_payment, fc_receipt
from tests.budgets.helpers import approved_budget, available, document, item, item_of
from tests.closing import helpers
from tests.closing.helpers import blocked
from tests.factories import account, entry
from tests.vouchers import flow
from tests.vouchers.flow import journal_body, refused, row
from vouchers import services as vouchers
from vouchers.models import JournalPurpose, VoucherStatus

D = Decimal
OTHER_BANK = "11102"
USD, HOLDING, FC_REVENUE = "11105", "21201", "41203"


def _year(number: int) -> FiscalYear:
    return FiscalYear.objects.get(year=number)


def _december(code: str, ended) -> banking.MonthState:
    return banking.months(account(code), until=ended)[-1]


# ---------- ترتيب المراحل والسنوات ----------


def test_R37_year_closes_after_its_last_day_and_years_close_in_order(office):
    first = time.today().year
    with blocked("YEAR_NOT_ENDED"):
        helpers.request(office, first)
    with blocked("YEAR_NOT_SOFT_CLOSED"):
        helpers.request(office, first, ClosingStage.FINAL)
    with refused("NOT_FOUND", 404):
        helpers.request(office, first + 1)

    # سنتان انتهتا ولم تُقفل الأولى: الثانية تنتظرها، مبدئياً ونهائياً.
    fiscal_service.create_next_year(office.fm)
    helpers.into_next_year(office)
    helpers.into_next_year(office)
    with blocked("EARLIER_YEAR_OPEN"):
        helpers.request(office, first + 1)
    helpers.close(office, first)
    with blocked("YEAR_NOT_OPEN"):
        helpers.request(office, first)
    helpers.close(office, first + 1)
    with blocked("EARLIER_YEAR_OPEN"):
        helpers.request(office, first + 1, ClosingStage.FINAL)
    helpers.close(office, first, ClosingStage.FINAL)
    with blocked("YEAR_CLOSED"):
        helpers.request(office, first, ClosingStage.FINAL)
    helpers.close(office, first + 1, ClosingStage.FINAL)
    assert [_year(first + n).status for n in (0, 1, 2)] == ["CLOSED", "CLOSED", "OPEN"]


def test_R38_fc_difference_from_a_soft_closed_year_is_closed_again_in_the_next_soft_closed_year(
    office, invariants_hold
):
    """قيد تسوية في سنة مقفلة مبدئياً يغيّر 21201: الاعتراف التكميلي يقع في السنة التالية، وهي
    مقفلة مبدئياً أيضاً، فيُقفل إيراده فيها بقيد تكميلي ولا يُرحَّل منه شيء إلى التي بعدها."""
    first = time.today().year
    fiscal_service.create_next_year(office.fm)
    ended = helpers.into_next_year(office)
    helpers.into_next_year(office)
    helpers.close(office, first)
    helpers.close(office, first + 1)

    posted = helpers.adjustment(
        office, [row("11101", debit=300), row(HOLDING, credit=300)], on=ended
    )
    [recognition] = helpers.closing_entries(first, ClosingEntryKind.FC_RECOGNITION)
    assert recognition.date == _year(first + 1).start_date
    assert helpers.lines(recognition) == [
        (HOLDING, D("300"), D("0")),
        (FC_REVENUE, D("0"), D("300")),
    ]
    assert recognition.closing_of.trigger == posted.journal_entry
    [again] = helpers.closing_entries(first + 1, ClosingEntryKind.CLOSING)
    assert helpers.lines(again) == [(FC_REVENUE, D("300"), D("0")), ("31102", D("0"), D("300"))]
    assert again.closing_of.trigger == recognition
    assert helpers.closing_entries(first + 1, ClosingEntryKind.FC_RECOGNITION) == []
    assert helpers.result_nets(first) == helpers.result_nets(first + 1) == {}
    assert helpers.balance(HOLDING) == D("0")


# ---------- R37: العملة الأجنبية ----------


def test_R37_fc_balance_on_the_last_day_blocks_closing(office):
    office.clock.to(bank.day(12, 20))
    fc_receipt(office, 1000, 570)
    ended = helpers.into_next_year(office)
    with blocked("FC_BALANCE_AT_YEAR_END") as caught:
        helpers.request(office, ended.year)
    [found] = caught.value.details["blockers"][0]["details"]["accounts"]
    assert (found["account"]["code"], found["fc_balance"], found["book_balance"]) == (
        USD,
        "1000.00",
        "570000.00",
    )
    assert FiscalYear.objects.get(year=ended.year).status == YearStatus.OPEN
    # حساب العملة لا يُحرَّك بسطر قيد تسوية: مخرجه سند تحويل وقع قبل نهاية السنة (السؤال 226).
    body = journal_body(
        JournalPurpose.YEAR_END_ADJUSTMENT,
        [row("11101", debit=570000), row(USD, credit=570000)],
        effective_date=ended,
    )
    with refused("FC_NOT_AVAILABLE"):
        vouchers.create_voucher(office.fm, body)


LATE = {
    "late_entry": True,
    "late_entry_reason": "حُوّل قبل نهاية السنة ولم يُسجَّل",
    "paper_ref": "تحويل-12",
}


def _paper_policy() -> None:
    policy = FinancialPolicy.load()
    policy.offline_payment_policy = OfflinePaymentPolicy.PAPER_THEN_ENTER
    policy.save()


def _late_conversion(people, amount, rate, signed_on, to="11101"):
    """تحويل وقع على الورق في `signed_on` وأُدخل بعده: مرّ محطاته بتوقيعاتها وبقي صرفه."""
    voucher = vouchers.create_voucher(people.clerk, conversion_body(amount, rate, to, **LATE))
    flow.attach(people.clerk, voucher)
    submitted = vouchers.submit(people.clerk, voucher.pk)
    return flow.advance(people, submitted, paper_signed_on=signed_on)


def _pay_on(people, voucher, date):
    return vouchers.pay(people.treasurer, voucher.pk, version=voucher.version, effective_date=date)


def test_R37_late_conversion_dated_before_the_year_end_clears_the_blocker(office, invariants_hold):
    """السؤال 226: تحويل وقع قبل نهاية السنة ولم يُسجَّل يُدخل متأخراً بتاريخه. يُحسب سعر خروجه
    على رصيد يومه، فيصير رصيد آخر يوم صفراً بالعملة وبالجنيه، وما قُبض في يناير يبقى بسعره."""
    office.clock.to(bank.day(12, 20))
    fc_receipt(office, 1000, 570)
    sold_on = bank.day(12, 28)
    ended = helpers.into_next_year(office, day=15)
    fc_receipt(office, 100, 600)
    with blocked("FC_BALANCE_AT_YEAR_END"):
        helpers.request(office, ended.year)
    # سياسة الكلية توقف الصرف خارج النظام: لا إدخال متأخراً.
    with refused("LATE_ENTRY_NOT_ALLOWED"):
        vouchers.create_voucher(office.clerk, conversion_body(1000, 650, **LATE))
    _paper_policy()

    voucher = _pay_on(office, _late_conversion(office, 1000, 650, sold_on), sold_on)
    assert (voucher.journal_entry.date, voucher.fiscal_year.year) == (sold_on, ended.year)
    assert flow.entry_lines(voucher) == [
        ("11101", D("650000"), D("0"), None),
        (USD, D("0"), D("570000"), None),
        (HOLDING, D("0"), D("80000"), None),
    ]
    usd = account(USD)
    at_end = (balances.fc_balance(usd, as_of=ended), balances.balance(usd, as_of=ended))
    assert at_end == (D("0"), D("0"))
    assert (balances.fc_balance(usd), balances.balance(usd)) == (D("100"), D("60000"))
    assert helpers.balance(HOLDING, as_of=ended) == D("650000")

    helpers.close(office, ended.year)
    [recognition] = helpers.closing_entries(ended.year, ClosingEntryKind.FC_RECOGNITION)
    assert helpers.lines(recognition) == [
        (HOLDING, D("650000"), D("0")),
        (FC_REVENUE, D("0"), D("650000")),
    ]
    assert helpers.balance(HOLDING) == D("60000")


def test_R37_conversion_approved_in_december_and_paid_with_its_date_clears_the_blocker(
    office, invariants_hold
):
    """المراجعة 03: تحويل عادي اعتُمد في آخر يوم وسُجّل صرفه في يناير بتاريخ يومه، بعد قبض جديد.
    يخرج بدفتري ديسمبر كله، فلا يبقى في آخر السنة عملة ولا مقابلها."""
    office.clock.to(bank.day(12, 31))
    fc_receipt(office, 100, 500)
    voucher = vouchers.create_voucher(office.clerk, conversion_body(100, 520))
    flow.attach(office.clerk, voucher)
    voucher = flow.advance(office, vouchers.submit(office.clerk, voucher.pk))
    ended = helpers.into_next_year(office, day=5)
    fc_receipt(office, 100, 700)

    paid = _pay_on(office, voucher, ended)
    assert (paid.journal_entry.date, paid.fiscal_year.year) == (ended, ended.year)
    usd = account(USD)
    assert (balances.fc_balance(usd, as_of=ended), balances.balance(usd, as_of=ended)) == (
        D("0"),
        D("0"),
    )
    assert (balances.fc_balance(usd), balances.balance(usd)) == (D("100"), D("70000"))
    helpers.close(office, ended.year)


def test_R37_late_conversion_is_bound_by_the_balance_of_its_day_and_by_later_exits(
    office, invariants_hold
):
    office.clock.to(bank.day(12, 20))
    fc_receipt(office, 1000, 570)
    before, sold_on = bank.day(12, 10), bank.day(12, 28)
    ended = helpers.into_next_year(office, day=15)
    fc_receipt(office, 100, 600)
    _paper_policy()
    # في الحساب اليوم 1,100 دولار، وفي يوم التحويل 1,000، وقبل قبض ديسمبر لا شيء.
    over = _late_conversion(office, 1100, 650, sold_on)
    with refused("FC_BALANCE_EXCEEDED", 409):
        _pay_on(office, over, sold_on)
    early = _late_conversion(office, 500, 650, before)
    with refused("FC_BALANCE_EXCEEDED", 409):
        _pay_on(office, early, before)

    # تحويل عادي في يناير يُؤرَّخ بيومه: لا يرفع المانع، وسعر خروجه حُسب على رصيد فيه دولار ديسمبر.
    fc_conversion(office, 400, 600)
    with blocked("FC_BALANCE_AT_YEAR_END") as caught:
        helpers.request(office, ended.year)
    [found] = caught.value.details["blockers"][0]["details"]["accounts"]
    assert found["fc_balance"] == "1000.00"
    late = _late_conversion(office, 600, 650, sold_on)
    entries = JournalEntry.objects.count()
    with refused("FC_LATER_EXIT", 409):
        _pay_on(office, late, sold_on)
    late.refresh_from_db()
    assert (late.status, JournalEntry.objects.count()) == (VoucherStatus.READY_TO_PAY, entries)


def test_R37_late_conversion_into_a_reconciled_bank_month_reopens_its_reconciliation(office):
    office.clock.to(bank.day(12, 20))
    fc_receipt(office, 1000, 570)
    bank.deposit(office, OTHER_BANK, 250000, time.today())
    sold_on = bank.day(12, 28)
    office.clock.to(bank.day(12, 31))
    december = bank.reconciled(office, OTHER_BANK, 12, 250000)
    ended = helpers.into_next_year(office)
    _paper_policy()

    _pay_on(office, _late_conversion(office, 1000, 650, sold_on, to=OTHER_BANK), sold_on)
    december.refresh_from_db()
    assert december.status == ReconciliationStatus.DRAFT
    # رصيد العملة زال، وبقي أن تُعتمد مطابقة الشهر الذي دخله التحويل.
    with blocked("RECONCILIATION_PENDING"):
        helpers.request(office, ended.year)
    bank.approve(office, bank.fill(office, december, 900000))
    assert helpers.close(office, ended.year).status == ClosingStatus.CONFIRMED


def test_R37_january_fc_receipt_does_not_block_and_recognition_takes_the_december_balance(
    office, invariants_hold
):
    """مثال القسم 13.3 ثم إقفال في فبراير: 21201 في آخر ديسمبر 520,000، وقبض يناير 60,000."""
    office.clock.to(bank.day(12, 10))
    fc_receipt(office, 1000, 570)
    fc_payment(office, 200, 600)
    bank.deposit(office, OTHER_BANK, 250000, time.today())
    office.clock.to(bank.day(12, 31))
    fc_conversion(office, 800, 650)
    december = bank.reconciled(office, OTHER_BANK, 12, 250000)
    assert helpers.balance(HOLDING) == D("520000")

    ended = helpers.into_next_year(office, day=15)
    received = fc_receipt(office, 100, 600)
    office.clock.to(time.today().replace(month=2, day=10))
    january = bank.reconciled(office, OTHER_BANK, 1, 250000)
    # فترتا آخر شهر وأول شهر مقفلتان: قيود الإقفال تُرحَّل فيهما (R5).
    last = Period.objects.get(fiscal_year__year=ended.year, month=12)
    first = Period.objects.get(fiscal_year__year=ended.year + 1, month=1)
    for period in (last, first):
        fiscal_service.set_period_status(office.fm, period.pk, close=True)
    receipt_lines = helpers.lines(received.journal_entry)
    usd = account(USD)
    cash = (balances.fc_balance(usd), balances.balance(usd))
    assert cash == (D("100"), D("60000"))

    helpers.close(office, ended.year)
    [closing_entry] = helpers.closing_entries(ended.year, ClosingEntryKind.CLOSING)
    assert (closing_entry.date, closing_entry.period) == (ended, last)
    [recognition] = helpers.closing_entries(ended.year, ClosingEntryKind.FC_RECOGNITION)
    assert (recognition.source, recognition.date, recognition.period) == (
        EntrySource.FC_RECOGNITION,
        first.start_date,
        first,
    )
    assert helpers.lines(recognition) == [
        (HOLDING, D("520000"), D("0")),
        (FC_REVENUE, D("0"), D("520000")),
    ]
    # 21201 يبقى فيه ما قُبض في يناير، و41203 زاد في السنة الجديدة بما اعتُرف به.
    assert helpers.balance(HOLDING) == D("60000")
    new_year = balances.account_totals(account(FC_REVENUE), date_from=first.start_date)
    assert (new_year.debit, new_year.credit) == (D("0"), D("520000"))
    assert helpers.result_nets(ended.year) == {}
    # خزينة العملة وسند قبض يناير كما هما.
    assert (balances.fc_balance(usd), balances.balance(usd)) == cash
    assert helpers.lines(received.journal_entry) == receipt_lines
    # لا مطابقة أُعيد فتحها ولا فترة: قيود الإقفال لا تمس حساب بنك.
    for rec in (december, january):
        rec.refresh_from_db()
        assert rec.status == ReconciliationStatus.APPROVED
    for period in (last, first):
        period.refresh_from_db()
        assert period.status == PeriodStatus.CLOSED


# ---------- R37: مطابقات البنك ----------


def test_R37_two_reopened_reconciliations_block_closing_until_both_are_approved_again(office):
    office.clock.to(bank.day(11, 20))
    bank.deposit(office, OTHER_BANK, 250000, time.today())
    office.clock.to(bank.day(11, 30))
    november = bank.reconciled(office, OTHER_BANK, 11, 250000)
    office.clock.to(bank.day(12, 31))
    december = bank.reconciled(office, OTHER_BANK, 12, 250000)
    ended = helpers.into_next_year(office)
    assert conditions.blockers(_year(ended.year), ClosingStage.SOFT) == []

    # عمولة ظهرت في كشف نوفمبر وسُجّلت بعد اعتماد الشهرين: يعودان مسودة (R51).
    bank.charge(office, november, 5500, ended.replace(month=11, day=30))
    with blocked("RECONCILIATION_PENDING") as caught:
        helpers.request(office, ended.year)
    [found] = caught.value.details["blockers"][0]["details"]["accounts"]
    assert found["account"]["code"] == OTHER_BANK and len(found["months"]) == 2
    bank.approve(office, bank.fill(office, november, 244500))
    with blocked("RECONCILIATION_PENDING") as caught:
        helpers.request(office, ended.year)
    assert len(caught.value.details["blockers"][0]["details"]["accounts"][0]["months"]) == 1
    bank.approve(office, bank.fill(office, december, 244500))
    assert helpers.close(office, ended.year).status == ClosingStatus.CONFIRMED


def test_R37_exempt_december_is_not_awaited_until_a_december_deposit_makes_it_required(
    office, invariants_hold
):
    """حساب صُفّر في نوفمبر: ديسمبر معفى فلا يُنتظر. إيداع بتاريخ ديسمبر بعد الإقفال المبدئي
    يجعله مطلوباً، فلا إقفال نهائي قبل اعتماد مطابقته."""
    office.clock.to(bank.day(11, 5))
    bank.deposit(office, OTHER_BANK, 250000, time.today())
    office.clock.to(bank.day(11, 20))
    helpers.cash_transfer(office, OTHER_BANK, "11101", 250000)
    office.clock.to(bank.day(11, 30))
    november = bank.reconciled(office, OTHER_BANK, 11, 0)
    ended = helpers.into_next_year(office)
    state = _december(OTHER_BANK, ended)
    assert (state.status, state.reconciliation) == (MonthStatus.EXEMPT, None)

    helpers.close(office, ended.year)
    posted = helpers.adjustment(
        office,
        [row(OTHER_BANK, debit=700), row("41101", credit=700)],
        on=ended.replace(day=15),
    )
    # يمس حساب بنك: أكّده العميد بعد المراجع.
    assert posted.steps.get(action="CONFIRM").actor == office.dean
    assert _december(OTHER_BANK, ended).status == MonthStatus.REQUIRED
    november.refresh_from_db()
    assert november.status == ReconciliationStatus.APPROVED
    with blocked("RECONCILIATION_PENDING"):
        helpers.request(office, ended.year, ClosingStage.FINAL)

    december = helpers.open_month(office, OTHER_BANK, ended.year, 12)
    bank.approve(office, bank.fill(office, december, 700))
    helpers.close(office, ended.year, ClosingStage.FINAL)
    assert _year(ended.year).status == YearStatus.CLOSED
    assert helpers.result_nets(ended.year) == {}


# ---------- R57 والاحتياط ----------


def test_R57_item_with_negative_available_blocks_soft_close_until_covered_from_the_reserve(
    desk, invariants_hold
):
    charges = item_of("54208")
    approved_budget(desk, {charges.code: 0}, reserve=100000)
    desk.clock.to(bank.day(12, 20))
    bank.deposit(desk, OTHER_BANK, 1000000, time.today())
    desk.clock.to(bank.day(12, 31))
    rec = bank.open_month(desk, OTHER_BANK, 12)
    bank.charge(desk, rec, 5500, time.today())
    bank.approve(desk, bank.fill(desk, rec, 994500))
    ended = helpers.into_next_year(desk)
    assert available(charges.code, year=ended.year) == D("-5500")

    with blocked("BUDGET_ITEM_NEGATIVE") as caught:
        helpers.request(desk, ended.year)
    [short] = caught.value.details["blockers"][0]["details"]["items"]
    assert (short["item"]["code"], short["available"]) == (charges.code, "-5500.00")

    # السنة المنتهية ما زالت مفتوحة: تُغطّى من احتياطها.
    reserve_service.create_transfer(
        desk.auditor,
        ended.year,
        to_item_id=item(charges.code).pk,
        amount=D("5500"),
        meeting_date=time.today(),
        attendees="العميد والوكيل والمدير المالي",
        minutes_id=document(desk.auditor),
    )
    assert available(charges.code, year=ended.year) == D("0")
    helpers.close(desk, ended.year)
    # باقي الاحتياط يعود إلى الفائض المرحّل: مدين 31103، دائن 31102.
    [released] = helpers.closing_entries(ended.year, ClosingEntryKind.RESERVE)
    assert (released.source, released.date) == (EntrySource.RESERVE_RELEASE, ended)
    assert helpers.lines(released) == [("31103", D("94500"), D("0")), ("31102", D("0"), D("94500"))]
    assert helpers.balance("31103") == D("0")


def test_closing_leaves_the_reserve_fund_cash_which_returns_by_a_transfer_voucher(
    desk, invariants_hold
):
    """القسم 15.2: مال الاحتياط في حساب مستقل لا يحركه قيد الإقفال. إعادته سند تحويل بتاريخه."""
    fund = account("11106")
    fund.is_active = True
    fund.save()
    policy = FinancialPolicy.load()
    policy.reserve_cash_account = fund
    policy.save()
    entry(desk.fm, [("11106", 900, 0), ("31101", 0, 900)], source="OPENING")
    approved_budget(desk, reserve=5000)
    ended = helpers.into_next_year(desk)

    helpers.close(desk, ended.year)
    [released] = helpers.closing_entries(ended.year)
    assert helpers.lines(released) == [("31103", D("5000"), D("0")), ("31102", D("0"), D("5000"))]
    assert helpers.balance("11106") == D("900")

    moved = helpers.cash_transfer(desk, "11106", "11101", 900)
    assert (moved.type, moved.journal_entry.date) == ("TRANSFER", time.today())
    assert helpers.lines(moved.journal_entry) == [
        ("11101", D("900"), D("0")),
        ("11106", D("0"), D("900")),
    ]
    assert helpers.balance("11106") == D("0")


# ---------- ما يُعرض ولا يمنع ----------


def test_closing_request_keeps_what_the_finance_manager_saw(college):
    with refused("CLOSING_NOTES_UNACKNOWLEDGED"):
        helpers.request(college, college.year, acknowledged=False)
    row_ = helpers.request(college, college.year)
    seen = row_.acknowledged
    assert seen["as_of"] == _year(college.year).end_date.isoformat()
    # الاستقطاعات التي لم تُورَّد في آخر يوم: تأمينات 40,000 ودمغة 2.
    assert [(item["account"]["code"], item["balance"]) for item in seen["deductions"]] == [
        ("21103", "40000.00"),
        ("21105", "2.00"),
    ]
    assert seen["custody"] == seen["receivables"] == seen["vouchers"] == []
    assert row_.status == ClosingStatus.PENDING_AUDITOR
    with refused("REQUEST_PENDING", 409):
        helpers.request(college, college.year)
    assert closing.withdraw(college.fm, row_.pk).status == ClosingStatus.WITHDRAWN
    assert _year(college.year).status == YearStatus.OPEN
