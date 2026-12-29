"""محرك القيود: R1 و R2 و R3 و R5 و R6 و R7 و R18 و R36 و R38 و R44 و R49 و R53 و R59."""

import datetime
from decimal import Decimal

import pytest
from django.contrib.admin.sites import all_sites
from django.db import transaction
from django.urls import get_resolver
from freezegun import freeze_time

from accounts.models import Account, FiscalYear, Payee, Period, PeriodStatus, YearStatus
from budgets.models import BudgetItem
from core import time
from core.errors import AppError
from core.models import AuditLog
from ledger import services
from ledger.models import JournalEntry, JournalLine, Sequence
from tests.factories import account, entry, line

pytestmark = pytest.mark.django_db


def refused(code: str):
    """سياق يتوقع رفض الترحيل برمز الخطأ، ويتأكد بعده أن لا قيد ولا رقم."""
    return _Refused(code)


class _Refused:
    def __init__(self, code: str):
        self.code = code

    def __enter__(self):
        self.entries = JournalEntry.objects.count()
        self.numbers = dict(Sequence.objects.values_list("key", "last_value"))
        self.raises = pytest.raises(AppError)
        self.info = self.raises.__enter__()
        return self

    def __exit__(self, *exc):
        handled = self.raises.__exit__(*exc)
        assert self.info.value.app_code == self.code
        assert JournalEntry.objects.count() == self.entries
        assert dict(Sequence.objects.values_list("key", "last_value")) == self.numbers
        return handled


def payee(name: str = "أحمد محمد") -> Payee:
    return Payee.objects.create(name=name, search_name=name, kind="STAFF")


def year_dates() -> tuple[datetime.date, datetime.date]:
    """يومان في سنة اليوم: آخر يونيو وثاني يوليو. الاختبار يجمّد الوقت بعدهما."""
    year = time.today().year
    return datetime.date(year, 6, 30), datetime.date(year, 7, 2)


# ---------- الترحيل ----------


def test_post_entry_creates_a_posted_entry_with_its_lines_and_audit(books):
    made = entry(
        books.fm,
        [("54201", "1500.50", 0), ("11102", 0, "1500.50")],
        description="  مطبوعات  ",
    )
    assert (made.number, made.source, made.description) == (1, "JOURNAL", "مطبوعات")
    assert made.posted_by == books.fm and made.posted_at is not None
    assert made.fiscal_year.year == time.today().year
    assert made.period.month == time.today().month
    rows = list(made.lines.order_by("line_no").values_list("line_no", "account__code", "debit"))
    assert rows == [(1, "54201", Decimal("1500.50")), (2, "11102", Decimal("0.00"))]
    assert set(made.lines.values_list("date", flat=True)) == {made.date}
    log = AuditLog.objects.get(action="ENTRY_POSTED")
    assert log.user == books.fm and log.object_id == str(made.pk)
    assert log.after["number"] == 1 and log.after["total"] == "1500.50"


def test_post_entry_refuses_whoever_does_not_write_financial_data(books):
    for person in (books.admin, books.viewer, books.fm_deputy):
        with pytest.raises(AppError) as error:
            entry(person, [("54201", 10, 0), ("11102", 0, 10)])
        assert error.value.status_code == 403
    assert not JournalEntry.objects.exists()


def test_post_entry_records_the_delegation_of_a_deputy(books):
    from core.models import Delegation, DelegationStatus

    today = time.today()
    delegation = Delegation.objects.create(
        role=books.fm.role,
        principal=books.fm,
        deputy=books.fm_deputy,
        start_date=today,
        end_date=today,
        reason="إجازة",
        status=DelegationStatus.ACTIVE,
        requested_by=books.fm,
    )
    entry(books.fm_deputy, [("54201", 10, 0), ("11102", 0, 10)])
    assert AuditLog.objects.get(action="ENTRY_POSTED").acting_for == delegation
    with pytest.raises(AppError):
        entry(books.fm, [("54201", 10, 0), ("11102", 0, 10)])


# ---------- R1 ----------


