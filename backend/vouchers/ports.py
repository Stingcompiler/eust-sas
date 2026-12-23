"""منفذا الاستقطاع والموازنة: الاستقطاع من قواعده المخزّنة، والموازنة من `vouchers.budget`.

الحسبة (`calc.compute`) والمسار (`services`) يستدعيان هذه الدوال وحدها، فتدخل الاستقطاعات
وفحص الموازنة دون تغيير في المسار ولا في شكل المعاينة.
"""

import datetime
from dataclasses import dataclass
from decimal import Decimal

from accounts.models import Account, Payee
from deductions import engine
from deductions.models import BorneBy, DeductionRule, Per, Target
from vouchers import budget
from vouchers.drafts import ZERO, Draft
from vouchers.models import LineKind, Voucher, VoucherType


@dataclass(frozen=True, kw_only=True)
class Generated:
    """سطر يولّده النظام (R26): استقطاع من مستفيد، أو دمغة وحصة تتحملهما الكلية."""

    kind: str  # LineKind: DEDUCTION | EMPLOYER_CONTRIB | COLLEGE_STAMP
    amount: Decimal
    rule: DeductionRule
    payee: Payee | None = None
    # أرقام سطور السند (من 1) التي حُسب عليها، لعرض استقطاع كل سطر وصافيه.
    covers: tuple[int, ...] = ()

    @property
    def credit_account(self) -> Account:
        """حساب الالتزام، دائن دائماً."""
        return self.rule.liability_account

    @property
    def debit_account(self) -> Account | None:
        """حساب المصروف لما تتحمله الكلية وحده."""
        return self.rule.expense_account

    @property
    def description(self) -> str:
        return self.rule.name


# القسم 9.2: نوع السند أولاً، ثم `payment_class` لسطور سند الصرف. ما ليس هنا بلا استقطاع:
# التحويل وصرف العهدة والعمولة وتحويل العملة والقبض والقيد اليدوي. كشف المرتبات يحسب استقطاعات
# موظفيه من سجلاته (المرحلة 7).
_BY_TYPE = {
    VoucherType.CUSTODY_SETTLEMENT: Target.CUSTODY_SETTLEMENT,
    VoucherType.ADVANCE: Target.ADVANCE,
}
_BY_CLASS = frozenset({Target.PERSONAL, Target.PURCHASE, Target.FEE_REFUND})


def _targets(draft: Draft) -> dict[int, str]:
    """ما تنطبق عليه القواعد في كل سطر له مبلغ، برقم السطر. الفارغ: سند بلا استقطاع."""
    if draft.type == VoucherType.PAYMENT:
        return {
            no: line.account.payment_class
            for no, line in enumerate(draft.lines, start=1)
            if line.amount and line.account.payment_class in _BY_CLASS
        }
    target = _BY_TYPE.get(draft.type)
    if target is None:
        return {}
    return {no: target for no, line in enumerate(draft.lines, start=1) if line.amount}


def _kind(rule: DeductionRule) -> str:
    if rule.borne_by == BorneBy.PAYEE:
        return LineKind.DEDUCTION
    return LineKind.EMPLOYER_CONTRIB if rule.per == Per.EMPLOYEE else LineKind.COLLEGE_STAMP


def deduction_lines(draft: Draft, on_date: datetime.date) -> list[Generated]:
    """سطور الاستقطاع والدمغة بالقواعد السارية في `on_date`."""
    targets = _targets(draft)
    found = []
    for rule in engine.rules_for(set(targets.values()), on_date):
        groups: dict[int | None, list[int]] = {}
        payees: dict[int | None, Payee | None] = {}
        for no, target in targets.items():
            if target not in rule.applies_to:
                continue
            payee = draft.lines[no - 1].root_payee
            key = payee.pk if rule.per == Per.PAYEE and payee is not None else None
            groups.setdefault(key, []).append(no)
            payees.setdefault(key, payee)
        for key, numbers in groups.items():
            base = sum((draft.lines[no - 1].amount for no in numbers), ZERO)
            amount = engine.amount_of(rule, base)
            if not amount:
                continue
            found.append(
                Generated(
                    kind=_kind(rule),
                    amount=amount,
                    rule=rule,
                    payee=payees[key] if rule.borne_by == BorneBy.PAYEE else None,
                    covers=tuple(numbers),
                )
            )
    return found


def stored_lines(draft: Draft, voucher: Voucher) -> list[Generated]:
    """السطور المولَّدة كما حُفظت مع السند: ما رُحّل يُعرض كما رُحّل ولو تغيّرت القواعد بعده."""
    rows = voucher.lines.exclude(kind=LineKind.NORMAL).select_related(
        "rule__liability_account", "rule__expense_account", "payee", "payee__merged_into"
    )
    found = []
    for row in rows:
        payee = row.payee.root if row.payee is not None else None
        covers = [
            no
            for no, line in enumerate(draft.lines, start=1)
            if line.amount and (payee is None or line.root_payee == payee)
        ]
        found.append(
            Generated(
                kind=row.kind, amount=row.amount, rule=row.rule, payee=payee, covers=tuple(covers)
            )
        )
    return found


def budget_positions(draft: Draft, entry, on_date: datetime.date) -> list[dict]:
    """موقف كل بند يمسه السند: السقف الفعّال والمنصرف والمحجوز والمتاح والمطلوب."""
    return budget.positions(draft, entry, on_date)


def budget_distribution(draft: Draft, entry, on_date: datetime.date) -> list[dict]:
    """توزيع السند على بنود الموازنة كما يُثبَّت في النسخة."""
    return budget.effect(draft, entry, on_date).rows
