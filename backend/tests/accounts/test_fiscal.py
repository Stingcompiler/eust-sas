"""السنوات والفترات ومعالج الإعداد المالي (D12، القسمان 15.5 و19.1)."""

import datetime

import pytest
from django.core.management import call_command
from freezegun import freeze_time

from accounts import fiscal_service
from accounts.models import Account, FiscalYear, Period
from core import jobs, time
from core.models import AuditLog, FinancialPolicy
from core.roles import Permission
from tests.factories import client_for, entry, grant, post

pytestmark = pytest.mark.django_db


def go_live(client, date: str):
    return client.put(
        "/api/financial-policy/", {"go_live_date": date}, content_type="application/json"
    )


def closed_months(year: int) -> list[int]:
    rows = Period.objects.filter(fiscal_year__year=year, status="CLOSED")
    return sorted(rows.values_list("month", flat=True))


@pytest.mark.parametrize(
    ("date", "closed"),
    [
        ("2031-01-01", []),  # سنة أولى من أولها
        ("2044-07-18", [1, 2, 3, 4, 5, 6]),  # سنة أولى أخرى، بدء وسط السنة ووسط الشهر
        ("2027-12-31", list(range(1, 12))),
    ],
)
def test_wizard_first_year_comes_from_the_chosen_date(staff, date, closed):
    client = client_for(staff.fm)
    before = client.get("/api/financial-setup/").json()
    # لا قيمة افتراضية لأي تاريخ (D12).
    assert before["go_live_date"] is None and before["first_year"] is None
    assert not FiscalYear.objects.exists()
    response = go_live(client, date)
    assert response.status_code == 200, response.content
    year = int(date[:4])
    fiscal_year = FiscalYear.objects.get()
    assert (fiscal_year.year, fiscal_year.status) == (year, "OPEN")
    assert fiscal_year.start_date == datetime.date(year, 1, 1)
    assert fiscal_year.end_date == datetime.date(year, 12, 31)
    periods = list(fiscal_year.periods.order_by("month"))
    assert [period.month for period in periods] == list(range(1, 13))
    for previous, period in zip(periods, periods[1:], strict=False):
        assert period.start_date == previous.end_date + datetime.timedelta(days=1)
    assert periods[0].start_date == fiscal_year.start_date
    assert periods[-1].end_date == fiscal_year.end_date
    assert closed_months(year) == closed
    after = client.get("/api/financial-setup/").json()
    assert after["go_live_date"] == date and after["first_year"] == year
    me = client.get("/api/auth/me/").json()
    assert me["open_years"] == [{"year": year, "status": "OPEN"}]


def test_wizard_date_is_corrected_before_the_first_entry_and_locked_after(staff, chart):
    client = client_for(staff.fm)
    go_live(client, "2031-09-01")
    # تصحيح داخل السنة: الفترات تتبع التاريخ الجديد في الاتجاهين.
    go_live(client, "2031-03-10")
    assert closed_months(2031) == [1, 2]
    go_live(client, "2031-05-02")
    assert closed_months(2031) == [1, 2, 3, 4]
    # تصحيح إلى سنة أخرى: لا تبقى السنة الخطأ.
    assert go_live(client, "2029-02-01").status_code == 200
    assert list(FiscalYear.objects.values_list("year", flat=True)) == [2029]
    # القيد بتاريخه الفعلي، فيُرحَّل في يوم لا يسبقه.
    with freeze_time("2029-02-10 09:00:00"):
        entry(staff.fm, [("11101", 10, 0), ("11102", 0, 10)], date=datetime.date(2029, 2, 1))
    locked = go_live(client, "2029-03-01")
    assert locked.status_code == 409 and locked.json()["code"] == "GO_LIVE_LOCKED"
    assert closed_months(2029) == [1]
    assert client.get("/api/financial-setup/").json()["go_live_locked"] is True


def test_wizard_step_1_is_for_the_finance_manager_only(staff):
    for person in (staff.dean, staff.vice, staff.clerk, staff.admin, staff.fm_deputy):
        assert go_live(client_for(person), "2031-01-01").status_code == 403
        assert post(client_for(person), "/api/fiscal-years/").status_code == 403
    assert not FiscalYear.objects.exists()


