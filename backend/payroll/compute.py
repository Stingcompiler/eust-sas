"""حسبة كشف المرتبات: بنود كل موظف، استقطاعاته بقواعدها، صافيه، والقيد المجمّع (القسمان 10.2 و10.5).

البنود غير النظامية (الهيكل والغياب والأقساط والخصوم) محفوظة مع الكشف منذ توليده. والاستقطاعات
النظامية تُحسب من البنود بقواعد تاريخ الحسبة، فإن تغيّرت قاعدة قبل الصرف طُبِّق D36 كأي سند.
"""

import datetime
from collections.abc import Iterable
from dataclasses import dataclass
from decimal import Decimal

from accounts.models import Account
from core.errors import AppError
from core.models import FinancialPolicy, InsuranceBase
from deductions import engine
from deductions.models import BaseComponent, BorneBy, DeductionRule, Target
from payroll.models import (
    ADVANCES_ACCOUNT,
    OTHER_DEDUCTIONS_ACCOUNT,
    OVERTIME_ACCOUNT,
    ComponentKind,
    ItemKind,
    PayrollItem,
    PayrollLine,
    PayrollRun,
    SourceType,
)
from payroll.sources import ZERO, EmployeeSources
from vouchers import ports
from vouchers.calc import Computation, EntryLine, PayeeNet


@dataclass(frozen=True, kw_only=True)
class RuleAmount:
    """استقطاع نظامي لموظف، أو حصة الكلية عنه."""

    rule: DeductionRule
    base: Decimal
    amount: Decimal

    @property
    def kind(self) -> str:
        return ItemKind.EMPLOYER if self.rule.borne_by == BorneBy.COLLEGE else ItemKind.DEDUCTION

    @property
    def account(self) -> Account:
        """ما يُسجَّل على البند: مصروف حصة الكلية، والتزام المستقطع."""
        return self.rule.expense_account or self.rule.liability_account


@dataclass(frozen=True, kw_only=True)
class EmployeePay:
    line: PayrollLine
    # ما وُلّد من المصادر، بلا الاستقطاعات النظامية.
    items: tuple[PayrollItem, ...]
    statutory: tuple[RuleAmount, ...]

    def _sum(self, kind: str) -> Decimal:
        return sum((item.amount for item in self.items if item.kind == kind), ZERO) + sum(
            (row.amount for row in self.statutory if row.kind == kind), ZERO
        )

    @property
    def gross(self) -> Decimal:
        return self._sum(ItemKind.EARNING)

    @property
    def deductions(self) -> Decimal:
        return self._sum(ItemKind.DEDUCTION)

    @property
    def net(self) -> Decimal:
        return self.gross - self.deductions

    @property
    def employer(self) -> Decimal:
        return self._sum(ItemKind.EMPLOYER)


@dataclass(frozen=True, kw_only=True)
class RunPay:
    run: PayrollRun
    on_date: datetime.date
    # حُسبت استقطاعاته الآن، لا كما حُفظت.
    fresh: bool
    employees: tuple[EmployeePay, ...]


# ---------- توليد البنود من المصادر ----------


def _account(code: str) -> Account:
    return Account.objects.get(code=code)


def _absence_items(people: EmployeeSources, accounts: dict) -> list[PayrollItem]:
    """الغياب ينقص الأساسي أولاً ثم ما يليه من المكوّنات: لا مكوّن يصير سالباً."""
    if people.absence_total > people.structure_total:
        raise AppError(
            "ABSENCE_EXCEEDS_STRUCTURE",
            f"غياب {people.employee.name} في الشهر أكبر من مرتبه. راجع سجلات الغياب.",
            status_code=409,
            details={"employee": people.employee.pk},
        )
    left = {line.component_id: line.amount for line in people.structure}
    ordered = sorted(
        people.structure, key=lambda line: (line.component.kind != ComponentKind.BASIC, line.pk)
    )
    items = []
    for record in people.absences:
        remaining = record.amount
        for line in ordered:
            taken = min(remaining, left[line.component_id])
            if not taken:
                continue
            left[line.component_id] -= taken
            remaining -= taken
            items.append(
                PayrollItem(
                    kind=ItemKind.EARNING,
                    component=line.component,
                    account=accounts[line.component_id],
                    amount=-taken,
                    reason=f"غياب {record.days} يوم",
                    source_type=SourceType.ABSENCE,
                    source_id=record.pk,
                )
            )
    return items


