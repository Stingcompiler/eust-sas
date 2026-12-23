"""الرقابة على الموازنة في مسار السند: التعليق عند التجاوز، الحجز، الصرف، والتنبيه المبكر (12.2، 12.3)."""

from decimal import Decimal

import pytest

from budgets import control
from budgets.models import Commitment, CommitmentKind, CommitmentStatus
from core import time
from core.errors import AppError
from core.models import Notification
from ledger.models import JournalEntry
from tests.budgets.helpers import (
    approved_budget,
    available,
    document,
    item,
    item_of,
    position,
    reserve_available,
    transfer,
)
from tests.factories import account
from tests.vouchers.flow import (
    advance,
    journal_body,
    paid_payment,
    refused,
    row,
    submitted_payment,
)
from vouchers import budget as voucher_budget
from vouchers import calc, services
from vouchers.drafts import from_data
from vouchers.models import VoucherStatus
from workflow.paths import Action, Station

D = Decimal
# 54201 مطبوعات على البند 2-17. الدمغة التي تتحملها الكلية على 2-40، وسقفه واسع.
PRINTS = "2-17"


def _at_auditor(people, amount, code="54201"):
    voucher = submitted_payment(people.clerk, [row(code, amount)])
    return advance(people, voucher, until=Station.INTERNAL_AUDITOR)


def _held(people, voucher) -> AppError:
    """المراجع يوافق فيُعلَّق السند: يعود الخطأ بمبلغ التجاوز."""
    with pytest.raises(AppError) as caught:
        services.approve(people.auditor, voucher.pk, version=voucher.version)
    assert caught.value.app_code == "BUDGET_EXCEEDED", caught.value.message
    assert caught.value.status_code == 409 and caught.value.details["held"] is True
    voucher.refresh_from_db()
    assert voucher.status == VoucherStatus.ON_HOLD_BUDGET
    assert voucher.current_station == Station.INTERNAL_AUDITOR
    return caught.value


def _overruns(error: AppError) -> list[tuple]:
    return [(o["item"]["code"], o["overrun"]) for o in error.details["overruns"]]


def _year():
    return control.year_of(time.today())


# ---------- R22: التعليق والمناقلة ----------


def test_R22_overrun_holds_the_voucher_until_a_reserve_transfer_covers_it(desk, invariants_hold):
    """سقف 5,000,000 صُرف منه 4,800,000: سند 500,000 يُعلَّق بتجاوز 300,000، ومناقلة 300,000 تمرره."""
    approved_budget(desk, {PRINTS: 5000000}, reserve=1000000)
    paid_payment(desk, [row("54201", 4800000)])
    assert available(PRINTS) == D("200000")

    voucher = _at_auditor(desk, 500000)
    entries = JournalEntry.objects.count()
    error = _held(desk, voucher)
    assert _overruns(error) == [(PRINTS, "300000.00")]
    hold = voucher.steps.get(action=Action.HOLD)
    assert (hold.station, hold.actor, hold.fiscal_year) == (
        Station.INTERNAL_AUDITOR,
        desk.auditor,
        _year(),
    )
    assert "300,000.00" in hold.reason
    # لا حجز ولا قيد لسند معلَّق، ولا يُصرف.
    assert not Commitment.objects.filter(voucher=voucher).exists()
    assert JournalEntry.objects.count() == entries
    with refused("VOUCHER_STATE", 409):
        services.pay(desk.treasurer, voucher.pk, version=voucher.version)
    # محاولة ثانية تعيد الرفض نفسه ولا تكرر خطوة التعليق.
    _held(desk, voucher)
    assert voucher.steps.filter(action=Action.HOLD).count() == 1
    preview = services.describe(voucher).computation.budget
    shown = {b["item"]["code"]: b for b in preview}[PRINTS]
    assert (shown["available"], shown["required"], shown["overrun"], shown["exceeds"]) == (
        D("200000"),
        D("500000"),
        D("300000"),
        True,
    )

    # مناقلة أقل من التجاوز لا تفرج عنه.
    transfer(desk, PRINTS, 100000, held_voucher_id=voucher.pk)
    voucher.refresh_from_db()
    assert voucher.status == VoucherStatus.ON_HOLD_BUDGET
    assert _overruns(_held(desk, voucher)) == [(PRINTS, "200000.00")]
    # المناقلة التي تغطيه تعيده قابلاً للموافقة.
    done = transfer(desk, PRINTS, 200000, held_voucher_id=voucher.pk)
    assert done.status == "EXECUTED"
    voucher.refresh_from_db()
    assert voucher.status == VoucherStatus.IN_APPROVAL
    release = voucher.steps.get(action=Action.RELEASE)
    assert (release.station, release.actor) == (Station.INTERNAL_AUDITOR, desk.auditor)
    assert (available(PRINTS), reserve_available()) == (D("500000"), D("700000"))

    voucher = services.approve(desk.auditor, voucher.pk, version=voucher.version)
    assert voucher.status == VoucherStatus.READY_TO_PAY
    assert available(PRINTS) == D("0")
    voucher = services.pay(desk.treasurer, voucher.pk, version=voucher.version)
    assert voucher.status == VoucherStatus.PAID
    row_now = position(PRINTS)
    assert (row_now.spent, row_now.committed, row_now.available) == (D("5300000"), D("0"), D("0"))