def test_R1_unbalanced_entry_is_refused(books):
    with refused("ENTRY_UNBALANCED") as result:
        entry(books.fm, [("54201", 100, 0), ("11102", 0, "99.99")])
    assert result.info.value.details == {"debit": "100.00", "credit": "99.99"}


def test_R1_database_refuses_an_unbalanced_entry_when_constraints_are_checked(books):
    """الفحص المؤجَّل نفسه الذي يجري عند تثبيت المعاملة. التثبيت الفعلي في test_committed."""
    from django.db import connection
    from django.db.utils import IntegrityError

    fiscal_year = FiscalYear.objects.get()
    with pytest.raises(IntegrityError) as error, transaction.atomic():
        made = JournalEntry.objects.create(
            fiscal_year=fiscal_year,
            period=fiscal_year.periods.get(month=time.today().month),
            number=1,
            date=time.today(),
            description="قيد خام غير متوازن",
            source="JOURNAL",
            posted_by=books.fm,
            posted_at=time.now(),
        )
        JournalLine.objects.create(
            entry=made, line_no=1, date=made.date, account=account("54201"), debit=100
        )
        with connection.cursor() as cursor:
            cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")
    assert "R1" in str(error.value)


# ---------- R2 ----------


def test_R2_line_is_debit_or_credit_and_positive(books):
    with refused("LINE_TWO_SIDED"):
        entry(books.fm, [("54201", 100, 100), ("11102", 0, 0)])
    with refused("AMOUNT_INVALID"):
        entry(books.fm, [("54201", -100, 0), ("11102", 0, -100)])
    with refused("AMOUNT_PRECISION"):
        entry(books.fm, [("54201", "10.001", 0), ("11102", 0, "10.001")])


def test_R2_amounts_are_decimal_never_float(books):
    with pytest.raises(TypeError):
        services.post_entry(
            date=time.today(),
            description="قيد",
            source="JOURNAL",
            lines=[
                services.Line(account=account("54201"), debit=10.5),
                services.Line(account=account("11102"), credit=10.5),
            ],
            posted_by=books.fm,
        )
    assert not JournalEntry.objects.exists()


def test_R2_database_refuses_a_two_sided_or_empty_line(books):
    from django.db.utils import IntegrityError

    made = entry(books.fm, [("54201", 10, 0), ("11102", 0, 10)])
    for debit, credit in ((5, 5), (0, 0), (-5, 0)):
        with pytest.raises(IntegrityError), transaction.atomic():
            JournalLine.objects.create(
                entry=made,
                line_no=9,
                date=made.date,
                account=account("54201"),
                debit=debit,
                credit=credit,
            )


# ---------- R3 و R44 و R59 ----------


def test_R3_posting_needs_an_active_level_4_account(books):
    with refused("ACCOUNT_NOT_POSTABLE"):
        entry(books.fm, [("542", 10, 0), ("11102", 0, 10)])
    # 11302 معطَّل في الشجرة الأولية.
    with refused("ACCOUNT_INACTIVE"):
        entry(books.fm, [("11302", 10, 0), ("11102", 0, 10)])


def test_R3_engine_reads_the_account_state_now_not_the_callers_copy(books):
    stale = account("54201")
    Account.objects.filter(pk=stale.pk).update(is_active=False)
    with refused("ACCOUNT_INACTIVE"):
        entry(books.fm, [(stale, 10, 0), ("11102", 0, 10)])


def test_R3_database_refuses_a_line_on_a_group_account(books):
    from django.db.utils import IntegrityError

    made = entry(books.fm, [("54201", 10, 0), ("11102", 0, 10)])
    with pytest.raises(IntegrityError) as error, transaction.atomic():
        JournalLine.objects.create(
            entry=made, line_no=9, date=made.date, account=account("542"), debit=10
        )
    assert "R3" in str(error.value)


def test_R44_payroll_only_account_takes_lines_from_payroll_alone(books):
    # 52101 مرتبات: payroll_only في الشجرة الأولية.
    assert account("52101").payroll_only
    with refused("ACCOUNT_PAYROLL_ONLY"):
        entry(books.fm, [("52101", 10, 0), ("11102", 0, 10)])
    assert entry(books.fm, [("52101", 10, 0), ("11102", 0, 10)], source="PAYROLL").number == 1


