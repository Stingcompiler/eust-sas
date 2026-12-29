"""من يقرأ العقود والأصول (القسم 17.4): فيها أسماء أفراد، فلا يفتحها `VIEWER` بلا `VIEW_DETAILS`."""

from core import attachments, authority
from core.errors import AppError
from core.models import Attachment, User
from core.roles import Role

_DENIED = "ليست لديك صلاحية لهذه الشاشة."


def _denied() -> AppError:
    return AppError("PERMISSION_DENIED", _DENIED, status_code=403)


def can_read_leases(user: User) -> bool:
    """أدوار الإشراف، و`VIEWER` بالتفاصيل، وموظف الإيرادات الذي يُدخلها ويقبضها."""
    return authority.can_read_documents(user) or authority.reading_role(user) == Role.REVENUE_CLERK


def can_read_assets(user: User) -> bool:
    """أدوار الإشراف، و`VIEWER` بالتفاصيل، وموظف المصروفات الذي يكتب البطاقات."""
    return authority.can_read_documents(user) or authority.reading_role(user) == Role.EXPENSE_CLERK


def require_leases(user: User) -> None:
    if not can_read_leases(user):
        raise _denied()


def require_assets(user: User) -> None:
    if not can_read_assets(user):
        raise _denied()


def deposits_only(user: User) -> bool:
    """يربط سطر السند بعقد من يقرأ العقود، وموظف المصروفات ليردّ تأميناً: ما بقي تأمينه وحده."""
    if can_read_leases(user):
        return False
    if authority.reading_role(user) == Role.EXPENSE_CLERK:
        return True
    raise _denied()


@attachments.policy("registers.lease")
def _lease_policy(user: User, attachment: Attachment) -> bool:
    return can_read_leases(user)


@attachments.policy("registers.fixedasset")
def _asset_policy(user: User, attachment: Attachment) -> bool:
    return can_read_assets(user)
