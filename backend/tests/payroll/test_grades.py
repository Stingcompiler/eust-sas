"""السؤال 293: التصنيف والدرجات ومبالغها، ومن الدرجة إلى المرتب باعتماد المدير المالي."""

import io
from decimal import Decimal

import pytest
from openpyxl import load_workbook

from core import time
from core.models import AuditLog, Notification
from payroll import grades, pay_requests, present, staff
from payroll.models import Employee, Grade, PayRequest, PayRequestStatus, StructureChange
from tests.factories import client_for
from tests.payroll.helpers import (
    change,
    component,
    hire,
    month,
    nets,
    new_run,
    paid_run,
    send,
    set_grade,
)
from tests.vouchers.flow import refused

D = Decimal


def _states(people) -> dict[str, str]:
    rows = pay_requests.standings(staff.search(active=True))
    return {row.employee.name: row.state for row in rows}


# ---------- الدرجات ----------


def test_q293_grades_are_created_by_the_payroll_clerk_only(office):
    body = {"name": "الأولى", "category": "STAFF", "position": 1, "amounts": []}
    for user in (office.vice, office.fm, office.dean, office.clerk, office.admin, office.viewer):
        with refused("PERMISSION_DENIED", 403):
            grades.save_grade(user, **body)
    grades.save_grade(office.payroll, **body)
    with refused("GRADE_EXISTS"):
        grades.save_grade(office.payroll, **{**body, "name": " الأولى  "})
    # الاسم نفسه في التصنيف الآخر درجة أخرى.
    grades.save_grade(office.payroll, **{**body, "category": "FACULTY"})
    with refused("NAME_REQUIRED"):
        grades.save_grade(office.payroll, **{**body, "name": "  "})
    with refused("CATEGORY_REQUIRED"):
        grades.save_grade(office.payroll, **{**body, "category": ""})
    basic = component("BASIC").pk
    with refused("AMOUNT_INVALID"):
        rows = [{"component": basic, "amount": D("-1")}]
        grades.save_grade(office.payroll, **{**body, "name": "الثانية", "amounts": rows})
    with refused("COMPONENT_DUPLICATE"):
        rows = [{"component": basic, "amount": D("1")}] * 2
        grades.save_grade(office.payroll, **{**body, "name": "الثانية", "amounts": rows})


def test_q293_a_grade_saved_in_another_window_is_not_overwritten(office):
    grade = set_grade(office, BASIC=1000)
    seen = grade.revision
    set_grade(office, grade, BASIC=2000)
    with refused("GRADE_CHANGED", 409):
        grades.save_grade(
            office.payroll,
            grade.pk,
            name=grade.name,
            position=0,
            amounts=[{"component": component("BASIC").pk, "amount": D("1500")}],
            revision=seen,
        )
    assert grade.amounts.get().amount == D("2000")
    logged = AuditLog.objects.filter(action="GRADE_UPDATED").latest("id")
    assert (logged.before["amounts"], logged.after["amounts"]) == (
        {"BASIC": "1000.00"},
        {"BASIC": "2000.00"},
    )


def test_q293_every_new_name_takes_a_category_and_a_grade_of_it(office):
    job = set_grade(office, name="الأولى")
    rank = set_grade(office, name="محاضر", category="FACULTY")
    new = {"staff_no": "1", "name": "اسم جديد", "hire_date": time.today()}
    with refused("CATEGORY_REQUIRED"):
        staff.create_employee(office.payroll, grade=job.pk, **new)
    with refused("GRADE_REQUIRED"):
        staff.create_employee(office.payroll, category="STAFF", **new)
    with refused("GRADE_CATEGORY_MISMATCH"):
        staff.create_employee(office.payroll, category="STAFF", grade=rank.pk, **new)
    person = staff.create_employee(office.payroll, category="FACULTY", grade=rank.pk, **new)
    # درجة عُطّلت: من عليها يبقى، ولا يدخلها غيره.
    grades.save_grade(
        office.payroll,
        rank.pk,
        name=rank.name,
        position=0,
        amounts=[],
        is_active=False,
        revision=rank.revision,
    )
    kept = {"staff_no": "1", "hire_date": time.today(), "is_active": True}
    staff.update_employee(office.payroll, person.pk, category="FACULTY", grade=rank.pk, **kept)
    with refused("GRADE_INACTIVE"):
        staff.create_employee(
            office.payroll,
            category="FACULTY",
            grade=rank.pk,
            **{**new, "staff_no": "2", "name": "شخص آخر"},
        )
    # من صُنّف لا يعود بلا تصنيف.
    with refused("CATEGORY_REQUIRED"):
        staff.update_employee(office.payroll, person.pk, **kept)


