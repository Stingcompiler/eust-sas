"""السيناريو المرجعي، الخطوة و: الإقفال المبدئي بأرقام الملحق."""

from decimal import Decimal

from accounts.models import FiscalYear, YearStatus
from closing.models import ClosingEntryKind, ClosingStatus
from core.invariants import CHECKS, check_all
from ledger import balances
from ledger.models import EntrySource
from tests.closing import helpers

D = Decimal


def test_scenario_step_f_soft_close_matches_the_appendix(college, invariants_hold):
    row = helpers.close(college, college.year)
    assert row.status == ClosingStatus.CONFIRMED
    assert FiscalYear.objects.get(year=college.year).status == YearStatus.SOFT_CLOSED

    # قيد واحد: لا قيد لباقي الاحتياط ولا للعملة الأجنبية لأن مبلغيهما صفر (R53).
    [entry] = helpers.closing_entries(college.year)
    assert helpers.closing_entries(college.year, ClosingEntryKind.CLOSING) == [entry]
    assert (entry.source, entry.date) == (EntrySource.CLOSING, entry.fiscal_year.end_date)
    rows = helpers.lines(entry)
    assert ("41101", D("2100000"), D("0")) in rows
    assert rows[-1] == ("31102", D("0"), D("1037299"))
    expenses = [row for row in rows if row[0].startswith("5")]
    assert sum(row[2] for row in expenses) == D("1062701")
    assert all(row[1] == 0 for row in expenses)
    # سطر واحد لكل حساب، بلا مستفيد.
    assert len({row[0] for row in rows}) == len(rows)
    assert not entry.lines.filter(payee__isnull=False).exists()

    # الميزان بعده: أرصدة الإيرادات والمصروفات صفر، والإجمالي 53,077,301.
    trial = balances.trial_balance(date_to=entry.date)
    leaves = {
        row.account.code: (row.closing.debit, row.closing.credit)
        for row in trial.rows
        if row.account.is_postable and (row.closing.debit or row.closing.credit)
    }
    assert leaves == {
        "11104": (D("51377300"), D("0")),
        "11101": (D("1700001"), D("0")),
        "21103": (D("0"), D("40000")),
        "21105": (D("0"), D("2")),
        "31101": (D("0"), D("52000000")),
        "31102": (D("0"), D("1037299")),
    }
    assert sum(debit for debit, _ in leaves.values()) == D("53077301")
    assert sum(credit for _, credit in leaves.values()) == D("53077301")
    # الثوابت العشرة كلها تُفحص على هذه البيانات، لا بعضها (R61).
    assert sorted(CHECKS) == sorted(f"I{no}" for no in range(1, 11))
    assert check_all() == []


def test_statements_of_the_closed_year_still_match_the_appendix(college):
    """القسم 15.4: القوائم تستثني قيود الإقفال من إيراد السنة ومصروفها، والفائض صار في 31102."""
    from reports import figures
    from tests.reports.helpers import footer, table, tiles, view

    year = FiscalYear.objects.get(year=college.year)
    before = figures.position(year.end_date)
    assert (before.surplus, before.net_assets, before.difference) == (
        D("1037299"),
        D("53037299"),
        0,
    )
    helpers.close(college, college.year)

    span = {"date_from": year.start_date, "date_to": year.end_date}
    report = view(college.dean, "income", **span)
    assert tiles(report) == {
        "الإيرادات": "2100000.00",
        "المصروفات": "1062701.00",
        "الفائض": "1037299.00",
    }
    assert footer(table(report))["now"] == "1037299.00"
    found = figures.income(year.start_date, year.end_date)
    assert (found.revenue_total, found.expense_total) == (D("2100000"), D("1062701"))
    # المركز المالي في آخر يوم وفي السنة الجديدة: المجموع نفسه، ولا فائض معلَّق لسنة لم تُقفل.
    for day in (year.end_date, year.end_date.replace(year=year.year + 1, month=1, day=2)):
        position = figures.position(day)
        assert (position.net_assets, position.difference) == (D("53037299"), 0), day
    after = figures.position(year.end_date.replace(year=year.year + 1, month=1, day=2))
    assert (after.surplus, after.unclosed) == (0, 0)
    assert tiles(view(college.dean, "position", as_of=year.end_date)) == {
        "الأصول": "53077301.00",
        "الالتزامات": "40002.00",
        "صافي الأصول": "53037299.00",
    }
    # السنة الجديدة تبدأ إيراداتها ومصروفاتها من صفر.
    start = year.end_date.replace(year=year.year + 1, month=1, day=1)
    later = figures.income(start, start.replace(month=12, day=31))
    assert (later.revenue_total, later.expense_total) == (0, 0)
