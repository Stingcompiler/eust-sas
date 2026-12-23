"""الموظفون وهيكلهم وسجلات الشهر (القسمان 4.7 و10.1، R30)."""

import datetime
from decimal import Decimal

import pytest
from django.db import DatabaseError, transaction

from accounts import payee_service
from core import time
from core.models import Attachment, AuditLog, FinancialPolicy
from payroll import records, staff
from payroll.models import (
    AbsenceRecord,
    AdjustmentKind,
    OvertimeOrder,
    OvertimeStatus,
    StructureChange,
    StructureLine,
)
from tests.factories import account
from tests.payroll.helpers import change, component, document, hire, month, paid_run
from tests.vouchers.flow import draft_payment, paid_payment, payee, payment_body, refused, row
from vouchers import services

D = Decimal


def _change(user, people, employee, amount, **fields):
    return staff.change_structure(
        user,
        decision_ref=fields.get("decision_ref", "قرار 7"),
        effective_from=fields.get("on", month()),
        lines=[{"employee": employee.pk, "component": component("BASIC").pk, "amount": D(amount)}],
        attachment_id=fields.get("attachment"),
    )


# ---------- R30 ----------


def test_R30_structure_is_changed_by_the_vice_dean_only_with_a_decision(pair):
    others = (pair.dean, pair.fm, pair.auditor, pair.payroll, pair.clerk, pair.admin, pair.viewer)
    for user in others:
        with refused("PERMISSION_DENIED", 403):
            _change(user, pair, pair.sara, 65000)
    with refused("DEPUTY_IDLE", 403):
        _change(pair.vice_deputy, pair, pair.sara, 65000)
    with refused("ATTACHMENT_REQUIRED"):
        _change(pair.vice, pair, pair.sara, 65000)
    with refused("DECISION_REQUIRED"):
        _change(pair.vice, pair, pair.sara, 65000, decision_ref=" ")
    assert StructureLine.objects.filter(employee=pair.sara).count() == 2


def test_R30_earlier_lines_are_ended_and_never_erased(pair):
    old = StructureLine.objects.get(employee=pair.sara, component__code="BASIC")
    decision = change(pair, pair.sara, on=month(1), BASIC=65000)
    old.refresh_from_db()
    assert (old.amount, old.effective_to) == (D("60000"), month(1) - datetime.timedelta(days=1))
    assert old.ended_by == decision
    new = StructureLine.objects.get(employee=pair.sara, component__code="BASIC", change=decision)
    assert (new.amount, new.effective_from, new.effective_to) == (D("65000"), month(1), None)
    [entry] = staff.change_rows(decision)
    assert (entry["before"], entry["after"]) == (D("60000"), D("65000"))
    logged = AuditLog.objects.filter(action="STRUCTURE_CHANGED").latest("id")
    assert logged.after["lines"][0]["before"] == "60000.00"
    assert logged.after["attachment"] == decision.attachment_id


def test_R30_database_refuses_to_change_or_erase_a_structure_line(pair):
    line = StructureLine.objects.filter(employee=pair.sara).first()
    for attempt in (
        lambda: StructureLine.objects.filter(pk=line.pk).update(amount=D("1")),
        lambda: StructureLine.objects.filter(pk=line.pk).delete(),
        lambda: StructureChange.objects.filter(pk=line.change_id).update(decision_ref="غيره"),
    ):
        with pytest.raises(DatabaseError), transaction.atomic():
            attempt()
    change(pair, pair.sara, on=month(1), BASIC=1, ALLOWANCE=1)
    # سطر أُنهي لا يُفتح من جديد ولا يتغير تاريخ نهايته.
    with pytest.raises(DatabaseError), transaction.atomic():
        StructureLine.objects.filter(pk=line.pk).update(effective_to=None, ended_by=None)


