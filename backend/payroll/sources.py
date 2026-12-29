"""ما يُولَّد منه كشف شهر: الموظفون وهيكلهم الساري، وسجلات الشهر، والأقساط المستحقة (القسم 10.2).

بصمة هذه المصادر تُحفظ مع الكشف. اختلافها عن بصمة الحاضر يعني أن الكشف قديم: تغيّر الهيكل، أو سُدّدت
سلفة، أو أُجّل قسط، أو أُدخل سجل بعد توليده. لا يُعتمد ولا يُصرف حتى يُعاد توليده.
"""

import hashlib
import json
from dataclasses import dataclass, field
from decimal import Decimal

from django.db.models import Q

from core.models import FinancialPolicy, InsuranceBase, OvertimeMode
from payroll import months
from payroll.models import (
    OUTSTANDING,
    AbsenceRecord,
    AdjustmentKind,
    AdvanceInstallment,
    Employee,
    OvertimeOrder,
    OvertimeStatus,
    PayrollAdjustment,
    PayrollRun,
    StructureLine,
)
from vouchers.models import POSTED

ZERO = Decimal("0.00")


@dataclass
class EmployeeSources:
    """مصادر موظف واحد في الشهر."""

    employee: Employee
    structure: list[StructureLine] = field(default_factory=list)
    absences: list[AbsenceRecord] = field(default_factory=list)
    overtime: list[OvertimeOrder] = field(default_factory=list)
    additions: list[PayrollAdjustment] = field(default_factory=list)
    deductions: list[PayrollAdjustment] = field(default_factory=list)
    installments: list[AdvanceInstallment] = field(default_factory=list)

    @property
    def structure_total(self) -> Decimal:
        return sum((line.amount for line in self.structure), ZERO)

    @property
    def absence_total(self) -> Decimal:
        return sum((row.amount for row in self.absences), ZERO)

    @property
    def has_earnings(self) -> bool:
        return bool(self.structure or self.overtime or self.additions)

    @property
    def has_records(self) -> bool:
        return bool(self.absences or self.deductions or self.installments)


@dataclass
class MonthSources:
    month: months.Month
    insurance_on_structure: bool
    overtime_in_payroll: bool
    people: dict[int, EmployeeSources]

    @property
    def paid_people(self) -> list[EmployeeSources]:
        """من له سطر في الكشف: من له استحقاق في الشهر، بترتيب الرقم الوظيفي."""
        return [row for row in self.people.values() if row.has_earnings]

    @property
    def left_out(self) -> list[EmployeeSources]:
        """موظف نشط بلا استحقاق: بلا هيكل في هذا الشهر. يُعرض تنبيهاً، ولا سطر له."""
        return [row for row in self.people.values() if not row.has_earnings]

    def fingerprint(self) -> str:
        content = {
            "policy": [self.insurance_on_structure, self.overtime_in_payroll],
            "people": [
                [
                    row.employee.pk,
                    row.employee.salary_account_id,
                    [
                        [
                            line.pk,
                            line.component_id,
                            f"{line.amount:.2f}",
                            line.component.in_insurance_base,
                            line.component.in_tax_base,
                        ]
                        for line in row.structure
                    ],
                    *(
                        [[item.pk, f"{item.amount:.2f}"] for item in rows]
                        for rows in (
                            row.absences,
                            row.overtime,
                            row.additions,
                            row.deductions,
                            row.installments,
                        )
                    ),
                ]
                for row in self.paid_people
            ],
        }
        return hashlib.sha256(json.dumps(content, separators=(",", ":")).encode()).hexdigest()


def structure_in(month: months.Month):
    """سطور الهيكل السارية في الشهر. التغيير يسري من أول شهر، فلا يُجزَّأ شهر."""
    day = months.first_day(month)
    return StructureLine.objects.filter(
        Q(effective_to__isnull=True) | Q(effective_to__gte=day), effective_from__lte=day
    )


def due_by(month: months.Month) -> Q:
    """قسط يُخصم في هذا الشهر: موعده فيه، أو فات ولم يُخصم. المؤجَّل بشهره الجديد."""
    year, number = month
    own = Q(year__lt=year) | Q(year=year, month__lte=number)
    moved = Q(deferred_year__lt=year) | Q(deferred_year=year, deferred_month__lte=number)
    return Q(deferred_year__isnull=True) & own | Q(deferred_year__isnull=False) & moved


def load(month: months.Month) -> MonthSources:
    policy = FinancialPolicy.load()
    in_payroll = policy.overtime_mode == OvertimeMode.IN_PAYROLL
    people = {
        employee.pk: EmployeeSources(employee)
        for employee in Employee.objects.filter(
            is_active=True, hire_date__lte=months.last_day(month)
        )
        .select_related("payee", "payee__merged_into", "salary_account", "grade")
        .order_by("staff_no")
    }
    mine = {"employee__in": people.keys()}
    for line in (
        structure_in(month)
        .filter(**mine)
        .select_related("component", "component__account")
        .order_by("component__position", "id")
    ):
        people[line.employee_id].structure.append(line)
    period = {"year": month[0], "month": month[1]}
    for row in AbsenceRecord.objects.filter(**mine, **period).order_by("id"):
        people[row.employee_id].absences.append(row)
    if in_payroll:
        # أمر من شهر سابق لم يُصرف (تغيّرت السياسة بعده) يدخل أول كشف بعده.
        orders = OvertimeOrder.objects.filter(
            Q(year__lt=month[0]) | Q(year=month[0], month__lte=month[1]),
            status=OvertimeStatus.OPEN,
            **mine,
        )
        for row in orders.order_by("id"):
            people[row.employee_id].overtime.append(row)
    for row in PayrollAdjustment.objects.filter(**mine, **period).order_by("id"):
        kept = people[row.employee_id]
        (kept.additions if row.kind == AdjustmentKind.ADDITION else kept.deductions).append(row)
    installments = AdvanceInstallment.objects.filter(
        due_by(month), advance__employee__in=people.keys(), status__in=OUTSTANDING
    )
    for row in installments.select_related("advance").order_by("advance_id", "number"):
        people[row.advance.employee_id].installments.append(row)
    return MonthSources(
        month=month,
        insurance_on_structure=policy.insurance_base_on_absence == InsuranceBase.STRUCTURE,
        overtime_in_payroll=in_payroll,
        people=people,
    )


def is_stale(run: PayrollRun) -> bool:
    return load(run.period).fingerprint() != run.sources_sha256


# ---------- شهور صُرف كشفها ----------


def paid_runs():
    return PayrollRun.objects.filter(is_open=True, voucher__status__in=POSTED)


def is_paid(month: months.Month) -> bool:
    return paid_runs().filter(year=month[0], month=month[1]).exists()


def last_paid_before(month: months.Month | None = None) -> months.Month | None:
    """شهر آخر كشف صُرف، أو آخر ما صُرف قبل `month`."""
    rows = paid_runs()
    if month is not None:
        rows = rows.filter(Q(year__lt=month[0]) | Q(year=month[0], month__lt=month[1]))
    last = rows.order_by("-year", "-month").first()
    return last.period if last is not None else None
