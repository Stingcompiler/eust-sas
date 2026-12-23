"""منفذا ميزان المراجعة وكشف الحساب: المحتوى، وحدود الاطلاع (القسم 17.4، R52)."""

import datetime

import pytest

from accounts.models import Payee
from core import time
from core.roles import Permission
from tests.factories import account, client_for, entry, grant, line

pytestmark = pytest.mark.django_db

TRIAL = "/api/ledger/trial-balance/"


def statement_url(code: str) -> str:
    return f"/api/ledger/accounts/{account(code).pk}/statement/"


@pytest.fixture
def posted(books):
    """قبض في البنك، صرف مطبوعات منه، عهدة لأمين، وسطر مرتبات على العهدة."""
    holder = Payee.objects.create(name="أمين العهدة", search_name="امين العهده", kind="STAFF")
    entry(books.fm, [("11102", 1000, 0), ("41101", 0, 1000)], source="RECEIPT", description="رسوم")
    entry(books.fm, [("54201", 300, 0), ("11102", 0, 300)], source="PAYMENT", description="مطبوعات")
    entry(
        books.fm,
        [line("11201", 200, 0, payee=holder), ("11101", 0, 200)],
        source="CUSTODY_ISSUE",
        description="عهدة",
    )
    entry(
        books.fm,
        [("52101", 500, 0), ("11102", 0, 450), line("11201", 0, 50, payee=holder)],
        source="PAYROLL",
        description="كشف مرتبات الشهر",
    )
    books.holder = holder
    return books


# ---------- ميزان المراجعة ----------


def test_trial_balance_returns_amounts_as_strings_with_totals(posted):
    body = client_for(posted.fm).get(TRIAL).json()
    today = time.today()
    assert body["date_to"] == today.isoformat() and body["level"] == 4
    assert body["date_from"] == today.replace(month=1, day=1).isoformat()
    rows = {row["code"]: row for row in body["rows"]}
    assert set(rows) == {"11101", "11102", "11201", "41101", "52101", "54201"}
    assert rows["11102"]["closing_debit"] == "250.00" and rows["11102"]["closing_credit"] == "0.00"
    assert (rows["11102"]["debit"], rows["11102"]["credit"]) == ("1000.00", "750.00")
    assert rows["11101"]["abnormal"] is True and rows["11101"]["closing_credit"] == "200.00"
    assert rows["11102"]["abnormal"] is False
    assert body["totals"]["closing_debit"] == body["totals"]["closing_credit"] == "1200.00"
    assert body["balanced"] is True
    upper = client_for(posted.fm).get(TRIAL, {"level": 1}).json()
    assert {row["code"] for row in upper["rows"]} == {"1", "4", "5"}
    assert all(row["level"] == 1 for row in upper["rows"])


def test_trial_balance_takes_a_date_range_and_refuses_a_bad_one(posted):
    client = client_for(posted.fm)
    today = time.today()
    empty = client.get(TRIAL, {"date_to": (today.replace(month=1, day=1)).isoformat()})
    if today > today.replace(month=1, day=1):
        assert empty.json()["rows"] == []
    bad = client.get(TRIAL, {"date_from": today.isoformat(), "date_to": "2000-01-01"})
    assert bad.status_code == 400 and "date_from" in bad.json()["fields"]
    assert client.get(TRIAL, {"level": 5}).status_code == 400


def test_trial_balance_is_an_aggregate_report(posted):
    """الأدوار الأربعة و VIEWER يقرؤونه. مدير النظام والموظفون لا يقرؤونه."""
    for person in (posted.dean, posted.vice, posted.fm, posted.auditor, posted.viewer):
        assert client_for(person).get(TRIAL).status_code == 200
    for person in (posted.admin, posted.clerk, posted.treasurer, posted.fm_deputy):
        refused = client_for(person).get(TRIAL)
        assert refused.status_code == 403 and refused.json()["code"] == "PERMISSION_DENIED"
    from django.test import Client

    assert Client().get(TRIAL).status_code in (401, 403)


# ---------- كشف الحساب ----------


def test_statement_lists_movements_with_a_running_balance(posted):
    body = client_for(posted.fm).get(statement_url("11102")).json()
    assert body["account"]["code"] == "11102" and body["payee_id"] is None
    assert (body["opening"], body["debit"], body["credit"], body["closing"]) == (
        "0.00",
        "1000.00",
        "750.00",
        "250.00",
    )
    assert body["abnormal"] is False and body["fc_closing"] is None and body["count"] == 3
    rows = [(row["number"], row["source"], row["balance"]) for row in body["lines"]]
    assert rows == [(1, "RECEIPT", "1000.00"), (2, "PAYMENT", "700.00"), (4, "PAYROLL", "250.00")]
    assert body["lines"][0]["description"] == "رسوم" and body["lines"][0]["masked"] is False
    page = client_for(posted.fm).get(statement_url("11102"), {"offset": 1, "limit": 1}).json()
    assert [(row["number"], row["balance"]) for row in page["lines"]] == [(2, "700.00")]
    assert page["count"] == 3 and page["closing"] == "250.00"


