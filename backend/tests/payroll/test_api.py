"""مسارات المرتبات وصلاحياتها (القسمان 3 و17.4، R52)."""

import io
from decimal import Decimal

import pytest
from openpyxl import load_workbook

from core.models import AuditLog, FinancialPolicy
from core.roles import Permission
from payroll.models import PayrollRun
from tests.factories import account, client_for, grant, post, upload
from tests.payroll.helpers import (
    advance_body,
    change,
    component,
    document,
    give_advance,
    month,
    new_run,
    paid_run,
    set_grade,
    submitted_run,
)
from tests.vouchers.flow import attach
from vouchers import services

D = Decimal
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _put(client, url, body):
    return client.put(url, body, content_type="application/json")


def _strings(value) -> bool:
    """لا float في الرد: كل مبلغ نص (R9)."""
    if isinstance(value, dict):
        return all(_strings(item) for item in value.values())
    if isinstance(value, list):
        return all(_strings(item) for item in value)
    return not isinstance(value, float)


def test_viewer_with_details_only_opens_no_payroll_attachment_or_export(pair):
    run = submitted_run(pair)
    voucher = run.voucher
    file = document(pair.payroll)
    services.return_voucher(pair.vice, voucher.pk, reason="أرفق كشف الحضور", version=1)
    services.add_attachment(pair.payroll, voucher.pk, file)
    decision = change(pair, pair.sara, on=month(1), BASIC=61000)
    paths = [
        f"/api/payroll/runs/{run.pk}/",
        f"/api/payroll/runs/{run.pk}/print/",
        f"/api/payroll/runs/{run.pk}/export/",
        f"/api/payroll/runs/{run.pk}/insurance/",
        f"/api/payroll/runs/{run.pk}/insurance/export/",
        "/api/payroll/runs/",
        "/api/payroll/structure/",
        "/api/payroll/structure/history/",
        "/api/payroll/pay/",
        "/api/payroll/pay/history/",
        "/api/payroll/employees/",
        "/api/payroll/advances/",
        "/api/payroll/records/",
        f"/files/{file}/",
        f"/files/{decision.attachment_id}/",
        f"/api/vouchers/{voucher.pk}/",
        f"/api/vouchers/{voucher.pk}/print/",
    ]
    grant(pair.viewer, Permission.VIEW_DETAILS)
    viewer = client_for(pair.viewer)
    for path in paths:
        assert viewer.get(path).status_code in (403, 404), path
    assert not AuditLog.objects.filter(action="PAYROLL_EXPORTED").exists()
    listed = viewer.get("/api/vouchers/").json()["results"]
    assert not any(row["type"] == "PAYROLL" for row in listed)
    # ولا يراه موظف المصروفات ولا محصّل الإيرادات ولا مدير النظام.
    for user in (pair.clerk, pair.revenue, pair.admin):
        client = client_for(user)
        for path in paths:
            assert client.get(path).status_code in (403, 404), (user.username, path)

    grant(pair.viewer, Permission.VIEW_PAYROLL)
    viewer = client_for(pair.viewer)
    for path in paths:
        assert viewer.get(path).status_code == 200, path
    assert AuditLog.objects.filter(action="PAYROLL_EXPORTED", user=pair.viewer).count() == 1


def test_treasurer_opens_the_run_but_not_the_lists_behind_it(pair):
    run = submitted_run(pair)
    client = client_for(pair.treasurer)
    assert client.get(f"/api/payroll/runs/{run.pk}/").status_code == 200
    assert client.get("/api/payroll/structure/").status_code == 200
    for path in ("advances", "employees", "records"):
        assert client.get(f"/api/payroll/{path}/").status_code == 403, path


