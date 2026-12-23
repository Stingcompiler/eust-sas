"""حدود الاطلاع على دفتر الأستاذ وميزان المراجعة (القسم 17.4، R52).

- ميزان المراجعة تقرير إجمالي: أرقام بلا أسماء أفراد.
- كشف الحساب تفصيل: بيان كل حركة ومستفيدها. يقرؤه من يقرأ السندات، وأمين الخزينة في حسابات
  النقدية والبنوك والعهد.
- صلاحية المرتبات أسبق: حساب `payroll_only` وسطور كشف المرتبات لمن يقرأ المرتبات وحده.
"""

from django.db.models import Q

from accounts.models import Account, AccountKind
from core import authority
from core.errors import AppError
from core.models import User
from core.roles import Role
from ledger.balances import of_payee
from ledger.models import EntrySource, JournalEntry, JournalLine

TREASURY_KINDS = frozenset({AccountKind.BANK, AccountKind.CASH, AccountKind.CUSTODY})

# سطور كشف المرتبات، وسطور عكسه لموظف: كلاهما يدل على مرتب صاحبه.
PAYROLL_LINES = Q(entry__source=EntrySource.PAYROLL) | Q(entry__voucher__type=EntrySource.PAYROLL)


def _denied(message: str) -> AppError:
    return AppError("PERMISSION_DENIED", message, status_code=403)


def require_trial_balance_reader(user: User) -> None:
    if not authority.can_read_aggregates(user):
        raise _denied("ليست لديك صلاحية لهذا التقرير.")


def payroll_entries(entry_ids) -> set[int]:
    """ما يُحجب تفصيله من هذه القيود عمن لا يقرأ المرتبات."""
    rows = JournalEntry.objects.filter(pk__in=set(entry_ids)).filter(
        Q(source=EntrySource.PAYROLL) | Q(voucher__type=EntrySource.PAYROLL)
    )
    return set(rows.values_list("pk", flat=True))


def can_read_any_statement(user: User) -> bool:
    return authority.can_read_documents(user) or authority.reading_role(user) == Role.TREASURER


def require_statement_reader(user: User, account: Account, payee=None) -> bool:
    """يرفض من لا يقرأ الكشف، ويعيد True إن وجب حجب تفاصيل سطور المرتبات عن القارئ."""
    treasurer = authority.reading_role(user) == Role.TREASURER and account.kind in TREASURY_KINDS
    if not (authority.can_read_documents(user) or treasurer):
        raise _denied("ليست لديك صلاحية لكشف هذا الحساب.")
    if authority.can_read_payroll(user):
        return False
    if account.payroll_only:
        raise _denied("كشف هذا الحساب من كشوف المرتبات، ويلزمه صلاحية الاطلاع عليها.")
    # التصفية بمستفيد تعزل ما خُصم منه في كشف المرتبات، ولو حُجب البيان.
    if payee is not None and (
        JournalLine.objects.filter(PAYROLL_LINES, of_payee(payee), account=account).exists()
    ):
        raise _denied("لهذا المستفيد حركات من كشف المرتبات، ويلزمها صلاحية الاطلاع عليها.")
    return True
