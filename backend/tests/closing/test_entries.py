"""قيود الإقفال (القسم 15.2 و15.3): R38 و R59 و R11، والإقفال التكميلي بعد قيود التسوية."""

from decimal import Decimal

import pytest
from django.db import IntegrityError, transaction

from accounts import chart_service, fiscal_service
from accounts.models import FiscalYear, Period, PeriodStatus, YearStatus
from banking.models import ReconciliationStatus
from budgets.models import Commitment, CommitmentStatus
from closing.models import ClosingEntry, ClosingEntryKind, ClosingStage, YearClosing
from core.errors import AppError
from core.models import AuditLog, Permission
from tests.banking import helpers as bank
from tests.closing import helpers
from tests.closing.helpers import blocked
from tests.factories import account, entry, grant
from tests.vouchers.flow import journal_body, paid_payment, payee, payment_body, refused, row
from vouchers import services
from vouchers.models import JournalPurpose

D = Decimal
YEAR_END = JournalPurpose.YEAR_END_ADJUSTMENT


def _year(number: int) -> FiscalYear:
    return FiscalYear.objects.get(year=number)


def _end(college):
    return _year(college.year).end_date


# ---------- R38: بعد الإقفال المبدئي ----------


def test_R38_adjustment_after_soft_close_gets_a_supplementary_closing_and_results_stay_zero(
    college, invariants_hold
):
    helpers.close(college, college.year)
    [first] = helpers.closing_entries(college.year)
    first_lines = helpers.lines(first)
    ended = _end(college)
    # سنة مقفلة مبدئياً لا تقبل إلا قيد التسوية.
    with pytest.raises(AppError, check=lambda error: error.app_code == "YEAR_SOFT_CLOSED"):
        entry(college.fm, [("54202", 250, 0), ("54201", 0, 250)], date=ended)

    # بين حسابي مصروف: لا يمس نقداً، فيؤكده المراجع. إقفاله التكميلي بلا سطر على 31102.
    moved = helpers.adjustment(
        college, [row("54202", debit=250), row("54201", credit=250)], on=ended
    )
    assert moved.steps.get(action="CONFIRM").actor == college.auditor
    second = helpers.closing_entries(college.year)[-1]
    assert (second.source, second.date) == ("CLOSING", ended)
    assert helpers.lines(second) == [("54201", D("250"), D("0")), ("54202", D("0"), D("250"))]
    assert second.closing_of.trigger == moved.journal_entry
    assert helpers.result_nets(college.year) == {}

    # يمس بنكاً وإيراداً بتاريخ ديسمبر: يؤكده العميد، ويعيد مطابقة ديسمبر مسودة (R51).
    found = helpers.adjustment(
        college, [row("11104", debit=1000), row("41101", credit=1000)], on=ended
    )
    assert found.steps.get(action="CONFIRM").actor == college.dean
    third = helpers.closing_entries(college.year)[-1]
    assert helpers.lines(third) == [("41101", D("1000"), D("0")), ("31102", D("0"), D("1000"))]
    assert third.closing_of.trigger == found.journal_entry
    assert helpers.result_nets(college.year) == {}
    assert helpers.balance("31102") == D("1037299") + D("1000")
    # قيد الإقفال الأول لم يُحذف ولم يُعدَّل، والقيود ثلاثة.
    assert helpers.lines(first) == first_lines
    kinds = ClosingEntry.objects.filter(fiscal_year__year=college.year).values_list(
        "kind", "trigger"
    )
    assert [kind for kind, _ in kinds] == [ClosingEntryKind.CLOSING] * 3
    college.rec.refresh_from_db()
    assert college.rec.status == ReconciliationStatus.DRAFT

    # لا إقفال نهائي قبل اعتماد المطابقة التي أُعيد فتحها.
    with blocked("RECONCILIATION_PENDING"):
        helpers.request(college, college.year, ClosingStage.FINAL)
    book = helpers.balance("11104", as_of=ended)
    bank.approve(college, bank.fill(college, college.rec, book))
    helpers.close(college, college.year, ClosingStage.FINAL)
    assert _year(college.year).status == YearStatus.CLOSED


def test_R38_adjustment_on_21201_after_soft_close_recognizes_the_difference_on_the_first_day(
    office, invariants_hold
):
    ended = helpers.into_next_year(office)
    helpers.close(office, ended.year)
    # سنة بلا حركة: لا قيد مبلغه صفر (R53).
    assert helpers.closing_entries(ended.year) == []
    first_day = _year(ended.year + 1).start_date

    more = helpers.adjustment(office, [row("11101", debit=300), row("21201", credit=300)], on=ended)
    # سطر على 21201: يؤكده العميد.
    assert more.steps.get(action="CONFIRM").actor == office.dean
    [up] = helpers.closing_entries(ended.year)
    assert (up.source, up.date) == ("FC_RECOGNITION", first_day)
    assert helpers.lines(up) == [("21201", D("300"), D("0")), ("41203", D("0"), D("300"))]
    assert up.closing_of.trigger == more.journal_entry

    less = helpers.adjustment(office, [row("21201", debit=100), row("11101", credit=100)], on=ended)
    down = helpers.closing_entries(ended.year)[-1]
    assert (down.source, down.date) == ("FC_RECOGNITION", first_day)
    assert helpers.lines(down) == [("41203", D("100"), D("0")), ("21201", D("0"), D("100"))]
    assert down.closing_of.trigger == less.journal_entry
    assert helpers.balance("21201") == D("0")
    assert helpers.balance("41203") == D("200")


def test_R38_adjustment_never_takes_a_line_on_the_reserve_or_the_surplus(office):
    ended = helpers.into_next_year(office)
    helpers.close(office, ended.year)
    for code in ("31103", "31102"):
        body = journal_body(
            YEAR_END, [row("54201", debit=10), row(code, credit=10)], effective_date=ended
        )
        with refused("ACCOUNT_SYSTEM"):
            services.create_voucher(office.fm, body)


