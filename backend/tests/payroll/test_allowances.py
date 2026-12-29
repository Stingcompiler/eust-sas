"""السؤال 294: بنود مرنة وبدلات يضعها المدير المالي، ووظيفة إدارية وحالة اجتماعية لكل عامل."""

import datetime
from decimal import Decimal

import pytest

from core.models import AuditLog, Notification
from payroll import allowances, pay_requests, present, staff
from payroll.models import Employee, SalaryComponent, StructureChange, StructureLine
from tests.factories import client_for
from tests.payroll.helpers import (
    change,
    component,
    decide,
    document,
    hire,
    month,
    new_run,
    paid_run,
    ready,
    send,
    set_grade,
    submitted_run,
)
from tests.vouchers.flow import refused
from vouchers import services

D = Decimal
ITEM = {"in_insurance_base": False, "in_tax_base": False}


def _amounts(employee, on=0) -> dict[str, Decimal]:
    day = month(on)
    rows = staff.current_structure([employee], (day.year, day.month)).get(employee.pk, [])
    return {row.component.code: row.amount for row in rows}


def _place(people, employee, **fields) -> None:
    """بيانات العامل من معدّ الرواتب: وظيفته الإدارية وحالته الاجتماعية."""
    employee.refresh_from_db()
    staff.update_employee(
        people.payroll,
        employee.pk,
        **{
            "staff_no": employee.staff_no,
            "hire_date": employee.hire_date,
            "is_active": True,
            "category": employee.category,
            "grade": employee.grade_id,
            "family_status": employee.family_status,
            "admin_position": employee.admin_position_id,
            **fields,
        },
    )


# ---------- البنود ----------


def test_q294_items_and_positions_are_kept_by_the_finance_manager_only(office):
    others = (office.payroll, office.vice, office.dean, office.auditor, office.admin, office.clerk)
    for user in others:
        with refused("PERMISSION_DENIED", 403):
            allowances.save_item(user, name="بدل خطر", kind="ALLOWANCE", **ITEM)
        with refused("PERMISSION_DENIED", 403):
            allowances.save_position(user, name="عميد")
        with refused("PERMISSION_DENIED", 403):
            allowances.preview(user, grades=[], wanted_positions=[], cash_substitute=True)
    item = allowances.save_item(office.fm, name=" بدل  خطر ", kind="ALLOWANCE", **ITEM)
    assert (item.name, item.account.code, item.is_active) == ("بدل خطر", "52102", True)
    # حساب كل نوع معروف، ولا يُسأل عنه.
    basic = allowances.save_item(office.fm, name="علاوة مؤهل", kind="BASIC", **ITEM)
    social = allowances.save_item(office.fm, name="علاوة إعالة", kind="SOCIAL_ALLOWANCE", **ITEM)
    assert (basic.account.code, social.account.code) == ("52101", "52103")
    with refused("ITEM_EXISTS"):
        allowances.save_item(office.fm, name="بدل خطر", kind="ALLOWANCE", **ITEM)
    with refused("KIND_REQUIRED"):
        allowances.save_item(office.fm, name="بدل ثانٍ", **ITEM)
    with refused("NAME_REQUIRED"):
        allowances.save_item(office.fm, name=" ", kind="ALLOWANCE", **ITEM)
    allowances.save_position(office.fm, name="عميد")
    with refused("POSITION_EXISTS"):
        allowances.save_position(office.fm, name="عميد ")
    actions = set(AuditLog.objects.values_list("action", flat=True))
    assert {"SALARY_ITEM_CREATED", "ADMIN_POSITION_CREATED"} <= actions


def test_q294_an_item_in_use_keeps_its_name_and_who_deserves_it(pair):
    bonus = component("ALLOWANCE")
    same = {"name": bonus.name, "entitled": "ALL", "in_cash_base": False, **ITEM}
    for changed in ({"name": "غيره"}, {"entitled": "MARRIED"}, {"in_cash_base": True}):
        with refused("ITEM_IN_USE", 409):
            allowances.save_item(pair.fm, bonus.pk, **{**same, **changed})
    with refused("ITEM_HAS_AMOUNTS", 409):
        allowances.save_item(pair.fm, bonus.pk, **same, is_active=False)
    # وعاء التأمين يتغير، ويصير الكشف غير المرسل قديماً.
    run = new_run(pair)
    allowances.save_item(pair.fm, bonus.pk, **{**same, "in_insurance_base": True})
    assert present.run_detail(pair.payroll, run)["stale"]
    # بلا مبالغ يُعطَّل، ولا يُستعمل بعدها.
    for grade in (pair.ahmed.grade, pair.sara.grade):
        decide(pair, grade, ALLOWANCE=0)
    allowances.save_item(pair.fm, bonus.pk, **same, is_active=False)
    with refused("ALLOWANCE_INVALID"):
        decide(pair, pair.sara.grade, ALLOWANCE=100)


