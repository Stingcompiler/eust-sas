"""السؤال 295: الدرجات بلا مبالغ، والهيكل الراتبي بالدرجات وحدها، ثم الأسماء على درجاتها."""

import json
from decimal import Decimal

import pytest
from django.db import IntegrityError, transaction

from core import authority
from core.models import AuditLog, Notification
from payroll import allowances, grades, pay_requests, present, scale, staff
from payroll.models import (
    Employee,
    GradeAmount,
    PayRequestStatus,
    ScaleDecision,
    StructureChange,
    StructureLine,
)
from tests.factories import client_for
from tests.payroll.helpers import (
    component,
    decide,
    document,
    hire,
    month,
    new_run,
    paid_run,
    propose,
    send,
    set_grade,
)
from tests.vouchers.flow import refused

D = Decimal


def _basic(grade) -> Decimal:
    return grade.amounts.get(component__code="BASIC").amount


def _gross(run, employee) -> Decimal:
    return run.lines.get(employee=employee).gross


def _paid(employee) -> dict[str, Decimal]:
    """المرتب المعتمد للاسم."""
    lines = StructureLine.objects.filter(employee=employee, effective_to__isnull=True)
    return dict(lines.values_list("component__code", "amount"))


def _promote(people, employee, grade) -> None:
    staff.update_employee(
        people.payroll,
        employee.pk,
        staff_no=employee.staff_no,
        hire_date=employee.hire_date,
        is_active=True,
        category=grade.category,
        grade=grade.pk,
    )


# ---------- الدرجة أولاً، ثم مبلغها ----------


def test_q295_a_grade_is_made_without_any_amount(office):
    client = client_for(office.payroll)
    body = {"category": "FACULTY", "name": "محاضر", "position": 1}
    made = client.post("/api/payroll/grades/", body, content_type="application/json")
    assert made.status_code == 201, made.content
    [row] = made.json()["rows"]
    assert set(row) == {
        "id",
        "category",
        "category_label",
        "name",
        "position",
        "is_active",
        "revision",
        "holders",
    }
    assert set(made.json()) == {"can_edit", "rows"}
    assert not GradeAmount.objects.exists()
    [shown] = client.get("/api/payroll/structure/").json()["grades"]
    assert (shown["name"], shown["total"]) == ("محاضر", "0.00")


def test_q295_renaming_a_grade_keeps_its_approved_amounts(office):
    grade = set_grade(office, BASIC=1000, ALLOWANCE=300)
    grades.save_grade(office.payroll, grade.pk, name="غيرها", position=2, revision=grade.revision)
    assert {row.amount for row in grade.amounts.all()} == {D("1000"), D("300")}


# ---------- الإرسال والاعتماد ----------


def test_q295_amounts_reach_nobody_before_the_finance_manager_approves(pair):
    request = propose(pair, pair.sara.grade, BASIC=65000)
    assert Notification.objects.filter(user=pair.fm, kind="SCALE_REQUESTED").exists()
    assert _basic(pair.sara.grade) == D("60000")
    run = new_run(pair)
    assert _gross(run, pair.sara) == D("80000")
    others = (pair.dean, pair.vice, pair.auditor, pair.payroll, pair.clerk, pair.admin, pair.viewer)
    for user in others:
        with refused("PERMISSION_DENIED", 403):
            scale.approve(user, request.pk)
        with refused("PERMISSION_DENIED", 403):
            scale.send_back(user, request.pk, "سبب")
    scale.approve(pair.fm, request.pk)
    assert _basic(pair.sara.grade) == D("65000")
    # من مرتبه معتمد على الدرجة يأخذ مبلغها دون طلب باسمه، وغيرها لا يُمس.
    [entry] = staff.change_rows(StructureChange.objects.first())
    assert (entry["employee"].pk, entry["before"], entry["after"]) == (
        pair.sara.pk,
        D("60000"),
        D("65000"),
    )
    assert present.run_detail(pair.payroll, run)["stale"]
    assert {row.state for row in pay_requests.standings(staff.search(active=True))} == {"MATCHED"}
    assert Notification.objects.filter(user=pair.payroll, kind="SCALE_DECIDED").exists()
    with refused("SCALE_REQUEST_DECIDED", 409):
        scale.approve(pair.fm, request.pk)