def test_structure_change_starts_a_month_after_the_last_paid_run(pair):
    with refused("STRUCTURE_DATE_INVALID"):
        _change(pair.vice, pair, pair.sara, 1, on=month() + datetime.timedelta(days=1))
    paid_run(pair)
    with refused("STRUCTURE_MONTH_PAID", 409):
        _change(pair.vice, pair, pair.sara, 1, attachment=document(pair.vice))
    change(pair, pair.sara, on=month(2), BASIC=65000)
    with refused("STRUCTURE_LATER_CHANGE", 409):
        change(pair, pair.sara, on=month(1), BASIC=66000)
    with refused("STRUCTURE_UNCHANGED"):
        change(pair, pair.sara, on=month(3), BASIC=65000)
    # الصفر يُنهي المكوّن بلا سطر جديد.
    change(pair, pair.sara, on=month(2), ALLOWANCE=0)
    rows = staff.current_structure([pair.sara], (month(2).year, month(2).month))[pair.sara.pk]
    assert [(line.component.code, line.amount) for line in rows] == [("BASIC", D("65000"))]


def test_annual_structure_total_is_split_on_its_budget_items(pair):
    """القسم 10.1: ما يُعرض بجانب سقف 1-01. الهيكل من يونيو: سبعة شهور في السنة."""
    count = 13 - time.today().month
    totals = {row["item"]: row["amount"] for row in staff.annual_totals(time.today().year)}
    expected: dict[int, Decimal] = {}
    for code, amount in (("52101", 160000), ("52102", 70000)):
        item = account(code).budget_item_id
        expected[item] = expected.get(item, D("0")) + D(amount * count)
    assert totals == expected


# ---------- الموظفون ----------


def test_employee_is_registered_by_the_payroll_clerk(office):
    for user in (office.vice, office.fm, office.clerk, office.admin, office.viewer):
        with refused("PERMISSION_DENIED", 403):
            staff.create_employee(user, staff_no="1", name="موظف", hire_date=time.today())
    first = hire(office, "موظف أول")
    assert first.payee.kind == "STAFF" and first.payee.staff_no == first.staff_no
    with refused("STAFF_NO_TAKEN"):
        staff.create_employee(
            office.payroll, staff_no=first.staff_no, name="غيره", hire_date=time.today()
        )
    supplier = payee(office.clerk, "مورد")
    with refused("PAYEE_NOT_STAFF"):
        staff.create_employee(
            office.payroll, staff_no="77", payee=supplier.pk, hire_date=time.today()
        )
    with refused("EMPLOYEE_EXISTS", 409):
        staff.create_employee(
            office.payroll, staff_no="78", payee=first.payee_id, hire_date=time.today()
        )
    with refused("SALARY_ACCOUNT_INVALID"):
        staff.create_employee(
            office.payroll,
            staff_no="79",
            name="موظف ثانٍ",
            hire_date=time.today(),
            salary_account=account("54201").pk,
        )


def test_merging_payees_keeps_one_employee(office):
    first, second = hire(office, "موظف أول"), hire(office, "موظف ثانٍ")
    with refused("PAYEE_MERGE_EMPLOYEES", 409):
        payee_service.merge_payees(office.fm, first.payee_id, second.payee_id)
    copy = payee(office.clerk, "موظف أول مكرر", "STAFF")
    payee_service.merge_payees(office.fm, first.payee_id, copy.pk)
    first.refresh_from_db()
    assert first.payee_id == copy.pk


# ---------- سجلات الشهر ----------


def _record(people, employee, **fields):
    data = {
        "employee": employee.pk,
        "month": month(),
        "days": 2,
        "amount": D("1000"),
        "attachment": document(people.payroll),
        **fields,
    }
    return records.record_absence(people.payroll, **data)


