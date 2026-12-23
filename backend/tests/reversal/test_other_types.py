"""عكس الأنواع الأخرى القابلة للعكس: العمولة البنكية وتسوية العهدة. وما لا يُعكس بطلب عكس."""

from decimal import Decimal

import pytest

from banking.models import ReconciliationStatus
from core.errors import AppError
from ledger import balances
from tests.banking import helpers as bank
from tests.banking.helpers import day
from tests.banking.test_fc import fc_payment, fc_receipt
from tests.custody.helpers import ELECTRICITY, FUEL, held, settle
from tests.factories import account
from tests.reversal import helpers
from tests.reversal.helpers import BANK, line_of
from tests.vouchers import flow
from vouchers.models import VoucherStatus

D = Decimal


def _refused(code: str):
    return pytest.raises(AppError, check=lambda error: error.app_code == code)


def test_R51_reversing_a_bank_charge_reopens_the_approved_reconciliation(office, invariants_hold):
    """عمولة ردّها البنك: دائن 54208 ومدين البنك بتاريخ الرد، ومطابقة شهره المعتمدة تعود مسودة."""
    office.clock.to(day(5, 20))
    bank.deposit(office, BANK, 1000000, day(5, 20))
    office.clock.to(day(6, 2))
    may = bank.open_month(office, BANK, 5)
    charge = bank.charge(office, may, 5500, day(5, 31))
    may = bank.approve(office, bank.fill(office, may, 994500))
    office.clock.to(day(7, 1))
    june = bank.reconciled(office, BANK, 6, 994500)
    assert (may.status, june.status) == ("APPROVED", "APPROVED")

    request = helpers.approved(office, helpers.ask(office.clerk, charge, "RECOVERED"))
    request = helpers.reversal.receive(
        office.treasurer, request.pk, version=request.version, received_on=day(6, 20)
    )
    assert helpers.entry_of(request) == [("54208", D("0"), D("5500")), (BANK, D("5500"), D("0"))]
    assert request.journal_entry.date == day(6, 20)
    assert balances.balance(account(BANK)) == D("1000000")
    charge.refresh_from_db()
    assert charge.status == VoucherStatus.REVERSED
    may.refresh_from_db()
    june.refresh_from_db()
    # حركة بتاريخ يونيو: مطابقته تعود مسودة، ومايو قبله لا يُمس.
    assert (may.status, june.status) == (
        ReconciliationStatus.APPROVED,
        ReconciliationStatus.DRAFT,
    )
    # العمولة لا تُعاد تصنيفها: حسابها وحده.
    other = bank.charge(office, bank.open_month(office, BANK, 7), 100, day(7, 1))
    with _refused("ACCOUNT_NOT_ALLOWED"):
        helpers.ask(office.clerk, other, "RECLASSIFY", target_account="54201")


def test_custody_settlement_line_is_recovered_without_touching_the_custody(funded, invariants_hold):
    """سطر من تسوية عهدة ردّ المورّد قيمته: دائن المصروف ومدين البنك. رصيد العهدة لا يتغير."""
    row = funded.cashier
    settled = settle(funded, row, [(ELECTRICITY, 1200000), (FUEL, 800000)])
    assert held(row) == D("3000000")
    stamp = balances.balance(account("21105"))

    first = helpers.recover(funded, settled, [(line_of(settled, FUEL), None)])
    assert helpers.entry_of(first) == [(FUEL, D("0"), D("800000")), (BANK, D("800000"), D("0"))]
    assert balances.balance(account("21105")) == stamp
    assert held(row) == D("3000000")
    settled.refresh_from_db()
    assert settled.status == VoucherStatus.PAID
    # السطر الأخير يعكس دمغة السند معه.
    second = helpers.charge_debtor(
        funded,
        settled,
        [(line_of(settled, ELECTRICITY), None)],
        debtor=flow.payee(funded.clerk, "شركة الكهرباء").pk,
    )
    assert helpers.entry_of(second) == [
        (ELECTRICITY, D("0"), D("1200000")),
        ("54210", D("0"), D("1")),
        ("21105", D("1"), D("0")),
        ("11303", D("1200000"), D("0")),
    ]
    assert balances.balance(account("21105")) == stamp - 1
    assert held(row) == D("3000000")
    settled.refresh_from_db()
    assert settled.status == VoucherStatus.REVERSED


def test_vouchers_outside_the_reversal_request_are_refused(funded):
    office = funded
    # سندات العملة الأجنبية: عكسها بسعر خروجها ليس في هذا الطلب.
    fc_receipt(office, 1000, 570)
    paid = fc_payment(office, 200, 600)
    with _refused("REVERSAL_FC_NOT_SUPPORTED"):
        helpers.ask(office.clerk, paid, "RECOVERED")
    # صرف العهدة والتحويل والسلفة حركات داخلية أو ذمم: لا تُعكس بطلب عكس.
    from vouchers.models import Voucher

    issued = Voucher.objects.get(type="CUSTODY_ISSUE")
    with _refused("REVERSAL_TYPE_NOT_ALLOWED"):
        helpers.ask(office.clerk, issued, "RECOVERED")
