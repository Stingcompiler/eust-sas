"""بيئة اختبارات السندات: ساعة مثبَّتة في منتصف السنة، ودفاتر مفتوحة، وأصحاب المناصب كلهم."""

import datetime

import pytest
from freezegun import freeze_time

from core import time


def _noon(day: datetime.date) -> datetime.datetime:
    """ظهر اليوم بتوقيت الخادم (UTC): اليوم نفسه في توقيت الكلية."""
    return datetime.datetime.combine(day, datetime.time(9, 0), tzinfo=datetime.UTC)


class Clock:
    """ساعة الاختبار. تتقدم بالأيام، ولا سنة ولا تاريخ مكتوب في اختبار."""

    def __init__(self, frozen):
        self.frozen = frozen

    def to(self, day: datetime.date) -> None:
        self.frozen.move_to(_noon(day))

    def days(self, count: int) -> None:
        self.to(time.today() + datetime.timedelta(days=count))


@pytest.fixture
def clock():
    """منتصف السنة الجارية: أيام قبله وبعده كلها في السنة نفسها."""
    middle = time.today().replace(month=6, day=10)
    with freeze_time(_noon(middle)) as frozen:
        yield Clock(frozen)


@pytest.fixture
def desk(clock, staff, chart):
    """دفاتر مفتوحة من أول السنة، وكل من يلزم مسارات السندات. بلا موازنة: يُدخلها الاختبار."""
    from accounts import fiscal_service
    from core.roles import Role
    from tests.factories import UserFactory

    staff.revenue = UserFactory(username="revenue", role=Role.REVENUE_CLERK)
    staff.clerk2 = UserFactory(username="clerk2", role=Role.EXPENSE_CLERK)
    fiscal_service.set_go_live(staff.fm, time.today().replace(month=1, day=1))
    staff.clock = clock
    return staff


@pytest.fixture
def office(desk):
    """المكتب وموازنة السنة معتمدة بسقوف واسعة واحتياط صفر (R45): لا يقف سند عند الموازنة."""
    from tests.budgets.helpers import approved_budget

    approved_budget(desk)
    return desk
