"""الثابتان I9 و I10 (القسم 22.1): ما يتسلل إلى الجداول مباشرة يُكشف."""

from decimal import Decimal

import pytest
from django.db import IntegrityError, transaction

from core.invariants import check_all
from payroll.models import PayrollLine
from tests.factories import entry, line
from tests.payroll import helpers as pay
from tests.reversal import helpers
from tests.reversal.helpers import line_of
from tests.vouchers import flow
from vouchers.models import Recovery, ReversalLine, VoucherLine

D = Decimal
PRINTS, STATIONERY = "54201", "54202"


def _found() -> set[tuple[str, str]]:
    return {(row.invariant, row.subject) for row in check_all()}


def _purchase(people, amount):
    return flow.paid_payment(people, [flow.row(PRINTS, amount)], cash="11104")


def test_I9_fc_balance_at_zero_with_a_book_balance_is_reported(office):
    # دخلت 100 بسعر 500 وخرجت بسعر 400 بقيد مباشر: العملة صفر والدفتري 10,000.
    entry(
        office.fm,
        [line("11105", 50000, 0, fc_amount=D("100"), fx_rate=D("500")), ("21201", 0, 50000)],
    )
    assert check_all() == []
    entry(
        office.fm,
        [line("11105", 0, 40000, fc_amount=D("100"), fx_rate=D("400")), ("21201", 40000, 0)],
    )
    assert _found() == {("I9", "Account#11105")}


def test_I10_recovered_amount_that_differs_from_its_entries_is_reported(office):
    voucher = _purchase(office, 100000)
    target = line_of(voucher, PRINTS)
    helpers.recover(office, voucher, [(target, 30000)])
    assert check_all() == []
    subject = f"VoucherLine#{target.pk}"
    # المسجَّل على السطر لا يساوي سطور استرداده.
    VoucherLine.objects.filter(pk=target.pk).update(recovered_amount=D("20000"))
    assert _found() == {("I10", subject)}
    VoucherLine.objects.filter(pk=target.pk).update(recovered_amount=D("30000"))
    # استرداد ثانٍ للسطر نفسه أُدخل مباشرة بطلب مرحَّل آخر: عدد الطلبات يكشفه.
    other = _purchase(office, 700)
    second = helpers.recover(office, other)
    stray = ReversalLine.objects.get(request=second)
    ReversalLine.objects.filter(pk=stray.pk).update(voucher_line=target)
    assert ("I10", subject) in _found()
    assert "استُرد السطر أكثر من مرة." in {row.message for row in check_all()}
    ReversalLine.objects.filter(pk=stray.pk).update(voucher_line=stray.voucher_line)
    assert check_all() == []
    # والسطر الواحد لا يتكرر في طلبه: قيد في قاعدة البيانات.
    with pytest.raises(IntegrityError), transaction.atomic():
        ReversalLine.objects.create(request=stray.request, voucher_line=stray.voucher_line)


def test_I10_a_broken_reclassification_chain_is_reported(office):
    voucher = _purchase(office, 100000)
    target = line_of(voucher, PRINTS)
    subject = f"VoucherLine#{target.pk}"
    origin = target.origin_line
    # السطر الحامل تغيّر بلا إعادة تصنيف.
    other = line_of(_purchase(office, 500), PRINTS).origin_line
    VoucherLine.objects.filter(pk=target.pk).update(bearing_line=other)
    assert _found() == {("I10", subject)}
    VoucherLine.objects.filter(pk=target.pk).update(bearing_line=origin)

    helpers.reclassify(office, voucher, PRINTS, STATIONERY)
    assert check_all() == []
    target.refresh_from_db()
    bearing = target.bearing_line
    # العلامة لا توافق قيودها.
    VoucherLine.objects.filter(pk=target.pk).update(reclassified=False)
    assert _found() == {("I10", subject)}
    # الحامل ليس مدين إعادة التصنيف.
    VoucherLine.objects.filter(pk=target.pk).update(reclassified=True, bearing_line=origin)
    assert _found() == {("I10", subject)}
    VoucherLine.objects.filter(pk=target.pk).update(bearing_line=bearing)

    # استرداد بعدها يعكس الحامل: تبديل الحامل يكشفه.
    helpers.recover(office, voucher)
    assert check_all() == []
    VoucherLine.objects.filter(pk=target.pk).update(bearing_line=origin)
    assert _found() == {("I10", subject)}
    VoucherLine.objects.filter(pk=target.pk).update(bearing_line=bearing)
    assert check_all() == []
    # ما استُرد لا يتجاوز مبلغ السطر: قيد في قاعدة البيانات.
    with pytest.raises(IntegrityError), transaction.atomic():
        VoucherLine.objects.filter(pk=target.pk).update(recovered_amount=D("100001"))


def test_I10_payroll_recovery_state_must_match_its_posted_requests(office):
    ahmed, sara = pay.ahmed_and_sara(office)
    run = pay.paid_run(office)
    unit = run.lines.get(employee=ahmed)
    request = helpers.ask(office.payroll, run.voucher, "RECOVERED", employees=[unit.pk])
    helpers.finish(office, request)
    assert check_all() == []
    other = run.lines.get(employee=sara)
    # موظف عُلِّم معكوساً بلا طلب مرحَّل.
    PayrollLine.objects.filter(pk=other.pk).update(recovery=Recovery.RECOVERED)
    assert ("I10", f"PayrollLine#{other.pk}") in _found()
    PayrollLine.objects.filter(pk=other.pk).update(recovery=Recovery.NONE)
    # وموظف عُكس وعلامته ممحوّة.
    PayrollLine.objects.filter(pk=unit.pk).update(recovery=Recovery.NONE)
    assert ("I10", f"PayrollLine#{unit.pk}") in _found()
    PayrollLine.objects.filter(pk=unit.pk).update(recovery=Recovery.RECOVERED)
    assert check_all() == []