def items_of(people: EmployeeSources) -> list[PayrollItem]:
    """بنود الموظف من مصادره، غير محفوظة. الأساسي على حساب مرتبه، وغيره على حساب مكوّنه."""
    employee = people.employee
    accounts = {
        line.component_id: employee.salary_account
        if line.component.kind == ComponentKind.BASIC
        else line.component.account
        for line in people.structure
    }
    items = [
        PayrollItem(
            kind=ItemKind.EARNING,
            component=line.component,
            account=accounts[line.component_id],
            amount=line.amount,
            source_type=SourceType.STRUCTURE,
            source_id=line.pk,
        )
        for line in people.structure
    ]
    items += _absence_items(people, accounts)
    for order in people.overtime:
        items.append(
            PayrollItem(
                kind=ItemKind.EARNING,
                account=_account(OVERTIME_ACCOUNT),
                amount=order.amount,
                reason=f"عمل إضافي: {order.order_ref}",
                source_type=SourceType.OVERTIME,
                source_id=order.pk,
            )
        )
    for row in people.additions:
        items.append(
            PayrollItem(
                kind=ItemKind.EARNING,
                account=employee.salary_account,
                amount=row.amount,
                reason=row.reason,
                source_type=SourceType.ADJUSTMENT,
                source_id=row.pk,
            )
        )
    for row in people.installments:
        items.append(
            PayrollItem(
                kind=ItemKind.DEDUCTION,
                account=_account(ADVANCES_ACCOUNT),
                amount=row.amount,
                reason=f"قسط سلفة {row.number} من {row.advance.installments}",
                source_type=SourceType.INSTALLMENT,
                source_id=row.pk,
            )
        )
    for row in people.deductions:
        items.append(
            PayrollItem(
                kind=ItemKind.DEDUCTION,
                account=_account(OTHER_DEDUCTIONS_ACCOUNT),
                amount=row.amount,
                reason=row.reason,
                source_type=SourceType.ADJUSTMENT,
                source_id=row.pk,
            )
        )
    return items


# ---------- الاستقطاعات النظامية ----------


def _base(rule: DeductionRule, items: Iterable[PayrollItem], on_structure: bool) -> Decimal:
    """وعاء القاعدة من بنود المكوّنات. ما ليس له وعاء محدد فوعاؤه الإجمالي (الدمغة).

    العمل الإضافي والإضافات بلا مكوّن، فلا يدخلان وعاء التأمين ولا الضريبة (القسم 10.2).
    """
    earnings = [item for item in items if item.kind == ItemKind.EARNING]
    wanted = set(rule.base_components)
    if not wanted:
        return sum((item.amount for item in earnings), ZERO)
    total = ZERO
    for item in earnings:
        component = item.component
        if component is None:
            continue
        absent = item.source_type == SourceType.ABSENCE
        insured = (
            BaseComponent.INSURANCE_BASE in wanted
            and component.in_insurance_base
            # `insurance_base_on_absence`: الهيكل كاملاً، أو ما استُحق بعد الغياب.
            and not (absent and on_structure)
        )
        taxed = BaseComponent.TAX_BASE in wanted and component.in_tax_base
        if insured or taxed:
            total += item.amount
    return total


def statutory(items, rules: list[DeductionRule], on_structure: bool) -> tuple[RuleAmount, ...]:
    found = []
    for rule in rules:
        base = _base(rule, items, on_structure)
        amount = engine.amount_of(rule, base)
        if amount:
            found.append(RuleAmount(rule=rule, base=base, amount=amount))
    return tuple(found)


# ---------- الحسبة ----------


def _stored_items(run: PayrollRun) -> list[tuple[PayrollLine, list[PayrollItem]]]:
    lines = run.lines.select_related(
        "employee__payee__merged_into", "employee__salary_account"
    ).prefetch_related(
        "items__component",
        "items__account",
        "items__rule__liability_account",
        "items__rule__expense_account",
    )
    return [(line, list(line.items.all())) for line in lines.order_by("employee__staff_no")]


def pay_of(run: PayrollRun, on_date: datetime.date, *, stored: bool) -> RunPay:
    rows = _stored_items(run)
    rules = [] if stored else engine.rules_for({Target.PAYROLL}, on_date)
    policy = FinancialPolicy.load()
    on_structure = policy.insurance_base_on_absence == InsuranceBase.STRUCTURE
    employees = []
    for line, items in rows:
        own = tuple(item for item in items if item.source_type != SourceType.RULE)
        if stored:
            amounts = tuple(
                RuleAmount(rule=item.rule, base=item.base or ZERO, amount=item.amount)
                for item in items
                if item.source_type == SourceType.RULE
            )
        else:
            amounts = statutory(own, rules, on_structure)
        employees.append(EmployeePay(line=line, items=own, statutory=amounts))
    return RunPay(run=run, on_date=on_date, fresh=not stored, employees=tuple(employees))