def test_q293_who_was_registered_before_keeps_the_salary_until_classified(pair):
    """موظف سُجّل قبل التصنيف: درجته نص، ومرتبه يُصرف كما هو."""
    Employee.objects.filter(pk=pair.sara.pk).update(category="", grade=None, old_grade="السابعة")
    pair.sara.refresh_from_db()
    assert _states(pair)["سارة الطيب"] == "UNGRADED"
    with refused("PAY_NOT_SENDABLE", 409):
        send(pair, pair.sara)
    run = new_run(pair)
    assert run.lines.get(employee=pair.sara).gross == D("80000")
    body = {"staff_no": pair.sara.staff_no, "hire_date": pair.sara.hire_date, "is_active": True}
    # بقية بياناته تُعدَّل دون إلزامه بالتصنيف.
    edited = staff.update_employee(pair.payroll, pair.sara.pk, **body)
    assert (edited.category, edited.grade_name) == ("", "السابعة")
    grade = set_grade(pair, name="السابعة", BASIC=60000, ALLOWANCE=20000)
    done = staff.update_employee(
        pair.payroll, pair.sara.pk, category="STAFF", grade=grade.pk, **body
    )
    assert (done.old_grade, done.grade_name) == ("", "السابعة")
    assert _states(pair)["سارة الطيب"] == "MATCHED"


# ---------- من الدرجة إلى المرتب ----------


def test_q293_one_request_carries_everyone_of_the_grade_with_the_same_amounts(office):
    grade = set_grade(office, name="مساعد تدريس", category="FACULTY", BASIC=30000, ALLOWANCE=5000)
    first, second = (hire(office, name, grade=grade) for name in ("معيد أول", "معيد ثانٍ"))
    assert set(_states(office).values()) == {"DIFFERS"}
    request = send(office, first, second)
    assert set(_states(office).values()) == {"PENDING"}
    assert Notification.objects.filter(user=office.fm, kind="PAY_REQUESTED").exists()
    # ما ينتظر لا يُرسل ثانية.
    with refused("PAY_NOT_SENDABLE", 409):
        send(office, first)
    pay_requests.approve(office.fm, request.pk)
    assert set(_states(office).values()) == {"MATCHED"}
    run = new_run(office)
    assert {line.gross for line in run.lines.all()} == {D("35000")}
    assert Notification.objects.filter(user=office.payroll, kind="PAY_DECIDED").exists()


def test_q293_new_grade_amounts_reach_nobody_before_approval(pair):
    set_grade(pair, pair.sara.grade, BASIC=90000, ALLOWANCE=20000)
    run = new_run(pair)
    assert run.lines.get(employee=pair.sara).gross == D("80000")
    assert not present.run_detail(pair.payroll, run)["stale"]
    pay_requests.approve(pair.fm, send(pair, pair.sara).pk)
    # بالاعتماد يصير الكشف قديماً، ويدخله الجديد عند إعادة توليده.
    assert present.run_detail(pair.payroll, run)["stale"]
    [entry] = staff.change_rows(StructureChange.objects.first())
    assert (entry["before"], entry["after"]) == (D("60000"), D("90000"))


