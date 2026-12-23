"""بيئة اختبارات التقارير: مكتب السندات، والسيناريو المرجعي بعد خطوته هـ."""

import datetime

import pytest
from freezegun import freeze_time

from core import time
from core.roles import Role
from tests import scenario
from tests.factories import UserFactory
from tests.vouchers.conftest import clock, desk, office  # noqa: F401


@pytest.fixture
def college(staff, chart):
    """الكلية بعد مطابقة البنك: أرقام الملحق كلها في الدفاتر. منتصف آخر شهر في السنة."""
    middle = time.today().replace(month=12, day=15)
    moment = datetime.datetime.combine(middle, datetime.time(9, 0), tzinfo=datetime.UTC)
    with freeze_time(moment):
        staff.revenue = UserFactory(username="revenue", role=Role.REVENUE_CLERK)
        scenario.go_live(staff)
        scenario.opening_entry(staff)
        scenario.budget(staff)
        staff.receipt = scenario.step_a(staff)
        staff.incentive, staff.prints, staff.remittance = scenario.step_b(staff)
        staff.salaries = scenario.step_d(staff)
        staff.rec, staff.deposit, staff.charge, _ = scenario.step_e(staff)
        yield staff
