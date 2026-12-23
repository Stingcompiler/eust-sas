"""I6 (القسم 22.1، R61): لكل موظف، مجموع أقساطه غير المخصومة يساوي رصيده في 11301."""

from decimal import Decimal

from django.db.models import Sum

from accounts.models import Account, Payee
from core.invariants import Violation, invariant
from ledger import balances
from payroll.models import ADVANCES_ACCOUNT, OUTSTANDING, AdvanceInstallment

ZERO = Decimal("0.00")


@invariant("I6")
def advances_match_the_ledger(using: str) -> list[Violation]:
    account = Account.objects.using(using).filter(code=ADVANCES_ACCOUNT).first()
    if account is None:
        return []
    ledger = balances.payee_balances(account, using=using)
    rows = (
        AdvanceInstallment.objects.using(using)
        .filter(status__in=OUTSTANDING)
        .order_by()
        .values("advance__employee__payee", "advance__employee__payee__merged_into")
        .annotate(total=Sum("amount"))
    )
    scheduled: dict[int, Decimal] = {}
    for row in rows:
        key = row["advance__employee__payee__merged_into"] or row["advance__employee__payee"]
        scheduled[key] = scheduled.get(key, ZERO) + row["total"]
    wrong = {
        key: (ledger.get(key, ZERO), scheduled.get(key, ZERO))
        for key in set(ledger) | set(scheduled)
        if ledger.get(key, ZERO) != scheduled.get(key, ZERO)
    }
    names = dict(Payee.objects.using(using).filter(pk__in=wrong).values_list("pk", "name"))
    return [
        Violation(
            "I6",
            f"Payee#{key}@{ADVANCES_ACCOUNT}",
            f"رصيد {names.get(key, key)} على السلف {balance}، وأقساطه غير المخصومة {total}.",
        )
        for key, (balance, total) in sorted(wrong.items())
    ]