def test_q294_the_bases_do_not_change_under_a_run_being_approved(pair):
    run = submitted_run(pair)
    basic = component("BASIC")
    body = {"name": basic.name, "entitled": "ALL", "in_cash_base": True, **ITEM}
    with refused("PAYROLL_IN_APPROVAL", 409):
        allowances.save_item(pair.fm, basic.pk, **body)
    voucher = ready(pair, run)
    services.pay(pair.treasurer, voucher.pk, version=voucher.version)
    allowances.save_item(pair.fm, basic.pk, **body)


def test_q294_the_payroll_clerk_does_not_write_an_allowance(pair):
    from payroll import grades

    grade = pair.sara.grade
    grade.refresh_from_db()
    with refused("COMPONENT_NOT_BASIC"):
        grades.save_grade(
            pair.payroll,
            grade.pk,
            name=grade.name,
            position=0,
            revision=grade.revision,
            amounts=[{"component": component("ALLOWANCE").pk, "amount": D("9")}],
        )
    # وتعديله الدرجة لا يمس بدلها.
    grades.save_grade(
        pair.payroll,
        grade.pk,
        name="السابعة",
        position=2,
        revision=grade.revision,
        amounts=[{"component": component("BASIC").pk, "amount": D("61000")}],
    )
    held = {row.component.code: row.amount for row in grade.amounts.all()}
    assert held == {"BASIC": D("61000"), "ALLOWANCE": D("20000")}


# ---------- قرار البدلات ----------


def test_q294_a_decision_changes_the_allowances_without_a_request(pair):
    grade = pair.sara.grade
    decision = decide(pair, grade, on=month(1), ALLOWANCE=25000, WORK_NATURE=5000)
    assert _amounts(pair.sara) == {"BASIC": D("60000"), "ALLOWANCE": D("20000")}
    assert _amounts(pair.sara, 1) == {
        "BASIC": D("60000"),
        "ALLOWANCE": D("25000"),
        "WORK_NATURE": D("5000"),
    }
    # من ليس على الدرجة لا يمسه، ولا يبقى فرق يُرسله معدّ الرواتب.
    assert _amounts(pair.ahmed, 1) == {"BASIC": D("100000"), "ALLOWANCE": D("50000")}
    assert {row.state for row in pay_requests.standings([pair.sara])} == {"MATCHED"}
    assert (decision.created_by, decision.allowances_only) == (pair.fm, True)
    # يُخطَر به من يعتمد الكشف ومن يراجعه، ويظهر في تغييرات الهيكل.
    for user in (pair.dean, pair.vice, pair.auditor):
        assert Notification.objects.filter(user=user, kind="ALLOWANCES_CHANGED").exists()
    shown = present.structure_table()["changes"][0]
    assert (shown["id"], shown["allowances_only"], shown["prepared_by"]) == (decision.pk, True, "")
    logged = AuditLog.objects.filter(action="ALLOWANCES_CHANGED").latest("id")
    assert (logged.after["employees"], logged.after["difference"]) == (1, "10000.00")
    key = f"{grade.pk}:{component('ALLOWANCE').pk}"
    assert (logged.before["grades"][key], logged.after["grades"][key]) == ("20000.00", "25000.00")


