"""زرع قواعد الاستقطاع. الإعادة بلا ضرر: قاعدة لها نسخة، ولو عدّلها المستخدم، لا تُمس."""

from decimal import Decimal

from django.db import transaction

from accounts.models import Account
from core import audit
from deductions.models import DeductionRule
from deductions.rule_seed import RULES


@transaction.atomic
def seed_rules() -> int:
    existing = set(DeductionRule.objects.values_list("code", flat=True))
    missing = [row for row in RULES if row.code not in existing]
    codes = {row.liability for row in missing} | {row.expense for row in missing if row.expense}
    accounts = {a.code: a for a in Account.objects.filter(code__in=codes)}
    for row in missing:
        DeductionRule.objects.create(
            code=row.code,
            name=row.name,
            is_active=row.active,
            applies_to=[row.applies_to],
            base_components=[row.base] if row.base else [],
            calc=row.calc,
            rate=Decimal(row.rate) if row.rate else None,
            amount=Decimal(row.amount) if row.amount else None,
            borne_by=row.borne_by,
            liability_account=accounts[row.liability],
            expense_account=accounts[row.expense] if row.expense else None,
            per=row.per,
        )
    if missing:
        audit.record(
            action="DEDUCTION_RULES_SEEDED",
            object_type="DeductionRule",
            after={"created": len(missing)},
        )
    return len(missing)
