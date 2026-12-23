"""بيئة اختبارات العهد: مكتب السندات نفسه بساعته وموازنته الواسعة."""

import pytest

from tests.custody import helpers
from tests.vouchers.conftest import clock, desk, office  # noqa: F401


@pytest.fixture
def cashier(office):  # noqa: F811
    """المكتب وفيه أمين عهدة مسجَّل بلا عهدة بعد: الكهرباء والوقود، وسقف العملية 1,500,000."""
    office.cashier = helpers.custodian(office)
    return office


@pytest.fixture
def funded(cashier):
    """عهدة 5,000,000 صُرفت بمحطاتها السبع."""
    helpers.issue(cashier, cashier.cashier, 5000000, ceiling=5000000)
    cashier.cashier.refresh_from_db()
    return cashier
