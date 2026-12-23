"""I4 و I5 (القسم 22.1، R61). يقرآن الجداول كما هي: غايتهما كشف ما تسلل رغم الكود والقيود."""

from decimal import Decimal

from django.db import connections
from django.db.models import Sum

from accounts.models import YearStatus
from budgets.budget_service import RESERVE_EQUITY
from budgets.models import (
    Budget,
    BudgetLine,
    BudgetStatus,
    ReserveSupplement,
    ReserveTransfer,
    SupplementStatus,
    TransferStatus,
)
from core.invariants import Violation, invariant
from ledger.models import JournalLine

ZERO = Decimal("0.00")

_HELD = "('ACTIVE', 'PENDING_BUDGET')"

# أكثر من حجز غير مستهلك للسند على البند والسنة نفسيهما (نسختان معاً).
_DUPLICATES = f"""
SELECT c.voucher_id, i.code, y.year, COUNT(*)
FROM budgets_commitment c
JOIN budgets_budgetitem i ON i.id = c.item_id
JOIN accounts_fiscalyear y ON y.id = c.fiscal_year_id
WHERE c.status IN {_HELD}
GROUP BY c.voucher_id, i.code, y.year
HAVING COUNT(*) > 1
ORDER BY c.voucher_id, i.code
"""

# حجز قائم لسند انتهى أمره، أو لنسخة غير نسخته الحالية.
_STALE = f"""
SELECT c.id, c.voucher_id, c.version, v.version, v.status
FROM budgets_commitment c
JOIN vouchers_voucher v ON v.id = c.voucher_id
WHERE c.status IN {_HELD}
  AND (v.status IN ('PAID', 'CANCELLED', 'REVERSED') OR c.version <> v.version)
ORDER BY c.id
"""


def _total(rows, using: str) -> Decimal:
    return rows.using(using).aggregate(total=Sum("amount"))["total"] or ZERO


@invariant("I4")
def reserve_account_matches_available(using: str) -> list[Violation]:
    """رصيد 31103 = مجموع متاح الاحتياط للسنوات ذات الموازنة المعتمدة التي لم تُقفل مبدئياً."""
    expected = ZERO
    budgets = Budget.objects.using(using).filter(
        status=BudgetStatus.APPROVED, fiscal_year__status=YearStatus.OPEN
    )
    for budget in budgets:
        line = BudgetLine.objects.using(using).filter(budget=budget, item__is_reserve=True).first()
        ceiling = line.ceiling - line.pre_golive_transfer if line is not None else ZERO
        added = _total(
            ReserveSupplement.objects.filter(budget=budget, status=SupplementStatus.APPROVED),
            using,
        )
        moved = _total(
            ReserveTransfer.objects.filter(budget=budget, status=TransferStatus.EXECUTED), using
        )
        expected += ceiling + added - moved
    sums = (
        JournalLine.objects.using(using)
        .filter(account__code=RESERVE_EQUITY)
        .aggregate(debit=Sum("debit"), credit=Sum("credit"))
    )
    balance = (sums["credit"] or ZERO) - (sums["debit"] or ZERO)
    if balance != expected:
        return [
            Violation(
                "I4",
                f"Account#{RESERVE_EQUITY}",
                f"رصيد حساب الاحتياطي {balance:,.2f} لا يساوي متاح الاحتياط {expected:,.2f}.",
            )
        ]
    return []


@invariant("I5")
def commitments_are_single_and_live(using: str) -> list[Violation]:
    """للسند حجز واحد غير مستهلك لكل بند وسنة، ولا حجز قائم لسند انتهى أو لنسخة غير الحالية."""
    found = []
    with connections[using].cursor() as cursor:
        cursor.execute(_DUPLICATES)
        for voucher_id, code, year, count in cursor.fetchall():
            found.append(
                Violation(
                    "I5",
                    f"Voucher#{voucher_id}",
                    f"{count} حجوزات قائمة على البند {code} في سنة {year}.",
                )
            )
        cursor.execute(_STALE)
        for commitment_id, voucher_id, version, current, status in cursor.fetchall():
            reason = (
                f"السند في حالة {status}"
                if status in ("PAID", "CANCELLED", "REVERSED")
                else f"حجز النسخة {version} والنسخة الحالية {current}"
            )
            found.append(
                Violation(
                    "I5", f"Commitment#{commitment_id}", f"حجز قائم للسند {voucher_id}: {reason}."
                )
            )
    return found
