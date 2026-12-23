"""حدود الاطلاع على التقارير (القسم 17.4): من يفتح كل تقرير، وأين يصل التتبع، وما يخرج في التصدير."""

import pytest

from core.models import AuditLog
from core.roles import Role
from reports.engine import REPORTS
from tests.factories import account, client_for, grant
from tests.reports.helpers import (
    book,
    download,
    follow,
    footer,
    get,
    href,
    hrefs,
    rows,
    table,
    view,
)
from tests.vouchers import flow

STATEMENTS = {"income", "position", "cash", "trial"}
AGGREGATES = STATEMENTS | {"budget", "overruns", "reserve", "monthly", "deductions-due", "currency"}
DOCUMENTS = {
    "journal",
    "statement",
    "receivables",
    "custody",
    "bank",
    "leases",
    "assets",
    "stations",
    "late",
}
PAYROLL = {"individuals", "payroll", "insurance"}


def keys(user) -> set[str]:
    groups = client_for(user).get("/api/reports/catalog/")
    assert groups.status_code == 200
    return {row["key"] for group in groups.json() for row in group["reports"]}


def test_catalog_lists_only_what_each_role_opens(office):
    everything = AGGREGATES | DOCUMENTS | PAYROLL
    assert keys(office.dean) == everything | {"audit"}
    assert keys(office.auditor) == everything | {"audit"}
    assert keys(office.vice) == keys(office.fm) == everything
    assert keys(office.viewer) == AGGREGATES
    assert keys(office.treasurer) == {
        "statement",
        "custody",
        "bank",
        "currency",
        "payroll",
        "insurance",
    }
    assert keys(office.clerk) == {
        "assets",
        "bank",
        "currency",
        "deductions-due",
        "receivables",
    } | (keys(office.clerk) & {"custody"})
    assert keys(office.revenue) == {"leases", "receivables"}
    assert keys(office.admin) == set()


@pytest.mark.parametrize(
    "role", ["dean", "vice", "fm", "auditor", "treasurer", "clerk", "revenue", "payroll", "viewer"]
)
def test_every_listed_report_opens_exports_and_the_rest_are_refused(office, role):
    """كل تقرير في قائمة الدور يُفتح ويُصدَّر، وما ليس فيها مرفوض من الـ API نفسه."""
    flow.paid_payment(office)
    user = getattr(office, role)
    listed = keys(user)
    for key, spec in REPORTS.items():
        if spec.hidden:
            continue
        response = get(user, key)
        if key not in listed:
            assert response.status_code == 403, key
            assert download(user, key).status_code == 403, key
            continue
        assert response.status_code == 200, (key, response.content.decode())
        if not response.json()["prompt"]:
            assert download(user, key).status_code == 200, key


def test_R31_system_admin_reads_no_report_and_no_dashboard_figure(office, settings):
    settings.BACKUP_KEY, settings.BACKUP_TARGET = "key", "elsewhere"  # النسخ يعمل: لا تنبيه.
    flow.paid_payment(office)
    for key in REPORTS:
        assert get(office.admin, key).status_code == 403, key
    board = client_for(office.admin).get("/api/dashboard/").json()
    assert board["tiles"] == []
    assert [card["key"] for card in board["cards"]] == ["setup", "health", "people"]
    kinds = {row["kind"] for card in board["cards"] for row in card["rows"]}
    assert kinds <= {"count", "status", "datetime", "code"}


# ---------- التتبع من الرقم إلى السند ----------


def _payment_link(user, college) -> str | None:
    """من قائمة الإيرادات والمصروفات إلى بند المطبوعات، فالسند."""
    income = table(view(user, "income"))
    link = href(income, "2-17", "now")
    if link is None:
        return None
    return href(table(follow(user, link)), "500000.00", "voucher")


@pytest.mark.parametrize("role", ["dean", "vice", "fm", "auditor"])
def test_a_figure_opens_down_to_the_voucher_for_the_four_oversight_roles(college, role):
    user = getattr(college, role)
    link = _payment_link(user, college)
    assert link == f"/vouchers/view/?id={college.prints.pk}"
    opened = client_for(user).get(f"/api/vouchers/{college.prints.pk}/")
    assert opened.status_code == 200
    # ومرفقاته من السند نفسه.
    files = opened.json()["attachments"]
    assert files
    assert client_for(user).get(f"/files/{files[0]['id']}/").status_code == 200


def test_viewer_reaches_an_ordinary_voucher_only_with_view_details(college):
    viewer = college.viewer
    assert hrefs(view(viewer, "position")) == [
        link for link in hrefs(view(viewer, "position")) if "report=income" in link
    ]
    assert _payment_link(viewer, college) is None
    movement = {"item": "1", "date_from": "2000-01-01", "date_to": "2000-01-02"}
    assert get(viewer, "movement", **movement).status_code == 403

    grant(viewer, "VIEW_DETAILS")
    assert _payment_link(viewer, college) == f"/vouchers/view/?id={college.prints.pk}"
    assert client_for(viewer).get(f"/api/vouchers/{college.prints.pk}/").status_code == 200


