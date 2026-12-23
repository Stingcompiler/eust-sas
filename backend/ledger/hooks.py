"""ما يتبع ترحيل قيد في تطبيق فوق الدفتر، فلا يستورده الدفتر.

مطابقة البنك (القسم 14.1) تسجّل هنا: كل قيد يمس حساب بنك يعيد فتح مطابقات شهره وما بعده (R51).
الدالة المسجَّلة تُستدعى داخل معاملة الترحيل نفسها، بعد كتابة السطور.
"""

from collections.abc import Callable

_posted: list[Callable] = []


def on_entry_posted(func: Callable) -> Callable:
    _posted.append(func)
    return func


def entry_posted(entry, lines, actor, ip) -> None:
    for func in _posted:
        func(entry, lines, actor, ip)