def test_R59_system_entries_post_on_inactive_and_payroll_only_accounts(books):
    Account.objects.filter(code="52101").update(is_active=False)
    closing = entry(books.fm, [("31102", 10, 0), ("52101", 0, 10)], source="CLOSING")
    assert closing.number == 1
    original = entry(books.fm, [("54201", 10, 0), ("11102", 0, 10)], source="PAYMENT")
    Account.objects.filter(code="54201").update(is_active=False)
    debit_line = original.lines.get(line_no=1)
    reversal = entry(
        books.fm,
        [line("11102", 10, 0), line("54201", 0, 10, reverses_line=debit_line)],
        source="REVERSAL",
        reverses=original,
    )
    assert reversal.reverses == original
    for source in ("FC_RECOGNITION", "RESERVE_EARMARK", "RESERVE_RELEASE"):
        assert entry(books.fm, [("52101", 10, 0), ("31102", 0, 10)], source=source)
    # قيد المستخدم يبقى مرفوضاً على الحساب المعطَّل.
    with refused("ACCOUNT_INACTIVE"):
        entry(books.fm, [("54201", 10, 0), ("11102", 0, 10)])


# ---------- R5 و R38 ----------


def test_R5_entry_lands_in_the_month_of_its_effective_date_not_of_its_confirmation(books):
    """قيد تاريخه الفعلي في شهر ووقت تأكيده في الشهر التالي يظهر في الشهر الأول."""
    effective, confirmed = year_dates()
    with freeze_time(f"{confirmed.isoformat()} 10:00:00"):
        made = entry(books.fm, [("54201", 100, 0), ("11102", 0, 100)], date=effective)
        assert time.today() == confirmed
    assert made.date == effective and made.period.month == effective.month
    assert time.org_tz() and made.posted_at.astimezone(time.org_tz()).date() == confirmed
    from ledger import balances

    expense = account("54201")
    first_month = balances.account_totals(
        expense, date_from=effective.replace(day=1), date_to=effective
    )
    next_month = balances.account_totals(
        expense, date_from=confirmed.replace(day=1), date_to=confirmed
    )
    assert (first_month.debit, next_month.debit) == (Decimal("100.00"), Decimal("0.00"))


def test_R5_date_must_fall_in_an_open_period(books):
    effective, confirmed = year_dates()
    Period.objects.filter(month=effective.month).update(status=PeriodStatus.CLOSED)
    with freeze_time(f"{confirmed.isoformat()} 10:00:00"):
        with refused("PERIOD_CLOSED") as result:
            entry(books.fm, [("54201", 100, 0), ("11102", 0, 100)], date=effective)
        assert result.info.value.status_code == 409
        # المدير المالي يعيد فتح الفترة فيُقبل القيد (R11).
        Period.objects.filter(month=effective.month).update(status=PeriodStatus.OPEN)
        assert entry(books.fm, [("54201", 100, 0), ("11102", 0, 100)], date=effective)


def test_R5_date_outside_any_fiscal_year_or_in_the_future_is_refused(books):
    today = time.today()
    with refused("PERIOD_NOT_FOUND"):
        entry(books.fm, [("54201", 1, 0), ("11102", 0, 1)], date=today.replace(year=today.year - 1))
    with refused("ENTRY_DATE_FUTURE"):
        entry(books.fm, [("54201", 1, 0), ("11102", 0, 1)], date=today + datetime.timedelta(days=1))


def test_R5_closing_entries_post_into_a_closed_period(books):
    effective, confirmed = year_dates()
    Period.objects.filter(month=effective.month).update(status=PeriodStatus.CLOSED)
    with freeze_time(f"{confirmed.isoformat()} 10:00:00"):
        lines = [("31103", 10, 0), ("31102", 0, 10)]
        for source in ("CLOSING", "FC_RECOGNITION"):
            assert entry(books.fm, lines, date=effective, source=source)
        # قيد باقي الاحتياط يولّده الإقفال، وغيره من قيود الاحتياط يتبع الفترة.
        assert entry(books.fm, lines, date=effective, source="RESERVE_RELEASE", year_close=True)
        with refused("PERIOD_CLOSED"):
            entry(books.fm, lines, date=effective, source="RESERVE_RELEASE")
        with pytest.raises(ValueError, match="year_close"):
            entry(books.fm, lines, date=effective, source="JOURNAL", year_close=True)


