"""الموظفون وهيكلهم الراتبي (القسمان 4.7 و10.1).

بيانات الموظف وتصنيفه ودرجته ووظيفته الإدارية وحالته الاجتماعية لمعدّ الرواتب، ومرتبه منها ويسري
باعتماد المدير المالي وحده (`payroll.pay_requests` و`payroll.allowances`، R30). سطر الهيكل لا يُعدَّل: التغيير يُنهي الساري وينشئ غيره من أول شهر،
ولا يمس شهراً صُرف كشفه.
"""

import datetime
from dataclasses import dataclass
from decimal import Decimal

from django.db import transaction
from django.db.models import Exists, OuterRef, Q, Sum

from accounts import payee_service
from accounts.models import Account, FiscalYear, Payee, PayeeKind
from budgets import mapping
from core import audit, authority, time
from core.errors import AppError
from core.models import User
from core.roles import Role
from core.text import normalize_arabic
from payroll import months, sources
from payroll.models import (
    SALARY,
    SALARY_ACCOUNTS,
    AdminPosition,
    ComponentKind,
    Employee,
    FamilyStatus,
    Grade,
    SalaryComponent,
    StaffCategory,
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
        "category": employee.category,
        "grade": employee.grade_name,
        "family_status": employee.family_status,
        "admin_position": employee.admin_position.name if employee.admin_position else "",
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


def _classify(employee: Employee, category: str, grade_id: int | None) -> None:
    """التصنيف والدرجة معاً (السؤال 293). من لم يُصنَّف بعد تُعدَّل بقية بياناته دون إلزامه."""
    if employee.pk and not employee.category and not category and grade_id is None:
        return
    if category not in StaffCategory.values:
        raise _field("CATEGORY_REQUIRED", "category", "اختر التصنيف: موظف أو هيئة تدريس.")
    grade = Grade.objects.filter(pk=grade_id).first() if grade_id is not None else None
    if grade is None:
        raise _field("GRADE_REQUIRED", "grade", "اختر الدرجة من القائمة.")
    if grade.category != category:
        message = f"«{grade.name}» ليست من درجات {StaffCategory(category).label}."
        raise _field("GRADE_CATEGORY_MISMATCH", "grade", message)
    if not grade.is_active and grade.pk != employee.grade_id:
        raise _field("GRADE_INACTIVE", "grade", f"الدرجة «{grade.name}» معطَّلة.")
    employee.category, employee.grade, employee.old_grade = category, grade, ""


def _place(employee: Employee, family_status: str, position_id: int | None) -> None:
    if family_status not in FamilyStatus.values:
        raise _field("FAMILY_STATUS_REQUIRED", "family_status", "اختر الحالة الاجتماعية.")
    position = None
    if position_id is not None:
        position = AdminPosition.objects.filter(pk=position_id).first()
        if position is None:
            raise _field("POSITION_INVALID", "admin_position", "الوظيفة غير موجودة.")
        if not position.is_active and position.pk != employee.admin_position_id:
            message = f"الوظيفة «{position.name}» معطَّلة."
            raise _field("POSITION_INACTIVE", "admin_position", message)
    employee.family_status, employee.admin_position = family_status, position


def _fill(
    employee: Employee,
    *,
    staff_no: str,
    category: str,
    grade,
    family_status: str,
    admin_position,
    hire_date,
    salary_account,
) -> None:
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
    _classify(employee, category, grade)
    _place(employee, family_status, admin_position)
    employee.staff_no = staff_no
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
    category: str = "",
    grade: int | None = None,
    family_status: str = FamilyStatus.SINGLE,
    admin_position: int | None = None,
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
        category=category,
        grade=grade,
        family_status=family_status,
        admin_position=admin_position,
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
    category: str = "",
    grade: int | None = None,
    family_status: str = FamilyStatus.SINGLE,
    admin_position: int | None = None,
    salary_account: int | None = None,
    ip: str | None = None,
) -> Employee:
    cap = authority.require_role(actor, Role.PAYROLL_CLERK)
    audit.lock()
    employee = (
        Employee.objects.select_for_update(of=("self",))
        .select_related("payee", "salary_account", "grade", "admin_position")
        .filter(pk=employee_id)
        .first()
    )
    if employee is None:
        raise AppError("NOT_FOUND", "الموظف غير موجود.", status_code=404)
    before = _audit_view(employee)
    _fill(
        employee,
        staff_no=staff_no,
        category=category,
        grade=grade,
        family_status=family_status,
        admin_position=admin_position,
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
    rows = Employee.objects.select_related("payee", "salary_account", "grade", "admin_position")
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


def require_first_of_open_month(effective_from: datetime.date) -> None:
    if effective_from.day != 1:
        message = "التغيير يسري من أول الشهر."
        raise _field("STRUCTURE_DATE_INVALID", "effective_from", message)
    last = sources.last_paid_before()
    if last is not None and months.of(effective_from) <= last:
        message = f"صُرف كشف {months.label(last)}، فالتغيير يسري من شهر بعده."
        raise _field("STRUCTURE_MONTH_PAID", "effective_from", message, 409)


def earliest_open_month() -> datetime.date:
    """أقرب شهر يسري فيه قرار جديد: الجاري، أو ما بعد آخر شهر صُرف."""
    month, last = months.of(time.today()), sources.last_paid_before()
    return months.first_day(max(month, months.shift(last, 1)) if last is not None else month)


@dataclass(frozen=True)
class NewLine:
    """مبلغ بند لموظف قبل القرار وبعده."""

    employee: Employee
    component: SalaryComponent
    before: Decimal
    after: Decimal


def open_amounts(employees) -> dict[int, dict[int, Decimal]]:
    """آخر ما اعتُمد لكل موظف في كل بند، ولو لم يحن شهره."""
    found: dict[int, dict[int, Decimal]] = {}
    rows = StructureLine.objects.filter(employee__in=employees, effective_to__isnull=True)
    for employee, component, amount in rows.order_by().values_list(
        "employee_id", "component_id", "amount"
    ):
        found.setdefault(employee, {})[component] = amount
    return found


def refuse_later_change(rows: list[NewLine], start: datetime.date) -> None:
    """على أحد البنود تغيير لاحق لهذا التاريخ: لا يُدسّ قرار قبله."""
    wanted = {(row.employee.pk, row.component.pk): row for row in rows}
    later = StructureLine.objects.filter(
        Q(effective_from__gt=start, effective_to__isnull=True) | Q(effective_to__gte=start),
        employee__in={employee for employee, _ in wanted},
    )
    for key in later.order_by("id").values_list("employee_id", "component_id"):
        if key in wanted:
            row = wanted[key]
            message = (
                f"على {row.component.name} لـ{row.employee.name} تغيير لاحق لهذا التاريخ. "
                "اختر شهراً بعده."
            )
            raise _field("STRUCTURE_LATER_CHANGE", "effective_from", message, 409)


def write_lines(change: StructureChange, rows: list[NewLine]) -> None:
    """يُنهي السطور السارية وينشئ غيرها، دفعة واحدة: قرار واحد قد يشمل كل العاملين."""
    rows = [row for row in rows if row.before != row.after]
    start = change.effective_from
    refuse_later_change(rows, start)
    wanted = {(row.employee.pk, row.component.pk): row for row in rows}
    open_lines = StructureLine.objects.select_for_update().filter(
        employee__in={employee for employee, _ in wanted}, effective_to__isnull=True
    )
    ended = [line for line in open_lines if (line.employee_id, line.component_id) in wanted]
    for line in ended:
        line.effective_to = start - datetime.timedelta(days=1)
        line.ended_by = change
    StructureLine.objects.bulk_update(ended, ["effective_to", "ended_by"], batch_size=500)
    StructureLine.objects.bulk_create(
        [
            StructureLine(
                employee=row.employee,
                component=row.component,
                amount=row.after,
                effective_from=start,
                change=change,
            )
            for row in rows
            if row.after > 0
        ],
        batch_size=500,
    )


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
    rows = StructureChange.objects.select_related(
        "attachment", "created_by", "request__created_by", "scale__created_by"
    )
    if after is not None:
        rows = rows.filter(effective_from__gt=months.first_day(after))
    if until is not None:
        rows = rows.filter(effective_from__lte=months.first_day(until))
    return rows.order_by("-effective_from", "-id")


def changes_since_last_run(month: months.Month | None = None):
    """تغييرات الهيكل منذ آخر كشف صُرف (القسم 10.1). بـ `month`: ما دخل منها كشف ذلك الشهر."""
    return changes(after=sources.last_paid_before(month), until=month)


def that_moved_pay(rows):
    """ما غيّر مرتب أحد من قرارات الهيكل. قرار غيّر مبالغ درجات وحدها مكانه تاريخ الهيكل."""
    own = StructureLine.objects.filter(Q(change=OuterRef("pk")) | Q(ended_by=OuterRef("pk")))
    return rows.filter(Exists(own))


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