def test_month_records_need_a_document_and_an_open_month(pair):
    with refused("ATTACHMENT_REQUIRED"):
        _record(pair, pair.sara, attachment=None)
    with refused("AMOUNT_INVALID"):
        _record(pair, pair.sara, amount=D("0"))
    with refused("MONTH_FUTURE"):
        _record(pair, pair.sara, month=month(1))
    with refused("MONTH_BEFORE_START"):
        _record(pair, pair.sara, month=month().replace(year=month().year - 1))
    with refused("PERMISSION_DENIED", 403):
        records.record_adjustment(
            pair.vice,
            employee=pair.sara.pk,
            month=month(),
            amount=D("1"),
            kind=AdjustmentKind.ADDITION,
            reason="سبب مكتوب",
            attachment=None,
        )
    kept = _record(pair, pair.sara)
    file = kept.attachment_id
    records.remove(AbsenceRecord, pair.payroll, kept.pk)
    # السجل حُذف وأثره في التدقيق، وملفه باقٍ.
    assert AuditLog.objects.filter(action="ABSENCE_REMOVED", object_id=kept.pk).exists()
    assert Attachment.objects.filter(pk=file).exists()
    kept = _record(pair, pair.sara)
    paid_run(pair)
    with refused("PAYROLL_MONTH_PAID", 409):
        _record(pair, pair.sara)
    with refused("PAYROLL_MONTH_PAID", 409):
        records.remove(AbsenceRecord, pair.payroll, kept.pk)


def _order(people, employee, amount):
    return records.record_overtime(
        people.payroll,
        employee=employee.pk,
        month=month(),
        order_ref="أمر 12",
        amount=D(amount),
        attachment=document(people.payroll),
    )


def test_overtime_in_a_separate_voucher_is_paid_once(pair):
    FinancialPolicy.objects.update(overtime_mode="SEPARATE_VOUCHER")
    order = _order(pair, pair.sara, 4000)
    person = pair.sara.payee
    with refused("OVERTIME_ORDER_MISMATCH"):
        services.create_voucher(
            pair.clerk, payment_body([row("52204", 3999, payee=person, overtime_order=order.pk)])
        )
    unlinked = draft_payment(pair.clerk, [row("52204", 4000, payee=person)])
    with refused("OVERTIME_ORDER_REQUIRED"):
        services.submit(pair.clerk, unlinked.pk)
    assert [r["id"] for r in records.payable_overtime()] == [order.pk]
    linked = draft_payment(pair.clerk, [row("52204", 4000, payee=person, overtime_order=order.pk)])
    # المربوط بمسودة يخرج من القائمة إلا لها، فلا يُصرف في سندين ويُعرف في نموذجها.
    assert records.payable_overtime() == []
    assert [r["id"] for r in records.payable_overtime(linked)] == [order.pk]
    services.delete_draft(pair.clerk, linked.pk)
    paid_payment(pair, [row("52204", 4000, payee=person, overtime_order=order.pk)])
    order.refresh_from_db()
    assert (order.status, records.payable_overtime()) == (OvertimeStatus.PAID, [])
    with refused("OVERTIME_ORDER_USED"):
        services.create_voucher(
            pair.clerk, payment_body([row("52204", 4000, payee=person, overtime_order=order.pk)])
        )
    with refused("OVERTIME_ORDER_USED", 409):
        records.remove(OvertimeOrder, pair.payroll, order.pk)
    # لا يدخل الكشف.
    assert paid_run(pair).voucher.gross_total == D("230000")


def test_overtime_inside_the_payroll_is_not_paid_by_a_voucher(pair):
    _order(pair, pair.sara, 4000)
    with refused("OVERTIME_IN_PAYROLL"):
        services.create_voucher(
            pair.clerk, payment_body([row("52204", 4000, payee=pair.sara.payee)])
        )
    # متعاون من خارج سجل الموظفين يُصرف له بسند.
    outsider = payee(pair.clerk, "متعاون", "PART_TIME")
    services.create_voucher(pair.clerk, payment_body([row("52204", 500, payee=outsider)]))
    run = paid_run(pair)
    assert run.voucher.gross_total == D("234000")
    assert OvertimeOrder.objects.get().status == OvertimeStatus.PAID
