"""I4 و I5 (القسم 22.1، R61): الفحص يكشف ما تسلل رغم الكود."""

from decimal import Decimal

from budgets.models import Commitment, CommitmentStatus
from core.invariants import check_all
from tests.budgets.helpers import approved_budget, item, transfer
from tests.factories import entry
from tests.vouchers.flow import advance, paid_payment, row, submitted_payment
from vouchers import services

D = Decimal
PRINTS = "2-17"


def _broken() -> list[str]:
    return [violation.invariant for violation in check_all()]


def test_I4_reserve_account_must_equal_the_reserve_available(desk):
    approved_budget(desk, {PRINTS: 1000}, reserve=5000)
    transfer(desk, PRINTS, 400)
    assert check_all() == []
    # قيد على حساب الاحتياطي بلا مناقلة ولا اعتماد إضافي: الرصيد يفارق المتاح.
    entry(desk.fm, [("31103", 100, 0), ("31102", 0, 100)], source="RESERVE_RELEASE")
    found = check_all()
    assert [v.invariant for v in found] == ["I4"]
    assert "4,500.00" in found[0].message and "4,600.00" in found[0].message


def test_I5_no_live_commitment_for_a_finished_voucher_or_an_old_version(desk):
    approved_budget(desk, {PRINTS: 100000})
    paid = paid_payment(desk, [row("54201", 500)])
    waiting = advance(desk, submitted_payment(desk.clerk, [row("54201", 700)]))
    assert check_all() == []

    # حجز سند رُحّل عاد نشطاً.
    spent = Commitment.objects.get(voucher=paid, item=item(PRINTS))
    Commitment.objects.filter(pk=spent.pk).update(status=CommitmentStatus.ACTIVE)
    assert _broken() == ["I5"]
    Commitment.objects.filter(pk=spent.pk).update(status=CommitmentStatus.CONSUMED)

    # حجزان قائمان للسند على البند والسنة نفسيهما، أحدهما لنسخة غير الحالية.
    live = Commitment.objects.get(voucher=waiting, item=item(PRINTS))
    Commitment.objects.create(
        voucher=waiting,
        version=waiting.version + 1,
        item=live.item,
        fiscal_year=live.fiscal_year,
        amount=D("700"),
    )
    assert _broken() == ["I5", "I5"]
    Commitment.objects.filter(voucher=waiting, version=waiting.version + 1).delete()

    # حجز سند أُلغي.
    services.cancel(desk.clerk, waiting.pk)
    assert check_all() == []
    Commitment.objects.filter(pk=live.pk).update(status=CommitmentStatus.ACTIVE)
    assert _broken() == ["I5"]