def test_q293_a_promotion_changes_the_salary_only_with_its_request(pair):
    higher = set_grade(pair, name="السادسة", BASIC=70000, ALLOWANCE=20000)
    staff.update_employee(
        pair.payroll,
        pair.sara.pk,
        staff_no=pair.sara.staff_no,
        hire_date=pair.sara.hire_date,
        is_active=True,
        category="STAFF",
        grade=higher.pk,
    )
    assert _states(pair) == {"أحمد عثمان": "MATCHED", "سارة الطيب": "DIFFERS"}
    request = send(pair, Employee.objects.get(pk=pair.sara.pk), on=month(1))
    body = present.pay_request(request)
    [row] = body["people"]
    assert (row["before"], row["after"], row["difference"]) == (D("80000"), D("90000"), D("10000"))
    change_ = pay_requests.approve(pair.fm, request.pk)
    # ما لم يتغير من المكوّنات لا سطر له في القرار.
    assert [line.component.code for line in change_.lines.all()] == ["BASIC"]
    assert new_run(pair).lines.get(employee=pair.sara).gross == D("80000")


def test_q293_what_changed_after_sending_is_not_approved(pair):
    set_grade(pair, pair.sara.grade, BASIC=65000, ALLOWANCE=20000)
    request = send(pair, pair.sara)
    set_grade(pair, pair.sara.grade, BASIC=99000, ALLOWANCE=20000)
    assert present.pay_request(request)["stale"]
    with refused("PAY_REQUEST_STALE", 409):
        pay_requests.approve(pair.fm, request.pk)
    with refused("RETURN_REASON_REQUIRED"):
        pay_requests.send_back(pair.fm, request.pk, " ")
    pay_requests.send_back(pair.fm, request.pk, "تغيّرت مبالغ الدرجة")
    # سببه يبقى ظاهراً حتى يُرسل غيره.
    assert [row.status for row in pay_requests.shown()] == [PayRequestStatus.RETURNED]
    again = send(pair, pair.sara)
    assert [row.pk for row in pay_requests.shown()] == [again.pk]
    pay_requests.withdraw(pair.payroll, again.pk)
    assert pay_requests.shown() == []
    statuses = PayRequest.objects.order_by("id").values_list("status", flat=True)
    assert list(statuses)[-2:] == ["RETURNED", "WITHDRAWN"]
    assert not StructureChange.objects.filter(effective_from__gt=month()).exists()


def test_q293_a_grade_without_amounts_ends_no_salary(pair):
    set_grade(pair, pair.sara.grade)
    assert _states(pair)["سارة الطيب"] == "EMPTY"
    with refused("PAY_NOT_SENDABLE", 409):
        send(pair, pair.sara)
    assert new_run(pair).lines.get(employee=pair.sara).gross == D("80000")


# ---------- الكشف بأقسامه ----------


def _faculty(people):
    grade = set_grade(people, name="أستاذ مساعد", category="FACULTY")
    return hire(people, "عضو هيئة تدريس", grade=grade, BASIC=200000)


def test_q293_the_run_is_grouped_by_category_with_totals(pair):
    _faculty(pair)
    body = present.run_detail(pair.payroll, new_run(pair))
    assert [(g["label"], g["employees"]) for g in body["groups"]] == [
        ("الموظفون", 2),
        ("هيئة التدريس", 1),
    ]
    assert [g["totals"]["gross"] for g in body["groups"]] == [D("230000"), D("200000")]
    for key in ("structure", "gross", "deductions", "net", "employer"):
        assert sum(g["totals"][key] for g in body["groups"]) == body["totals"][key]
    assert [p["category"] for p in body["employees"]] == ["STAFF", "STAFF", "FACULTY"]


