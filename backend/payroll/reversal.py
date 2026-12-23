"""عكس كشف المرتبات لموظف بعينه (القسم 14.3)، بما تطلبه `vouchers.reversal`.

العكس من تفاصيل الموظف المحفوظة (`PayrollItem`) لا من القيد المجمّع: استحقاقه، وتأمينه بحصتيه،
وضريبته ودمغته، وقسط سلفته إن وُجد (يعود القسط `DUE` ويرجع رصيد 11301، I6). سطور بقية الموظفين
لا تُمس. كل دائن يعكس سطر القيد المجمّع الذي حمل المبلغ، فيأخذ بنده وسنته (R56).
"""

from dataclasses import dataclass, field
from decimal import Decimal

from accounts.models import Account, Payee
from core import time
from core.errors import AppError
from ledger.services import Line
from payroll import compute
from payroll.models import (
    AdvanceInstallment,
    AdvanceStatus,
    InstallmentStatus,
    ItemKind,
    PayrollLine,
    SourceType,
)
from payroll.sources import ZERO
from vouchers import reversal
from vouchers.models import Recovery, VoucherLine, VoucherType


@dataclass(kw_only=True)
class Built:
    lines: list[Line] = field(default_factory=list)
    # صافي كل موظف: ما يُسترد منه نقداً أو يُحمَّل ذمة عليه.
    nets: list[tuple[Payee, Decimal]] = field(default_factory=list)
    # ما عُكس من كل سطر سند مجمّع، ليتراكم في `recovered_amount` (I10).
    credited: dict[int, Decimal] = field(default_factory=dict)


def credits_of(person: compute.EmployeePay) -> dict[tuple[int, int | None], tuple]:
    """ما يُعكس من مصروف الموظف: (الحساب، المستفيد إن لزم الحساب) → (الحساب، المبلغ)."""
    payee = person.line.employee.payee.root
    found: dict[tuple[int, int | None], tuple] = {}

    def add(account: Account, amount: Decimal) -> None:
        key = (account.pk, payee.pk if account.requires_payee else None)
        _, total = found.get(key, (account, ZERO))
        found[key] = (account, total + amount)

    for item in person.items:
        if item.kind == ItemKind.EARNING:
            add(item.account, item.amount)
    for row in person.statutory:
        if row.rule.expense_account is not None:
            add(row.rule.expense_account, row.amount)
    return found


class Handler:
    def units(self, voucher):
        return list(
            voucher.payroll_run.lines.select_related("employee__payee__merged_into").order_by(
                "employee__staff_no"
            )
        )

    def amount_of(self, unit: PayrollLine) -> Decimal:
        return unit.gross

    def lock(self, voucher, units) -> None:
        list(
            PayrollLine.objects.select_for_update(of=("self",)).filter(
                pk__in=[unit.pk for unit in units]
            )
        )
        for unit in units:
            unit.refresh_from_db(fields=["recovery"])

    def build(self, voucher, units, fiscal_year, text: str) -> Built:
        pay = compute.pay_of(voucher.payroll_run, time.today(), stored=True)
        people = {person.line.pk: person for person in pay.employees}
        originals = {
            (row.account_id, row.payee_id): row
            for row in voucher.journal_entry.lines.select_related(
                "account", "entry", "voucher_line"
            ).filter(debit__gt=0)
        }
        built = Built()
        debits: dict[int, tuple[Account, Decimal]] = {}
        for unit in units:
            person = people[unit.pk]
            payee = unit.employee.payee.root
            for key, (account, amount) in credits_of(person).items():
                if amount <= 0:
                    continue
                original = originals.get(key)
                if original is None:
                    raise AppError(
                        "REVERSAL_LINE_MISSING",
                        f"لا سطر في قيد الكشف على الحساب {account.code} يُعكس منه.",
                        status_code=409,
                    )
                built.lines.append(
                    Line(
                        account=reversal.credit_account(original, fiscal_year),
                        credit=amount,
                        description=text,
                        reverses_line=original,
                        voucher_line=original.voucher_line,
                    )
                )
                if original.voucher_line_id is not None:
                    built.credited[original.voucher_line_id] = (
                        built.credited.get(original.voucher_line_id, ZERO) + amount
                    )
            for row in person.statutory:
                account = row.rule.liability_account
                _, total = debits.get(account.pk, (account, ZERO))
                debits[account.pk] = (account, total + row.amount)
            for item in person.items:
                if item.kind != ItemKind.DEDUCTION:
                    continue
                if item.source_type == SourceType.INSTALLMENT:
                    # القسط يعود ديناً على الموظف في 11301.
                    built.lines.append(
                        Line(account=item.account, debit=item.amount, description=text, payee=payee)
                    )
                    continue
                _, total = debits.get(item.account_id, (item.account, ZERO))
                debits[item.account_id] = (item.account, total + item.amount)
            built.nets.append((payee, person.net))
        built.lines.extend(
            Line(account=account, debit=total, description=text)
            for account, total in sorted(debits.values(), key=lambda pair: pair[0].code)
        )
        self._credited = built.credited
        return built

    def apply(self, voucher, units, state: str) -> None:
        PayrollLine.objects.filter(pk__in=[unit.pk for unit in units]).update(recovery=state)
        reopened = {}
        rows = AdvanceInstallment.objects.select_for_update(of=("self",)).filter(
            payroll_item__line__in=units
        )
        for row in rows.select_related("advance"):
            row.status, row.payroll_item = InstallmentStatus.DUE, None
            row.save(update_fields=["status", "payroll_item", "updated_at"])
            reopened[row.advance_id] = row.advance
        for advance in reopened.values():
            if advance.status == AdvanceStatus.SETTLED:
                advance.status = AdvanceStatus.ACTIVE
                advance.save(update_fields=["status", "updated_at"])
        for line in VoucherLine.objects.select_for_update().filter(pk__in=self._credited):
            line.recovered_amount += self._credited[line.pk]
            if line.recovered_amount == line.amount:
                line.recovery = state
            line.save(update_fields=["recovered_amount", "recovery"])

    def all_reversed(self, voucher) -> bool:
        return not voucher.payroll_run.lines.filter(recovery=Recovery.NONE).exists()


def handler_for(voucher):
    if voucher.type != VoucherType.PAYROLL:
        return None
    return Handler()