def test_R38_closed_year_takes_no_entry_and_soft_closed_takes_adjustments_only(books):
    lines = [("54201", 10, 0), ("11102", 0, 10)]
    FiscalYear.objects.update(status=YearStatus.SOFT_CLOSED)
    with refused("YEAR_SOFT_CLOSED"):
        entry(books.fm, lines)
    assert entry(books.fm, lines, adjustment=True)
    assert entry(books.fm, [("31102", 10, 0), ("54201", 0, 10)], source="CLOSING")
    FiscalYear.objects.update(status=YearStatus.CLOSED)
    for options in ({}, {"adjustment": True}, {"source": "CLOSING"}):
        with refused("YEAR_CLOSED"):
            entry(books.fm, lines, **options)


def test_R38_database_refuses_an_entry_in_a_closed_year(books):
    from django.db.utils import IntegrityError

    fiscal_year = FiscalYear.objects.get()
    FiscalYear.objects.update(status=YearStatus.CLOSED)
    with pytest.raises(IntegrityError) as error, transaction.atomic():
        JournalEntry.objects.create(
            fiscal_year=fiscal_year,
            period=fiscal_year.periods.get(month=1),
            number=1,
            date=fiscal_year.start_date,
            description="قيد خام",
            source="JOURNAL",
            posted_by=books.fm,
            posted_at=time.now(),
        )
    assert "R38" in str(error.value)


def test_R5_database_refuses_an_entry_dated_outside_its_period(books):
    from django.db.utils import IntegrityError

    fiscal_year = FiscalYear.objects.get()
    with pytest.raises(IntegrityError) as error, transaction.atomic():
        JournalEntry.objects.create(
            fiscal_year=fiscal_year,
            period=fiscal_year.periods.get(month=1),
            number=1,
            date=fiscal_year.start_date.replace(month=2),
            description="قيد خام",
            source="JOURNAL",
            posted_by=books.fm,
            posted_at=time.now(),
        )
    assert "R5" in str(error.value)


# ---------- R6 ----------


def test_R6_correction_is_a_new_entry_linked_to_the_original(books):
    original = entry(books.fm, [("54201", 100, 0), ("11102", 0, 100)], source="PAYMENT")
    debit_line = original.lines.get(line_no=1)
    reversal = entry(
        books.fm,
        [line("11102", 100, 0), line("54201", 0, 100, reverses_line=debit_line)],
        source="REVERSAL",
        reverses=original,
    )
    assert list(original.reversed_by.all()) == [reversal]
    assert reversal.lines.get(line_no=2).reverses_line == debit_line
    # الأصل كما هو.
    assert JournalEntry.objects.get(pk=original.pk).description == original.description
    assert original.lines.count() == 2


