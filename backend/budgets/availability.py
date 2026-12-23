"""حساب المتاح (القسم 12.2). قراءة خالصة: لا رقم مخزَّن، وكل رقم تجميع لحظة السؤال (R8).

لبند غير الاحتياط:
    المتاح = السقف + pre_golive_transfer + المناقلات الواردة − pre_golive_actual − الفعلي − الحجوزات النشطة
لبند الاحتياط:
    المتاح = السقف + الاعتمادات الإضافية المؤكَّدة − pre_golive_transfer − المناقلات الخارجة

الفعلي صافي (مدين − دائن) سطور القيود التي تحمل البند في سنة الموازنة.
"""

import datetime
from dataclasses import dataclass
from decimal import Decimal

from django.db.models import Sum

from budgets.models import (
    Budget,
    BudgetItem,
    BudgetLine,
    Commitment,
    CommitmentStatus,
    ReserveSupplement,
    ReserveTransfer,
    SupplementStatus,
    TransferStatus,
)
from ledger.models import JournalLine

ZERO = Decimal("0.00")


@dataclass(frozen=True, kw_only=True)
class Position:
    """موقف بند في موازنة. كل الحقول مبالغ، والمتاح مشتق منها."""

    item_id: int
    is_reserve: bool = False
    # المصدَّق: السقف الأصلي.
    ceiling: Decimal = ZERO
    # الاعتمادات الإضافية المؤكَّدة. لبند الاحتياط وحده (R58).
    supplements: Decimal = ZERO
    # من الاحتياط: ما ورد إلى البند (موجب)، ولبند الاحتياط ما خرج منه (سالب).
    covered: Decimal = ZERO
    # المنصرف: ما صُرف قبل البدء والفعلي من القيود.
    spent: Decimal = ZERO
    committed: Decimal = ZERO

    @property
    def effective(self) -> Decimal:
        """السقف الفعّال."""
        return self.ceiling + self.supplements + self.covered

    @property
    def available(self) -> Decimal:
        return self.effective - self.spent - self.committed

    @property
    def used(self) -> Decimal:
        """الفعلي والحجوزات معاً: ما يُقاس به التنبيه المبكر."""
        return self.spent + self.committed


def _sums(rows, key: str, value: str = "amount") -> dict[int, Decimal]:
    return {row[key]: row["total"] or ZERO for row in rows.values(key).annotate(total=Sum(value))}


def actuals(
    fiscal_year,
    item_ids=None,
    *,
    date_from: datetime.date | None = None,
    date_to: datetime.date | None = None,
) -> dict[int, Decimal]:
    """فعلي كل بند في السنة، أو في مدى منها: صافي السطور التي تحمله."""
    lines = JournalLine.objects.filter(entry__fiscal_year=fiscal_year, budget_item__isnull=False)
    if item_ids is not None:
        lines = lines.filter(budget_item_id__in=item_ids)
    if date_from is not None:
        lines = lines.filter(date__gte=date_from)
    if date_to is not None:
        lines = lines.filter(date__lte=date_to)
    rows = lines.values("budget_item_id").annotate(debit=Sum("debit"), credit=Sum("credit"))
    return {row["budget_item_id"]: (row["debit"] or ZERO) - (row["credit"] or ZERO) for row in rows}


def committed(fiscal_year, item_ids=None) -> dict[int, Decimal]:
    rows = Commitment.objects.filter(fiscal_year=fiscal_year, status=CommitmentStatus.ACTIVE)
    if item_ids is not None:
        rows = rows.filter(item_id__in=item_ids)
    return _sums(rows, "item_id")


def transfers_in(budget: Budget, *, until: datetime.date | None = None) -> dict[int, Decimal]:
    """المناقلات المنفَّذة داخل النظام إلى كل بند. مجموعها ما خرج من الاحتياط."""
    rows = ReserveTransfer.objects.filter(budget=budget, status=TransferStatus.EXECUTED)
    if until is not None:
        rows = rows.filter(journal_entry__date__lte=until)
    return _sums(rows, "to_item_id")


def supplements(budget: Budget, *, until: datetime.date | None = None) -> Decimal:
    rows = ReserveSupplement.objects.filter(budget=budget, status=SupplementStatus.APPROVED)
    if until is not None:
        rows = rows.filter(journal_entry__date__lte=until)
    return rows.aggregate(total=Sum("amount"))["total"] or ZERO


def positions(budget: Budget, item_ids=None, *, lock: bool = False) -> dict[int, Position]:
    """موقف البنود المطلوبة، أو كل بنود الموازنة. `lock` يقفل سطورها بترتيب رمز البند قبل القراءة.

    بند لا سطر له في الموازنة سقفه صفر: لا يزيد إلا بمناقلة من الاحتياط (R23).
    """
    lines = BudgetLine.objects.filter(budget=budget).select_related("item")
    if item_ids is not None:
        item_ids = set(item_ids)
        lines = lines.filter(item_id__in=item_ids)
    if lock:
        lines = lines.select_for_update(of=("self",))
    lines = list(lines.order_by("item__code"))
    year = budget.fiscal_year
    spent = actuals(year, item_ids)
    held = committed(year, item_ids)
    incoming = transfers_in(budget)
    found = {}
    for line in lines:
        item = line.item
        if item.is_reserve:
            found[item.pk] = Position(
                item_id=item.pk,
                is_reserve=True,
                ceiling=line.ceiling,
                supplements=supplements(budget),
                covered=-(line.pre_golive_transfer + sum(incoming.values(), ZERO)),
            )
            continue
        found[item.pk] = Position(
            item_id=item.pk,
            ceiling=line.ceiling,
            covered=line.pre_golive_transfer + incoming.get(item.pk, ZERO),
            spent=line.pre_golive_actual + spent.get(item.pk, ZERO),
            committed=held.get(item.pk, ZERO),
        )
    wanted = item_ids if item_ids is not None else set()
    for item_id in wanted - set(found):
        if BudgetItem.objects.filter(pk=item_id, is_reserve=True).exists():
            found[item_id] = Position(
                item_id=item_id,
                is_reserve=True,
                supplements=supplements(budget),
                covered=-sum(incoming.values(), ZERO),
            )
            continue
        found[item_id] = Position(
            item_id=item_id,
            covered=incoming.get(item_id, ZERO),
            spent=spent.get(item_id, ZERO),
            committed=held.get(item_id, ZERO),
        )
    return found


def reserve_item() -> BudgetItem:
    return BudgetItem.objects.get(is_reserve=True)


def reserve_position(budget: Budget, *, lock: bool = False) -> Position:
    item = reserve_item()
    return positions(budget, [item.pk], lock=lock)[item.pk]
