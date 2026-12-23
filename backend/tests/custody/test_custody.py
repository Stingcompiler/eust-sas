"""الأمناء وحدودهم، الجرد المفاجئ، وقرار مسار التسوية (القسم 11)."""

from decimal import Decimal

import pytest
from django.db import InternalError, ProgrammingError, transaction

from accounts import payee_service
from core.models import AuditLog, FinancialPolicy
from custody import services as custody
from custody.models import Custodian, CustodyCount, PathDecision
from tests.custody.helpers import (
    ELECTRICITY,
    FUEL,
    custodian,
    draft_settlement,
    finish,
    held,
    issue,
    items,
    new_account,
    settle,
    submitted_issue,
    submitted_settlement,
    update,
)
from tests.factories import account
from tests.vouchers.flow import payee, refused, row
from vouchers import opening, services
from workflow.paths import FULL, MEDIUM

D = Decimal
pytestmark = pytest.mark.usefixtures("invariants_hold")


# ---------- الأمناء ----------


def test_custodian_needs_the_limits_permission(office):
    person = payee(office.clerk, "أمين", "STAFF")
    values = {
        "payee": person.pk,
        "account": account("11201").pk,
        "per_txn_limit": D("1000"),
        "allowed_items": items(FUEL),
    }
    for actor in (office.fm, office.vice, office.clerk, office.dean, office.treasurer):
        with refused("PERMISSION_DENIED"):
            custody.create_custodian(actor, **values)
    with refused("FINANCIAL_WRITE_DENIED"):
        custody.create_custodian(office.admin, **values)


def test_custodian_is_an_active_person_with_an_account_of_his_own(cashier):
    with refused("CUSTODY_ACCOUNT_TAKEN"):
        custodian(cashier, "أمين ثان")
    with refused("CUSTODY_ACCOUNT_INVALID"):
        custodian(cashier, "أمين ثان", on=account("11101"))
    free = new_account(cashier)
    with refused("CUSTODIAN_EXISTS"):
        custodian(cashier, on=free, payee=cashier.cashier.payee)
    with refused("CUSTODIAN_PAYEE_INVALID"):
        custodian(cashier, on=free, payee=payee(cashier.clerk, "مورّد", "SUPPLIER"))
    with refused("CUSTODY_LIMIT_INVALID"):
        custodian(cashier, "أمين ثان", on=free, limit=0)
    reserve = custody.BudgetItem.objects.get(is_reserve=True)
    with refused("CUSTODY_ITEM_INVALID"):
        update(cashier, cashier.cashier, allowed_items=[reserve.pk])
    with refused("CUSTODY_ITEMS_REQUIRED"):
        update(cashier, cashier.cashier, allowed_items=[])
    second = custodian(cashier, "أمين ثان", on=free)
    assert (second.ceiling, held(second)) == (D("0"), D("0"))


def test_ceiling_is_never_typed_after_golive(funded):
    row_ = funded.cashier
    with refused("CUSTODY_CEILING_BY_VOUCHER", 409):
        update(funded, row_, ceiling=D("9000000"))
    with refused("CUSTODY_CEILING_BY_VOUCHER", 409):
        custodian(funded, "أمين ثان", on=new_account(funded), ceiling=D("100"))
    # القيمة نفسها ليست تغييراً.
    assert update(funded, row_, ceiling=D("5000000")).ceiling == D("5000000")


def test_opening_custody_takes_its_ceiling_once(desk):
    """القسم 19.1، الخطوة 6: عهدة قائمة عند البدء رصيدها افتتاحي، وسقفها لا يقل عنه."""
    person = payee(desk.clerk, "أمين قائم", "STAFF")
    voucher = opening.save(
        desk.fm, [{"account": account("11201").pk, "amount": D("700"), "payee": person.pk}]
    )
    voucher = services.submit(desk.fm, voucher.pk)
    services.confirm(desk.auditor, voucher.pk, version=voucher.version)
    with refused("CUSTODY_CEILING_BELOW_BALANCE"):
        custodian(desk, payee=person, ceiling=D("699"))
    row_ = custodian(desk, payee=person)
    assert custody.opening_ceiling_allowed(row_)
    row_ = update(desk, row_, ceiling=D("1000"))
    assert (row_.ceiling, held(row_)) == (D("1000"), D("700"))
    with refused("CUSTODY_CEILING_BY_VOUCHER", 409):
        update(desk, row_, ceiling=D("2000"))


