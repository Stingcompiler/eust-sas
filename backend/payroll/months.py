"""شهر الكشف: زوج (سنة، شهر). كل تاريخ هنا من مدخل أو من `core.time.today()`، لا من الساعة."""

import calendar
import datetime

Month = tuple[int, int]


def of(date: datetime.date) -> Month:
    return date.year, date.month


def first_day(month: Month) -> datetime.date:
    return datetime.date(month[0], month[1], 1)


def last_day(month: Month) -> datetime.date:
    return datetime.date(month[0], month[1], calendar.monthrange(*month)[1])


def shift(month: Month, count: int) -> Month:
    index = month[0] * 12 + month[1] - 1 + count
    return index // 12, index % 12 + 1


def label(month: Month) -> str:
    return f"{month[1]:02d}/{month[0]}"
