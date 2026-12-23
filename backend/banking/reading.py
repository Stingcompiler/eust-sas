"""من يقرأ مطابقات البنك وكشوفها المرفقة (القسمان 14.1 و17.4).

أدوار الإشراف، و`VIEWER` بالتفاصيل، ومُعدّها موظف المصروفات، وأمين الخزينة الذي يرى كشوف البنوك.
"""

from banking.models import BankReconciliation
from core import attachments, authority
from core.errors import AppError
from core.models import Attachment, User
from core.roles import Role

_PREPARING = frozenset({Role.EXPENSE_CLERK, Role.TREASURER})


def can_read(user: User) -> bool:
    return authority.can_read_documents(user) or authority.reading_role(user) in _PREPARING


def require_reader(user: User) -> None:
    if not can_read(user):
        raise AppError("PERMISSION_DENIED", "ليست لديك صلاحية لهذه الشاشة.", status_code=403)


def get_for(user: User, pk: int) -> BankReconciliation:
    require_reader(user)
    row = (
        BankReconciliation.objects.select_related(
            "account", "period__fiscal_year", "prepared_by", "approved_by", "statement_file"
        )
        .filter(pk=pk)
        .first()
    )
    if row is None:
        raise AppError("NOT_FOUND", "المطابقة غير موجودة.", status_code=404)
    return row


@attachments.policy("banking.bankreconciliation")
def _statement_policy(user: User, attachment: Attachment) -> bool:
    return can_read(user)