def test_q293_a_paid_run_keeps_the_grade_it_was_made_with(pair, invariants_hold):
    teacher = _faculty(pair)
    run = paid_run(pair)
    before = nets(run)
    job = set_grade(pair, name="الأولى", BASIC=1000)
    staff.update_employee(
        pair.payroll,
        teacher.pk,
        staff_no=teacher.staff_no,
        hire_date=teacher.hire_date,
        is_active=True,
        category="STAFF",
        grade=job.pk,
    )
    grade = Grade.objects.get(name="أستاذ مساعد")
    grades.save_grade(
        pair.payroll,
        grade.pk,
        name="مدرس",
        position=0,
        amounts=[],
        revision=grade.revision,
    )
    person = present.run_detail(pair.auditor, run)["employees"][-1]
    assert (person["category_label"], person["grade_name"]) == ("هيئة تدريس", "أستاذ مساعد")
    assert nets(run) == before


def test_q293_excel_and_report_carry_the_category_and_its_totals(pair):
    _faculty(pair)
    run = paid_run(pair)
    client = client_for(pair.fm)
    response = client.get(f"/api/payroll/runs/{run.pk}/export/")
    sheet = load_workbook(io.BytesIO(response.content)).active
    rows = list(sheet.iter_rows(values_only=True))
    assert rows[0][:4] == ("الرقم الوظيفي", "الموظف", "التصنيف", "الدرجة")
    gross = rows[0].index("الإجمالي")
    totals = {row[1]: row[gross] for row in rows if row[0] in (None, "")}
    assert totals == {
        "مجموع الموظفين": 230000,
        "مجموع هيئة التدريس": 200000,
        "الإجمالي": 430000,
    }
    report = client.get(f"/api/reports/view/payroll/?run={run.pk}")
    assert report.status_code == 200, report.content
    assert "المجاميع بالتصنيف" in [table["title"] for table in report.json()["tables"]]


# ---------- الـ API ----------


@pytest.mark.parametrize("who", ["dean", "vice", "fm", "auditor", "payroll"])
def test_q293_grades_are_read_by_who_reads_salaries(pair, who):
    body = client_for(getattr(pair, who)).get("/api/payroll/grades/").json()
    assert body["can_edit"] is (who == "payroll")
    totals = [{part["kind"]: part["amount"] for part in row["groups"]} for row in body["rows"]]
    assert {row["BASIC"] for row in totals} == {"100000.00", "60000.00"}
    assert {row["ALLOWANCE"] for row in totals} == {"50000.00", "20000.00"}
    # معدّ الرواتب لا يكتب بدلاً.
    assert "ALLOWANCE" not in {row["kind"] for row in body["components"]}
    assert {row["holders"] for row in body["rows"]} == {1}


def test_q293_the_clerk_makes_a_grade_and_a_name_through_the_api(office):
    client = client_for(office.payroll)
    basic = component("BASIC").pk

    def send_json(method, path, body):
        return getattr(client, method)(path, body, content_type="application/json")

    made = send_json(
        "post",
        "/api/payroll/grades/",
        {
            "category": "FACULTY",
            "name": "بروفيسور",
            "position": 1,
            "amounts": [{"component": basic, "amount": "500000.00"}],
        },
    )
    assert made.status_code == 201, made.content
    [grade] = made.json()["rows"]
    assert (grade["groups"][0]["amount"], grade["revision"]) == ("500000.00", 1)
    person = {"staff_no": "7", "name": "اسم جديد", "hire_date": str(month())}
    person |= {"family_status": "MARRIED", "admin_position": None}
    assert send_json("post", "/api/payroll/employees/", person).status_code == 400
    person |= {"category": "FACULTY", "grade": grade["id"]}
    saved = send_json("post", "/api/payroll/employees/", person)
    assert saved.status_code == 201, saved.content
    assert (saved.json()["category_label"], saved.json()["grade_name"]) == (
        "هيئة تدريس",
        "بروفيسور",
    )
    old = {**grade, "revision": 9, "amounts": []}
    url = f"/api/payroll/grades/{grade['id']}/"
    assert send_json("put", url, old).status_code == 409
    assert send_json("put", url, {**old, "revision": 1}).json()["rows"][0]["amounts"] == []
    change(office, Employee.objects.get(staff_no="7"), BASIC=1)