def test_statement_filters_by_payee(posted):
    url = statement_url("11201")
    body = client_for(posted.fm).get(url, {"payee": posted.holder.pk}).json()
    assert body["payee_id"] == posted.holder.pk and body["closing"] == "150.00"
    assert [row["payee_name"] for row in body["lines"]] == ["أمين العهدة", "أمين العهدة"]
    missing = client_for(posted.fm).get(url, {"payee": 999_999})
    assert missing.status_code == 404


def test_statement_of_a_foreign_currency_account_shows_its_currency_balance(posted):
    from decimal import Decimal

    entry(
        posted.fm,
        [
            line("11105", 6000, 0, fc_amount=Decimal("10"), fx_rate=Decimal("600")),
            ("21201", 0, 6000),
        ],
        source="RECEIPT",
    )
    body = client_for(posted.fm).get(statement_url("11105")).json()
    assert body["account"]["currency"] == "USD"
    assert (body["closing"], body["fc_closing"]) == ("6000.00", "10.00")


def test_statement_is_for_posting_accounts_and_a_valid_range(posted):
    client = client_for(posted.fm)
    group = client.get(statement_url("111"))
    assert group.status_code == 400 and group.json()["code"] == "ACCOUNT_IS_GROUP"
    assert client.get("/api/ledger/accounts/999999/statement/").status_code == 404
    today = time.today()
    bad = client.get(
        statement_url("11102"),
        {
            "date_from": today.isoformat(),
            "date_to": (today - datetime.timedelta(days=1)).isoformat(),
        },
    )
    assert bad.status_code == 400
    assert client.get(statement_url("11102"), {"limit": 501}).status_code == 400


def test_R52_statement_follows_the_document_reading_limits(posted):
    """تفصيل: الأدوار الأربعة بحكم أدوارها، و VIEWER بـ VIEW_DETAILS، ولا يقرؤه مدير النظام."""
    url = statement_url("54201")
    for person in (posted.dean, posted.vice, posted.fm, posted.auditor):
        assert client_for(person).get(url).status_code == 200
    for person in (posted.admin, posted.clerk, posted.viewer, posted.treasurer):
        refused = client_for(person).get(url)
        assert refused.status_code == 403 and refused.json()["code"] == "PERMISSION_DENIED"
    # من لا يقرأ لا يعرف أي حساب موجود.
    assert client_for(posted.admin).get("/api/ledger/accounts/999999/statement/").status_code == 403
    grant(posted.viewer, Permission.VIEW_DETAILS)
    assert client_for(posted.viewer).get(url).status_code == 200


def test_R52_treasurer_reads_cash_bank_and_custody_statements_only(posted):
    client = client_for(posted.treasurer)
    for code in ("11101", "11102", "11201"):
        assert client.get(statement_url(code)).status_code == 200
    for code in ("54201", "41101", "52101"):
        assert client.get(statement_url(code)).status_code == 403


def test_R52_payroll_permission_comes_first(posted):
    """VIEW_DETAILS وحدها لا تفتح حساب المرتبات، وسطر الكشف يظهر رقماً بلا بيان ولا مستفيد."""
    grant(posted.viewer, Permission.VIEW_DETAILS)
    client = client_for(posted.viewer)
    assert client.get(statement_url("52101")).status_code == 403
    bank = client.get(statement_url("11102")).json()
    payroll = [row for row in bank["lines"] if row["source"] == "PAYROLL"]
    assert len(payroll) == 1 and payroll[0]["masked"] is True
    assert (payroll[0]["description"], payroll[0]["payee_name"], payroll[0]["credit"]) == (
        "",
        "",
        "450.00",
    )
    assert bank["closing"] == "250.00"
    custody = client.get(statement_url("11201")).json()
    masked = [row for row in custody["lines"] if row["masked"]]
    assert len(masked) == 1 and masked[0]["payee_id"] is None
    # التصفية بمستفيد كانت ستعزل ما خُصم منه في الكشف.
    filtered = client.get(statement_url("11201"), {"payee": posted.holder.pk})
    assert filtered.status_code == 403
    # أمين الخزينة مثله: يقرأ كشف البنك ولا يقرأ تفاصيل المرتبات.
    treasurer = client_for(posted.treasurer).get(statement_url("11102")).json()
    assert [row["masked"] for row in treasurer["lines"]] == [False, False, True]
    grant(posted.viewer, Permission.VIEW_PAYROLL)
    client = client_for(posted.viewer)
    assert client.get(statement_url("52101")).status_code == 200
    opened = client.get(statement_url("11201"), {"payee": posted.holder.pk}).json()
    assert [row["masked"] for row in opened["lines"]] == [False, False]
    assert opened["lines"][1]["description"] == "كشف مرتبات الشهر"


def test_overview_counts_posted_entries_and_their_totals(posted):
    body = client_for(posted.dean).get("/api/reports/overview/").json()
    assert body == {"entries": 4, "debit_total": "2000.00", "credit_total": "2000.00"}
