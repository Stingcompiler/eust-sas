"""ما يستحقه العامل كل شهر من درجته ووظيفته الإدارية وحالته الاجتماعية (السؤال 294).

حسبة بلا أثر: لا يصير منها مرتب حتى يُعتمد طلب (`pay_requests`) أو يُسجَّل قرار بدلات (`allowances`).
"""

from decimal import ROUND_HALF_UP, Decimal

from payroll.models import (
    AmountSource,
    ComponentKind,
    Employee,
    Entitled,
    FamilyStatus,
    Grade,
    SalaryComponent,
)
from payroll.sources import ZERO

# البديل النقدي في السنة: مرتب شهر لغير المتزوج، وشهرين للمتزوج، وثلاثة لمن له أبناء.
CASH_MONTHS = {FamilyStatus.SINGLE: 1, FamilyStatus.MARRIED: 2, FamilyStatus.PARENT: 3}
_ENTITLED = {
    Entitled.ALL: set(FamilyStatus.values),
    Entitled.MARRIED: {FamilyStatus.MARRIED, FamilyStatus.PARENT},
    Entitled.PARENT: {FamilyStatus.PARENT},
}


def cash_substitute(base: Decimal, status: str) -> Decimal:
    return (base * CASH_MONTHS[status] / 12).quantize(Decimal("0.01"), ROUND_HALF_UP)


def targets(employees: list[Employee]) -> dict[int, dict[int, Decimal]]:
    """مبلغ كل بند لكل موظف. لا يظهر من لا درجة له، ولا من درجته بلا راتب أساسي بعد."""
    items = {row.pk: row for row in SalaryComponent.objects.filter(is_active=True)}
    burden = [row for row in items.values() if row.amount_source == AmountSource.POSITION]
    cash = [row for row in items.values() if row.amount_source == AmountSource.CASH]
    grades = Grade.objects.filter(pk__in={e.grade_id for e in employees if e.grade_id})
    amounts = {
        grade.pk: {row.component_id: row.amount for row in grade.amounts.all()}
        for grade in grades.prefetch_related("amounts")
    }
    found = {}
    for employee in employees:
        own = {
            pk: amount
            for pk, amount in amounts.get(employee.grade_id, {}).items()
            if pk in items and employee.family_status in _ENTITLED[items[pk].entitled]
        }
        if not any(items[pk].kind == ComponentKind.BASIC for pk in own):
            continue
        base = sum((own[pk] for pk in own if items[pk].in_cash_base), ZERO)
        position = employee.admin_position
        for row in burden:
            if position is not None and position.amount > 0:
                own[row.pk] = position.amount
        for row in cash:
            amount = cash_substitute(base, employee.family_status)
            if amount > 0:
                own[row.pk] = amount
        found[employee.pk] = own
    return found