def test_q291_opening_entry_is_reversed_whole_and_once_by_an_opening_entry(books):
    """تصحيح الأرصدة الافتتاحية (QUESTIONS 291): عكس القيد الافتتاحي مصدره `OPENING`، وسطوره
    سطور أصله كلها بالطرف المقابل، ومرة واحدة."""
    debtor = Payee.objects.create(name="مدين عند البدء", search_name="مدين عند البدء", kind="STAFF")
    date = time.today().replace(month=1, day=1)
    first = [
        line("11104", 900, 0),
        line("11303", 100, 0, payee=debtor),
        line("11105", 250, 0, fc_amount=Decimal("100"), fx_rate=Decimal("2.5")),
        line("31101", 0, 1250),
    ]
    original = entry(books.fm, first, source="OPENING", date=date)
    payment = entry(books.fm, [("54201", 100, 0), ("11104", 0, 100)], source="PAYMENT")

    mirror = [
        line("11104", 0, 900),
        line("11303", 0, 100, payee=debtor),
        line("11105", 0, 250, fc_amount=Decimal("100"), fx_rate=Decimal("2.5")),
        line("31101", 1250, 0),
    ]
    # ليس عكساً جزئياً ولا بمبلغ آخر ولا بمستفيد آخر، ولا لقيد غير افتتاحي، ولا بمصدر آخر.
    wrong = {
        "partial": mirror[:1] + [line("31101", 900, 0)],
        "amount": [line("11104", 0, 800), *mirror[1:3], line("31101", 1150, 0)],
        "payee": [mirror[0], line("11303", 0, 100), *mirror[2:]],
        "same side": first,
    }
    for lines in wrong.values():
        with refused("REVERSAL_NOT_MIRROR"):
            entry(books.fm, lines, source="OPENING", reverses=original, date=date)
    with refused("REVERSAL_LINK_INVALID"):
        entry(
            books.fm,
            [("11104", 100, 0), ("54201", 0, 100)],
            source="OPENING",
            reverses=payment,
        )
    with refused("REVERSAL_LINK_INVALID"):
        entry(books.fm, mirror, source="JOURNAL", reverses=original, date=date)

    # الحساب عُطّل بعد الافتتاح: عكسه يُرحَّل عليه (R59).
    Account.objects.filter(code="11303").update(is_active=False)
    counter = services.reverse_opening(original, description="عكس لتصحيحه", posted_by=books.fm)
    assert (counter.source, counter.reverses, counter.date) == ("OPENING", original, date)
    assert [
        (row.account.code, row.debit, row.credit, row.payee, row.fc_amount, row.fx_rate)
        for row in counter.lines.select_related("account", "payee").order_by("line_no")
    ] == [
        ("11104", 0, 900, None, None, None),
        ("11303", 0, 100, debtor, None, None),
        ("11105", 0, 250, None, Decimal("100"), Decimal("2.5")),
        ("31101", 1250, 0, None, None, None),
    ]
    # R49: سطور الافتتاح وعكسه بلا بند موازنة، ولا مرجع سطر معكوس.
    assert set(counter.lines.values_list("budget_item", "reverses_line")) == {(None, None)}
    logged = AuditLog.objects.get(action="ENTRY_POSTED", object_id=counter.pk)
    assert logged.after["reverses"] == original.pk
    # مرة واحدة، وعكسه لا يُعكس.
    with refused("ENTRY_ALREADY_REVERSED"):
        services.reverse_opening(original, description="عكس ثانٍ", posted_by=books.fm)
    with refused("REVERSAL_LINK_INVALID"):
        services.reverse_opening(counter, description="عكس العكس", posted_by=books.fm)
    assert JournalEntry.objects.count() == 3


def test_R6_reversal_link_rules(books):
    original = entry(books.fm, [("54201", 100, 0), ("11102", 0, 100)], source="PAYMENT")
    debit_line = original.lines.get(line_no=1)
    back = [line("11102", 100, 0), line("54201", 0, 100, reverses_line=debit_line)]
    with refused("REVERSAL_LINK_INVALID"):
        entry(books.fm, back, source="REVERSAL")
    with refused("REVERSAL_LINK_INVALID"):
        entry(books.fm, [("11102", 100, 0), ("54201", 0, 100)], reverses=original)
    with refused("REVERSES_LINE_NOT_ALLOWED"):
        entry(books.fm, back)
    with refused("REVERSES_LINE_SAME_SIDE"):
        entry(
            books.fm,
            [line("54201", 100, 0, reverses_line=debit_line), line("11102", 0, 100)],
            source="REVERSAL",
            reverses=original,
        )
    reversal = entry(books.fm, back, source="REVERSAL", reverses=original)
    # القيد العكسي لا يُعكس.
    with refused("REVERSAL_OF_REVERSAL"):
        entry(
            books.fm,
            [("54201", 100, 0), ("11102", 0, 100)],
            source="REVERSAL",
            reverses=reversal,
        )