def test_payroll_writes_are_checked_in_the_api(pair):
    run = new_run(pair)
    item = run.lines.first().items.filter(source_type="STRUCTURE").first()
    loan = give_advance(pair, pair.ahmed, 1000, 1)
    installment = loan.schedule.get()
    record = {"employee": pair.sara.pk, "month": str(month()), "amount": "10.00"}
    writes = [
        ("post", "/api/payroll/runs/", {"year": month().year, "month": 1}),
        ("post", f"/api/payroll/runs/{run.pk}/regenerate/", {}),
        ("put", f"/api/payroll/runs/{run.pk}/items/{item.pk}/", {"amount": "1.00"}),
        (
            "put",
            f"/api/payroll/runs/{run.pk}/",
            {"description": "كشف", "cash_account": None, "payment_method": "", "revision": 1},
        ),
        (
            "post",
            f"/api/payroll/installments/{installment.pk}/defer/",
            {"to_month": str(month(1)), "reason": "سبب مكتوب"},
        ),
        ("post", "/api/payroll/absences/", {**record, "days": 1}),
        ("post", "/api/payroll/overtime/", {**record, "order_ref": "أمر"}),
        (
            "post",
            "/api/payroll/adjustments/",
            {**record, "kind": "ADDITION", "reason": "سبب مكتوب"},
        ),
        (
            "post",
            "/api/payroll/employees/",
            {
                "staff_no": "9",
                "name": "موظف",
                "hire_date": str(month()),
                "category": "STAFF",
                "grade": pair.sara.grade_id,
                "family_status": "SINGLE",
                "admin_position": None,
            },
        ),
        (
            "post",
            "/api/payroll/grades/",
            {"category": "STAFF", "name": "الأولى", "position": 1, "amounts": []},
        ),
        (
            "put",
            f"/api/payroll/grades/{pair.sara.grade_id}/",
            {"name": "الأولى", "position": 1, "is_active": True, "amounts": [], "revision": 1},
        ),
        (
            "post",
            "/api/payroll/pay-requests/",
            {"employees": [pair.sara.pk], "decision_ref": "ق", "effective_from": str(month())},
        ),
        ("post", "/api/payroll/pay-requests/1/withdraw/", None),
        ("delete", "/api/payroll/records/absences/1/", None),
    ]
    for user in (pair.vice, pair.fm, pair.auditor, pair.treasurer, pair.clerk, pair.admin):
        client = client_for(user)
        for method, path, body in writes:
            response = getattr(client, method)(path, body, content_type="application/json")
            assert response.status_code == 403, (user.username, path, response.content)
    # لا يُكتب الهيكل مباشرة بيد أحد: من الدرجة باعتماد المدير المالي، أو بقرار بدلات.
    for user in (pair.payroll, pair.fm):
        assert post(client_for(user), "/api/payroll/structure/", {}).status_code == 405


def test_clerk_works_a_month_through_the_api(pair):
    client = client_for(pair.payroll)
    listing = client.get("/api/payroll/runs/").json()
    assert listing["can_create"] and listing["rows"] == []
    assert listing["open_months"][0]["month"] == month().month
    created = post(client, "/api/payroll/runs/", {"year": month().year, "month": month().month})
    assert created.status_code == 201, created.content
    run = created.json()
    assert _strings(run) and run["can_edit"] and not run["stale"]
    assert run["totals"] == {
        "structure": "230000.00",
        "gross": "230000.00",
        "deductions": "12802.00",
        "net": "217198.00",
        "employer": "27200.00",
    }
    assert [c["label"] for c in run["earning_columns"]] == [
        component("BASIC").name,
        component("ALLOWANCE").name,
    ]
    assert "SUBMIT" in run["voucher"]["actions"]

    base = f"/api/payroll/runs/{run['id']}/"
    sent = {
        "description": "كشف مرتبات الشهر",
        "cash_account": account("11104").pk,
        "payment_method": "TRANSFER",
        "revision": run["voucher"]["revision"],
    }
    assert _put(client, base, sent).status_code == 200
    sara = next(p for p in run["employees"] if p["employee"]["id"] == pair.sara.pk)
    item = next(i for i in sara["items"] if i["editable"])
    edited = _put(client, f"{base}items/{item['id']}/", {"amount": "61000.00"}).json()
    assert edited["unexplained_count"] == 1
    # مبلغ رقماً لا نصاً يُرفض.
    assert _put(client, f"{base}items/{item['id']}/", {"amount": 61000}).status_code == 400

    absence = {
        "employee": pair.sara.pk,
        "month": str(month()),
        "days": 2,
        "amount": "4000.00",
        "attachment": upload(client, b"%PDF-1.4\nabsence"),
    }
    saved = post(client, "/api/payroll/absences/", absence)
    assert saved.status_code == 201, saved.content
    assert saved.json()["absences"][0]["amount"] == "4000.00"
    assert client.get(base).json()["stale"] is True
    fresh = post(client, f"{base}regenerate/").json()
    assert (fresh["stale"], fresh["unexplained_count"]) == (False, 0)
    assert fresh["totals"]["gross"] == "226000.00"
    absence_item = next(
        i for p in fresh["employees"] for i in p["items"] if i["source_type"] == "ABSENCE"
    )
    assert absence_item["attachment"]["id"] == absence["attachment"]
    seen = {"revision": client.get(base).json()["voucher"]["revision"]}
    submitted = post(client, f"/api/vouchers/{run['voucher']['id']}/submit/", seen)
    assert submitted.status_code == 200, submitted.content
    assert client.get(base).json()["can_edit"] is False