def test_q295_only_the_payroll_clerk_writes_the_structure(pair):
    rows = [{"grade": pair.sara.grade_id, "component": component("BASIC").pk, "amount": D("1")}]
    for user in (pair.fm, pair.vice, pair.dean, pair.clerk, pair.admin, pair.auditor):
        with refused("PERMISSION_DENIED", 403):
            scale.preview(user, grades=rows)
        with refused("PERMISSION_DENIED", 403):
            scale.submit(
                user,
                grades=rows,
                effective_from=month(),
                decision_ref="قرار",
                attachment_id=None,
                seen=scale.version(allowances=False),
            )


def test_q295_a_request_needs_a_decision_its_document_and_a_change(pair):
    def submit(**fields):
        body = {
            "grades": [
                {
                    "grade": pair.sara.grade_id,
                    "component": component("BASIC").pk,
                    "amount": D("65000"),
                }
            ],
            "effective_from": month(),
            "decision_ref": "قرار",
            "attachment_id": None,
            "seen": scale.version(allowances=False),
        }
        return scale.submit(pair.payroll, **{**body, **fields})

    with refused("DECISION_REQUIRED"):
        submit(decision_ref=" ")
    with refused("ATTACHMENT_REQUIRED"):
        submit()
    with refused("STRUCTURE_DATE_INVALID"):
        submit(effective_from=month().replace(day=2))
    with refused("SCALE_CHANGED_SINCE", 409):
        submit(seen="قديمة")
    with refused("SCALE_UNCHANGED"):
        submit(grades=[])
    basic = {"grade": pair.sara.grade_id, "component": component("BASIC").pk}
    with refused("SCALE_UNCHANGED"):
        submit(grades=[{**basic, "amount": D("60000")}])
    with refused("AMOUNT_INVALID"):
        submit(grades=[{**basic, "amount": D("-1")}])
    with refused("AMOUNT_DUPLICATE"):
        submit(grades=[{**basic, "amount": D("1")}] * 2)
    with refused("GRADE_INVALID"):
        submit(grades=[{**basic, "grade": 0, "amount": D("1")}])
    # درجة عليها أسماء لا تبقى بلا راتب أساسي.
    with refused("BASIC_REQUIRED"):
        submit(grades=[{**basic, "amount": D("0")}])
    assert not ScaleDecision.objects.filter(status=PayRequestStatus.PENDING).exists()


def test_q295_one_request_waits_at_a_time_and_may_be_withdrawn_or_returned(pair):
    first = propose(pair, pair.sara.grade, BASIC=65000)
    with refused("SCALE_REQUEST_WAITING", 409):
        propose(pair, pair.sara.grade, BASIC=66000)
    with pytest.raises(IntegrityError), transaction.atomic():
        ScaleDecision.objects.create(
            kind="PAY",
            decision_ref="آخر",
            attachment_id=document(pair.payroll),
            effective_from=month(),
            created_by=pair.payroll,
        )
    with refused("PERMISSION_DENIED", 403):
        scale.withdraw(pair.fm, first.pk)
    scale.withdraw(pair.payroll, first.pk)
    # يبقى له ليصحّحه، ولا يحجب إرسال غيره.
    assert (scale.shown().pk, scale.shown().status) == (first.pk, "WITHDRAWN")
    second = propose(pair, pair.sara.grade, BASIC=66000)
    with refused("RETURN_REASON_REQUIRED"):
        scale.send_back(pair.fm, second.pk, " ")
    scale.send_back(pair.fm, second.pk, "المبلغ غير القرار")
    # سببه يبقى ظاهراً حتى يُرسل غيره.
    assert (scale.shown().pk, scale.shown().reason) == (second.pk, "المبلغ غير القرار")
    assert _basic(pair.sara.grade) == D("60000")
    third = propose(pair, pair.sara.grade, BASIC=64000)
    assert scale.shown().pk == third.pk