def test_viewer_with_details_does_not_reach_payroll_without_view_payroll(college):
    viewer = college.viewer
    grant(viewer, "VIEW_DETAILS")
    # الكشف في القائمة رقم واحد لكل حساب، ولا يُفتح سنده ولا يظهر بيان سطوره.
    found = table(view(viewer, "journal"))
    entries = [row for row in rows(found) if row["description"] == "كشف مرتبات"]
    assert [row["debit"] for row in entries] == ["257200.00"]
    assert href(found, "257200.00", "voucher") is None
    payroll_id = college.salaries.journal_entry_id
    detail = view(viewer, "entry", entry=payroll_id)
    assert table(detail)["rows"] == []
    assert footer(table(detail))["debit"] == "257200.00"
    text = str(view(viewer, "journal")) + str(detail)
    # لا اسم موظف في كل ما يصله.
    assert "أحمد" not in text and "سارة" not in text
    assert get(viewer, "payroll").status_code == 403
    assert get(viewer, "individuals").status_code == 403

    grant(viewer, "VIEW_PAYROLL")
    found = table(view(viewer, "journal"))
    assert href(found, "257200.00", "voucher") == f"/vouchers/view/?id={college.salaries.pk}"
    assert len(table(view(viewer, "entry", entry=payroll_id))["rows"]) == 6
    assert get(viewer, "payroll").status_code == 200


def test_treasurer_opens_only_cash_and_custody_statements(college):
    options = {
        field["key"]: {option["code"] for option in field["options"]}
        for field in view(college.treasurer, "statement")["filters"]
    }
    assert {"11101", "11104"} <= options["account"]
    assert not {code for code in options["account"] if code[0] != "1"}
    bank = account("11104")
    assert get(college.treasurer, "statement", account=bank.pk).status_code == 200
    other = get(college.treasurer, "statement", account=account("54201").pk)
    assert (other.status_code, other.json()["code"]) == (400, "VALIDATION_ERROR")


# ---------- التصدير ----------


@pytest.mark.parametrize("key", ["income", "position", "cash", "trial", "budget", "journal"])
def test_export_holds_exactly_the_columns_and_rows_on_screen(college, key):
    screen = view(college.viewer if key != "journal" else college.dean, key)
    user = college.viewer if key != "journal" else college.dean
    workbook = book(user, key)
    assert len(workbook.sheetnames) == len(screen["tables"])
    for sheet, shown in zip(workbook.worksheets, screen["tables"], strict=True):
        assert sheet.sheet_view.rightToLeft
        values = list(sheet.iter_rows(values_only=True))
        header = next(i for i, row in enumerate(values) if row[0] == shown["columns"][0]["label"])
        labels = [column["label"] for column in shown["columns"]]
        assert [cell for cell in values[header] if cell is not None] == labels
        count = len(shown["rows"]) + (shown["footer"] is not None)
        body = values[header + 1 : header + 1 + count]
        for line, row in zip(body, [*shown["rows"], shown["footer"]], strict=True):
            for value, cell, column in zip(line, row["cells"], shown["columns"], strict=True):
                if column["kind"] == "money" and cell["value"] is not None:
                    assert f"{value:.2f}" == cell["value"]


def test_every_export_is_written_to_the_audit_log(college):
    before = AuditLog.objects.filter(action="REPORT_EXPORTED").count()
    book(college.fm, "trial", level=2)
    log = AuditLog.objects.filter(action="REPORT_EXPORTED").latest("id")
    assert AuditLog.objects.filter(action="REPORT_EXPORTED").count() == before + 1
    assert (log.user, log.object_type, log.object_id) == (college.fm, "Report", "trial")
    assert log.after["params"]["level"] == "2"
    # العرض على الشاشة لا يكتب حدثاً.
    view(college.fm, "trial")
    assert AuditLog.objects.filter(action="REPORT_EXPORTED").count() == before + 1


def test_a_text_that_looks_like_a_formula_stays_text(office):
    flow.paid_payment(office, description="=1+1+1")
    sheet = book(office.dean, "journal").worksheets[0]
    cells = [cell for row in sheet.iter_rows() for cell in row if cell.value == "=1+1+1"]
    assert cells and all(cell.data_type == "s" or cell.quotePrefix for cell in cells)


# ---------- المعاملات ----------


def test_bad_parameters_are_refused_with_their_field(office):
    dean = office.dean
    bad = {"date_from": "2020-02-31"}, {"level": "9"}, {"view": "x"}
    for params in bad:
        response = get(dean, "trial", **params)
        assert response.status_code == 400
        assert list(response.json()["fields"]) == list(params)
    response = get(dean, "income", date_from="2020-02-02", date_to="2020-01-01")
    assert (response.status_code, response.json()["code"]) == (400, "VALIDATION_ERROR")
    assert get(dean, "nothing").status_code == 404
    assert download(dean, "statement").json()["code"] == "REPORT_INCOMPLETE"


def test_nav_shows_reports_and_ledger_by_role(office):
    def items(user):
        nav = client_for(user).get("/api/auth/me/").json()["nav"]
        return {item["key"] for group in nav for item in group["items"]}

    for user in (office.dean, office.fm, office.auditor, office.treasurer):
        assert {"reports", "ledger"} <= items(user)
    for user in (office.viewer, office.clerk, office.revenue):
        assert "reports" in items(user) and "ledger" not in items(user)
    assert not {"reports", "ledger"} & items(office.admin)
    assert Role.SYS_ADMIN == office.admin.role