def test_print_export_and_insurance_match_the_run(pair):
    run = paid_run(pair)
    client = client_for(pair.fm)
    printed = client.get(f"/api/payroll/runs/{run.pk}/print/").json()
    assert printed["printed_by"] == pair.fm.full_name
    assert printed["run"]["totals"]["net"] == "217198.00"
    insurance = client.get(f"/api/payroll/runs/{run.pk}/insurance/").json()
    assert insurance["posted"] is True
    assert [
        (r["base"], r["employee_share"], r["college_share"], r["total"]) for r in insurance["rows"]
    ] == [
        ("100000.00", "8000.00", "17000.00", "25000.00"),
        ("60000.00", "4800.00", "10200.00", "15000.00"),
    ]
    assert insurance["totals"]["total"] == "40000.00"
    response = client.get(f"/api/payroll/runs/{run.pk}/export/")
    assert (response.status_code, response["Content-Type"]) == (200, XLSX)
    sheet = load_workbook(io.BytesIO(response.content)).active
    assert [sheet.cell(sheet.max_row, sheet.max_column).value] == [217198]
    exported = client.get(f"/api/payroll/runs/{run.pk}/insurance/export/")
    sheet = load_workbook(io.BytesIO(exported.content)).active
    assert sheet.cell(sheet.max_row, sheet.max_column).value == 40000
    actions = AuditLog.objects.filter(user=pair.fm).values_list("action", flat=True)
    assert {"PAYROLL_EXPORTED", "INSURANCE_EXPORTED"} <= set(actions)


def test_excel_text_that_looks_like_a_formula_stays_text(pair):
    pair.sara.payee.name = "=1+1"
    pair.sara.payee.save(update_fields=["name"])
    run = new_run(pair)
    response = client_for(pair.payroll).get(f"/api/payroll/runs/{run.pk}/export/")
    sheet = load_workbook(io.BytesIO(response.content)).active
    cell = next(c for c in sheet["B"] if c.value == "=1+1")
    assert cell.data_type == "s"