def test_q294_a_decision_needs_its_document_and_an_unpaid_month(pair):
    grade = {"grade": pair.sara.grade_id, "component": component("ALLOWANCE").pk}
    body = {
        "effective_from": month(),
        "decision_ref": "قرار 9",
        "attachment_id": document(pair.fm),
        "seen": allowances.version(),
        "grades": [{**grade, "amount": D("21000")}],
        "wanted_positions": [],
        "cash_substitute": False,
    }

    def attempt(**changed):
        return allowances.change(pair.fm, **{**body, **changed})

    with refused("ATTACHMENT_REQUIRED"):
        attempt(attachment_id=None)
    with refused("DECISION_REQUIRED"):
        attempt(decision_ref=" ")
    with refused("STRUCTURE_DATE_INVALID"):
        attempt(effective_from=month() + datetime.timedelta(days=1))
    with refused("ALLOWANCES_CHANGED_SINCE", 409):
        attempt(seen="0" * 64)
    with refused("AMOUNT_INVALID"):
        attempt(grades=[{**grade, "amount": D("-1")}])
    with refused("ALLOWANCE_DUPLICATE"):
        attempt(grades=[{**grade, "amount": D("1")}, {**grade, "amount": D("2")}])
    with refused("ALLOWANCE_INVALID"):
        basic = {**grade, "component": component("BASIC").pk, "amount": D("1")}
        attempt(grades=[basic])
    with refused("ALLOWANCES_UNCHANGED"):
        attempt(grades=[{**grade, "amount": D("20000")}])
    # الرفض لا يترك مبلغاً.
    assert body["seen"] == allowances.version()
    paid_run(pair)
    with refused("STRUCTURE_MONTH_PAID", 409):
        attempt()
    attempt(effective_from=month(1))
    decide(pair, pair.sara.grade, on=month(2), ALLOWANCE=22000)
    with refused("STRUCTURE_LATER_CHANGE", 409):
        decide(pair, pair.sara.grade, on=month(1), ALLOWANCE=23000)


def test_q294_no_decision_while_a_request_waits(pair):
    set_grade(pair, pair.sara.grade, BASIC=65000, ALLOWANCE=20000)
    request = send(pair, pair.sara)
    with refused("PAY_REQUEST_WAITING", 409):
        decide(pair, pair.sara.grade, ALLOWANCE=1)
    pay_requests.approve(pair.fm, request.pk)
    decide(pair, pair.sara.grade, ALLOWANCE=1)


def test_q294_who_waits_for_a_request_is_left_to_it(pair):
    """رُقّيت ولم يُعتمد مرتبها: القرار لا يعطيها بدل درجتها الجديدة قبل اعتمادها."""
    higher = set_grade(pair, name="السادسة", BASIC=70000, ALLOWANCE=30000)
    _place(pair, pair.sara, grade=higher.pk)
    before = StructureChange.objects.count()
    effect = allowances.preview(
        pair.fm,
        grades=[{"grade": higher.pk, "component": component("ALLOWANCE").pk, "amount": D("35000")}],
        wanted_positions=[],
        cash_substitute=False,
    )
    assert [row.pk for row in effect.left_out] == [pair.sara.pk]
    assert (effect.employees, effect.difference) == (0, D("0"))
    # المعاينة لا تحفظ شيئاً.
    assert higher.amounts.get(component__code="ALLOWANCE").amount == D("30000")
    assert StructureChange.objects.count() == before
    decide(pair, higher, ALLOWANCE=35000)
    assert _amounts(pair.sara)["ALLOWANCE"] == D("20000")
    pay_requests.approve(pair.fm, send(pair, Employee.objects.get(pk=pair.sara.pk)).pk)
    assert _amounts(pair.sara) == {"BASIC": D("70000"), "ALLOWANCE": D("35000")}


# ---------- الوظيفة والحالة الاجتماعية ----------


def test_q294_the_burden_allowance_follows_the_position_held(pair):
    head = allowances.save_position(pair.fm, name="رئيس قسم")
    _place(pair, pair.sara, admin_position=head.pk)
    decide(pair, positions={head: 12000})
    assert _amounts(pair.sara)["ADMIN_BURDEN"] == D("12000")
    assert "ADMIN_BURDEN" not in _amounts(pair.ahmed)
    # من أُسندت إليه بعدها يدخلها بطلب يعتمده المدير المالي، ومن تركها كذلك.
    _place(pair, pair.sara, admin_position=None)
    _place(pair, pair.ahmed, admin_position=head.pk)
    assert _amounts(pair.sara)["ADMIN_BURDEN"] == D("12000")
    people = Employee.objects.filter(pk__in=(pair.sara.pk, pair.ahmed.pk))
    pay_requests.approve(pair.fm, send(pair, *people).pk)
    assert "ADMIN_BURDEN" not in _amounts(pair.sara)
    assert _amounts(pair.ahmed)["ADMIN_BURDEN"] == D("12000")
    allowances.save_position(pair.fm, head.pk, name="رئيس قسم", is_active=False)
    with refused("POSITION_INACTIVE"):
        _place(pair, pair.sara, admin_position=head.pk)
    _place(pair, pair.ahmed)


