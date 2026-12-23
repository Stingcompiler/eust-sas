"""الموازنة السنوية: إدخال الوكيل، تأكيد العميد، خريطة الحسابات، وما قبل بدء التشغيل (القسم 12.1)."""

from decimal import Decimal

import pytest

from accounts import fiscal_service
from accounts.models import Account
from budgets import budget_service, mapping
from budgets.models import BudgetAccountMap, BudgetStatus, Commitment, CommitmentStatus
from core import time
from core.errors import AppError
from core.invariants import check_all
from ledger import balances
from ledger.models import JournalEntry
from tests.budgets.helpers import (
    approved_budget,
    available,
    document,
    draft_budget,
    item,
    item_of,
    lines,
    position,
    reserve_available,
    reserve_item,
)
from tests.factories import account
from tests.vouchers.flow import (
    advance,
    attach,
    paid_payment,
    receipt,
    refused,
    row,
    submitted_payment,
)
from vouchers import opening, services
from vouchers.models import VoucherStatus
from workflow.paths import Action, Station

D = Decimal


def _year() -> int:
    return time.today().year


def _unlink(code: str) -> None:
    Account.objects.filter(code=code).update(budget_item=None)


# ---------- الإدخال والتأكيد ----------


def test_budget_is_entered_by_the_vice_dean_and_confirmed_by_the_dean(desk):
    for other in (desk.dean, desk.fm, desk.auditor, desk.clerk, desk.admin):
        with pytest.raises(AppError) as caught:
            budget_service.create_budget(other, _year())
        assert caught.value.status_code == 403
    budget = draft_budget(desk, {"2-17": 5000})
    assert budget.status == BudgetStatus.DRAFT
    assert budget.lines.get(item=item("2-17")).ceiling == D("5000")

    budget_service.submit_budget(desk.vice, _year())
    # عند العميد: لا يعدّلها الوكيل، ولا يؤكدها غير العميد.
    with refused("BUDGET_LOCKED", 409):
        budget_service.save_budget(desk.vice, _year(), lines=lines({"2-17": 9000}))
    for other in (desk.vice, desk.fm, desk.auditor):
        with pytest.raises(AppError) as caught:
            budget_service.decide_budget(other, _year(), confirm=True)
        assert caught.value.status_code == 403

    # العميد يعيدها بملاحظة، فتعود مسودة يصحّحها الوكيل.
    with refused("NOTE_REQUIRED"):
        budget_service.decide_budget(desk.dean, _year(), confirm=False)
    returned = budget_service.decide_budget(
        desk.dean, _year(), confirm=False, note="سقف المطبوعات أقل من المقرر"
    )
    assert (returned.status, returned.note) == (BudgetStatus.DRAFT, "سقف المطبوعات أقل من المقرر")
    budget_service.save_budget(desk.vice, _year(), lines=lines({"2-17": 9000}))
    budget_service.submit_budget(desk.vice, _year())
    approved = budget_service.decide_budget(desk.dean, _year(), confirm=True)
    assert (approved.status, approved.confirmed_by) == (BudgetStatus.APPROVED, desk.dean)
    assert available("2-17") == D("9000")
    with refused("REQUEST_NOT_PENDING", 409):
        budget_service.decide_budget(desk.dean, _year(), confirm=True)


def test_budget_needs_its_document_and_one_budget_per_year(desk):
    budget_service.create_budget(desk.vice, _year())
    with refused("BUDGET_EXISTS", 409):
        budget_service.create_budget(desk.vice, _year())
    budget_service.save_budget(desk.vice, _year(), lines=lines())
    with refused("BUDGET_DOCUMENT_REQUIRED", 409):
        budget_service.submit_budget(desk.vice, _year())
    budget_service.save_budget(desk.vice, _year(), document_id=document(desk.vice))
    assert budget_service.submit_budget(desk.vice, _year()).status == BudgetStatus.PENDING_DEAN


def test_R23_no_ceiling_changes_after_approval(desk):
    """بعد الاعتماد لا يُعدَّل سقف: الطريق الوحيد لزيادة بند مناقلة من الاحتياط."""
    approved_budget(desk, {"2-17": 5000}, reserve=1000)
    with refused("BUDGET_LOCKED", 409):
        budget_service.save_budget(desk.vice, _year(), lines=lines({"2-17": 6000}))
    with refused("BUDGET_LOCKED", 409):
        budget_service.submit_budget(desk.vice, _year())
    assert available("2-17") == D("5000")


