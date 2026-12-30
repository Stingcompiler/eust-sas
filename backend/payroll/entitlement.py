"""ما يستحقه العامل كل شهر من درجته ووظيفته الإدارية وحالته الاجتماعية (السؤال 294).

حسبة بلا أثر: لا يصير منها مرتب حتى يُعتمد الهيكل (`scale`)، أو قرار بدلات (`allowances`)، أو مرتب
الاسم نفسه (`pay_requests`).
"""

from dataclasses import dataclass, replace
from decimal import ROUND_HALF_UP, Decimal

from payroll import staff
from payroll.models import (
    AdminPosition,
    AmountSource,
    ComponentKind,
    Employee,
    Entitled,
    FamilyStatus,
    GradeAmount,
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


@dataclass(frozen=True)
class Scale:
    """الهيكل الراتبي كله: مبلغ كل بند لكل درجة، وأعباء كل وظيفة، وهل يُصرف البديل النقدي."""

    amounts: dict[tuple[int, int], Decimal]
    positions: dict[int, Decimal]
    cash: bool

    def changed(self, amounts: dict, positions: dict | None = None, cash: bool | None = None):
        """هيكل فيه ما ذُكر، وبقيته كما هي. الصفر يرفع البند عن الدرجة."""
        merged = {key: amount for key, amount in (self.amounts | amounts).items() if amount > 0}
        return replace(
            self,
            amounts=merged,
            positions=self.positions | (positions or {}),
            cash=self.cash if cash is None else cash,
        )


def current_scale() -> Scale:
    """المعتمد الآن."""
    rows = GradeAmount.objects.values_list("grade_id", "component_id", "amount")
    cash = SalaryComponent.objects.filter(amount_source=AmountSource.CASH, is_active=True)
    return Scale(
        amounts={(grade, component): amount for grade, component, amount in rows},
        positions=dict(AdminPosition.objects.values_list("pk", "amount")),
        cash=cash.exists(),
    )


def cash_substitute(base: Decimal, status: str) -> Decimal:
    return (base * CASH_MONTHS[status] / 12).quantize(Decimal("0.01"), ROUND_HALF_UP)


def targets(employees: list[Employee], scale: Scale | None = None) -> dict[int, dict[int, Decimal]]:
    """مبلغ كل بند لكل موظف. لا يظهر من لا درجة له، ولا من درجته بلا راتب أساسي بعد."""
    scale = scale or current_scale()
    items = {row.pk: row for row in SalaryComponent.objects.all()}
    burden = [row for row in items.values() if row.amount_source == AmountSource.POSITION]
    cash = [row for row in items.values() if row.amount_source == AmountSource.CASH]
    grades: dict[int, dict[int, Decimal]] = {}
    for (grade, component), amount in scale.amounts.items():
        if items[component].is_active:
            grades.setdefault(grade, {})[component] = amount
    found = {}
    for employee in employees:
        own = {
            pk: amount
            for pk, amount in grades.get(employee.grade_id, {}).items()
            if employee.family_status in _ENTITLED[items[pk].entitled]
        }
        if not any(items[pk].kind == ComponentKind.BASIC for pk in own):
            continue
        base = sum((own[pk] for pk in own if items[pk].in_cash_base), ZERO)
        held = scale.positions.get(employee.admin_position_id, ZERO)
        for row in burden:
            if held > 0:
                own[row.pk] = held
        for row in cash if scale.cash else ():
            amount = cash_substitute(base, employee.family_status)
            if amount > 0:
                own[row.pk] = amount
        found[employee.pk] = own
    return found


# ---------- أثر تغيير الهيكل ----------


@dataclass(frozen=True)
class Effect:
    """من يتغير مرتبه بتغيير الهيكل، ومن لا يمسه."""

    lines: list
    left_out: list[Employee]

    @property
    def employees(self) -> int:
        return len({line.employee.pk for line in self.lines})

    @property
    def difference(self) -> Decimal:
        return sum((line.after - line.before for line in self.lines), ZERO)


def effect(old: Scale, new: Scale) -> Effect:
    """أثر التغيير على من له مرتب معتمد.

    من مرتبه الساري في البند غير ما تقوله درجته (رُقّي ولم يُعتمد مرتبه بعد) لا يمسه التغيير، ويدخل
    مرتبه في طلبه. ومن لم يُعتمد له مرتب قط كذلك.
    """
    people = list(
        Employee.objects.select_related("payee", "grade", "admin_position")
        .filter(is_active=True)
        .order_by("staff_no")
    )
    items = {row.pk: row for row in SalaryComponent.objects.all()}
    before, after = targets(people, old), targets(people, new)
    current = staff.open_amounts(people)
    lines, left_out = [], []
    for employee in people:
        own = current.get(employee.pk)
        if not own:
            continue
        was, will = before.get(employee.pk, {}), after.get(employee.pk, {})
        moved = [pk for pk in items if was.get(pk, ZERO) != will.get(pk, ZERO)]
        if not moved:
            continue
        checked = set(moved)
        # البديل النقدي من الراتب الأساسي المعتمد: من تغيّر أساسه ولم يُعتمد ينتظر طلبه.
        if any(items[pk].amount_source == AmountSource.CASH for pk in moved):
            checked |= {pk for pk, item in items.items() if item.in_cash_base}
        if not will or any(own.get(pk, ZERO) != was.get(pk, ZERO) for pk in checked):
            left_out.append(employee)
            continue
        lines += [
            staff.NewLine(employee, items[pk], was.get(pk, ZERO), will.get(pk, ZERO))
            for pk in moved
        ]
    return Effect(lines, left_out)