def test_R6_no_api_route_and_no_admin_page_writes_entries(books):
    """لا منفذ يعدّل قيداً أو يحذفه، والجدولان غير مسجَّلين في لوحة Django admin."""
    registered = {model for site in all_sites for model in site._registry}
    assert JournalEntry not in registered and JournalLine not in registered

    def routes(patterns, prefix=""):
        for pattern in patterns:
            path = prefix + str(pattern.pattern)
            if hasattr(pattern, "url_patterns"):
                yield from routes(pattern.url_patterns, path)
            else:
                yield path, pattern.callback

    ledger_routes = [
        (path, callback)
        for path, callback in routes(get_resolver().url_patterns)
        if "ledger/" in path
    ]
    assert ledger_routes
    for path, callback in ledger_routes:
        view = callback.view_class
        writers = [m for m in ("post", "put", "patch", "delete") if hasattr(view, m)]
        assert writers == [], path


# ---------- R7 ----------


def test_R7_numbers_run_in_sequence_within_the_fiscal_year(books):
    lines = [("54201", 10, 0), ("11102", 0, 10)]
    assert [entry(books.fm, lines).number for _ in range(5)] == [1, 2, 3, 4, 5]
    year = time.today().year
    assert Sequence.objects.get(key=f"JE-{year}").last_value == 5


def test_R7_each_fiscal_year_has_its_own_series(books):
    from accounts import fiscal_service

    lines = [("54201", 10, 0), ("11102", 0, 10)]
    first = entry(books.fm, lines)
    next_year = time.today().year + 1
    fiscal_service.create_next_year(books.fm)
    with freeze_time(f"{next_year}-01-05 10:00:00"):
        later = entry(books.fm, lines, date=datetime.date(next_year, 1, 3))
        again = entry(books.fm, lines, date=first.date)
    assert (first.number, later.number, again.number) == (1, 1, 2)
    assert (later.fiscal_year.year, again.fiscal_year.year) == (next_year, first.fiscal_year.year)


def test_R7_a_refused_or_rolled_back_posting_leaves_no_gap(books):
    lines = [("54201", 10, 0), ("11102", 0, 10)]
    assert entry(books.fm, lines).number == 1
    with refused("ENTRY_UNBALANCED"):
        entry(books.fm, [("54201", 10, 0), ("11102", 0, 9)])
    # معاملة أخذت الرقم 2 ثم تراجعت: الرقم يعود.
    with transaction.atomic():
        assert entry(books.fm, lines).number == 2
        transaction.set_rollback(True)
    assert entry(books.fm, lines).number == 2
    assert list(JournalEntry.objects.order_by("number").values_list("number", flat=True)) == [1, 2]


def test_R7_database_refuses_a_duplicate_number_in_the_year(books):
    from django.db.utils import IntegrityError

    made = entry(books.fm, [("54201", 10, 0), ("11102", 0, 10)])
    with pytest.raises(IntegrityError), transaction.atomic():
        JournalEntry.objects.create(
            fiscal_year=made.fiscal_year,
            period=made.period,
            number=made.number,
            date=made.date,
            description="رقم مكرر",
            source="JOURNAL",
            posted_by=books.fm,
            posted_at=time.now(),
        )


# ---------- R18 ----------


def test_R18_line_on_a_payee_account_needs_a_payee(books):
    # 11201 عهدة الصراف: يلزمها مستفيد.
    with refused("PAYEE_REQUIRED"):
        entry(books.fm, [("11201", 500, 0), ("11101", 0, 500)])
    holder = payee()
    made = entry(books.fm, [line("11201", 500, 0, payee=holder), line("11101", 0, 500)])
    assert made.lines.get(line_no=1).payee == holder
    # المستفيد اختياري على غيره.
    optional = entry(books.fm, [line("54201", 5, 0, payee=holder), line("11101", 0, 5)])
    assert optional.lines.get(line_no=1).payee == holder


def test_R18_database_refuses_a_payee_account_line_without_payee(books):
    from django.db.utils import IntegrityError

    holder = payee()
    made = entry(books.fm, [line("11201", 500, 0, payee=holder), line("11101", 0, 500)])
    with pytest.raises(IntegrityError) as error, transaction.atomic():
        JournalLine.objects.create(
            entry=made, line_no=9, date=made.date, account=account("11201"), debit=10
        )
    assert "R18" in str(error.value)


