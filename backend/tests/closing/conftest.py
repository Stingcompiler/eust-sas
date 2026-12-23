"""بيئة اختبارات الإقفال: مكتب السندات بساعته، والسيناريو المرجعي حتى مطابقة البنك."""

import pytest
from freezegun import freeze_time

from core import time
from core.roles import Role
from tests import scenario
from tests.closing import helpers
from tests.closing.helpers import noon
from tests.factories import UserFactory
from tests.vouchers.conftest import Clock, clock, desk, office  # noqa: F401


@pytest.fixture
def december(staff, chart):
    """السيناريو المرجعي حتى الخطوة هـ، في منتصف آخر شهر من السنة. مطابقته لم تُعتمد بعد."""
    middle = time.today().replace(month=12, day=15)
    with freeze_time(noon(middle)) as frozen:
        staff.clock = Clock(frozen)
        staff.revenue = UserFactory(username="revenue", role=Role.REVENUE_CLERK)
        scenario.go_live(staff)
        scenario.opening_entry(staff)
        scenario.budget(staff)
        scenario.step_a(staff)
        scenario.step_b(staff)
        scenario.step_d(staff)
        staff.rec, *_ = scenario.step_e(staff)
        staff.year = middle.year
        yield staff


@pytest.fixture
def college(december):
    """الكلية بعد الخطوة هـ ومطابقة آخر شهر معتمدة. الساعة ثاني يوم من السنة التالية."""
    helpers.cross(december)
    return december