def test_q295_who_sent_it_does_not_approve_it(pair, monkeypatch):
    request = propose(pair, pair.sara.grade, BASIC=65000)
    role = authority.require_role(pair.fm, "FINANCE_MANAGER")
    monkeypatch.setattr(authority, "require_role", lambda *args, **kwargs: role)
    with refused("SELF_APPROVAL", 403):
        scale.approve(pair.payroll, request.pk)


def test_q295_the_month_of_a_paid_run_is_closed_to_the_structure(pair):
    request = propose(pair, pair.sara.grade, BASIC=65000)
    paid_run(pair)
    with refused("STRUCTURE_MONTH_PAID", 409):
        scale.approve(pair.fm, request.pk)
    scale.withdraw(pair.payroll, request.pk)
    with refused("STRUCTURE_MONTH_PAID", 409):
        propose(pair, pair.sara.grade, BASIC=65000)
    scale.approve(pair.fm, propose(pair, pair.sara.grade, on=month(1), BASIC=65000).pk)
    assert _paid(pair.sara)["BASIC"] == D("65000")


# ---------- الأسماء على الدرجات ----------


def test_q295_a_name_waits_for_its_own_approval_on_an_approved_grade(office):
    grade = set_grade(office, BASIC=50000)
    first = hire(office, "عامل أول", grade=grade)
    scale.approve(office.fm, propose(office, grade, BASIC=55000).pk)
    # لم يُعتمد مرتبه بعد، فلا يدخله تغيير الدرجة ولا يدخل الكشف.
    assert _paid(first) == {}
    pay_requests.approve(office.fm, send(office, first).pk)
    second = hire(office, "عامل ثانٍ", grade=grade)
    run = new_run(office)
    assert [line.employee_id for line in run.lines.all()] == [first.pk]
    assert _gross(run, first) == D("55000")
    assert second.pk != first.pk


def test_q295_a_promotion_not_yet_approved_is_left_to_its_request(pair):
    higher = set_grade(pair, BASIC=70000, ALLOWANCE=20000)
    _promote(pair, pair.sara, higher)
    basic = component("BASIC").pk
    effect = scale.preview(
        pair.payroll, grades=[{"grade": higher.pk, "component": basic, "amount": D("75000")}]
    )
    assert [row.pk for row in effect.left_out] == [pair.sara.pk]
    assert (effect.employees, effect.difference) == (0, D("0"))
    assert _basic(higher) == D("70000")
    scale.approve(pair.fm, propose(pair, higher, BASIC=75000).pk)
    assert _gross(new_run(pair), pair.sara) == D("80000")
    request = send(pair, Employee.objects.get(pk=pair.sara.pk))
    # مرتبات أسماء أُرسلت بالمبالغ الحالية: لا تتغير تحتها.
    waiting = propose(pair, higher, BASIC=76000)
    with refused("PAY_REQUEST_WAITING", 409):
        scale.approve(pair.fm, waiting.pk)
    pay_requests.approve(pair.fm, request.pk)
    scale.approve(pair.fm, waiting.pk)
    assert _paid(pair.sara)["BASIC"] == D("76000")


def test_q295_a_name_does_not_take_amounts_before_their_month(office):
    grade = set_grade(office, on=month(1), BASIC=50000)
    person = hire(office, "عامل", grade=grade)
    with refused("SCALE_STARTS_LATER", 409):
        send(office, person)
    pay_requests.approve(office.fm, send(office, person, on=month(1)).pk)
    assert _paid(person) == {"BASIC": D("50000")}


def test_q295_the_cash_substitute_follows_an_approved_basic_pay(pair):
    decide(pair, cash=True)
    scale.approve(pair.fm, propose(pair, pair.sara.grade, BASIC=120000).pk)
    assert _paid(pair.sara)["CASH_SUBSTITUTE"] == D("10000")


# ---------- الشاشة بلا أسماء ----------