def test_R22_held_voucher_can_be_returned_or_passes_when_room_appears(desk):
    approved_budget(desk, {PRINTS: 1000})
    first = advance(desk, submitted_payment(desk.clerk, [row("54201", 800)]))
    second = _at_auditor(desk, 500)
    assert _overruns(_held(desk, second)) == [(PRINTS, "300.00")]
    # إرجاع السند الأول يحرر حجزه، فيتسع البند للثاني دون مناقلة.
    services.return_voucher(
        desk.treasurer, first.pk, reason="المستند غير مكتمل", version=first.version
    )
    freed = Commitment.objects.get(voucher=first, item=item(PRINTS))
    assert freed.status == CommitmentStatus.RELEASED
    second = services.approve(desk.auditor, second.pk, version=second.version)
    assert second.status == VoucherStatus.READY_TO_PAY
    assert [s.action for s in second.steps.filter(station=Station.INTERNAL_AUDITOR)] == [
        Action.HOLD,
        Action.RELEASE,
        Action.APPROVE,
    ]
    # سند معلَّق يُرجَع إلى مُعدّه كغيره.
    third = _at_auditor(desk, 900)
    _held(desk, third)
    returned = services.return_voucher(
        desk.auditor, third.pk, reason="يتجاوز البند", version=third.version
    )
    assert returned.status == VoucherStatus.RETURNED


# ---------- R47: المعادلة والحجز ----------


def test_R47_voucher_is_reserved_at_the_auditor_and_consumed_once_at_payment(desk, invariants_hold):
    """متاح 200,000: سند 150,000 يُحجز ثم يُصرف مرة واحدة، والمتاح بعده 50,000."""
    approved_budget(desk, {PRINTS: 200000})
    voucher = _at_auditor(desk, 150000)
    voucher = services.approve(desk.auditor, voucher.pk, version=voucher.version)
    held = Commitment.objects.get(voucher=voucher, item=item(PRINTS))
    assert (held.amount, held.kind, held.status, held.version, held.fiscal_year) == (
        D("150000"),
        CommitmentKind.NORMAL,
        CommitmentStatus.ACTIVE,
        voucher.version,
        _year(),
    )
    step = voucher.steps.get(station=Station.INTERNAL_AUDITOR, action=Action.APPROVE)
    assert step.fiscal_year == _year()
    assert {(r["item"]["code"], r["amount"]) for r in step.budget_distribution} == {
        (PRINTS, "150000.00"),
        ("2-40", "1.00"),
    }
    now = position(PRINTS)
    assert (now.spent, now.committed, now.available) == (D("0"), D("150000"), D("50000"))

    voucher = services.pay(desk.treasurer, voucher.pk, version=voucher.version)
    held.refresh_from_db()
    assert held.status == CommitmentStatus.CONSUMED
    now = position(PRINTS)
    assert (now.spent, now.committed, now.available) == (D("150000"), D("0"), D("50000"))
    # تكرار الصرف لا يغيّر شيئاً: الحجز استُهلك مرة واحدة.
    with refused("VOUCHER_STATE", 409):
        services.pay(desk.treasurer, voucher.pk, version=voucher.version)
    assert available(PRINTS) == D("50000")
    assert Commitment.objects.filter(voucher=voucher).count() == 2  # البند وبند الدمغة


def test_R47_lines_on_the_same_item_are_summed(desk):
    """متاح 200,000: سند بسطرين على البند نفسه، كل منهما 120,000، يُعلَّق بتجاوز 40,000."""
    approved_budget(desk, {PRINTS: 200000})
    voucher = submitted_payment(desk.clerk, [row("54201", 120000), row("54201", 120000)])
    voucher = advance(desk, voucher, until=Station.INTERNAL_AUDITOR)
    assert _overruns(_held(desk, voucher)) == [(PRINTS, "40000.00")]


def test_R47_cancelled_and_returned_vouchers_release_their_reservation(desk, invariants_hold):
    approved_budget(desk, {PRINTS: 1000})
    voucher = advance(desk, submitted_payment(desk.clerk, [row("54201", 600)]))
    assert available(PRINTS) == D("400")
    services.cancel(desk.clerk, voucher.pk)
    assert available(PRINTS) == D("1000")
    assert not Commitment.objects.filter(status=CommitmentStatus.ACTIVE).exists()


