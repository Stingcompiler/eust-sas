"""أرقام المقارنة (القسم 19.2): مجاميع الدفعات المنشورة وحدها.

تُقرأ في عمود مستقل باسمه "سنة سابقة (تاريخي)"، ولا تُجمع مع رقم من الدفاتر (R50).
"""

import calendar
import datetime
from decimal import Decimal

from django.db.models import Sum

from importer.models import BatchStatus, EntryStatus, HistoricalEntry

ZERO = Decimal("0.00")
LABEL = "سنة سابقة (تاريخي)"
UNCLASSIFIED = "غير مصنف"
NOTE = (
    "عمود السنة السابقة من سجل البيانات التاريخية المستوردة، للمقارنة وحدها: لا يدخل في الدفاتر، "
    "ولا يُجمع مع أرقامها."
)


def published(date_from: datetime.date, date_to: datetime.date):
    return HistoricalEntry.objects.filter(
        batch__status=BatchStatus.PUBLISHED,
        status=EntryStatus.READY,
        date__gte=date_from,
        date__lte=date_to,
    )


def available(year: int) -> bool:
    """هل نُشرت بيانات لهذه السنة؟ غيابها يُخفي العمود، ولا يُعرض صفراً."""
    return HistoricalEntry.objects.filter(
        batch__status=BatchStatus.PUBLISHED, batch__year=year, status=EntryStatus.READY
    ).exists()


def _back(day: datetime.date) -> datetime.date:
    """اليوم نفسه في السنة السابقة. آخر الشهر يقابله آخر الشهر."""
    year = day.year - 1
    last = calendar.monthrange(year, day.month)[1]
    at_end = day.day == calendar.monthrange(day.year, day.month)[1]
    return datetime.date(year, day.month, last if at_end else min(day.day, last))


def year_before(
    date_from: datetime.date, date_to: datetime.date
) -> tuple[datetime.date, datetime.date]:
    """المدى المقابل في السنة السابقة."""
    return _back(date_from), _back(date_to)


def _sums(rows, key: str) -> dict[int | None, Decimal]:
    found = rows.order_by().values(key).annotate(total=Sum("amount"))
    return {row[key]: row["total"] for row in found}


def by_item(date_from: datetime.date, date_to: datetime.date) -> dict[int | None, Decimal]:
    """مجموع كل بند موازنة في المدى. المفتاح الفارغ: ما لا بند له."""
    return _sums(published(date_from, date_to), "budget_item_id")


def by_account(date_from: datetime.date, date_to: datetime.date) -> dict[int | None, Decimal]:
    return _sums(published(date_from, date_to), "account_id")
