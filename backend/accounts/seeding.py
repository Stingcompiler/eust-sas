"""زرع الشجرة وربطها بالقالب. الإعادة بلا ضرر: تضيف الناقص ولا تمس حساباً قائماً عدّله المستخدم."""

from django.db import transaction

from accounts.chart_seed import (
    BUDGET_EXEMPT,
    CHART,
    PAYROLL_ONLY,
    SYSTEM,
    payment_class,
    requires_attachment,
)
from accounts.models import NATURAL_BALANCE, Account
from budgets.models import BudgetItem
from budgets.template_seed import TEMPLATE
from core import audit


def _links() -> dict[str, BudgetItem]:
    items = {item.code: item for item in BudgetItem.objects.all()}
    return {
        account: items[code]
        for section in TEMPLATE
        for code, _, accounts in section.items
        for account in accounts
        if code in items
    }


@transaction.atomic
def seed_chart() -> int:
    existing = {account.code: account for account in Account.objects.all()}
    links = _links()
    created = 0
    for row in CHART:
        if row.code in existing:
            continue
        existing[row.code] = Account.objects.create(
            code=row.code,
            name=row.name,
            parent=existing[row.parent_code] if row.parent_code else None,
            level=row.level,
            type=row.type,
            normal_balance=row.balance or NATURAL_BALANCE[row.type],
            is_postable=row.level == 4,
            is_active=row.active,
            is_system=row.code in SYSTEM,
            kind=row.kind,
            currency=row.currency,
            requires_payee=row.payee,
            requires_attachment=requires_attachment(row),
            payment_class=payment_class(row),
            payroll_only=row.code in PAYROLL_ONLY,
            budget_item=links.get(row.code),
            budget_exempt=row.code in BUDGET_EXEMPT,
        )
        created += 1
    if created:
        audit.record(action="CHART_SEEDED", object_type="Account", after={"created": created})
    return created