@pytest.mark.parametrize(
    ("status", "cash"), [("SINGLE", "10000"), ("MARRIED", "20000"), ("PARENT", "30000")]
)
def test_q294_the_cash_substitute_is_months_of_the_basic_pay_over_twelve(office, status, cash):
    """القاعدة: ابتدائي وغلاء وسكن وترحيل، شهر أو شهران أو ثلاثة في السنة. بقية البنود خارجها."""
    grade = set_grade(
        office,
        BASIC=60000,
        COST_OF_LIVING=30000,
        HOUSING=20000,
        TRANSPORT=10000,
        CLOTHING=7000,
        WORK_NATURE=5000,
    )
    person = hire(office, "عامل", grade=grade)
    _place(office, person, family_status=status)
    pay_requests.approve(office.fm, send(office, person).pk)
    assert "CASH_SUBSTITUTE" not in _amounts(person)
    decide(office, cash=True)
    assert _amounts(person)["CASH_SUBSTITUTE"] == D(cash)
    # زيادة الأساسي تزيده في الطلب نفسه.
    person.refresh_from_db()
    change(office, person, BASIC=72000)
    assert _amounts(person)["CASH_SUBSTITUTE"] == D(cash) * D("1.1")
    decide(office, cash=False)
    assert "CASH_SUBSTITUTE" not in _amounts(person)


def test_q294_the_cash_substitute_waits_for_an_unapproved_basic_pay(pair):
    set_grade(pair, pair.sara.grade, BASIC=120000, ALLOWANCE=20000)
    decide(pair, cash=True)
    assert "CASH_SUBSTITUTE" not in _amounts(pair.sara)
    assert _amounts(pair.ahmed)["CASH_SUBSTITUTE"] == D("8333.33")
    pay_requests.approve(pair.fm, send(pair, pair.sara).pk)
    assert _amounts(pair.sara)["CASH_SUBSTITUTE"] == D("10000")


def test_q294_family_allowances_reach_only_who_deserves_them(office):
    grade = set_grade(office, BASIC=50000, SOCIAL_ALLOWANCE=1000, CHILDREN=2000)
    found = {}
    for no, status in enumerate(("SINGLE", "MARRIED", "PARENT")):
        person = hire(office, f"اسم {no}", grade=grade)
        _place(office, person, family_status=status)
        pay_requests.approve(office.fm, send(office, person).pk)
        found[status] = sum(_amounts(person).values())
    assert found == {"SINGLE": D("50000"), "MARRIED": D("51000"), "PARENT": D("53000")}


def test_q294_insurance_and_tax_are_on_the_basic_pay_items(office):
    person = hire(office, "عامل", BASIC=60000, COST_OF_LIVING=30000, WORK_NATURE=50000)
    run = new_run(office)
    insured = present.insurance(run)
    assert [(row["employee"]["id"], row["base"]) for row in insured["rows"]] == [
        (person.pk, D("90000"))
    ]
    flagged = SalaryComponent.objects.filter(in_insurance_base=True, in_tax_base=True)
    assert set(flagged.values_list("kind", flat=True)) == {"BASIC", "SOCIAL_ALLOWANCE"}
    assert not SalaryComponent.objects.filter(kind="ALLOWANCE", in_insurance_base=True).exists()


def test_q294_the_run_shows_groups_and_the_items_in_their_order(office):
    hire(office, "أول", WORK_NATURE=500, BASIC=1000)
    hire(office, "ثانٍ", TRANSPORT=300, BASIC=1000, HOUSING=200, WORK_NATURE=500)
    body = present.run_detail(office.payroll, new_run(office))
    labels = [row["label"] for row in body["earning_columns"]]
    assert labels == ["مرتب", "بدل سكن", "بدل ترحيل", "طبيعة عمل"]
    grouped = {row["label"]: row["amount"] for row in body["kind_columns"]}
    assert grouped == {"الراتب الأساسي": D("2500"), "البدلات": D("1000")}
    assert sum(grouped.values()) == body["totals"]["gross"]