def test_wizard_step_2_reviews_the_chart(staff, chart):
    client = client_for(staff.fm)
    refused = post(client, "/api/financial-setup/chart-reviewed/")
    assert refused.status_code == 403
    grant(staff.fm, Permission.MANAGE_CHART)
    status = client.get("/api/financial-setup/").json()
    assert status["can_manage_chart"] and status["unlinked"] == []
    assert status["chart_reviewed_at"] is None
    # حساب مصروف نشط بلا ربط يمنع الإقرار.
    Account.objects.filter(code="54201").update(budget_item=None)
    missing = post(client, "/api/financial-setup/chart-reviewed/")
    assert missing.json()["details"]["accounts"] == ["54201"]
    Account.objects.filter(code="54201").update(budget_exempt=True)
    assert post(client, "/api/financial-setup/chart-reviewed/").status_code == 204
    assert client.get("/api/financial-setup/").json()["chart_reviewed_at"]
    # الخطوة 2 تُكمل ولو لم تُنفَّذ الخطوة 1: كل خطوة تُتخطّى.
    assert FinancialPolicy.load().go_live_date is None


def test_next_year_is_created_in_advance_once(staff):
    client = client_for(staff.fm)
    empty = post(client, "/api/fiscal-years/")
    assert empty.json()["code"] == "GO_LIVE_NOT_SET"
    with freeze_time("2036-10-05 09:00:00"):
        client = client_for(staff.fm)
        go_live(client, "2036-04-01")
        assert client.get("/api/fiscal-years/").json()["next_year"] == 2037
        created = post(client, "/api/fiscal-years/")
        assert created.status_code == 201
        assert [year["year"] for year in created.json()["years"]] == [2037, 2036]
        # السنة التالية كل فتراتها مفتوحة.
        assert closed_months(2037) == [] and closed_months(2036) == [1, 2, 3]
        assert created.json()["next_year"] is None
        again = post(client, "/api/fiscal-years/")
        assert again.json()["code"] == "NEXT_YEAR_EXISTS"
    assert AuditLog.objects.filter(action="FISCAL_YEAR_CREATED").count() == 2


def test_daily_task_creates_the_year_on_its_first_day(staff, settings):
    settings.ORG_TIME_ZONE = "Africa/Khartoum"
    fiscal_service.set_go_live(staff.fm, datetime.date(2036, 4, 1))
    # آخر ساعة من السنة بمنطقة المؤسسة، ثم أول ساعة من التالية (المنطقة متقدمة على UTC).
    with freeze_time("2036-12-31 21:30:00"):
        assert fiscal_service.ensure_current_year() == 0
    with freeze_time("2036-12-31 22:30:00"):
        jobs.run_daily(force=True)
        assert list(FiscalYear.objects.values_list("year", flat=True).order_by("year")) == [
            2036,
            2037,
        ]
        assert fiscal_service.ensure_current_year() == 0
    # خادم توقف سنتين: لا فجوة.
    with freeze_time("2039-06-01 10:00:00"):
        assert fiscal_service.ensure_current_year() == 2
    assert FiscalYear.objects.count() == 4


def test_daily_task_creates_nothing_before_setup(db):
    assert fiscal_service.ensure_current_year() == 0
    assert not FiscalYear.objects.exists()


@pytest.mark.parametrize(
    "moment", ["1987-03-09 08:00:00", "2003-02-28 23:00:00", "2096-02-29 08:00:00"]
)
def test_nothing_depends_on_a_hardcoded_year(staff, moment):
    """الساعة على سنوات بعيدة قبل وبعد: الزرع والمعالج والسنة التالية تعمل كما هي."""
    with freeze_time(moment):
        today = time.today()
        call_command("seed_chart", verbosity=0)
        assert Account.objects.count() == 138
        client = client_for(staff.fm)
        assert client.get("/api/financial-setup/").json()["go_live_date"] is None
        assert go_live(client, today.isoformat()).status_code == 200
        assert closed_months(today.year) == list(range(1, today.month))
        body = post(client, "/api/fiscal-years/").json()
        assert [year["year"] for year in body["years"]] == [today.year + 1, today.year]
        assert client.get("/api/auth/me/").json()["today"] == today.isoformat()
        february = Period.objects.get(fiscal_year__year=today.year, month=2)
        leap = today.year % 4 == 0 and (today.year % 100 != 0 or today.year % 400 == 0)
        assert february.end_date.day == (29 if leap else 28)
