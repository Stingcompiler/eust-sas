"""المسارات ومحطاتها (القسم 8.1 و8.2). معرَّفة في الكود ومحمية: لا تُعدَّل من الواجهة.

المحطة للمنصب لا للشخص (القسم 17.3). `VICE_DEAN_1` و`VICE_DEAN_2` الاستثناء الوحيد من R9.
"""

from django.db import models

from core.roles import Role


class Station(models.TextChoices):
    PREPARER = "PREPARER", "المُعدّ"
    VICE_DEAN_1 = "VICE_DEAN_1", "الوكيل (الأولى)"
    DEAN = "DEAN", "العميد"
    VICE_DEAN_2 = "VICE_DEAN_2", "الوكيل (الثانية)"
    FINANCE_MANAGER = "FINANCE_MANAGER", "المدير المالي"
    INTERNAL_AUDITOR = "INTERNAL_AUDITOR", "المراجع الداخلي"
    TREASURER = "TREASURER", "أمين الخزينة"


class Path(models.TextChoices):
    FULL = "FULL", "المسار الكامل"
    MEDIUM = "MEDIUM", "المسار المتوسط"
    RECEIPT = "RECEIPT", "مسار القبض"
    BANK_CHARGE = "BANK_CHARGE", "مسار العمولة البنكية"
    ADJUSTMENT = "ADJUSTMENT", "مسار القيد اليدوي"


class Action(models.TextChoices):
    SUBMIT = "SUBMIT", "إرسال"
    APPROVE = "APPROVE", "موافقة"
    RETURN = "RETURN", "إرجاع"
    HOLD = "HOLD", "تعليق"
    RELEASE = "RELEASE", "إفراج"
    RECHECK = "RECHECK", "إعادة حسبة"
    PAY = "PAY", "صرف"
    CONFIRM = "CONFIRM", "تأكيد"


# من ينفّذ كل محطة. المُعدّ بحسب نوع السند (vouchers.rules.PREPARERS).
STATION_ROLE: dict[str, str] = {
    Station.VICE_DEAN_1: Role.VICE_DEAN,
    Station.DEAN: Role.DEAN,
    Station.VICE_DEAN_2: Role.VICE_DEAN,
    Station.FINANCE_MANAGER: Role.FINANCE_MANAGER,
    Station.INTERNAL_AUDITOR: Role.INTERNAL_AUDITOR,
    Station.TREASURER: Role.TREASURER,
}

FULL = (
    Station.PREPARER,
    Station.VICE_DEAN_1,
    Station.DEAN,
    Station.VICE_DEAN_2,
    Station.FINANCE_MANAGER,
    Station.INTERNAL_AUDITOR,
    Station.TREASURER,
)
MEDIUM = (
    Station.PREPARER,
    Station.FINANCE_MANAGER,
    Station.INTERNAL_AUDITOR,
    Station.TREASURER,
)
# D36: نسخة تولّدها إعادة الحسبة عند الصرف تبدأ من المدير المالي، لا من المحطة الأولى.
RECHECK_START = Station.FINANCE_MANAGER

# المسارات التي ينتهي آخرها بالصرف (`PAY`). ما سواها ينتهي بالتأكيد (`CONFIRM`).
PAY_PATHS = frozenset({Path.FULL, Path.MEDIUM})
# R9: المحطتان اللتان ينفّذهما المستخدم نفسه.
SAME_SIGNER = frozenset({Station.VICE_DEAN_1, Station.VICE_DEAN_2})


def route(path: str, *, confirmer: str | None = None, dean_confirms: bool = False) -> tuple:
    """محطات المسار بترتيبها. الأولى `PREPARER` دائماً، والأخيرة تصرف أو تؤكد.

    - `RECEIPT`: يؤكده `confirmer`: أمين الخزينة لحساب خزينة، والمدير المالي لحساب بنك.
    - `ADJUSTMENT`: المراجع الداخلي، ثم العميد في حالات القسم 8.6 (`dean_confirms`).
    """
    if path == Path.FULL:
        return FULL
    if path == Path.MEDIUM:
        return MEDIUM
    if path == Path.RECEIPT:
        if confirmer not in (Station.TREASURER, Station.FINANCE_MANAGER):
            raise ValueError("مسار القبض يلزمه مؤكِّد: أمين الخزينة أو المدير المالي.")
        return (Station.PREPARER, confirmer)
    if path == Path.BANK_CHARGE:
        return (Station.PREPARER, Station.FINANCE_MANAGER)
    if path == Path.ADJUSTMENT:
        tail = (Station.DEAN,) if dean_confirms else ()
        return (Station.PREPARER, Station.INTERNAL_AUDITOR, *tail)
    raise ValueError(f"مسار غير معروف: {path}")


def final_action(path: str) -> str:
    return Action.PAY if path in PAY_PATHS else Action.CONFIRM
