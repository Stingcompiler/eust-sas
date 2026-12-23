"""من يفتح السند وخطواته ومرفقاته (القسم 17.4، R52).

أدوار الإشراف بحكم أدوارها، و`VIEWER` بصلاحية `VIEW_DETAILS`، ومن هو في مسار السند، ومُعدّه.
المحاسبون يرون ما أعدّوه، لا كل السندات. مدير النظام لا يرى سنداً.
"""

from django.db.models import Q

from accounts.models import AccountKind
from core import attachments, authority
from core.errors import AppError
from core.models import Attachment, User
from core.roles import FINANCIAL_ROLES, Role
from vouchers.models import Voucher, VoucherType
from workflow.paths import Path

# أمين الخزينة في مسار كل سند ينتهي عنده بالصرف، وفي مسار سند القبض النقدي.
_TREASURER_PATHS = (Path.FULL, Path.MEDIUM)


def _in_path(role: str | None) -> Q:
    if role == Role.TREASURER:
        return Q(path__in=_TREASURER_PATHS) | Q(
            path=Path.RECEIPT, cash_account__kind=AccountKind.CASH
        )
    return Q(pk__in=[])


def visible(user: User):
    """ما يظهر للمستخدم في قائمة السندات.

    كشف المرتبات له صلاحيته وهي الأسبق: من يحملها يفتحه ولو لم يحمل `VIEW_DETAILS`، ومن لا يحملها
    لا يفتحه ولو حملها (R52).
    """
    role = authority.reading_role(user)
    rows = Voucher.objects.all()
    if role is None or role == Role.SYS_ADMIN:
        return rows.none()
    payroll = Q(type=VoucherType.PAYROLL) if authority.can_open_payroll(user) else Q(pk__in=[])
    if not authority.can_open_payroll(user):
        rows = rows.exclude(type=VoucherType.PAYROLL)
    if authority.can_read_documents(user):
        return rows
    if role not in FINANCIAL_ROLES:
        return rows.filter(payroll)
    signed = Voucher.objects.filter(steps__actor=user).values("pk")
    return rows.filter(Q(created_by=user) | Q(pk__in=signed) | _in_path(role) | payroll)


def can_read(user: User, voucher: Voucher) -> bool:
    return visible(user).filter(pk=voucher.pk).exists()


def get_for(user: User, voucher_id: int) -> Voucher:
    """لا يفرّق الرد بين سند غير موجود وسند ممنوع."""
    voucher = (
        visible(user)
        .select_related("cash_account", "created_by", "corrects_voucher", "fiscal_year")
        .filter(pk=voucher_id)
        .first()
    )
    if voucher is None:
        raise AppError("NOT_FOUND", "السند غير موجود.", status_code=404)
    return voucher


@attachments.policy("vouchers.voucher")
def _attachment_policy(user: User, attachment: Attachment) -> bool:
    return visible(user).filter(pk=attachment.object_id).exists()
