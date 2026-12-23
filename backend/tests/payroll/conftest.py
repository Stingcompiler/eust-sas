"""بيئة اختبارات المرتبات: مكتب السندات نفسه بساعته وموازنته الواسعة، ومثال القسم 10.5."""

import pytest

from tests.payroll import helpers
from tests.vouchers.conftest import clock, desk, office  # noqa: F401


@pytest.fixture
def pair(office):  # noqa: F811
    """أحمد وسارة بهيكليهما من أول الشهر الجاري."""
    office.ahmed, office.sara = helpers.ahmed_and_sara(office)
    return office
