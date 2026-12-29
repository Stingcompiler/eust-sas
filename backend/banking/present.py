"""ما يعود من مسارات مطابقة البنك. كل رقم (الأرصدة، المعلّقات، الفرق) يُحسب هنا في الخادم (R64)."""

from banking import services
from banking.models import BankReconciliation, ReconciliationStatus
from core import authority, time
from core.models import User
from core.roles import Role
from ledger import balances
from vouchers.models import VoucherType


def _account(account) -> dict:
    return {"id": account.pk, "code": account.code, "name": account.name}


def _month(state: services.MonthState, today) -> dict:
    period = state.period
    rec = state.reconciliation
    return {
        "period": period.pk,
        "year": period.fiscal_year.year,
        "month": period.month,
        "end_date": period.end_date,
        "status": state.status,
        "status_label": services.MonthStatus.labels[state.status],
        "opening": state.opening,
        "closing": state.closing,
        "reconciliation": rec.pk if rec is not None else None,
        # مطلوب انتهى شهره ولم تُعتمد مطابقته: ما تعرضه لوحة التحكم.
        "overdue": state.awaited and period.end_date < today,
    }


def overview(user: User) -> dict:
    """كل حساب بنك بشهوره منذ بدء التشغيل، الأحدث أولاً."""
    role = authority.capacity(user).role
    today = time.today()
    accounts = []
    for account in services.bank_accounts():
        states = services.months(account, until=today)
        rows = [_month(state, today) for state in reversed(states)]
        accounts.append(
            {
                "account": _account(account),
                "is_active": account.is_active,
                "book_balance": balances.balance(account),
                "overdue": sum(1 for row in rows if row["overdue"]),
                "months": rows,
            }
        )
    return {
        "today": today,
        "can_prepare": role == Role.EXPENSE_CLERK,
        "can_approve": role == Role.FINANCE_MANAGER,
        "accounts": accounts,
    }


def _line(line, rec: BankReconciliation, cleared: frozenset) -> dict:
    entry = line.entry
    voucher = entry.voucher
    return {
        "id": line.pk,
        "date": line.date,
        "entry_number": entry.number,
        "entry_year": entry.fiscal_year.year,
        "description": line.description or entry.description,
        "debit": line.debit,
        "credit": line.credit,
        "cleared": line.pk in cleared,
        # من شهر سابق ولم يظهر في كشفه: منقول معلَّقاً إلى هذا الشهر.
        "carried": line.date < rec.period.start_date,
        "voucher": {
            "id": voucher.pk,
            "type": voucher.type,
            "type_label": voucher.get_type_display(),
            "number": voucher.number,
            "reference_no": voucher.reference_no,
        }
        if voucher is not None
        else None,
    }


def actions_for(user: User, rec: BankReconciliation, blockers: list) -> list[str]:
    role = authority.capacity(user).role
    if rec.status != ReconciliationStatus.DRAFT:
        return []
    found = []
    if role == Role.EXPENSE_CLERK:
        found.append("EDIT")
    if role == Role.FINANCE_MANAGER and rec.prepared_by_id != user.pk and not blockers:
        found.append("APPROVE")
    return found


def detail(user: User, rec: BankReconciliation) -> dict:
    found = services.standing(rec)
    blockers = services.blockers(rec, found)
    period = rec.period
    file = rec.statement_file
    charges = rec.charges.filter(type=VoucherType.BANK_CHARGE).order_by("id")
    return {
        "id": rec.pk,
        "version": rec.version,
        "account": _account(rec.account),
        "period": period.pk,
        "year": period.fiscal_year.year,
        "month": period.month,
        "start_date": period.start_date,
        "end_date": period.end_date,
        "period_status": period.status,
        "status": rec.status,
        "status_label": rec.get_status_display(),
        "statement_balance": rec.statement_balance,
        "statement_file": {
            "id": file.pk,
            "original_name": file.original_name,
            "mime": file.mime,
            "size": file.size,
        }
        if file is not None
        else None,
        "book_balance": found.book_balance,
        "deposits_outstanding": found.deposits_outstanding,
        "payments_outstanding": found.payments_outstanding,
        "unexplained": found.unexplained,
        "lines": [_line(line, rec, found.cleared_ids) for line in found.lines],
        "lines_key": services.lines_key(found),
        "charges": [
            {
                "id": voucher.pk,
                "number": voucher.number,
                "status": voucher.status,
                "status_label": voucher.get_status_display(),
                "effective_date": voucher.effective_date,
                "amount": voucher.net_total,
                "description": voucher.description,
            }
            for voucher in charges
        ],
        "blockers": [{"code": row.code, "message": row.message} for row in blockers],
        "prepared_by": rec.prepared_by.full_name,
        "approved_by": rec.approved_by.full_name if rec.approved_by_id else None,
        "approved_at": rec.approved_at,
        "actions": actions_for(user, rec, blockers),
    }
