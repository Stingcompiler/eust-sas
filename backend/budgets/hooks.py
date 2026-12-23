"""ما تفعله السندات حين تتغير الموازنة. التطبيقات التي فوق `budgets` تسجّل هنا، فلا يستوردها.

- عند اعتماد موازنة: كل حجز `PENDING_BUDGET` على سنتها يُعاد توزيعه بخريطتها ويصير نشطاً (15.5).
- عند زيادة متاح بند (مناقلة من الاحتياط): السند المعلَّق عليه يعود قابلاً للموافقة (12.3).
- تقرير الأداء يسأل عن السندات المعلَّقة على بنود موازنة، ليعلّم بنودها.
"""

from collections.abc import Callable

_approved: list[Callable] = []
_increased: list[Callable] = []
_held: list[Callable] = []


def on_budget_approved(func: Callable) -> Callable:
    _approved.append(func)
    return func


def on_available_increased(func: Callable) -> Callable:
    _increased.append(func)
    return func


def budget_approved(budget) -> None:
    for func in _approved:
        func(budget)


def available_increased(budget, actor, cap, ip) -> None:
    for func in _increased:
        func(budget, actor, cap, ip)


def held_vouchers_provider(func: Callable) -> Callable:
    _held.append(func)
    return func


def held_vouchers(budget) -> list[dict]:
    """السندات المعلَّقة على بنود هذه الموازنة: `{voucher, title, item, overrun}` لكل بند تجاوزه سند."""
    rows: list[dict] = []
    for func in _held:
        rows.extend(func(budget))
    return rows
