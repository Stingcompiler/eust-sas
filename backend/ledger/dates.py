"""حدود تاريخ القيد التي لا تقولها الفترة (القسم 19.1، D6، R5)."""

import datetime

from core.errors import AppError
from core.models import FinancialPolicy


def before_go_live(date: datetime.date) -> AppError | None:
    """يوم بدء التشغيل حد يومي. ما سبقه في الأرصدة الافتتاحية، وقيد بتاريخه يكرر حركة دخلت
    فيها. الفترة تُقفل بالشهر، فشهر البدء مفتوح من أوله: الحد هنا لا فيها.
    """
    start = FinancialPolicy.load().go_live_date
    if start is None or date >= start:
        return None
    return AppError(
        "DATE_BEFORE_GO_LIVE",
        f"التاريخ يسبق يوم بدء التشغيل {start:%d/%m/%Y}. ما سبقه دخل في الأرصدة الافتتاحية، "
        "فلا يُسجَّل بسند.",
        fields={"effective_date": ["يسبق يوم بدء التشغيل."]},
        details={"go_live_date": start.isoformat()},
    )