def test_R47_check_function_uses_the_net_effect_per_item(desk):
    """دالة الفحص وحدها: نقل 50,000 إلى بند متاحه صفر يُرفض، ونقلها بين حسابين على البند نفسه يمر."""
    full, other = item_of("54201"), item_of("54202")
    # حساب ثانٍ على بند المطبوعات، ليكون النقل داخل البند.
    twin = account("54203")
    twin.budget_item = full
    twin.save()
    approved_budget(desk, {full.code: 0})
    assert available(full.code) == D("0")

    def effect(lines):
        data = journal_body("YEAR_END_ADJUSTMENT", lines, effective_date=time.today())
        draft = from_data(data)
        entry = calc.compute(draft, on_date=time.today()).entry
        return voucher_budget.effect(draft, entry, time.today())

    across = effect([row("54201", debit=50000), row("54202", credit=50000)])
    assert across.amounts == {full.pk: D("50000"), other.pk: D("-50000")}
    found = control.check(across.year, across.amounts)
    assert [(o.item, o.amount) for o in found] == [(full, D("50000"))]

    within = effect([row("54201", debit=50000), row("54203", credit=50000)])
    assert within.amounts == {full.pk: D("0")}
    assert control.check(within.year, within.amounts) == []
    # سند لا يمس بنداً لا يُفحص.
    nothing = effect([row("11104", debit=10), row("11101", credit=10)])
    assert nothing.amounts == {} and control.check(nothing.year, nothing.amounts) == []


def test_R47_recheck_at_payment_releases_the_old_version_reservation(desk, invariants_hold):
    """D36 و R48: حسبة الصرف اختلفت، فتتحرر حجوزات النسخة القديمة ويحجز المراجع للجديدة."""
    from tests.vouchers.flow import revise

    approved_budget(desk, {PRINTS: 1000})
    voucher = advance(desk, submitted_payment(desk.clerk, [row("54201", 600)]))
    old_version = voucher.version
    revise(desk, "STAMP_PURCHASE", amount=D("5"))
    voucher = services.pay(desk.treasurer, voucher.pk, version=voucher.version)
    assert (voucher.version, voucher.status) == (old_version + 1, VoucherStatus.IN_APPROVAL)
    assert not Commitment.objects.filter(status=CommitmentStatus.ACTIVE).exists()
    assert available(PRINTS) == D("1000")
    voucher = advance(desk, voucher)
    live = Commitment.objects.filter(voucher=voucher, status=CommitmentStatus.ACTIVE)
    assert {(c.version, c.item.code, c.amount) for c in live} == {
        (voucher.version, PRINTS, D("600")),
        (voucher.version, "2-40", D("5")),
    }
    voucher = services.pay(desk.treasurer, voucher.pk, version=voucher.version)
    assert voucher.status == VoucherStatus.PAID
    assert (available(PRINTS), available("2-40")) == (D("400"), position("2-40").ceiling - 5)


# ---------- R57: حجز ما خرج ماله ----------


def test_R57_post_fact_commitment_creates_a_deficit_that_blocks_the_item(desk, invariants_hold):
    """بند متاحه 100,000 وتسوية عليه بـ 150,000: عجز 50,000 يوقف كل سند حتى يُغطّى."""
    approved_budget(desk, {PRINTS: 100000}, reserve=500000)
    prints = item(PRINTS)
    # مسار التسوية في المرحلة 8: الحجز يُنشأ هنا بالدالة نفسها التي يستدعيها الإرسال.
    owner = _at_auditor(desk, 150000)
    control.replace_post_fact(owner, _year(), {prints.pk: D("150000")})
    assert available(PRINTS) == D("-50000")

    # سند جديد على البند يتوقف، أياً كان مبلغه. والتسوية نفسها تقف عند المراجع.
    new = _at_auditor(desk, 10000)
    assert _overruns(_held(desk, new)) == [(PRINTS, "60000.00")]
    assert _overruns(_held(desk, owner)) == [(PRINTS, "50000.00")]
    assert "متاحه سالب" in owner.steps.get(action=Action.HOLD).reason
    # تسوية ثانية قبل المناقلة تجمع عجزها مع الأولى.
    second = _at_auditor(desk, 30000)
    control.replace_post_fact(second, _year(), {prints.pk: D("30000")})
    assert available(PRINTS) == D("-80000")
    control.release_post_fact(
        second, desk.clerk, reason="رُدّ النقد إلى الخزينة", attachment_id=document(desk.clerk)
    )
    assert available(PRINTS) == D("-50000")

    # مناقلة 50,000: المتاح صفر، والتسوية تمر بحجزها دون حجز ثانٍ.
    transfer(desk, PRINTS, 50000)
    assert available(PRINTS) == D("0")
    owner.refresh_from_db()
    new.refresh_from_db()
    assert owner.status == VoucherStatus.IN_APPROVAL
    assert new.status == VoucherStatus.ON_HOLD_BUDGET
    assert (
        control.check(_year(), {prints.pk: D("150000")}, control.own_active(owner, _year())) == []
    )
    owner = services.approve(desk.auditor, owner.pk, version=owner.version)
    live = Commitment.objects.filter(voucher=owner, item=prints)
    assert [(c.kind, c.status, c.amount) for c in live] == [
        (CommitmentKind.POST_FACT, CommitmentStatus.ACTIVE, D("150000"))
    ]
    # والسند الجديد ما زال مرفوضاً: 10,000 على متاح صفر.
    assert _overruns(_held(desk, new)) == [(PRINTS, "10000.00")]

    # عند ترحيلها: لا حجز نشط، الفعلي زاد 150,000، والمتاح صفر.
    owner = services.pay(desk.treasurer, owner.pk, version=owner.version)
    now = position(PRINTS)
    assert (now.spent, now.committed, now.available) == (D("150000"), D("0"), D("0"))
    assert not Commitment.objects.filter(voucher=owner, status=CommitmentStatus.ACTIVE).exists()


