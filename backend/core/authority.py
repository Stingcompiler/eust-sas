"""من يوقّع اليوم بأي منصب (R10، R34)، وما يحمله من صلاحيات (R32)، وما يقرؤه (R52).

المحطة للمنصب لا للشخص: كل خدمة تسأل هنا قبل أن تنفّذ، ولا تقرأ `user.role` مباشرة لتقرر.
"""

from dataclasses import dataclass

from core import time
from core.errors import AppError
from core.models import Delegation, DelegationStatus, PermissionGrant, RequestStatus, User
from core.roles import FINANCIAL_ROLES, OVERSIGHT_ROLES, SINGLE_ROLES, Role


@dataclass(frozen=True)
class Capacity:
    """صفة المستخدم اليوم. `role` فارغ: لا ينفّذ شيئاً."""

    role: str | None = None
    # النائب ينفّذ ضمن هذه الإنابة، وكل إجراء له يُسجَّل بها.
    delegation: Delegation | None = None
    # الأصيل معطَّل التوقيع بهذه الإنابة.
    suspended_by: Delegation | None = None

    @property
    def acting_for(self) -> int | None:
        return self.delegation.pk if self.delegation else None


def effective_delegations():
    """الإنابات السارية بتاريخ اليوم. تنتهي تلقائياً بانتهاء فترتها دون انتظار مهمة."""
    today = time.today()
    return Delegation.objects.filter(
        status=DelegationStatus.ACTIVE, start_date__lte=today, end_date__gte=today
    )


def capacity(user: User) -> Capacity:
    if not user.is_authenticated or not user.is_active or not user.role:
        return Capacity()
    if user.is_deputy:
        delegation = effective_delegations().filter(deputy=user, role=user.role).first()
        return Capacity(role=user.role, delegation=delegation) if delegation else Capacity()
    if user.role in SINGLE_ROLES:
        delegation = effective_delegations().filter(principal=user, role=user.role).first()
        if delegation:
            return Capacity(suspended_by=delegation)
    return Capacity(role=user.role)


def _refusal(user: User, cap: Capacity) -> AppError:
    if cap.suspended_by is not None:
        return AppError(
            "DELEGATION_ACTIVE",
            "توقيعك معطَّل خلال الإنابة المفعَّلة. أنهِ الإنابة ليعود توقيعك.",
            status_code=403,
            details={"delegation": cap.suspended_by.pk},
        )
    if user.is_deputy:
        return AppError(
            "DEPUTY_IDLE",
            "حساب النائب لا ينفّذ إجراءً إلا ضمن إنابة مفعَّلة في تاريخ اليوم.",
            status_code=403,
        )
    return AppError("PERMISSION_DENIED", "ليست لديك صلاحية لهذا الإجراء.", status_code=403)


def require_role(user: User, *roles: str) -> Capacity:
    """ينفّذ المحطة صاحب دورها وحده، أو نائبه ضمن إنابة مفعَّلة (R10)."""
    cap = capacity(user)
    if cap.role is None:
        raise _refusal(user, cap)
    if cap.role not in roles:
        raise AppError("PERMISSION_DENIED", "ليست لديك صلاحية لهذا الإجراء.", status_code=403)
    return cap


def require_financial_actor(user: User) -> Capacity:
    """أي كتابة على جدول مالي: دور مالي نافذ اليوم. SYS_ADMIN و VIEWER لا يكتبان (R10، R31)."""
    cap = capacity(user)
    if cap.role is None:
        raise _refusal(user, cap)
    if cap.role not in FINANCIAL_ROLES:
        raise AppError(
            "FINANCIAL_WRITE_DENIED",
            "هذا الحساب لا يكتب بيانات مالية.",
            status_code=403,
        )
    return cap


def effective_permissions(user: User) -> frozenset[str]:
    """الصلاحيات المؤكدة. النائب يحمل صلاحيات أصيله ما دامت إنابته سارية، والأصيل المعطَّل لا يحمل شيئاً."""
    cap = capacity(user)
    if cap.role is None:
        return frozenset()
    holder = cap.delegation.principal_id if cap.delegation else user.pk
    return frozenset(
        PermissionGrant.objects.filter(user_id=holder, status=RequestStatus.ACTIVE).values_list(
            "permission", flat=True
        )
    )


def require_permission(user: User, permission: str) -> Capacity:
    cap = capacity(user)
    if cap.role is None:
        raise _refusal(user, cap)
    if permission not in effective_permissions(user):
        raise AppError("PERMISSION_DENIED", "ليست لديك صلاحية لهذا الإجراء.", status_code=403)
    return cap


def reading_role(user: User) -> str | None:
    """الدور الذي يقرأ به. الأصيل يقرأ خلال الإنابة، والنائب الخامل لا يقرأ شيئاً من أعمال المنصب."""
    if not user.is_authenticated or not user.is_active or not user.role:
        return None
    if user.is_deputy:
        return capacity(user).role
    return user.role


def can_read_aggregates(user: User) -> bool:
    """التقارير الإجمالية والقوائم: أرقام بلا أسماء أفراد (القسم 17.4)."""
    role = reading_role(user)
    return role in OVERSIGHT_ROLES or role == Role.VIEWER


def can_read_documents(user: User) -> bool:
    """السند ومرفقاته بحكم الدور، أو VIEWER بصلاحية VIEW_DETAILS (R52).

    من هو في مسار السند ومُعدّه يفتحانه كذلك: `vouchers.reading.visible`.
    """
    role = reading_role(user)
    if role in OVERSIGHT_ROLES:
        return True
    return role == Role.VIEWER and "VIEW_DETAILS" in _grants(user)


def can_read_payroll(user: User) -> bool:
    """صلاحية المرتبات أسبق: VIEW_DETAILS وحدها لا تفتح كشف مرتبات (R52)."""
    role = reading_role(user)
    if role in OVERSIGHT_ROLES or role == Role.PAYROLL_CLERK:
        return True
    return role == Role.VIEWER and "VIEW_PAYROLL" in _grants(user)


def can_open_payroll(user: User) -> bool:
    """كشف المرتبات نفسه ومرفقات سجلاته: من يقرأ المرتبات، وأمين الخزينة لأنه محطة صرفه (17.4).

    أمين الخزينة لا يقرأ حسابات المرتبات في دفتر الأستاذ: ذلك لـ `can_read_payroll`.
    """
    return can_read_payroll(user) or reading_role(user) == Role.TREASURER


def can_read_custody(user: User) -> bool:
    """كشوف العهد: من يفتح السندات، وأمين الخزينة لأنه محطة صرفها (القسم 17.4)."""
    return can_read_documents(user) or reading_role(user) == Role.TREASURER


def _grants(user: User) -> frozenset[str]:
    return frozenset(
        PermissionGrant.objects.filter(user=user, status=RequestStatus.ACTIVE).values_list(
            "permission", flat=True
        )
    )


def holders(role: str) -> list[User]:
    """من يشغل المنصب اليوم: الأصيل، أو نائبه إن سرت إنابة. للإشعارات."""
    delegation = effective_delegations().filter(role=role).select_related("deputy").first()
    if delegation:
        return [delegation.deputy]
    return list(User.objects.filter(role=role, is_active=True, is_deputy=False))