def test_R38_closed_year_takes_no_entry_and_its_status_never_goes_back(college):
    ended = _end(college)
    helpers.close(college, college.year)
    # المقفلة مبدئياً لا تعود مفتوحة، ولو كُتب على الجدول مباشرة.
    with pytest.raises(IntegrityError), transaction.atomic():
        FiscalYear.objects.filter(year=college.year).update(status=YearStatus.OPEN)
    with refused("ATTACHMENT_REQUIRED"):
        helpers.request(college, college.year, ClosingStage.FINAL, report_id=None)
    final = helpers.close(college, college.year, ClosingStage.FINAL)
    assert final.external_report is not None
    year = _year(college.year)
    assert year.status == YearStatus.CLOSED
    assert not Period.objects.filter(fiscal_year=year).exclude(status=PeriodStatus.CLOSED).exists()
    assert not Commitment.objects.filter(
        fiscal_year=year, status__in=(CommitmentStatus.ACTIVE, CommitmentStatus.PENDING_BUDGET)
    ).exists()

    lines = [row("54202", debit=250), row("54201", credit=250)]
    with refused("YEAR_CLOSED"):
        services.create_voucher(college.fm, journal_body(YEAR_END, lines, effective_date=ended))
    for options in ({}, {"adjustment": True}, {"source": "CLOSING"}):
        with pytest.raises(AppError, check=lambda error: error.app_code == "YEAR_CLOSED"):
            entry(college.fm, [("54202", 250, 0), ("54201", 0, 250)], date=ended, **options)
    for stage in ClosingStage.values:
        with pytest.raises(AppError, check=lambda error: error.app_code == "CLOSING_BLOCKED"):
            helpers.request(college, college.year, stage)
    for status in (YearStatus.OPEN, YearStatus.SOFT_CLOSED):
        with pytest.raises(IntegrityError), transaction.atomic():
            FiscalYear.objects.filter(year=college.year).update(status=status)
    assert YearClosing.objects.filter(fiscal_year=year).count() == 2
    actions = AuditLog.objects.filter(object_type="YearClosing").values_list("action", flat=True)
    assert sorted(set(actions)) == [
        "YEAR_CLOSED",
        "YEAR_CLOSE_REQUESTED",
        "YEAR_CLOSE_REVIEWED",
        "YEAR_SOFT_CLOSED",
    ]


def test_R11_period_of_a_finally_closed_year_is_never_reopened(college):
    helpers.close(college, college.year)
    december = Period.objects.get(fiscal_year__year=college.year, month=12)
    # مقفلة مبدئياً: المدير المالي ما زال يقفل الفترة ويفتحها، وكلاهما في سجل التدقيق.
    fiscal_service.set_period_status(college.fm, december.pk, close=True)
    fiscal_service.set_period_status(college.fm, december.pk, close=False)
    logged = AuditLog.objects.filter(object_type="Period", object_id=str(december.pk))
    assert [row.action for row in logged.order_by("id")] == ["PERIOD_CLOSED", "PERIOD_REOPENED"]

    helpers.close(college, college.year, ClosingStage.FINAL)
    december.refresh_from_db()
    assert december.status == PeriodStatus.CLOSED
    for close in (False, True):
        with pytest.raises(AppError, check=lambda error: error.app_code == "YEAR_CLOSED"):
            fiscal_service.set_period_status(college.fm, december.pk, close=close)
    december.refresh_from_db()
    assert december.status == PeriodStatus.CLOSED


# ---------- R59 ----------


def test_R59_closing_zeroes_payroll_incentives_and_fee_refunds_with_one_line_and_no_payee(
    december, invariants_hold
):
    """سنة فيها كشف مرتبات، وحوافز لمستفيدَين، واسترداد رسوم لطالبَين."""
    second = payee(december.clerk, "موظف الحافز الثاني", "STAFF")
    paid_payment(december, [row("52201", 20000, payee=second)], cash="11101", method="CASH")
    students = [payee(december.clerk, f"طالب {name}", "STUDENT") for name in ("أول", "ثان")]
    paid_payment(
        december,
        [row("41901", 50000, payee=student) for student in students],
        cash="11101",
        method="CASH",
    )
    before = {code: helpers.balance(code) for code in ("52101", "52201", "41901")}
    assert before == {"52101": D("160000"), "52201": D("320000"), "41901": D("100000")}
    helpers.cross(december)

    helpers.close(december, december.year)
    [closing_entry] = helpers.closing_entries(december.year)
    rows = helpers.lines(closing_entry)
    for code, amount in before.items():
        assert [row_ for row_ in rows if row_[0] == code] == [(code, D("0"), amount)]
    assert len({row_[0] for row_ in rows}) == len(rows)
    assert not closing_entry.lines.filter(payee__isnull=False).exists()
    assert helpers.result_nets(december.year) == {}

    # R44 باقية: لا صرف يدوياً على حساب المرتبات بعد الإقفال.
    with refused("ACCOUNT_NOT_ALLOWED"):
        services.create_voucher(december.clerk, payment_body([row("52101", 10)]))
    # حساب مصروف له رصيد في سنة لم تُقفل نهائياً لا يُعطَّل، ولو صفّره قيد الإقفال.
    grant(december.fm, Permission.MANAGE_CHART)
    incentives = account("52201")
    with refused("ACCOUNT_HAS_BALANCE", 409):
        chart_service.set_active(december.fm, incentives.pk, active=False)
    helpers.close(december, december.year, ClosingStage.FINAL)
    assert not chart_service.set_active(december.fm, incentives.pk, active=False).is_active
