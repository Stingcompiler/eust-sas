"""قبول المرحلة 11 على السيناريو المرجعي: القوائم الثلاث والميزان بأرقام الملحق."""

import datetime
from decimal import Decimal

import pytest
from freezegun import freeze_time

from core import time
from ledger import balances, services
from ledger.models import EntrySource
from ledger.services import Line
from reports import figures
from tests.factories import account
from tests.reports.helpers import follow, footer, href, named, rows, table, tiles, view

M = Decimal


def test_income_statement_matches_the_appendix(college):
    report = view(college.dean, "income")
    assert tiles(report) == {
        "الإيرادات": "2100000.00",
        "المصروفات": "1062701.00",
        "الفائض": "1037299.00",
    }
    found = table(report)
    assert named(found, "مجموع الإيرادات")["now"] == "2100000.00"
    chapters = [row for row in rows(found) if (row["name"] or "").startswith("الفصل ")]
    # الفصل الأول 257,200 والفصل الثاني 805,501.
    assert [row["now"] for row in chapters] == ["257200.00", "805501.00"]
    assert footer(found)["now"] == "1037299.00"
    # المصروفات بمجموعات الشجرة: المجموع نفسه.
    by_chart = table(view(college.dean, "income", by="chart"))
    assert named(by_chart, "مجموع المصروفات")["now"] == "1062701.00"
    assert named(by_chart, "52101")["now"] == "160000.00"


def test_income_compares_with_the_same_period_of_the_year_before(college):
    found = table(view(college.dean, "income"))
    assert footer(found)["before"] == "0.00"
    assert footer(found)["change"] == "1037299.00"
    alone = table(view(college.dean, "income", compare="no"))
    assert [column["key"] for column in alone["columns"]] == ["name", "code", "now"]
    # السنة التالية: أرقام هذه السنة في عمود المقارنة.
    start = time.today().replace(year=time.today().year + 1, month=1, day=1)
    later = figures.income(start, start.replace(month=12, day=31))
    assert (later.revenue_total, later.expense_total) == (0, 0)
    found = table(
        view(college.dean, "income", date_from=start, date_to=start.replace(month=12, day=31))
    )
    assert (footer(found)["now"], footer(found)["before"]) == ("0.00", "1037299.00")


def test_financial_position_matches_the_appendix_and_balances(college):
    report = view(college.dean, "position")
    assert tiles(report) == {
        "الأصول": "53077301.00",
        "الالتزامات": "40002.00",
        "صافي الأصول": "53037299.00",
    }
    found = table(report)
    assert named(found, "11104")["amount"] == "51377300.00"
    assert named(found, "11101")["amount"] == "1700001.00"
    # الأصول = الالتزامات + صافي الأصول، في كل يوم لا في آخره وحده.
    assert footer(found)["amount"] == named(found, "مجموع الأصول")["amount"]
    for days in (0, 1, 14, 15, 400):
        day = figures.position(time.today() - datetime.timedelta(days=days))
        assert day.difference == 0, days
    # الفائض يفتح قائمته بالرقم نفسه.
    surplus = next(row for row in rows(found) if (row["name"] or "").startswith("فائض الفترة"))
    opened = follow(college.dean, href(found, surplus["name"], "amount"))
    assert footer(table(opened))["now"] == surplus["amount"] == "1037299.00"


def test_position_keeps_an_unclosed_year_apart_from_this_years_surplus(college):
    """قبل الإقفال: فائض السنة الماضية بند وحده، ولا يُعد من فائض السنة الجارية."""
    following = time.today().replace(year=time.today().year + 1, month=1, day=20)
    found = figures.position(following)
    assert (found.surplus, found.unclosed) == (0, M("1037299"))
    assert (found.net_assets, found.difference) == (M("53037299"), 0)
    names = [row["name"] for row in rows(table(view(college.dean, "position", as_of=following)))]
    assert "فائض سنوات سابقة لم تُقفل" in names


def test_receipts_and_payments_match_the_appendix(college):
    report = view(college.dean, "cash")
    assert tiles(report) == {
        "نقد أول المدة": "52000000.00",
        "المقبوضات": "2100000.00",
        "المدفوعات": "1022699.00",
        "نقد آخر المدة": "53077301.00",
    }
    found = table(report, "cash")
    # ما احتُجز من المستفيدين لم يخرج نقداً: تأمينات 40,000 ودمغات 4.
    assert named(found, "يُطرح: ما احتُجز في قيودها ولم يخرج نقداً")["amount"] == "-40004.00"
    accounts = table(report, "accounts")
    assert named(accounts, "11104")["closing"] == "51377300.00"
    # نقد آخر المدة = مجموع أرصدة حسابات النقد في المركز المالي.
    position = table(view(college.dean, "position"))
    held = sum(M(named(position, code)["amount"]) for code in ("11101", "11104"))
    assert footer(accounts)["closing"] == str(held) == footer(found)["amount"]


def test_opening_balances_are_opening_cash_whether_inside_the_range_or_before_it(college):
    today = time.today()
    whole = figures.cash(today.replace(month=1, day=1), today)
    later = figures.cash(today, today)
    assert (whole.opening, whole.closing) == (M("52000000"), M("53077301"))
    # كل حركة السيناريو في يومه، والافتتاح أول الشهر.
    assert (later.opening, later.receipts, later.payments) == (
        whole.opening,
        whole.receipts,
        whole.payments,
    )