def test_q295_the_structure_shows_grades_and_never_a_name(pair):
    scale.approve(pair.fm, propose(pair, pair.sara.grade, BASIC=65000).pk)
    propose(pair, pair.sara.grade, BASIC=66000)
    paths = ("/api/payroll/structure/", "/api/payroll/structure/history/", "/api/payroll/grades/")
    for user in (pair.dean, pair.vice, pair.fm, pair.auditor, pair.payroll):
        for path in paths:
            body = json.dumps(client_for(user).get(path).json(), ensure_ascii=False)
            for employee in (pair.ahmed, pair.sara):
                assert employee.name not in body
                assert employee.staff_no not in body
    body = client_for(pair.fm).get(paths[0]).json()
    assert (body["can_prepare"], body["can_decide"]) == (False, True)
    assert {row["holders"] for row in body["grades"]} == {1}
    assert {row["total"] for row in body["grades"]} == {"150000.00", "85000.00"}
    # البدلات في شاشتها، فلا تُعرض بين ما يكتبه معدّ الرواتب.
    assert {row["kind"] for row in body["items"]} == {"BASIC", "SOCIAL_ALLOWANCE"}
    request = body["request"]
    assert (request["employees"], request["difference"]) == (1, "1000.00")
    [cell] = request["rows"][0]["cells"]
    assert (cell["before"], cell["after"]) == ("65000.00", "66000.00")
    assert not client_for(pair.clerk).get(paths[0]).status_code == 200


def test_q295_a_decision_that_moved_no_pay_is_not_listed_with_the_names(pair):
    seen = [row["id"] for row in present.people_pay()["changes"]]
    idle = set_grade(pair, BASIC=5000)
    assert [row["id"] for row in present.people_pay()["changes"]] == seen
    assert scale.history().first().lines.get().grade == idle
    # الصفر يُنهي البند بلا سطر جديد، وهو تغيير في المرتب.
    decide(pair, pair.sara.grade, ALLOWANCE=0)
    assert len(present.people_pay()["changes"]) == len(seen) + 1


def test_q295_the_history_holds_the_structure_and_the_allowance_decisions(pair):
    chair = allowances.save_position(pair.fm, name="رئيس قسم")
    decide(pair, pair.sara.grade, positions={chair: 15000}, cash=True, ALLOWANCE=25000)
    rows = client_for(pair.auditor).get("/api/payroll/structure/history/").json()["results"]
    latest = rows[0]
    assert (latest["kind"], latest["cash_substitute"]) == ("ALLOWANCES", True)
    assert {row["name"] for row in latest["rows"]} == {pair.sara.grade.name, "رئيس قسم"}
    assert {row["kind"] for row in rows} == {"PAY", "ALLOWANCES"}
    assert AuditLog.objects.filter(action="SCALE_APPROVED").count() == 2


def test_q295_the_structure_is_sent_and_approved_through_the_api(pair):
    clerk, manager = client_for(pair.payroll), client_for(pair.fm)

    def post(client, path, body=None):
        return client.post(path, body, content_type="application/json")

    screen = clerk.get("/api/payroll/structure/").json()
    amounts = [
        {"grade": pair.sara.grade_id, "component": component("BASIC").pk, "amount": "65000.00"}
    ]
    seen = post(clerk, "/api/payroll/structure/preview/", {"grades": amounts}).json()
    assert (seen["employees"], seen["difference"], seen["left_out"]) == (1, "5000.00", 0)
    body = {
        "grades": amounts,
        "version": screen["version"],
        "decision_ref": "قرار مجلس الكلية",
        "effective_from": str(month()),
        "attachment": document(pair.payroll),
    }
    sent = post(clerk, "/api/payroll/structure/requests/", body)
    assert sent.status_code == 201, sent.content
    [listed] = manager.get("/api/confirmations/").json()["items"]
    assert (listed["kind"], listed["id"]) == ("SCALE_REQUEST", sent.json()["request"]["id"])
    path = f"/api/payroll/structure/requests/{listed['id']}/approve/"
    assert post(clerk, path).status_code == 403
    approved = post(manager, path)
    assert approved.status_code == 200, approved.content
    assert approved.json()["request"] is None
    assert "85000.00" in {row["total"] for row in approved.json()["grades"]}
    assert manager.get("/api/confirmations/").json()["items"] == []