def test_closing_a_custody_needs_a_zero_balance_and_ends_its_ceiling(funded):
    row_ = funded.cashier
    with refused("CUSTODY_HAS_BALANCE", 409):
        update(funded, row_, is_active=False)
    settle(funded, row_, [(FUEL, 1000000)], returned=4000000)
    waiting = submitted_issue(funded, row_, 1000, ceiling=6000000)
    with refused("CUSTODY_HAS_VOUCHERS", 409):
        update(funded, row_, is_active=False)
    services.cancel(funded.clerk, waiting.pk)
    closed = update(funded, row_, is_active=False)
    assert (closed.is_active, closed.ceiling) == (False, D("0"))
    with refused("CUSTODIAN_INACTIVE"):
        draft_settlement(funded, row_, [(FUEL, 1)])
    # حسابه لأمين بعده، ولكل منهما رصيده باسمه.
    heir = custodian(funded, "الأمين الجديد")
    issue(funded, heir, 200, ceiling=200)
    assert (held(heir), held(row_)) == (D("200"), D("0"))
    with refused("CUSTODY_ACCOUNT_TAKEN"):
        update(funded, row_, is_active=True)


def test_account_is_fixed_once_the_custody_has_a_movement(cashier):
    free = new_account(cashier)
    moved = update(cashier, cashier.cashier, account=free.pk)
    assert moved.account == free
    issue(cashier, moved, 100, ceiling=100)
    with refused("CUSTODY_ACCOUNT_LOCKED", 409):
        update(cashier, moved, account=account("11201").pk)


def test_merging_a_duplicate_moves_its_custody(funded):
    target = payee(funded.clerk, "أمين العهدة نفسه", "STAFF")
    payee_service.merge_payees(funded.fm, funded.cashier.payee_id, target.pk)
    row_ = Custodian.objects.get(pk=funded.cashier.pk)
    assert row_.payee == target
    assert held(row_) == D("5000000")
    settle(funded, row_, [(FUEL, 1000000)])
    assert held(row_) == D("4000000")
    other = custodian(funded, "أمين ثان", on=new_account(funded))
    with refused("PAYEE_MERGE_CUSTODIANS", 409):
        payee_service.merge_payees(funded.fm, other.payee_id, target.pk)


# ---------- الجرد ----------


def _count(people, cash, receipts, **fields):
    return custody.record_count(
        people.auditor,
        custodian=people.cashier.pk,
        cash_counted=D(str(cash)),
        receipts_total=D(str(receipts)),
        **fields,
    )


def test_surprise_count_compares_cash_and_receipts_with_the_ledger(funded):
    even = _count(funded, 3000000, 2000000)
    assert (even.expected, even.difference) == (D("5000000"), D("0"))
    # تسوية قُدّمت ولم تُرحَّل: ما زالت في رصيده، وتُعرض للمراجع مع الفرق.
    submitted_settlement(funded, funded.cashier, [(FUEL, 1500000)])
    found = custody.preview_count(
        funded.auditor,
        custodian=funded.cashier.pk,
        cash_counted=D("3000000"),
        receipts_total=D("400000"),
    )
    assert (found.expected, found.difference) == (D("5000000"), D("-1600000"))
    assert (found.pending_settlements, found.note_required) == (D("1500000"), True)
    with refused("COUNT_NOTE_REQUIRED"):
        _count(funded, 3000000, 400000)
    short = _count(funded, 3000000, 400000, note="تسوية مقدَّمة ونقص 100,000")
    assert short.difference == D("-1600000")
    assert CustodyCount.objects.count() == 2
    for actor in (funded.fm, funded.vice, funded.dean, funded.treasurer, funded.clerk):
        with refused("PERMISSION_DENIED"):
            custody.record_count(
                actor, custodian=funded.cashier.pk, cash_counted=D("1"), receipts_total=D("0")
            )


@pytest.mark.parametrize("change", ["update", "delete"])
def test_count_is_never_changed(funded, change):
    count = _count(funded, 5000000, 0)
    rows = CustodyCount.objects.filter(pk=count.pk)
    with pytest.raises((InternalError, ProgrammingError)), transaction.atomic():
        rows.update(note="غيره") if change == "update" else rows.delete()