def test_every_cash_figure_opens_to_the_entries_that_make_it(college):
    found = table(view(college.dean, "cash"), "cash")
    checked = 0
    for row, values in zip(found["rows"], rows(found), strict=True):
        link = row["cells"][2]["href"]
        if link:
            detail = table(follow(college.dean, link))
            assert M(footer(detail)["amount"]) == abs(M(values["amount"])), values["name"]
            checked += 1
    assert checked >= 6


@pytest.mark.parametrize("level", [1, 2, 3, 4])
def test_trial_balance_is_right_at_every_level(college, level):
    report = view(college.dean, "trial", level=level)
    assert tiles(report)["الميزان"] == "متوازن"
    found = table(report)
    total = footer(found)
    assert total["closing_debit"] == total["closing_credit"]
    assert total["opening_debit"] == total["opening_credit"]
    assert total["movement_debit"] == total["movement_credit"]
    # صافي كل حساب على هذا المستوى يساوي صافي ما تحته من حسابات الترحيل.
    leaves = [row for row in rows(table(view(college.dean, "trial", level=4)))]

    def net(row):
        return M(row["closing_debit"]) - M(row["closing_credit"])

    for row in rows(found):
        below = [leaf for leaf in leaves if leaf["code"].startswith(row["code"])]
        assert net(row) == sum((net(leaf) for leaf in below), M(0)), row["code"]


def test_trial_balance_matches_the_appendix_after_reconciliation(college):
    found = table(view(college.dean, "trial", view="balances"))
    assert [column["key"] for column in found["columns"]] == [
        "code",
        "name",
        "closing_debit",
        "closing_credit",
        "remark",
    ]
    assert named(found, "11104")["closing_debit"] == "51377300.00"
    assert named(found, "21103")["closing_credit"] == "40000.00"
    assert named(found, "31101")["closing_credit"] == "52000000.00"


def test_trial_upper_levels_open_the_level_below_until_the_statement(college):
    """يُفتح للمشاهد حتى مستوى الترحيل: كلها أرقام إجمالية. كشف الحساب لمن يقرأ السندات."""
    found = table(view(college.viewer, "trial", level=1))
    code = "1"
    for level in (2, 3, 4):
        link = href(found, code, "name")
        found = table(follow(college.viewer, link))
        assert all(row["code"].startswith(code) for row in rows(found))
        code = next(row["code"] for row in rows(found) if "11104".startswith(row["code"]))
        assert len(code) == (level if level < 4 else 5)
    assert href(found, "11104", "name") is None
    own = table(view(college.dean, "trial"))
    opened = follow(college.dean, href(own, "11104", "name"))
    assert footer(table(opened))["balance"] == "51377300.00"


def test_an_abnormal_balance_is_marked_in_the_trial_balance(college):
    before = [row for row in rows(table(view(college.dean, "trial"))) if row["remark"]]
    assert before == []
    services.post_entry(
        source=EntrySource.JOURNAL,
        date=time.today(),
        description="توريد دمغة أكثر مما احتُجز",
        lines=[
            Line(account=account("21105"), debit=M("50")),
            Line(account=account("11101"), credit=M("50")),
        ],
        posted_by=college.fm,
    )
    marked = [row["code"] for row in rows(table(view(college.dean, "trial"))) if row["remark"]]
    assert marked == ["21105"]


def test_closing_entries_are_left_out_of_income_and_monthly_expenses(college):
    """القسم 15.4: قيد الإقفال يصفّر 4 و5، والقائمة تبقى بأرقام السنة."""
    before = figures.income(time.today().replace(month=1, day=1), time.today())
    lines = [Line(account=account("41101"), debit=M("2100000"))]
    for row in balances.trial_balance().rows:
        if row.account.code.startswith("5") and row.closing_net:
            lines.append(Line(account=row.account, credit=row.closing_net))
    lines.append(Line(account=account("31102"), credit=before.surplus))
    end = time.today().replace(day=31)
    with freeze_time(datetime.datetime.combine(end, datetime.time(9), tzinfo=datetime.UTC)):
        services.post_entry(
            source=EntrySource.CLOSING,
            date=end,
            description="إقفال السنة",
            lines=lines,
            posted_by=college.fm,
        )
        after = figures.income(end.replace(month=1, day=1), end)
        assert (after.revenue_total, after.expense_total) == (
            before.revenue_total,
            before.expense_total,
        )
        monthly = table(view(college.dean, "monthly"), "expenses")
        assert footer(monthly)["total"] == "1062701.00"
        # بعد الإقفال صار الفائض في 31102، فلا يُحسب مرة ثانية.
        found = figures.position(end)
        assert (found.surplus, found.net_assets, found.difference) == (0, M("53037299"), 0)


def test_statement_notes_carry_their_figures(college):
    text = "\n".join(view(college.dean, "income")["notes"])
    assert "الأساس النقدي المعدَّل" in text
    assert "ولم يُحسب عليها إهلاك" in text
    assert "متأخرات الإيجار غير مدرجة" in text
    assert "العهد غير المسوّاة" in text
