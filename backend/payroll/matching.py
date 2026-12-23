"""المطابقة على مستويين لكل موظف (القسم 10.3، R29): كل فرق إما له سجل، أو غير مفسَّر.

الطرف المفسَّر من السجلات نفسها (الهيكل والغياب والأوامر والأقساط)، لا من بنود الكشف: بند عُدّل بيد
لا يطابق سجله، فيظهر الفرق.
"""

from dataclasses import dataclass
from decimal import Decimal

from payroll.compute import EmployeePay, RunPay
from payroll.models import (
    ItemKind,
    PayrollVariance,
    SourceType,
    VarianceKind,
    VarianceLevel,
)
from payroll.sources import ZERO, EmployeeSources, MonthSources


@dataclass(frozen=True, kw_only=True)
class Variance:
    level: str
    kind: str
    amount: Decimal
    source_type: str = ""
    source_id: int | None = None

    @property
    def explained(self) -> bool:
        return self.kind != VarianceKind.UNEXPLAINED


def _records(level, kind, source_type, rows, sign) -> list[Variance]:
    return [
        Variance(
            level=level,
            kind=kind,
            amount=sign * row.amount,
            source_type=source_type,
            source_id=row.pk,
        )
        for row in rows
    ]


def of_employee(person: EmployeePay, sources: EmployeeSources | None) -> list[Variance]:
    sources = sources or EmployeeSources(person.line.employee)
    gross, net = VarianceLevel.GROSS, VarianceLevel.NET
    adjustment = SourceType.ADJUSTMENT
    found = _records(gross, VarianceKind.ABSENCE, SourceType.ABSENCE, sources.absences, -1)
    found += _records(gross, VarianceKind.OVERTIME, SourceType.OVERTIME, sources.overtime, 1)
    found += _records(gross, VarianceKind.ADDITION, adjustment, sources.additions, 1)
    # كل مكوّن بمبلغه في الهيكل: تعديلان يتعادلان في الإجمالي يبقيان فرقين غير مفسَّرين.
    fixed = {line.pk: line.amount for line in sources.structure}
    for item in person.items:
        if item.source_type == SourceType.STRUCTURE and item.source_id in fixed:
            gap = item.amount - fixed[item.source_id]
            if gap:
                found.append(Variance(level=gross, kind=VarianceKind.UNEXPLAINED, amount=gap))
    left = person.gross - sources.structure_total - sum((row.amount for row in found), ZERO)
    if left:
        found.append(Variance(level=gross, kind=VarianceKind.UNEXPLAINED, amount=left))

    second = [
        Variance(
            level=net,
            kind=VarianceKind.STATUTORY,
            amount=-row.amount,
            source_type=SourceType.RULE,
            source_id=row.rule.pk,
        )
        for row in person.statutory
        if row.kind == ItemKind.DEDUCTION
    ]
    second += _records(
        net,
        VarianceKind.ADVANCE_INSTALLMENT,
        SourceType.INSTALLMENT,
        sources.installments,
        -1,
    )
    second += _records(net, VarianceKind.DEDUCTION, adjustment, sources.deductions, -1)
    left = person.net - person.gross - sum((row.amount for row in second), ZERO)
    if left:
        second.append(Variance(level=net, kind=VarianceKind.UNEXPLAINED, amount=left))
    return found + second


def of_run(pay: RunPay, sources: MonthSources) -> dict[int, list[Variance]]:
    """فروق كل موظف، بمعرّف سطره في الكشف."""
    return {
        person.line.pk: of_employee(person, sources.people.get(person.line.employee_id))
        for person in pay.employees
    }


def stored(pay: RunPay) -> dict[int, list[Variance]]:
    """فروق كشف صُرف كما كانت عند صرفه: أقساطه خُصمت وسجلاته أُقفلت بعده."""
    found: dict[int, list[Variance]] = {person.line.pk: [] for person in pay.employees}
    for row in PayrollVariance.objects.filter(line__run=pay.run):
        found[row.line_id].append(
            Variance(
                level=row.level,
                kind=row.kind,
                amount=row.amount,
                source_type=row.source_type,
                source_id=row.source_id,
            )
        )
    return found


def save(pay: RunPay, sources: MonthSources) -> None:
    PayrollVariance.objects.filter(line__run=pay.run).delete()
    PayrollVariance.objects.bulk_create(
        PayrollVariance(
            line_id=line_id,
            level=row.level,
            kind=row.kind,
            amount=row.amount,
            source_type=row.source_type,
            source_id=row.source_id,
        )
        for line_id, rows in of_run(pay, sources).items()
        for row in rows
    )


def unexplained(pay: RunPay, sources: MonthSources) -> list[EmployeePay]:
    found = of_run(pay, sources)
    return [
        person
        for person in pay.employees
        if any(not row.explained for row in found[person.line.pk])
    ]