def entry_of(pay: RunPay, draft) -> tuple[EntryLine, ...]:
    """القيد المجمّع (القسم 10.5): سطر لكل حساب، و52204 و11301 باسم كل موظف."""
    entry = [
        EntryLine(
            account=line.account,
            debit=line.amount,
            description=line.description or draft.description,
            payee=line.root_payee,
            voucher_line=line.source,
        )
        for line in draft.lines
        if line.amount
    ]
    expenses: dict[int, tuple[DeductionRule, Decimal]] = {}
    owed: dict[int, tuple[Account, Decimal]] = {}
    advances: dict[int, tuple] = {}
    for person in pay.employees:
        for row in person.statutory:
            if row.rule.expense_account is not None:
                key = row.rule.expense_account_id
                rule, total = expenses.get(key, (row.rule, ZERO))
                expenses[key] = (rule, total + row.amount)
            account = row.rule.liability_account
            _, total = owed.get(account.pk, (account, ZERO))
            owed[account.pk] = (account, total + row.amount)
        for item in person.items:
            if item.kind != ItemKind.DEDUCTION:
                continue
            if item.source_type == SourceType.INSTALLMENT:
                payee = person.line.employee.payee.root
                _, _, total = advances.get(payee.pk, (item.account, payee, ZERO))
                advances[payee.pk] = (item.account, payee, total + item.amount)
            else:
                _, total = owed.get(item.account_id, (item.account, ZERO))
                owed[item.account_id] = (item.account, total + item.amount)
    entry += [
        EntryLine(account=rule.expense_account, debit=total, description=rule.name)
        for rule, total in expenses.values()
    ]
    net = sum((person.net for person in pay.employees), ZERO)
    if draft.cash_account is not None and net > 0:
        entry.append(
            EntryLine(account=draft.cash_account, credit=net, description=draft.description)
        )
    entry += [
        EntryLine(account=account, credit=total, description=draft.description)
        for account, total in sorted(owed.values(), key=lambda pair: pair[0].code)
    ]
    entry += [
        EntryLine(account=account, credit=total, description=draft.description, payee=payee)
        for account, payee, total in advances.values()
    ]
    return tuple(entry)


def computation(draft, on_date: datetime.date, *, stored: bool) -> Computation:
    pay = pay_of(draft.voucher.payroll_run, on_date, stored=stored)
    entry = entry_of(pay, draft)
    gross = sum((person.gross for person in pay.employees), ZERO)
    return Computation(
        gross_total=gross,
        deductions_total=sum((person.deductions for person in pay.employees), ZERO),
        college_cost=gross + sum((person.employer for person in pay.employees), ZERO),
        currency=draft.cash_account.currency if draft.cash_account is not None else "",
        payees=tuple(
            PayeeNet(
                payee=person.line.employee.payee.root,
                gross=person.gross,
                deductions=person.deductions,
            )
            for person in pay.employees
        ),
        lines=(),
        generated=(),
        entry=entry,
        budget=tuple(ports.budget_positions(draft, entry, on_date)),
        distribution=tuple(ports.budget_distribution(draft, entry, on_date)),
        detail=pay,
    )


def voucher_lines(pay: RunPay) -> list[dict]:
    """سطور سند الكشف: مجموع كل حساب مصروف، و52204 لكل موظف باسمه. مجموعها إجمالي الكشف."""
    totals: dict[tuple[int, int | None], dict] = {}
    for person in pay.employees:
        for item in person.items:
            if item.kind != ItemKind.EARNING:
                continue
            payee = person.line.employee.payee if item.account.requires_payee else None
            key = (item.account_id, payee.pk if payee is not None else None)
            row = totals.setdefault(key, {"account": item.account, "payee": payee, "amount": ZERO})
            row["amount"] += item.amount
    rows = [row for row in totals.values() if row["amount"]]
    return sorted(
        rows, key=lambda row: (row["account"].code, row["payee"].name if row["payee"] else "")
    )


def new_line(run: PayrollRun, people: EmployeeSources) -> tuple[PayrollLine, list[PayrollItem]]:
    line = PayrollLine(
        run=run,
        employee=people.employee,
        category=people.employee.category,
        grade_name=people.employee.grade_name,
        structure_total=people.structure_total,
        gross=ZERO,
        deductions=ZERO,
        net=ZERO,
    )
    return line, items_of(people)