# ---------- المسار ----------


def _path() -> str:
    return FinancialPolicy.load().custody_settlement_path


def test_path_change_waits_for_the_dean(funded):
    """قبول المرحلة: اختيار الوكيل لا يسري قبل تأكيد العميد، ويسري على ما يُرسل بعده."""
    row_ = funded.cashier
    before = submitted_settlement(funded, row_, [(FUEL, 10)])
    decision = custody.request_path(funded.vice, chosen_path="FULL", note="مبالغ كبيرة")
    assert _path() == "MEDIUM"
    waiting = submitted_settlement(funded, row_, [(FUEL, 20)])
    assert tuple(services.current_snapshot(waiting)["route"]) == MEDIUM
    with refused("REQUEST_PENDING", 409):
        custody.request_path(funded.vice, chosen_path="FULL")
    for actor in (funded.vice, funded.fm, funded.auditor):
        with refused("PERMISSION_DENIED"):
            custody.decide_path(actor, decision.pk, confirm=True)

    custody.decide_path(funded.dean, decision.pk, confirm=True)
    assert _path() == "FULL"
    after = submitted_settlement(funded, row_, [(ELECTRICITY, 30)])
    assert (after.path, tuple(services.current_snapshot(after)["route"])) == ("FULL", FULL)
    # ما أُرسل قبله يكمل بمساره.
    before.refresh_from_db()
    assert before.path == "MEDIUM"
    paid = finish(funded, before)
    assert paid.steps.filter(version=paid.version).count() == len(MEDIUM)
    # وما أُرجع يُرسل من جديد بالمسار الساري.
    services.return_voucher(funded.fm, waiting.pk, reason="بيان ناقص", version=1)
    again = services.submit(funded.clerk, waiting.pk)
    assert tuple(services.current_snapshot(again)["route"]) == FULL
    # والاستعاضة بالمسار نفسه.
    refill = submitted_issue(funded, row_, 10, settlement=paid)
    assert refill.path == "FULL"
    with refused("REQUEST_NOT_PENDING", 409):
        custody.decide_path(funded.dean, decision.pk, confirm=True)


def test_path_change_can_be_refused(funded):
    for actor in (funded.dean, funded.fm, funded.clerk):
        with refused("PERMISSION_DENIED"):
            custody.request_path(actor, chosen_path="FULL")
    with refused("NO_CHANGE"):
        custody.request_path(funded.vice, chosen_path="MEDIUM")
    decision = custody.request_path(funded.vice, chosen_path="FULL")
    custody.decide_path(funded.dean, decision.pk, confirm=False, note="يبقى المتوسط")
    decision = PathDecision.objects.get(pk=decision.pk)
    assert (_path(), decision.status, decision.confirmed_by) == ("MEDIUM", "REJECTED", funded.dean)
    actions = AuditLog.objects.filter(object_type="PathDecision").order_by("id")
    assert list(actions.values_list("action", flat=True)) == [
        "CUSTODY_PATH_REQUESTED",
        "CUSTODY_PATH_REJECTED",
    ]
    assert custody.request_path(funded.vice, chosen_path="FULL").pk


def test_settlement_may_pay_an_individual_without_deductions(funded):
    """القسم 9.2: نوع السند أولاً. مدفوعات لأفراد من عهدة بلا استقطاع من المستفيد."""
    update(funded, funded.cashier, allowed_items=items(FUEL, "52201"))
    person = payee(funded.clerk, "عامل يومية", "OTHER")
    from tests.custody.helpers import settlement_body
    from tests.vouchers.flow import attach, entry_lines

    body = settlement_body(funded.cashier, [])
    body["lines"] = [row("52201", 1000, payee=person), row(FUEL, 500)]
    voucher = services.create_voucher(funded.clerk, body)
    attach(funded.clerk, voucher)
    paid = finish(funded, services.submit(funded.clerk, voucher.pk))
    assert entry_lines(paid) == [
        ("52201", D("1000"), D("0"), person.pk),
        (FUEL, D("500"), D("0"), None),
        ("54210", D("1"), D("0"), None),
        ("11201", D("0"), D("1500"), funded.cashier.payee_id),
        ("21105", D("0"), D("1"), None),
    ]