def test_advance_and_its_repayment_through_the_api(pair):
    clerk, revenue = client_for(pair.clerk), client_for(pair.revenue)
    # منتقي الموظفين أسماء بلا مرتبات.
    names = clerk.get("/api/payroll/staff/").json()
    assert set(names[0]) == {"id", "payee", "staff_no", "name"}
    planned = post(
        clerk,
        "/api/payroll/advances/schedule/",
        {"amount": "100000.00", "installments": 3, "first_month": str(month())},
    ).json()
    assert [r["amount"] for r in planned] == ["33333.33", "33333.33", "33333.34"]
    body = {
        "type": "ADVANCE",
        "description": "سلفة موظف",
        "cash_account": account("11101").pk,
        "payment_method": "CASH",
        "advance_installments": 3,
        "advance_first_month": str(month()),
        "lines": [
            {
                "account": account("11301").pk,
                "amount": "100000.00",
                "payee": pair.ahmed.payee_id,
            }
        ],
    }
    created = post(clerk, "/api/vouchers/", body)
    assert created.status_code == 201, created.content
    voucher = created.json()
    assert (voucher["advance_installments"], voucher["advance_first_month"]) == (3, str(month()))
    assert clerk.get("/api/payroll/advances/").status_code == 403
    loan = give_advance(pair, pair.ahmed, 40000, 2)
    found = revenue.get(f"/api/payroll/advances/open/?payee={pair.ahmed.payee_id}").json()
    assert [(r["id"], r["balance"]) for r in found] == [(loan.pk, "40000.00")]
    detail = client_for(pair.payroll).get(f"/api/payroll/advances/{loan.pk}/").json()
    assert [r["amount"] for r in detail["schedule"]] == ["20000.00", "20000.00"]
    deferred = post(
        client_for(pair.payroll),
        f"/api/payroll/installments/{detail['schedule'][0]['id']}/defer/",
        {
            "to_month": str(month(3)),
            "reason": "ظرف طارئ",
            "attachment": document(pair.payroll),
        },
    )
    assert deferred.status_code == 200, deferred.content
    assert deferred.json()["schedule"][0]["deferred_to"] == str(month(3))


def test_q295_names_are_sent_and_approved_from_the_employees_screen(pair):
    clerk, manager = client_for(pair.payroll), client_for(pair.fm)
    higher = set_grade(pair, BASIC=65000, ALLOWANCE=20000)
    body = {
        "staff_no": pair.sara.staff_no,
        "hire_date": str(pair.sara.hire_date),
        "is_active": True,
        "category": "STAFF",
        "grade": higher.pk,
        "family_status": pair.sara.family_status,
        "admin_position": None,
    }
    saved = clerk.put(
        f"/api/payroll/employees/{pair.sara.pk}/", body, content_type="application/json"
    )
    assert saved.status_code == 200, saved.content
    screen = clerk.get("/api/payroll/pay/").json()
    assert (screen["can_prepare"], screen["can_decide"]) == (True, False)
    [proposal] = screen["proposals"]
    assert (proposal["before"], proposal["after"]) == ("80000.00", "85000.00")
    body = {
        "decision_ref": "قرار مجلس الكلية",
        "effective_from": str(month()),
        "attachment": document(pair.payroll),
        "employees": [pair.sara.pk],
    }
    sent = post(clerk, "/api/payroll/pay-requests/", body)
    assert sent.status_code == 201, sent.content
    # لم يتغير المرتب بعد.
    assert (sent.json()["total"], sent.json()["proposals"]) == ("230000.00", [])
    [request] = manager.get("/api/payroll/pay/").json()["requests"]
    assert (request["difference"], request["stale"]) == ("5000.00", False)
    [listed] = manager.get("/api/confirmations/").json()["items"]
    assert (listed["kind"], listed["id"]) == ("PAY_REQUEST", request["id"])
    approved = post(manager, f"/api/payroll/pay-requests/{request['id']}/approve/")
    assert approved.status_code == 200, approved.content
    assert approved.json()["total"] == "235000.00" and approved.json()["can_decide"]
    latest = approved.json()["changes"][0]
    assert (latest["prepared_by"], latest["source"]) == (pair.payroll.full_name, "PEOPLE")
    paid_run(pair)
    screen = client_for(pair.auditor).get("/api/payroll/pay/").json()
    assert (screen["changes"], screen["last_paid_month"]) == ([], str(month()))
    assert screen["earliest_month"] == str(month(1))
    history = client_for(pair.auditor).get("/api/payroll/pay/history/").json()
    assert history["results"][0]["source"] == "PEOPLE"
    url = f"/api/payroll/structure/annual/?year={month().year}"
    assert client_for(pair.vice).get(url).json()[0]["item"]["code"] == "1-01"
    assert client_for(pair.clerk).get(url).status_code == 403


