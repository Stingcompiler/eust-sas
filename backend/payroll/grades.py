"""الدرجات العلمية والوظيفية (السؤال 293): يُنشئها معدّ الرواتب بلا مبلغ.

مبالغها في الهيكل الراتبي (`scale`)، ويعتمدها المدير المالي (السؤال 295).
الدرجة لا تُحذف، بل تُعطَّل: لا تُختار لأحد بعدها، ومن عليها يبقى عليها.
"""

from django.db import transaction
from django.db.models import Count, Q

from core import audit, authority
from core.errors import AppError
from core.models import User
from core.roles import Role
from payroll.models import Grade, StaffCategory


def _field(code: str, field: str, message: str, status: int = 400) -> AppError:
    return AppError(code, message, fields={field: [message]}, status_code=status)


def _snapshot(grade: Grade) -> dict:
    return {
        "category": grade.category,
        "name": grade.name,
        "position": grade.position,
        "is_active": grade.is_active,
    }


def catalog():
    holders = Count("employees", filter=Q(employees__is_active=True))
    return Grade.objects.prefetch_related("amounts__component").annotate(holders=holders)


@transaction.atomic
def save_grade(
    actor: User,
    grade_id: int | None = None,
    *,
    name: str,
    position: int,
    category: str = "",
    is_active: bool = True,
    revision: int | None = None,
    ip: str | None = None,
) -> Grade:
    """درجة جديدة، أو تعديل اسمها وترتيبها. تصنيفها ثابت منذ إنشائها."""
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
    grade.name, grade.position, grade.is_active = name, position, is_active
    grade.revision += 1
    grade.save()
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