def test_R25_budget_is_not_approved_while_an_account_is_unlinked(desk):
    draft_budget(desk)
    _unlink("54202")
    with refused("BUDGET_UNLINKED_ACCOUNTS", 409) as caught:
        budget_service.submit_budget(desk.vice, _year())
    assert caught.value.details["blockers"][0]["accounts"] == ["54202"]

    # الإعفاء يكمل الربط: الحساب المعفى لا يدخل الخريطة.
    Account.objects.filter(code="54202").update(budget_exempt=True)
    budget_service.submit_budget(desk.vice, _year())
    # حساب فُكّ ربطه بعد الإرسال: العميد لا يعتمد حتى يُربط.
    linked = item_of("54203")
    _unlink("54203")
    with refused("BUDGET_UNLINKED_ACCOUNTS", 409):
        budget_service.decide_budget(desk.dean, _year(), confirm=True)
    Account.objects.filter(code="54203").update(budget_item=linked)
    budget = budget_service.decide_budget(desk.dean, _year(), confirm=True)
    assert budget.status == BudgetStatus.APPROVED
    mapped = dict(budget.account_map.values_list("account__code", "item__code"))
    assert "54202" not in mapped and mapped["54203"] == linked.code


def test_R45_no_reservation_or_payment_before_the_years_budget_is_approved(desk):
    voucher = advance(desk, submitted_payment(desk.clerk), until=Station.INTERNAL_AUDITOR)
    with refused("BUDGET_NOT_APPROVED", 409):
        services.approve(desk.auditor, voucher.pk, version=voucher.version)
    voucher.refresh_from_db()
    # السند ينتظر عند المراجع بلا حجز ولا تعليق.
    assert (voucher.status, voucher.current_station) == (
        VoucherStatus.IN_APPROVAL,
        Station.INTERNAL_AUDITOR,
    )
    assert not Commitment.objects.exists()
    assert not voucher.steps.filter(action=Action.HOLD).exists()
    # سند لا يمس بنداً يمر بلا موازنة.
    assert receipt(desk).status == VoucherStatus.PAID

    # موازنة أُدخلت ولم يؤكدها العميد ليست معتمدة.
    draft_budget(desk)
    budget_service.submit_budget(desk.vice, _year())
    with refused("BUDGET_NOT_APPROVED", 409):
        services.approve(desk.auditor, voucher.pk, version=voucher.version)
    budget_service.decide_budget(desk.dean, _year(), confirm=True)
    voucher = services.approve(desk.auditor, voucher.pk, version=voucher.version)
    assert voucher.status == VoucherStatus.READY_TO_PAY
    assert Commitment.objects.filter(voucher=voucher, status=CommitmentStatus.ACTIVE).exists()
    assert services.pay(desk.treasurer, voucher.pk, version=voucher.version).status == "PAID"


# ---------- قيد تخصيص الاحتياط ----------


def test_R53_zero_reserve_generates_no_earmark_entry(desk, invariants_hold):
    budget = approved_budget(desk, reserve=0)
    assert budget.earmark_entry is None
    assert not JournalEntry.objects.exists()
    assert reserve_available() == D("0")


def test_reserve_earmark_entry_is_posted_when_the_budget_is_approved(desk, invariants_hold):
    budget = approved_budget(desk, reserve=250000)
    entry = budget.earmark_entry
    assert (entry.source, entry.date) == ("RESERVE_EARMARK", time.today())
    assert [
        (line.account.code, line.debit, line.credit, line.budget_item_id)
        for line in entry.lines.select_related("account").order_by("line_no")
    ] == [("31102", D("250000"), D("0"), None), ("31103", D("0"), D("250000"), None)]
    assert balances.balance(account("31103")) == reserve_available() == D("250000")
    # الاحتياط لا يُصرف منه: لا يُحسب له فعلي ولا يُربط به حساب.
    assert position(reserve_item().code).spent == D("0")
    assert not Account.objects.filter(budget_item=reserve_item()).exists()


# ---------- الخريطة (R49) ----------


def test_R49_remapping_an_account_takes_effect_in_next_years_budget_only(desk, invariants_hold):
    budget = approved_budget(desk)
    old, new = item_of("54202"), item_of("54201")
    assert old != new
    paid_payment(desk, [row("54202", 700)])
    waiting = advance(desk, submitted_payment(desk.clerk, [row("54202", 300)]))
    assert waiting.status == VoucherStatus.READY_TO_PAY
    held = Commitment.objects.get(voucher=waiting, item=old)
    spent = position(old.code).spent
    assert (spent, position(old.code).committed) == (D("700"), D("300"))

    # الوكيل يغيّر ربط الحساب: خريطة السنة الجارية المعتمدة لا تتغير.
    target = account("54202")
    target.budget_item = new
    target.save()
    mapping.account_changed(target)
    assert BudgetAccountMap.objects.get(budget=budget, account=target).item == old
    assert mapping.item_for(target, budget.fiscal_year) == old
    assert (position(old.code).spent, position(old.code).committed) == (D("700"), D("300"))
    held.refresh_from_db()
    assert (held.item, held.status) == (old, CommitmentStatus.ACTIVE)
    # سند جديد في السنة نفسها يُحمَّل على البند القديم، والسند المنتظر يُصرف عليه بحجزه.
    paid_payment(desk, [row("54202", 50)])
    waiting = services.pay(desk.treasurer, waiting.pk, version=waiting.version)
    assert position(old.code).spent == D("1050")
    lines_items = set(
        waiting.journal_entry.lines.filter(account=target).values_list("budget_item", flat=True)
    )
    assert lines_items == {old.pk}

    # موازنة السنة التالية تُنسخ خريطتها من الربط الحالي.
    following = fiscal_service.create_next_year(desk.fm)
    next_budget = draft_budget(desk, year=following.year)
    assert BudgetAccountMap.objects.get(budget=next_budget, account=target).item == new
    # وتتبع الربط حتى اعتمادها.
    target.budget_item = old
    target.save()
    mapping.account_changed(target)
    assert BudgetAccountMap.objects.get(budget=next_budget, account=target).item == old
    assert BudgetAccountMap.objects.get(budget=budget, account=target).item == old