def test_overtime_orders_waiting_for_a_voucher_are_listed_by_policy(pair):
    clerk = client_for(pair.clerk)
    assert clerk.get("/api/payroll/overtime/payable/").json() == []
    FinancialPolicy.objects.update(overtime_mode="SEPARATE_VOUCHER")
    body = {
        "employee": pair.sara.pk,
        "month": str(month()),
        "amount": "700.00",
        "order_ref": "أمر 5",
        "attachment": document(pair.payroll),
    }
    saved = post(client_for(pair.payroll), "/api/payroll/overtime/", body)
    assert saved.status_code == 201, saved.content
    [order] = clerk.get("/api/payroll/overtime/payable/").json()
    assert (order["amount"], order["order_ref"]) == ("700.00", "أمر 5")
    kept = saved.json()["overtime"][0]
    path = f"/api/payroll/records/overtime/{kept['id']}/"
    assert client_for(pair.payroll).delete(path).status_code == 204
    assert client_for(pair.payroll).delete("/api/payroll/records/other/1/").status_code == 404


@pytest.mark.parametrize("path", ["runs/999/", "advances/999/", "runs/999/export/"])
def test_missing_rows_answer_404(pair, path):
    assert client_for(pair.payroll).get(f"/api/payroll/{path}").status_code == 404


def test_run_list_queries_do_not_grow_with_the_employees(pair, django_assert_max_num_queries):
    new_run(pair)
    client = client_for(pair.payroll)
    with django_assert_max_num_queries(45):
        assert client.get("/api/payroll/runs/").status_code == 200
    assert PayrollRun.objects.count() == 1


def test_voucher_form_of_an_advance_attaches_like_any_voucher(pair):
    voucher = services.create_voucher(pair.clerk, advance_body(pair.ahmed, 500, 1, month()))
    attach(pair.clerk, voucher)
    body = client_for(pair.clerk).get(f"/api/vouchers/{voucher.pk}/").json()
    assert body["payroll_run"] is None and body["advance_installments"] == 1


def test_R48_a_run_changed_in_another_window_is_not_saved_over_or_sent(pair):
    """الكشف كما رآه مُعدّه: تعديل بند أو إعادة توليد أو بيان من نافذة أخرى يوقف الحفظ والإرسال القديمين."""
    run = new_run(pair)
    client = client_for(pair.payroll)
    url = f"/api/payroll/runs/{run.pk}/"
    item = run.lines.first().items.filter(source_type="STRUCTURE").first()
    settings = {
        "description": "كشف الشهر كما في النافذة",
        "cash_account": run.voucher.cash_account_id,
        "payment_method": "TRANSFER",
    }

    def send(method: str, path: str, body: dict):
        return getattr(client, method)(path, body, content_type="application/json")

    changes = [
        ("put", f"{url}items/{item.pk}/", lambda seen: {"amount": "1.00"}),
        ("post", f"{url}regenerate/", lambda seen: {}),
        ("put", url, lambda seen: {**settings, "revision": seen}),
    ]
    for method, path, body in changes:
        seen = client.get(url).json()["voucher"]["revision"]
        done = send(method, path, body(seen))
        assert done.status_code == 200, done.json()
        assert done.json()["voucher"]["revision"] > seen
        for method_, path_, body_ in (
            ("put", url, {**settings, "description": "نص قديم", "revision": seen}),
            ("post", f"/api/vouchers/{run.voucher_id}/submit/", {"revision": seen}),
        ):
            refused = send(method_, path_, body_)
            assert refused.status_code == 409, (path, path_)
            assert refused.json()["code"] == "VOUCHER_DRAFT_CHANGED"
    run.voucher.refresh_from_db()
    assert run.voucher.status == "DRAFT" and not run.voucher.versions.exists()
    assert run.voucher.description == settings["description"]

    # حفظ بلا رقم مراجعة من واجهة قديمة لا يُقبل. وما رآه مُعدّه الآن يُرسل.
    assert send("put", url, settings).status_code == 400
    seen = client.get(url).json()["voucher"]["revision"]
    sent = send("post", f"/api/vouchers/{run.voucher_id}/submit/", {"revision": seen})
    assert sent.status_code == 200, sent.json()