def test_R57_post_fact_commitment_survives_return_and_needs_proof_to_cancel(desk):
    approved_budget(desk, {PRINTS: 100000})
    prints = item(PRINTS)
    owner = _at_auditor(desk, 40000)
    control.replace_post_fact(owner, _year(), {prints.pk: D("40000")})
    assert available(PRINTS) == D("60000")
    # الإرجاع لا يحرر حجز ما خرج ماله.
    services.return_voucher(desk.auditor, owner.pk, reason="فاتورة ناقصة", version=owner.version)
    assert available(PRINTS) == D("60000")
    # إعادة التقديم تستبدله بحجز النسخة الجديدة بمبلغها، في معاملة واحدة.
    owner.refresh_from_db()
    owner.version += 1
    control.replace_post_fact(owner, _year(), {prints.pk: D("45000")})
    live = Commitment.objects.filter(voucher=owner, status=CommitmentStatus.ACTIVE)
    assert [(c.version, c.amount) for c in live] == [(owner.version, D("45000"))]
    assert available(PRINTS) == D("55000")
    owner.refresh_from_db()

    # الإلغاء يلزمه سبب ومرفق يثبت رد المبلغ.
    with refused("RELEASE_REASON_REQUIRED"):
        services.cancel(desk.clerk, owner.pk)
    with refused("ATTACHMENT_REQUIRED"):
        services.cancel(desk.clerk, owner.pk, reason="رُدّ النقد إلى العهدة")
    assert available(PRINTS) == D("55000")


def test_R57_post_fact_on_a_year_without_budget_waits_then_activates(desk):
    """القسم 15.5: حجز ينتظر موازنة سنته، ويصير نشطاً بخريطتها عند اعتمادها، فيظهر العجز فوراً."""
    from budgets import budget_service
    from tests.budgets.helpers import draft_budget

    draft_budget(desk, {PRINTS: 100})
    owner = submitted_payment(desk.clerk, [row("54201", 150)])
    control.replace_post_fact(owner, _year(), {item(PRINTS).pk: D("150")})
    held = Commitment.objects.get(voucher=owner)
    assert held.status == CommitmentStatus.PENDING_BUDGET
    budget_service.submit_budget(desk.vice, _year().year)
    budget_service.decide_budget(desk.dean, _year().year, confirm=True)
    live = Commitment.objects.filter(voucher=owner, status=CommitmentStatus.ACTIVE)
    assert {(c.item.code, c.amount, c.kind) for c in live} == {
        (PRINTS, D("150"), CommitmentKind.POST_FACT),
        ("2-40", D("1"), CommitmentKind.POST_FACT),
    }
    assert available(PRINTS) == D("-50")


# ---------- التنبيه المبكر ----------


def test_early_warning_is_sent_once_per_item(desk):
    """حين يبلغ الفعلي والحجوزات حد التنبيه من السقف الفعّال: الوكيل والمدير المالي والمراجع، مرة."""
    approved_budget(desk, {PRINTS: 1000})

    def warned():
        rows = Notification.objects.filter(kind="BUDGET_WARNING")
        return sorted(rows.values_list("user__username", flat=True))

    advance(desk, submitted_payment(desk.clerk, [row("54201", 700)]))
    assert warned() == []
    advance(desk, submitted_payment(desk.clerk, [row("54201", 100)]))
    assert warned() == ["auditor", "fm", "vice"]
    assert PRINTS in Notification.objects.filter(kind="BUDGET_WARNING").first().title
    paid_payment(desk, [row("54201", 150)])
    assert warned() == ["auditor", "fm", "vice"]
