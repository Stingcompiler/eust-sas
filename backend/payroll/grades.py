"""الدرجات العلمية والوظيفية ومبالغها (السؤال 293): يُنشئها معدّ الرواتب.

يكتب بنود الراتب الأساسي والعلاوات. والبدلات بقرار المدير المالي (`allowances`، السؤال 294).
مبالغ الدرجة قائمة لا مرتب: تغييرها لا يمس مرتب أحد حتى يُرسل ويعتمده المدير المالي (`pay_requests`).
الدرجة لا تُحذف، بل تُعطَّل: لا تُختار لأحد بعدها، ومن عليها يبقى عليها.
"""

from decimal import Decimal

from django.db import transaction
from django.db.models import Count, Q

from core import audit, authority
from core.errors import AppError
from core.models import User
from core.roles import Role
from payroll.models import ComponentKind, Grade, GradeAmount, SalaryComponent, StaffCategory


def _field(code: str, field: str, message: str, status: int = 400) -> AppError:
    return AppError(code, message, fields={field: [message]}, status_code=status)


def _snapshot(grade: Grade) -> dict:
    rows = grade.amounts.select_related("component").order_by("component__position", "id")
    return {
        "category": grade.category,
        "name": grade.name,
        "position": grade.position,
        "is_active": grade.is_active,
        "amounts": {row.component.code: f"{row.amount:.2f}" for row in rows},
    }


def catalog():
    holders = Count("employees", filter=Q(employees__is_active=True))
    return Grade.objects.prefetch_related("amounts__component").annotate(holders=holders)


def _values(amounts: list[dict]) -> dict[int, Decimal]:
    """مبلغ كل مكوّن. الصفر يعني أن الدرجة بلا هذا المكوّن."""
    if len({row["component"] for row in amounts}) != len(amounts):
        raise _field("COMPONENT_DUPLICATE", "amounts", "المكوّن مكرر في الدرجة.")
    known = SalaryComponent.objects.in_bulk([row["component"] for row in amounts])
    for no, row in enumerate(amounts, start=1):
        if row["component"] not in known:
            raise _field("COMPONENT_INVALID", f"amounts.{no}.component", "المكوّن غير موجود.")
        item = known[row["component"]]
        if item.kind == ComponentKind.ALLOWANCE or not item.is_active:
            message = (
                f"«{item.name}» ليس من بنود الراتب الأساسي المفعَّلة. البدلات يضعها المدير المالي."
            )
            raise _field("COMPONENT_NOT_BASIC", f"amounts.{no}.component", message)
        if row["amount"] < 0:
            raise _field("AMOUNT_INVALID", f"amounts.{no}.amount", "المبلغ لا يكون سالباً.")
    return {row["component"]: row["amount"] for row in amounts if row["amount"] > 0}


@transaction.atomic
def save_grade(
    actor: User,
    grade_id: int | None = None,
    *,
    name: str,
    position: int,
    amounts: list[dict],
    category: str = "",
    is_active: bool = True,
    revision: int | None = None,
    ip: str | None = None,
) -> Grade:
    """درجة جديدة، أو تعديل اسمها وترتيبها ومبالغها. تصنيفها ثابت منذ إنشائها."""
    cap = authority.require_role(actor, Role.PAYROLL_CLERK)
    audit.lock()
    before = None
    if grade_id is None:
        if category not in StaffCategory.values:
            raise _field("CATEGORY_REQUIRED", "category", "اختر التصنيف: موظف أو هيئة تدريس.")
        grade = Grade(category=category, revision=0)
    else:
        grade = Grade.objects.select_for_update().filter(pk=grade_id).first()
        if grade is None:
            raise AppError("NOT_FOUND", "الدرجة غير موجودة.", status_code=404)
        if grade.revision != revision:
            raise AppError(
                "GRADE_CHANGED",
                "تغيّرت الدرجة بعد فتحها. راجع قيمها الأخيرة ثم أعد التعديل.",
                status_code=409,
            )
        before = _snapshot(grade)
    name = " ".join(name.split())
    if not name:
        raise _field("NAME_REQUIRED", "name", "اكتب اسم الدرجة.")
    if Grade.objects.filter(category=grade.category, name=name).exclude(pk=grade.pk).exists():
        label = StaffCategory(grade.category).label
        raise _field("GRADE_EXISTS", "name", f"«{name}» موجودة في درجات {label}.")
    values = _values(amounts)
    grade.name, grade.position, grade.is_active = name, position, is_active
    grade.revision += 1
    grade.save()
    # البدلات ليست في نموذج معدّ الرواتب، فتبقى كما وضعها المدير المالي.
    grade.amounts.exclude(component__kind=ComponentKind.ALLOWANCE).delete()
    GradeAmount.objects.bulk_create(
        GradeAmount(grade=grade, component_id=component, amount=amount)
        for component, amount in values.items()
    )
    after = _snapshot(grade)
    if after != before:
        audit.record(
            action="GRADE_CREATED" if before is None else "GRADE_UPDATED",
            object_type="Grade",
            object_id=grade.pk,
            before=before,
            after=after,
            user=actor,
            acting_for=cap.acting_for,
            ip=ip,
        )
    return grade