def test_R59_closing_lines_carry_no_payee_and_reversal_lines_carry_the_original_payee(books):
    holder, other = payee(), payee("سارة علي")
    issued = entry(
        books.fm,
        [line("11201", 500, 0, payee=holder), line("11101", 0, 500)],
        source="CUSTODY_ISSUE",
    )
    custody_line = issued.lines.get(line_no=1)
    # سطر الإقفال بلا مستفيد ولو كان الحساب يلزمه.
    closing = entry(books.fm, [("31102", 5, 0), ("11201", 0, 5)], source="CLOSING")
    assert closing.lines.get(line_no=2).payee is None
    with refused("CLOSING_LINE_PAYEE"):
        entry(
            books.fm,
            [line("31102", 5, 0), line("11201", 0, 5, payee=holder)],
            source="CLOSING",
        )
    # سطر العكس يأخذ مستفيد سطره الأصلي دون أن يُمرَّر.
    reversal = entry(
        books.fm,
        [line("11101", 500, 0), line("11201", 0, 500, reverses_line=custody_line)],
        source="REVERSAL",
        reverses=issued,
    )
    assert reversal.lines.get(line_no=2).payee == holder
    with refused("REVERSES_LINE_PAYEE"):
        entry(
            books.fm,
            [
                line("11101", 500, 0),
                line("11201", 0, 500, reverses_line=custody_line, payee=other),
            ],
            source="REVERSAL",
            reverses=issued,
        )


# ---------- R36 ----------


def test_R36_foreign_currency_line_carries_amount_and_rate(books):
    # 11105 خزينة العملة الأجنبية، و21201 وسيطها.
    with refused("FC_FIELDS_REQUIRED"):
        entry(books.fm, [("11105", 3000, 0), ("21201", 0, 3000)], source="RECEIPT")
    with refused("FC_FIELDS_NOT_ALLOWED"):
        entry(
            books.fm,
            [
                line("11105", 3000, 0, fc_amount=Decimal("5"), fx_rate=Decimal("600")),
                line("21201", 0, 3000, fc_amount=Decimal("5"), fx_rate=Decimal("600")),
            ],
            source="RECEIPT",
        )
    for rate in (Decimal("0"), Decimal("-600"), Decimal("600.1234567")):
        with refused("FX_RATE_INVALID"):
            entry(
                books.fm,
                [line("11105", 3000, 0, fc_amount=Decimal("5"), fx_rate=rate), ("21201", 0, 3000)],
                source="RECEIPT",
            )
    made = entry(
        books.fm,
        [
            line("11105", 3000, 0, fc_amount=Decimal("5"), fx_rate=Decimal("600")),
            ("21201", 0, 3000),
        ],
        source="RECEIPT",
    )
    stored = made.lines.get(line_no=1)
    assert (stored.fc_amount, stored.fx_rate) == (Decimal("5.00"), Decimal("600.000000"))


def test_R36_database_refuses_currency_fields_on_the_wrong_account(books):
    from django.db.utils import IntegrityError

    made = entry(books.fm, [("54201", 10, 0), ("11102", 0, 10)])
    cases = [
        {"account": account("11105"), "debit": 10},
        {"account": account("54201"), "debit": 10, "fc_amount": 1, "fx_rate": 10},
    ]
    for fields in cases:
        with pytest.raises(IntegrityError) as error, transaction.atomic():
            JournalLine.objects.create(entry=made, line_no=9, date=made.date, **fields)
        assert "R36" in str(error.value)


# ---------- R49 ----------


