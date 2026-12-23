"""محرك الاستقطاعات: أي قاعدة تسري على السند في تاريخ، وكم تحسب (القسم 9، R26، R27).

يقرأ القواعد من الجدول وحده: لا نسبة ولا مبلغ مكتوب هنا (D18). لا يعرف السندات، فيستدعيه منفذ
السندات (`vouchers.ports`) وكشف المرتبات (المرحلة 7).
"""

import datetime
from collections.abc import Iterable
from decimal import ROUND_HALF_UP, Decimal

from django.db.models import Q

from core.errors import AppError
from core.models import FinancialPolicy
from deductions.models import Calc, DeductionRule, Target
from deductions.rule_seed import ORDER, STAMP_ADVANCE

ZERO = Decimal("0.00")
_CENT = Decimal("0.01")
_HUNDRED = Decimal("100")


def covering(on_date: datetime.date) -> Q:
    """النسخة السارية في هذا اليوم."""
    return (Q(effective_from__isnull=True) | Q(effective_from__lte=on_date)) & (
        Q(effective_to__isnull=True) | Q(effective_to__gte=on_date)
    )


def rules_for(targets: Iterable[str], on_date: datetime.date) -> list[DeductionRule]:
    """القواعد المفعَّلة السارية على هذه الأنواع في `on_date`، بترتيب القسم 9.1."""
    wanted = {str(target) for target in targets}
    if not wanted:
        return []
    versions = [
        rule
        for rule in DeductionRule.objects.filter(covering(on_date))
        .select_related("liability_account", "expense_account")
        .prefetch_related("brackets")
        if wanted & set(rule.applies_to)
    ]
    # كل قاعدة مزروعة لها نسخة في كل يوم. غيابها يعني زرعاً ناقصاً، والسكوت عنه صرف بلا دمغة.
    if wanted - {target for rule in versions for target in rule.applies_to}:
        raise AppError(
            "DEDUCTION_RULES_MISSING",
            "قواعد الاستقطاع غير مزروعة في هذا النظام. اطلب من المسؤول التقني تشغيل أمر الزرع.",
            status_code=409,
        )
    active = [rule for rule in versions if rule.is_active]
    if any(rule.code == STAMP_ADVANCE for rule in active):
        # دمغة السلفة تتبع السياسة المالية لا القاعدة (القسم 9.2).
        if not FinancialPolicy.load().advance_stamp:
            active = [rule for rule in active if rule.code != STAMP_ADVANCE]
    return sorted(active, key=lambda rule: ORDER.get(rule.code, len(ORDER)))


def _percent(base: Decimal, rate: Decimal) -> Decimal:
    return (base * rate / _HUNDRED).quantize(_CENT, rounding=ROUND_HALF_UP)


def amount_of(rule: DeductionRule, base: Decimal) -> Decimal:
    """مبلغ القاعدة على هذا الوعاء، بخانتين. وعاء صفر لا استقطاع عليه."""
    if base <= 0:
        return ZERO
    if rule.calc == Calc.FIXED:
        return rule.amount
    if rule.calc == Calc.PERCENT:
        return _percent(base, rule.rate)
    for bracket in rule.brackets.all():
        if base > bracket.from_amount and (bracket.to_amount is None or base <= bracket.to_amount):
            return bracket.fixed_amount + _percent(base - bracket.from_amount, bracket.rate)
    return ZERO


__all__ = ["Target", "ZERO", "amount_of", "covering", "rules_for"]
