"""أدوات اختبارات الموازنة: كل موازنة تُدخل وتُؤكَّد بالخدمات، كما يفعل الوكيل والعميد."""

import itertools
from decimal import Decimal

from budgets import availability, budget_service, reserve_service
from budgets.models import Budget, BudgetItem
from core import attachments, time
from tests.factories import PDF_BYTES, account, pdf

# سقف واسع: لا يقف عنده سند في اختبار لا يختبر الموازنة.
WIDE = Decimal("900000000")
_serial = itertools.count(1)


def document(user) -> int:
    """مرفق بمحتوى فريد يرفعه صاحب الإجراء: وثيقة اللجنة، المحضر، القرار."""
    content = PDF_BYTES + f"budget-{next(_serial)}\n".encode()
    return attachments.store(user, pdf(content=content)).pk


def item(code: str) -> BudgetItem:
    return BudgetItem.objects.get(code=code)


def item_of(account_code: str) -> BudgetItem:
    return account(account_code).budget_item


def reserve_item() -> BudgetItem:
    return BudgetItem.objects.get(is_reserve=True)


def lines(ceilings=None, *, default=WIDE, reserve=0, before=None, moved=None) -> list[dict]:
    """سطر لكل بند نشط: سقف البند المذكور برمزه، و`default` لغيره، و`reserve` لبند الاحتياط."""
    ceilings, before, moved = ceilings or {}, before or {}, moved or {}
    rows = []
    for row in BudgetItem.objects.filter(is_active=True):
        ceiling = reserve if row.is_reserve else ceilings.get(row.code, default)
        rows.append(
            {
                "item": row.pk,
                "ceiling": Decimal(str(ceiling)),
                "pre_golive_actual": Decimal(str(before.get(row.code, 0))),
                "pre_golive_transfer": Decimal(str(moved.get(row.code, 0))),
            }
        )
    return rows


def draft_budget(people, ceilings=None, *, year: int | None = None, **amounts) -> Budget:
    year = year or time.today().year
    budget_service.create_budget(people.vice, year)
    return budget_service.save_budget(
        people.vice, year, lines=lines(ceilings, **amounts), document_id=document(people.vice)
    )


def approved_budget(people, ceilings=None, *, year: int | None = None, **amounts) -> Budget:
    """موازنة معتمدة: يُدخلها الوكيل بوثيقتها ويؤكدها العميد."""
    budget = draft_budget(people, ceilings, year=year, **amounts)
    year = budget.fiscal_year.year
    budget_service.submit_budget(people.vice, year)
    return budget_service.decide_budget(people.dean, year, confirm=True)


def position(code: str, *, year: int | None = None) -> availability.Position:
    budget = Budget.objects.get(fiscal_year__year=year or time.today().year)
    row = item(code)
    return availability.positions(budget, [row.pk])[row.pk]


def available(code: str, **options) -> Decimal:
    return position(code, **options).available


def reserve_available(*, year: int | None = None) -> Decimal:
    budget = Budget.objects.get(fiscal_year__year=year or time.today().year)
    return availability.reserve_position(budget).available


def transfer(people, code: str, amount, **fields):
    """مناقلة من الاحتياط إلى البند، ينشئها المراجع الداخلي بمحضرها."""
    fields.setdefault("meeting_date", time.today())
    fields.setdefault("attendees", "العميد والوكيل والمدير المالي")
    if "minutes_id" not in fields:
        fields["minutes_id"] = document(people.auditor)
    return reserve_service.create_transfer(
        people.auditor,
        time.today().year,
        to_item_id=item(code).pk,
        amount=Decimal(str(amount)),
        **fields,
    )