def test_R49_budget_item_is_stored_on_the_line_at_posting_and_does_not_follow_the_link(books):
    expense = account("54201")
    item = expense.budget_item
    assert item is not None
    made = entry(books.fm, [(expense, 100, 0), ("11102", 0, 100)], source="PAYMENT")
    expense_line, cash_line = made.lines.order_by("line_no")
    assert expense_line.budget_item == item and cash_line.budget_item is None
    # تغيير الربط لا يغيّر ما رُحِّل، والقيد التالي يأخذ الربط الجديد.
    other = BudgetItem.objects.exclude(pk=item.pk).filter(is_reserve=False, is_active=True).first()
    Account.objects.filter(pk=expense.pk).update(budget_item=other)
    later = entry(books.fm, [("54201", 100, 0), ("11102", 0, 100)], source="PAYMENT")
    assert JournalLine.objects.get(pk=expense_line.pk).budget_item == item
    assert later.lines.get(line_no=1).budget_item == other


def test_R49_only_budget_sources_carry_an_item_and_a_reversal_takes_its_original_item(books):
    expense = account("54201")
    item = expense.budget_item
    lines = [(expense, 100, 0), ("11102", 0, 100)]
    for source in ("PAYMENT", "PAYROLL", "CUSTODY_SETTLEMENT", "BANK_CHARGE", "JOURNAL"):
        assert entry(books.fm, lines, source=source).lines.get(line_no=1).budget_item == item
    for source in ("OPENING", "CLOSING", "RECEIPT", "TRANSFER"):
        assert entry(books.fm, lines, source=source).lines.get(line_no=1).budget_item is None
    original = entry(books.fm, lines, source="PAYMENT")
    debit_line = original.lines.get(line_no=1)
    other = BudgetItem.objects.exclude(pk=item.pk).filter(is_reserve=False, is_active=True).first()
    Account.objects.filter(pk=expense.pk).update(budget_item=other)
    # R56: بند السطر المعكوس، لا الربط الحالي للحساب.
    reversal = entry(
        books.fm,
        [line("11102", 100, 0), line("54201", 0, 100, reverses_line=debit_line)],
        source="REVERSAL",
        reverses=original,
    )
    assert reversal.lines.get(line_no=2).budget_item == item


def test_R56_reversal_of_a_line_from_an_earlier_year_carries_no_item(books):
    from accounts import fiscal_service

    original = entry(books.fm, [("54201", 100, 0), ("11102", 0, 100)], source="PAYMENT")
    debit_line = original.lines.get(line_no=1)
    assert debit_line.budget_item is not None
    next_year = time.today().year + 1
    fiscal_service.create_next_year(books.fm)
    with freeze_time(f"{next_year}-02-01 10:00:00"):
        # الدائن على 41204 "استرداد مصروفات سنوات سابقة" (القسم 14.3).
        reversal = entry(
            books.fm,
            [line("11102", 100, 0), line("41204", 0, 100, reverses_line=debit_line)],
            source="REVERSAL",
            reverses=original,
            date=datetime.date(next_year, 1, 20),
        )
    assert reversal.lines.get(line_no=2).budget_item is None


# ---------- R53 ----------


def test_R53_zero_total_entry_is_not_posted_and_takes_no_number(books):
    """طلب ترحيل قيد مجموعه صفر لا ينشئ قيداً ولا يستهلك رقماً."""
    assert entry(books.fm, [("54201", 10, 0), ("11102", 0, 10)]).number == 1
    for lines in ([], [("54201", 0, 0), ("11102", 0, 0)], [("54201", "0.00", "0.00")]):
        assert entry(books.fm, lines) is None
    assert JournalEntry.objects.count() == 1
    assert Sequence.objects.get().last_value == 1
    assert AuditLog.objects.filter(action="ENTRY_POSTED").count() == 1
    assert entry(books.fm, [("54201", 10, 0), ("11102", 0, 10)]).number == 2


def test_R53_zero_lines_are_dropped_from_a_posted_entry(books):
    made = entry(
        books.fm,
        [("54201", 100, 0), ("21105", 0, 0), ("11102", 0, 100)],
        source="PAYMENT",
    )
    rows = list(made.lines.order_by("line_no").values_list("line_no", "account__code"))
    assert rows == [(1, "54201"), (2, "11102")]


def test_entry_needs_a_description(books):
    with refused("ENTRY_DESCRIPTION_REQUIRED"):
        entry(books.fm, [("54201", 10, 0), ("11102", 0, 10)], description="   ")
