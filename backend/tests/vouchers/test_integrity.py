"""ما تحرسه قاعدة البيانات والثوابت: R20 بقيد، النسخ والخطوات للإضافة فقط (R48، R63)، I2 و I8."""

import pytest
from django.db import connections, transaction
from django.db.utils import IntegrityError, ProgrammingError

from core import time
from core.invariants import check_all
from ledger.models import Sequence
from tests.custody.helpers import custodian
from tests.factories import entry, line
from tests.vouchers.flow import (
    advance,
    draft_payment,
    paid_payment,
    payee,
    payment_body,
    receipt,
    row,
    submitted_payment,
)
from vouchers import services
from vouchers.models import Voucher, VoucherStatus, VoucherVersion
from workflow.models import ApprovalStep


def _rejected(statement: str, params, error=ProgrammingError) -> str:
    with pytest.raises(error) as caught, transaction.atomic(), connections["default"].cursor() as c:
        c.execute(statement, params)
    return str(caught.value)


def test_R20_database_refuses_a_number_or_an_entry_on_a_voucher_not_posted(office):
    draft = draft_payment(office.clerk)
    waiting = advance(office, submitted_payment(office.clerk))
    paid = paid_payment(office)
    year = paid.fiscal_year
    for voucher in (draft, waiting):
        for change in (
            {"number": 7, "fiscal_year": year},
            {"journal_entry": paid.journal_entry},
            {"status": VoucherStatus.PAID},
        ):
            with pytest.raises(IntegrityError), transaction.atomic():
                Voucher.objects.filter(pk=voucher.pk).update(**change)
    # ورقم مكرر في السلسلة نفسها مرفوض.
    other = paid_payment(office)
    with pytest.raises(IntegrityError), transaction.atomic():
        Voucher.objects.filter(pk=other.pk).update(number=paid.number)
    with pytest.raises(IntegrityError), transaction.atomic():
        Voucher.objects.filter(pk=other.pk).update(payment_order_no=paid.payment_order_no)
    # مرجع المستند الورقي حقل مستقل، ليس رقم الترحيل.
    saved = services.create_voucher(office.clerk, payment_body(paper_ref="ورقي-88"))
    assert (saved.paper_ref, saved.number) == ("ورقي-88", None)


def test_R48_frozen_version_and_approval_steps_are_append_only_for_the_runtime_role(office):
    voucher = submitted_payment(office.clerk)
    version = VoucherVersion.objects.get(voucher=voucher)
    step = ApprovalStep.objects.get(voucher=voucher)
    for statement, row_id in (
        ("UPDATE vouchers_voucherversion SET sha256 = 'x' WHERE id = %s", version.pk),
        ("UPDATE vouchers_voucherversion SET snapshot = '{}' WHERE id = %s", version.pk),
        ("DELETE FROM vouchers_voucherversion WHERE id = %s", version.pk),
        ("UPDATE workflow_approvalstep SET actor_id = actor_id WHERE id = %s", step.pk),
        ("UPDATE workflow_approvalstep SET action = 'APPROVE' WHERE id = %s", step.pk),
        ("DELETE FROM workflow_approvalstep WHERE id = %s", step.pk),
    ):
        assert "permission denied" in _rejected(statement, [row_id])
    # ومحفّز يرفضهما من أي دور، حتى مالك الجداول.
    with connections["default"].cursor() as cursor:
        cursor.execute(
            "SELECT tgname FROM pg_trigger WHERE tgname IN (%s, %s)",
            ["vouchers_voucherversion_append_only", "workflow_approvalstep_append_only"],
        )
        assert len(cursor.fetchall()) == 2
    # تعديل السند بعد إرجاعه لا يمس نسخته المثبَّتة.
    services.return_voucher(office.vice, voucher.pk, reason="يلزمه تصحيح", version=1)
    services.update_voucher(office.clerk, voucher.pk, payment_body([row("54201", 5)]))
    version.refresh_from_db()
    assert version.snapshot["totals"]["net"] == "1000.00"


def test_I2_voucher_and_payment_order_series_are_contiguous_and_breaks_are_reported(office):
    first = paid_payment(office)
    second = paid_payment(office)
    receipt(office)
    year = time.today().year
    assert (first.number, second.number) == (1, 2)
    assert dict(
        Sequence.objects.exclude(key__startswith="JE-").values_list("key", "last_value")
    ) == {
        f"PAY-{year}": 2,
        f"PO-{year}": 2,
        f"REC-{year}": 1,
    }
    assert check_all() == []

    Voucher.objects.filter(pk=second.pk).update(number=5)
    found = {(v.invariant, v.subject) for v in check_all()}
    assert ("I2", f"PAY-{year}") in found
    Voucher.objects.filter(pk=second.pk).update(number=2, payment_order_no=9)
    assert {(v.invariant, v.subject) for v in check_all()} == {("I2", f"PO-{year}")}
    Voucher.objects.filter(pk=second.pk).update(payment_order_no=2)
    # سلسلة تقدّمت بلا سند: رقم ضاع.
    Sequence.objects.filter(key=f"REC-{year}").update(last_value=3)
    assert {(v.invariant, v.subject) for v in check_all()} == {("I2", f"REC-{year}")}


def test_I2_refused_pay_takes_no_number_and_leaves_no_gap(office):
    """رفض الصرف بعد اكتمال الاعتماد لا يستهلك رقماً: الرقم آخر ما يؤخذ في المعاملة."""
    owner = payee(office.clerk, "مودع")
    receipt(office, [row("21102", 100, payee=owner)])
    one = advance(office, submitted_payment(office.clerk, [row("21102", 80, payee=owner)]))
    two = advance(office, submitted_payment(office.clerk, [row("21102", 80, payee=owner)]))
    services.pay(office.treasurer, two.pk, version=1)
    with pytest.raises(Exception, match="أكبر من رصيد"):
        services.pay(office.treasurer, one.pk, version=1)
    third = paid_payment(office)
    assert third.number == 2
    assert check_all() == []


def test_I8_custody_with_a_credit_balance_is_reported(office):
    """حساب العهدة يدخل الثابت بنوعه لا برمزه: أمين رصيده دائن صرف أكثر من عهدته."""
    held = custodian(office)
    assert check_all() == []
    entry(
        office.fm,
        [line("11104", 40, 0), line(held.account.code, 0, 40, payee=held.payee)],
    )
    found = {(v.invariant, v.subject) for v in check_all()}
    assert found == {("I8", f"Payee#{held.payee_id}@{held.account.code}")}


def test_I8_payee_balance_against_its_nature_is_reported(office):
    owner = payee(office.clerk, "مودع")
    debtor = payee(office.clerk, "صاحب سلفة")
    receipt(office, [row("21102", 100, payee=owner)])
    assert check_all() == []
    # قيد خام يتجاوز الخدمات: رصيد مدين لمودع، ودائن لصاحب سلفة.
    entry(office.fm, [line("21102", 150, 0, payee=owner), line("11104", 0, 150)])
    entry(office.fm, [line("11104", 40, 0), line("11301", 0, 40, payee=debtor)])
    found = {(v.invariant, v.subject) for v in check_all()}
    assert found == {
        ("I8", f"Payee#{owner.pk}@21102"),
        ("I8", f"Payee#{debtor.pk}@11301"),
        # ولا أقساط تقابل هذا الرصيد.
        ("I6", f"Payee#{debtor.pk}@11301"),
    }
