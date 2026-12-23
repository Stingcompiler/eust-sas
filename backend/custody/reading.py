"""من يقرأ العهد (القسم 17.4)."""

from core import authority
from core.errors import AppError
from core.models import User
from core.roles import FINANCIAL_ROLES
from custody import services
from custody.models import Custodian

_DENIED = "ليست لديك صلاحية لهذه الشاشة."


def require_reader(user: User) -> None:
    """الأمناء والكشف والجرد: أدوار الإشراف، و`VIEWER` بالتفاصيل، وأمين الخزينة."""
    if not authority.can_read_custody(user):
        raise AppError("PERMISSION_DENIED", _DENIED, status_code=403)


def require_preparer_view(user: User) -> None:
    """ما يحتاجه مُعدّ سند العهدة ليختار الأمين وحساباته: الأدوار المالية وحدها."""
    if authority.reading_role(user) not in FINANCIAL_ROLES:
        raise AppError("PERMISSION_DENIED", _DENIED, status_code=403)


def custodian_for(user: User, custodian_id: int) -> Custodian:
    require_reader(user)
    row = services.custodians().filter(pk=custodian_id).first()
    if row is None:
        raise AppError("NOT_FOUND", "أمين العهدة غير موجود.", status_code=404)
    return row
