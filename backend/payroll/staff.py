"""الموظفون وهيكلهم الراتبي (القسمان 4.7 و10.1).

بيانات الموظف لمعدّ الرواتب، ومرتبه للوكيل وحده بقرار مرفق (R30). سطر الهيكل لا يُعدَّل: التغيير
يُنهي الساري وينشئ غيره من أول شهر، ولا يمس شهراً صُرف كشفه.
"""

import datetime
from decimal import Decimal

from django.db import transaction
from django.db.models import Q, Sum

from accounts import payee_service
from accounts.models import Account, FiscalYear, Payee, PayeeKind
from budgets import mapping
from core import attachments, audit, authority
from core.errors import AppError
from core.models import User
from core.roles import Role
from core.text import normalize_arabic
from payroll import months, sources
from payroll.models import (
    SALARY,
    SALARY_ACCOUNTS,
    ComponentKind,
    Employee,
    SalaryComponent,
    StructureChange,
    StructureLine,
)
from payroll.sources import ZERO

STAFF_KINDS = (PayeeKind.STAFF, PayeeKind.PART_TIME)


def _field(code: str, field: str, message: str, status: int = 400) -> AppError:
    return AppError(code, message, fields={field: [message]}, status_code=status)


# ---------- الموظفون ----------


def _audit_view(employee: Employee) -> dict:
    return {
        "payee": employee.payee_id,
        "name": employee.payee.name,
        "staff_no": employee.staff_no,
        "grade": employee.grade,
        "hire_date": employee.hire_date.isoformat(),
        "is_active": employee.is_active,
        "salary_account": employee.salary_account.code,
    }


def _record(action: str, employee: Employee, actor, cap, ip, *, before=None) -> None:
    audit.record(
        action=action,
        object_type="Employee",
        object_id=employee.pk,
        before=before,
        after=_audit_view(employee),
        user=actor,
        acting_for=cap.acting_for,
        ip=ip,
    )


def salary_accounts():
    return Account.objects.filter(code__in=SALARY_ACCOUNTS).order_by("code")


def _fill(employee: Employee, *, staff_no: str, grade: str, hire_date, salary_account) -> None:
    staff_no = staff_no.strip()
    if not staff_no:
        raise _field("STAFF_NO_REQUIRED", "staff_no", "اكتب الرقم الوظيفي.")
    taken = Employee.objects.filter(staff_no=staff_no).exclude(pk=employee.pk).exists()
    others = Payee.objects.filter(staff_no=staff_no).exclude(pk=employee.payee_id)
    if taken or others.exists():
        raise _field("STAFF_NO_TAKEN", "staff_no", "الرقم الوظيفي مسجَّل لشخص آخر.")
    if salary_account:
        account = salary_accounts().filter(pk=salary_account).first()
        if account is None:
            message = "حساب المرتب 52101، أو 52105 للوظائف المقترحة."
            raise _field("SALARY_ACCOUNT_INVALID", "salary_account", message)
    else:
        account = Account.objects.get(code=SALARY)
    employee.staff_no, employee.grade = staff_no, " ".join(grade.split())
    employee.hire_date, employee.salary_account = hire_date, account


def _person(actor: User, payee_id: int | None, name: str, confirm_similar: bool, ip) -> Payee:
    """الموظف مستفيد مسجَّل من قبل، أو يُسجَّل معه مستفيداً جديداً."""
    if payee_id is None:
        return payee_service.create_payee(
            actor, name=name, kind=PayeeKind.STAFF, confirm_similar=confirm_similar, ip=ip
        )
    payee = Payee.objects.select_for_update().filter(pk=payee_id).first()
    if payee is None:
        raise _field("NOT_FOUND", "payee", "المستفيد غير موجود.", 404)
    if payee.merged_into_id or not payee.is_active or payee.kind not in STAFF_KINDS:
        message = f"{payee.name} ليس مستفيداً نشطاً من نوع موظف أو متعاون."
        raise _field("PAYEE_NOT_STAFF", "payee", message)
    if Employee.objects.filter(payee=payee).exists():
        raise _field("EMPLOYEE_EXISTS", "payee", f"{payee.name} مسجَّل موظفاً من قبل.", 409)
    return payee


@transaction.atomic
def create_employee(
    actor: User,
    *,
    staff_no: str,
    hire_date: datetime.date,
    payee: int | None = None,
    name: str = "",
    grade: str = "",
    salary_account: int | None = None,
    confirm_similar: bool = False,
    ip: str | None = None,
) -> Employee:
    cap = authority.require_role(actor, Role.PAYROLL_CLERK)
    audit.lock()
    person = _person(actor, payee, name, confirm_similar, ip)
    employee = Employee(payee=person)
    _fill(
        employee,
        staff_no=staff_no,
        grade=grade,
        hire_date=hire_date,
        salary_account=salary_account,
    )
    employee.save()
    _mirror(employee)
    _record("EMPLOYEE_CREATED", employee, actor, cap, ip)
    return employee