def test_R49_account_added_after_approval_joins_the_approved_map(desk):
    budget = approved_budget(desk)
    # حساب لم يكن في الخريطة (كان معفى) يُربط بعد الاعتماد: يُضاف، ولا يُغيَّر ربط قائم.
    target = account("54211")
    assert not BudgetAccountMap.objects.filter(budget=budget, account=target).exists()
    target.budget_exempt, target.budget_item = False, item_of("54201")
    target.save()
    mapping.account_changed(target)
    assert BudgetAccountMap.objects.get(budget=budget, account=target).item == item_of("54201")
    target.budget_item = item_of("54202")
    target.save()
    mapping.account_changed(target)
    assert BudgetAccountMap.objects.get(budget=budget, account=target).item == item_of("54201")


# ---------- البدء وسط السنة ----------


@pytest.fixture
def midyear(clock, staff, chart):
    """بدء التشغيل أول الشهر الجاري، وسط السنة."""
    fiscal_service.set_go_live(staff.fm, time.today().replace(day=1))
    return staff


def _opening_asset(code: str, amount: str) -> dict:
    card = {"description": "أجهزة قائمة", "cost": D(amount)}
    return {"account": account(code).pk, "amount": D(amount), "assets": [card]}


def test_pre_golive_actual_reduces_available_and_opening_assets_do_not(midyear, invariants_hold):
    """افتتاح 12101 بـ 1,000,000، وما صُرف قبل البدء على بنده 100,000 من سقف 300,000."""
    voucher = opening.save(midyear.fm, [_opening_asset("12101", "1000000")])
    attach(midyear.fm, voucher)
    voucher = services.submit(midyear.fm, voucher.pk)
    services.confirm(midyear.auditor, voucher.pk, version=voucher.version)
    code = item_of("12101").code
    approved_budget(midyear, {code: 300000}, before={code: 100000})
    assert available(code) == D("200000")
    assert position(code).spent == D("100000")
    assert balances.balance(account("12101")) == D("1000000")


def test_pre_golive_transfer_moves_from_reserve_to_item_once(midyear, invariants_hold):
    """مناقلة 50,000 سبقت البدء: الاحتياط ينقص 50,000 والبند يزيد 50,000، مرة واحدة."""
    reserve = reserve_item().code
    budget = approved_budget(
        midyear, {"2-17": 200000}, reserve=80000, moved={"2-17": 50000, reserve: 50000}
    )
    assert available("2-17") == D("250000")
    assert reserve_available() == D("30000")
    # قيد التخصيص بما بقي في الاحتياط، فرصيد 31103 يطابق متاحه (I4).
    assert budget.earmark_entry.lines.get(account__code="31103").credit == D("30000")
    assert balances.balance(account("31103")) == D("30000")
    assert check_all() == []


def test_pre_golive_amounts_must_be_consistent(midyear):
    reserve = reserve_item().code
    draft_budget(midyear, {"2-17": 200000}, reserve=80000, moved={"2-17": 50000})
    with refused("PRE_GOLIVE_TRANSFER_MISMATCH", 409):
        budget_service.submit_budget(midyear.vice, _year())
    rows = lines({"2-17": 200000}, reserve=40000, moved={"2-17": 50000, reserve: 50000})
    budget_service.save_budget(midyear.vice, _year(), lines=rows)
    with refused("RESERVE_OVERDRAWN", 409):
        budget_service.submit_budget(midyear.vice, _year())
    with refused("RESERVE_NOT_SPENDABLE"):
        budget_service.save_budget(
            midyear.vice, _year(), lines=lines(reserve=40000, before={reserve: 10})
        )


def test_pre_golive_amounts_are_refused_when_the_system_started_with_the_year(desk):
    budget_service.create_budget(desk.vice, _year())
    with refused("PRE_GOLIVE_NOT_ALLOWED"):
        budget_service.save_budget(desk.vice, _year(), lines=lines(before={"2-17": 100}))