def test_q294_one_decision_for_a_whole_college_stays_quick(office, django_assert_max_num_queries):
    """131 اسماً في قرار واحد: عدد الاستعلامات لا يتبع عدد الأسماء."""
    grade = set_grade(office, BASIC=1000, WORK_NATURE=100)
    people = [hire(office, f"اسم {no}", grade=grade) for no in range(131)]
    request = send(office, *people)
    with django_assert_max_num_queries(60):
        pay_requests.approve(office.fm, request.pk)
    seen, attachment = allowances.version(), document(office.fm)
    with django_assert_max_num_queries(80):
        allowances.change(
            office.fm,
            effective_from=month(),
            decision_ref="قرار",
            attachment_id=attachment,
            seen=seen,
            grades=[
                {"grade": grade.pk, "component": component("WORK_NATURE").pk, "amount": D("150")}
            ],
            wanted_positions=[],
            cash_substitute=False,
        )
    assert StructureLine.objects.filter(amount=D("150")).count() == 131


# ---------- الـ API ----------


@pytest.mark.parametrize("who", ["dean", "vice", "fm", "auditor", "payroll"])
def test_q294_allowances_are_read_by_who_reads_salaries(pair, who):
    body = client_for(getattr(pair, who)).get("/api/payroll/allowances/").json()
    assert body["can_edit"] is (who == "fm")
    assert {row["kind"] for row in body["items"]} == {"BASIC", "ALLOWANCE", "SOCIAL_ALLOWANCE"}


@pytest.mark.parametrize("who", ["treasurer", "clerk", "revenue", "admin", "viewer"])
def test_q294_allowances_are_closed_to_others(pair, who):
    client = client_for(getattr(pair, who))
    assert client.get("/api/payroll/allowances/").status_code == 403


def test_q294_the_finance_manager_works_through_the_api(pair):
    client = client_for(pair.fm)

    def send_json(method, path, body):
        return getattr(client, method)(
            f"/api/payroll/{path}/", body, content_type="application/json"
        )

    item = {"name": "بدل خطر", "entitled": "ALL", "in_cash_base": False, **ITEM}
    made = send_json("post", "items", {**item, "kind": "ALLOWANCE"})
    assert made.status_code == 201, made.content
    [risk] = [row for row in made.json()["items"] if row["name"] == "بدل خطر"]
    assert (risk["in_use"], risk["amount_source"]) == (False, "GRADE")
    url = f"items/{risk['id']}"
    edited = send_json("put", url, {**item, "name": "بدل مخاطر", "is_active": True})
    assert edited.status_code == 200, edited.content
    [head] = send_json("post", "positions", {"name": "رئيس قسم"}).json()["positions"]
    renamed = {"name": "رئيس القسم", "is_active": True}
    assert send_json("put", f"positions/{head['id']}", renamed).status_code == 200
    amounts = {
        "grades": [{"grade": pair.sara.grade_id, "component": risk["id"], "amount": "3000.00"}],
        "positions": [{"position": head["id"], "amount": "4000.00"}],
        "cash_substitute": False,
    }
    effect = send_json("post", "allowances/preview", amounts).json()
    assert effect == {"employees": 1, "difference": "3000.00", "left_out": []}
    screen = client.get("/api/payroll/allowances/").json()
    decision = {
        **amounts,
        "version": screen["version"],
        "decision_ref": "قرار 3",
        "effective_from": screen["earliest_month"],
        "attachment": document(pair.fm),
    }
    clerk = client_for(pair.payroll)
    for path in ("allowances", "allowances/preview", "items", "positions"):
        body = {"allowances": decision, "items": {**item, "kind": "ALLOWANCE"}}.get(path, amounts)
        body = {"name": "وظيفة"} if path == "positions" else body
        url = f"/api/payroll/{path}/"
        assert clerk.post(url, body, content_type="application/json").status_code == 403, path
    saved = send_json("post", "allowances", decision)
    assert saved.status_code == 201, saved.content
    assert saved.json()["positions"][0]["amount"] == "4000.00"
    assert send_json("post", "allowances", decision).json()["code"] == ("ALLOWANCES_CHANGED_SINCE")
    assert _amounts(pair.sara)["ALLOWANCE"] == D("20000")