def _mirror(employee: Employee) -> None:
    """الرقم الوظيفي نفسه على سجل المستفيد، ليُبحث به في كل مكان."""
    if employee.payee.staff_no != employee.staff_no:
        employee.payee.staff_no = employee.staff_no
        employee.payee.save(update_fields=["staff_no"])


@transaction.atomic
def update_employee(
    actor: User,
    employee_id: int,
    *,
    staff_no: str,
    hire_date: datetime.date,
    is_active: bool,
    grade: str = "",
    salary_account: int | None = None,
    ip: str | None = None,
) -> Employee:
    cap = authority.require_role(actor, Role.PAYROLL_CLERK)
    audit.lock()
    employee = (
        Employee.objects.select_for_update(of=("self",))
        .select_related("payee", "salary_account")
        .filter(pk=employee_id)
        .first()
    )
    if employee is None:
        raise AppError("NOT_FOUND", "الموظف غير موجود.", status_code=404)
    before = _audit_view(employee)
    _fill(
        employee,
        staff_no=staff_no,
        grade=grade,
        hire_date=hire_date,
        salary_account=salary_account,
    )
    employee.is_active = is_active
    employee.save()
    _mirror(employee)
    if _audit_view(employee) != before:
        _record("EMPLOYEE_UPDATED", employee, actor, cap, ip, before=before)
    return employee


def search(text: str = "", *, active: bool | None = None):
    rows = Employee.objects.select_related("payee", "salary_account")
    if active is not None:
        rows = rows.filter(is_active=active)
    text = text.strip()
    if text:
        words = Q()
        for word in normalize_arabic(text).split():
            words &= Q(payee__search_name__contains=word)
        rows = rows.filter(words | Q(staff_no=text))
    return rows


# ---------- الهيكل ----------


def current_structure(employees, month: months.Month) -> dict[int, list[StructureLine]]:
    found: dict[int, list[StructureLine]] = {}
    rows = sources.structure_in(month).filter(employee__in=employees).select_related("component")
    for row in rows.order_by("component__position", "id"):
        found.setdefault(row.employee_id, []).append(row)
    return found


def _require_first_of_open_month(effective_from: datetime.date) -> None:
    if effective_from.day != 1:
        message = "التغيير يسري من أول الشهر."
        raise _field("STRUCTURE_DATE_INVALID", "effective_from", message)
    last = sources.last_paid_before()
    if last is not None and months.of(effective_from) <= last:
        message = f"صُرف كشف {months.label(last)}، فالتغيير يسري من شهر بعده."
        raise _field("STRUCTURE_MONTH_PAID", "effective_from", message, 409)


@transaction.atomic
def change_structure(
    actor: User,
    *,
    decision_ref: str,
    effective_from: datetime.date,
    lines: list[dict],
    attachment_id: int | None,
    note: str = "",
    ip: str | None = None,
) -> StructureChange:
    """قرار الوكيل (R30). `lines`: موظف ومكوّن ومبلغه الجديد، والصفر يُنهي المكوّن."""
    cap = authority.require_role(actor, Role.VICE_DEAN)
    decision_ref = " ".join(decision_ref.split())
    if not decision_ref:
        raise _field("DECISION_REQUIRED", "decision_ref", "اكتب مرجع القرار.")
    _require_first_of_open_month(effective_from)
    if not lines:
        raise _field("LINES_REQUIRED", "lines", "أضف تغييراً واحداً على الأقل.")
    pairs = [(row["employee"], row["component"]) for row in lines]
    if len(set(pairs)) != len(pairs):
        raise _field("STRUCTURE_DUPLICATE", "lines", "مكوّن الموظف مكرر في القرار نفسه.")
    audit.lock()
    attachment = attachments.claim(attachment_id, actor, required=True, what="قرار التغيير")
    employees = Employee.objects.select_related("payee").in_bulk({row["employee"] for row in lines})
    components = SalaryComponent.objects.in_bulk({row["component"] for row in lines})
    change = StructureChange.objects.create(
        decision_ref=decision_ref,
        attachment=attachment,
        effective_from=effective_from,
        note=" ".join(note.split()),
        created_by=actor,
    )
    attachments.link(attachment, change)
    recorded = []
    for no, row in enumerate(lines, start=1):
        employee, component = employees.get(row["employee"]), components.get(row["component"])
        if employee is None or not employee.is_active:
            message = "الموظف غير موجود أو معطَّل."
            raise _field("EMPLOYEE_INVALID", f"lines.{no}.employee", message)
        if component is None:
            message = "المكوّن غير موجود."
            raise _field("COMPONENT_INVALID", f"lines.{no}.component", message)
        before = _replace(change, employee, component, row["amount"], no)
        recorded.append(
            {
                "employee": employee.pk,
                "component": component.code,
                "before": f"{before:.2f}",
                "after": f"{row['amount']:.2f}",
            }
        )
    audit.record(
        action="STRUCTURE_CHANGED",
        object_type="StructureChange",
        object_id=change.pk,
        after={
            "decision_ref": decision_ref,
            "effective_from": effective_from.isoformat(),
            "attachment": attachment.pk,
            "lines": recorded,
        },
        user=actor,
        acting_for=cap.acting_for,
        ip=ip,
    )
    return change


