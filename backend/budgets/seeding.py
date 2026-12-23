"""زرع قالب الموازنة (القسم 6). الإعادة تضيف الناقص ولا تمس بنداً قائماً."""

from django.db import transaction

from budgets.models import BudgetChapter, BudgetItem, BudgetSection
from budgets.template_seed import RESERVE_ITEM, TEMPLATE
from core import audit


@transaction.atomic
def seed_template() -> int:
    created = 0
    order: dict[int, int] = {}
    for row in TEMPLATE:
        chapter, _ = BudgetChapter.objects.get_or_create(
            no=row.chapter_no, defaults={"name": row.chapter}
        )
        order[row.chapter_no] = order.get(row.chapter_no, 0) + 1
        section, _ = BudgetSection.objects.get_or_create(
            chapter=chapter, order=order[row.chapter_no], defaults={"name": row.name}
        )
        for code, name, _accounts in row.items:
            _, is_new = BudgetItem.objects.get_or_create(
                code=code,
                defaults={"name": name, "section": section, "is_reserve": code == RESERVE_ITEM},
            )
            created += is_new
    if created:
        audit.record(
            action="BUDGET_TEMPLATE_SEEDED", object_type="BudgetItem", after={"created": created}
        )
    return created