def _replace(change, employee, component, amount: Decimal, no: int) -> Decimal:
    """يُنهي السطر الساري وينشئ غيره. يعيد المبلغ السابق."""
    start = change.effective_from
    label = f"{component.name} لـ{employee.name}"
    rows = StructureLine.objects.select_for_update().filter(employee=employee, component=component)
    later = rows.filter(
        Q(effective_from__gt=start, effective_to__isnull=True) | Q(effective_to__gte=start)
    )
    if later.exists():
        message = f"على {label} تغيير لاحق لهذا التاريخ. اختر شهراً بعده."
        raise _field("STRUCTURE_LATER_CHANGE", f"lines.{no}.employee", message, 409)
    current = rows.filter(effective_to__isnull=True).first()
    before = current.amount if current is not None else ZERO
    if amount == before:
        message = f"{label}: المبلغ هو الساري نفسه."
        raise _field("STRUCTURE_UNCHANGED", f"lines.{no}.amount", message)
    if current is not None:
        current.effective_to = start - datetime.timedelta(days=1)
        current.ended_by = change
        current.save(update_fields=["effective_to", "ended_by"])
    if amount > 0:
        StructureLine.objects.create(
            employee=employee,
            component=component,
            amount=amount,
            effective_from=start,
            change=change,
        )
    return before


def change_rows(change: StructureChange) -> list[dict]:
    """ما كان وما صار لكل مكوّن في القرار."""
    rows: dict[tuple[int, int], dict] = {}
    related = ("employee__payee", "component")
    for line in change.ended_lines.select_related(*related):
        rows[(line.employee_id, line.component_id)] = {
            "employee": line.employee,
            "component": line.component,
            "before": line.amount,
            "after": ZERO,
        }
    for line in change.lines.select_related(*related):
        row = rows.setdefault(
            (line.employee_id, line.component_id),
            {"employee": line.employee, "component": line.component, "before": ZERO},
        )
        row["after"] = line.amount
    return sorted(rows.values(), key=lambda r: (r["employee"].staff_no, r["component"].position))


def changes(*, after: months.Month | None = None, until: months.Month | None = None):
    rows = StructureChange.objects.select_related("attachment", "created_by")
    if after is not None:
        rows = rows.filter(effective_from__gt=months.first_day(after))
    if until is not None:
        rows = rows.filter(effective_from__lte=months.first_day(until))
    return rows.order_by("-effective_from", "-id")


def changes_since_last_run(month: months.Month | None = None):
    """تغييرات الهيكل منذ آخر كشف صُرف (القسم 10.1). بـ `month`: ما دخل منها كشف ذلك الشهر."""
    return changes(after=sources.last_paid_before(month), until=month)


def annual_totals(year: int) -> list[dict]:
    """مجموع هيكل السنة على كل بند مرتبات، ليُعرض بجانب سقفه عند إدخال الموازنة (القسم 10.1).

    مجموع ما يسري في كل شهر من شهورها الاثني عشر للموظفين النشطين: بلا تأمين ولا غياب ولا إضافي.
    """
    accounts = {account.pk: account for account in Account.objects.filter(payroll_only=True)}
    totals: dict[int, Decimal] = {}
    for number in range(1, 13):
        rows = (
            sources.structure_in((year, number))
            .filter(employee__is_active=True)
            .order_by()
            .values("component__kind", "component__account", "employee__salary_account")
            .annotate(total=Sum("amount"))
        )
        for row in rows:
            basic = row["component__kind"] == ComponentKind.BASIC
            key = row["employee__salary_account" if basic else "component__account"]
            totals[key] = totals.get(key, ZERO) + row["total"]
    fiscal_year = FiscalYear.objects.filter(year=year).first()
    items = mapping.item_ids_for([accounts[key] for key in totals], fiscal_year)
    by_item: dict[int, Decimal] = {}
    for key, total in totals.items():
        if items[key] is not None:
            by_item[items[key]] = by_item.get(items[key], ZERO) + total
    return [{"item": item, "amount": amount} for item, amount in sorted(by_item.items())]
