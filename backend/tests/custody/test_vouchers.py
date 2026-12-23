"""صرف العهدة وتسويتها واستعاضتها (القسم 11): R12 و R43 والسقف والقيود."""

from decimal import Decimal

import pytest

from budgets.models import Commitment, CommitmentKind, CommitmentStatus
from core import time
from custody import standing
from custody.models import Custodian
from ledger.models import JournalEntry
from tests.custody.helpers import (
    ELECTRICITY,
    FUEL,
    PRINTS,
    custodian,
    draft_settlement,
    finish,
    held,
    issue,
    issue_body,
    new_account,
    settle,
    settlement_body,
    submitted_issue,
    submitted_settlement,
    update,
)
from tests.factories import account
from tests.vouchers.flow import advance, attach, entry_lines, payee, refused, row
from vouchers import services
from vouchers.models import LineKind, VoucherStatus, VoucherType
from workflow.paths import FULL, MEDIUM, Station

D = Decimal
pytestmark = pytest.mark.usefixtures("invariants_hold")


def _ceiling(row) -> Decimal:
    return Custodian.objects.get(pk=row.pk).ceiling


# ---------- الدورة كاملة ----------


def test_custody_of_5000000_settled_by_2000000_leaves_3000000(cashier):
    """قبول المرحلة: عهدة بالمحطات السبع، تسوية بدمغة واحدة على الكلية، ورصيد 3,000,000."""
    row_ = cashier.cashier
    voucher = submitted_issue(cashier, row_, 5000000, ceiling=5000000)
    assert tuple(services.current_snapshot(voucher)["route"]) == FULL
    voucher = advance(cashier, voucher)
    # السقف أثر للصرف: لا يتغير بالموافقات.
    assert (_ceiling(row_), held(row_)) == (D("0"), D("0"))
    issued = services.pay(cashier.treasurer, voucher.pk, version=voucher.version)
    person = row_.payee_id
    assert entry_lines(issued) == [
        ("11201", D("5000000"), D("0"), person),
        ("11104", D("0"), D("5000000"), None),
    ]
    assert (_ceiling(row_), held(row_)) == (D("5000000"), D("5000000"))
    # حركة داخلية: بلا دمغة ولا أثر على الموازنة.
    assert not issued.lines.exclude(kind=LineKind.NORMAL).exists()
    assert not Commitment.objects.filter(voucher=issued).exists()

    settled = settle(cashier, row_, [(ELECTRICITY, 1200000), (FUEL, 800000)])
    assert tuple(services.current_snapshot(settled)["route"]) == MEDIUM
    assert entry_lines(settled) == [
        (ELECTRICITY, D("1200000"), D("0"), None),
        (FUEL, D("800000"), D("0"), None),
        ("54210", D("1"), D("0"), None),
        ("11201", D("0"), D("2000000"), person),
        ("21105", D("0"), D("1"), None),
    ]
    stamps = settled.lines.exclude(kind=LineKind.NORMAL)
    assert [(line.kind, line.amount) for line in stamps] == [(LineKind.COLLEGE_STAMP, D("1"))]
    assert held(row_) == D("3000000")
    assert (settled.gross_total, settled.net_total) == (D("2000000"), D("2000000"))


def test_settlement_with_returned_cash_debits_the_cash_account(funded):
    settled = settle(funded, funded.cashier, [(FUEL, 600000)], returned=400000)
    person = funded.cashier.payee_id
    assert entry_lines(settled) == [
        (FUEL, D("600000"), D("0"), None),
        ("54210", D("1"), D("0"), None),
        ("11101", D("400000"), D("0"), None),
        ("11201", D("0"), D("1000000"), person),
        ("21105", D("0"), D("1"), None),
    ]
    assert held(funded.cashier) == D("4000000")

    # نقد مُعاد وحده: لا مصروف، فلا دمغة ولا فاتورة.
    only_cash = settle(funded, funded.cashier, [], returned=1000000)
    assert entry_lines(only_cash) == [
        ("11101", D("1000000"), D("0"), None),
        ("11201", D("0"), D("1000000"), person),
    ]
    assert held(funded.cashier) == D("3000000")


def test_settlement_cash_fields_and_invoices(funded):
    row_ = funded.cashier
    with refused("CASH_ACCOUNT_NOT_ALLOWED"):
        services.create_voucher(funded.clerk, settlement_body(row_, [(FUEL, 10)], cash="11101"))
    with refused("PAYMENT_METHOD_NOT_ALLOWED"):
        services.create_voucher(
            funded.clerk, settlement_body(row_, [(FUEL, 10)], payment_method="CASH")
        )
    missing = settlement_body(row_, [(FUEL, 10)], returned=5)
    missing["cash_account"] = None
    voucher = services.create_voucher(funded.clerk, missing)
    attach(funded.clerk, voucher)
    with refused("CASH_ACCOUNT_REQUIRED"):
        services.submit(funded.clerk, voucher.pk)
    # بلا فواتير لا تُرسل، ولا تسوية فارغة.
    bare = services.create_voucher(funded.clerk, settlement_body(row_, [(FUEL, 10)]))
    with refused("ATTACHMENT_REQUIRED"):
        services.submit(funded.clerk, bare.pk)
    empty = services.create_voucher(funded.clerk, settlement_body(row_, []))
    with refused("LINES_REQUIRED"):
        services.submit(funded.clerk, empty.pk)
    # أمين الخزينة يغيّر حساب النقد المُعاد، ولا يضيف حساباً لتسوية بلا نقد.
    plain = advance(funded, submitted_settlement(funded, row_, [(FUEL, 10)]))
    with refused("CASH_ACCOUNT_NOT_ALLOWED"):
        services.pay(
            funded.treasurer,
            plain.pk,
            version=plain.version,
            cash_account=account("11101").pk,
        )
    back = advance(funded, submitted_settlement(funded, row_, [(FUEL, 10)], returned=5))
    paid = services.pay(
        funded.treasurer, back.pk, version=back.version, cash_account=account("11104").pk
    )
    assert ("11104", D("5"), D("0"), None) in entry_lines(paid)


# ---------- R12 ----------


def test_R12_settlement_never_exceeds_the_unsettled_balance(funded):
    row_ = funded.cashier
    with refused("CUSTODY_EXCEEDED"):
        draft_settlement(funded, row_, [(FUEL, 1500000)] * 3 + [(FUEL, 500001)])
    # المصروف والنقد المُعاد معاً.
    with refused("CUSTODY_EXCEEDED"):
        draft_settlement(funded, row_, [(FUEL, 1000000)], returned=4000001)
    submitted_settlement(funded, row_, [(FUEL, 1500000)] * 2)
    # ما قُدّمت به تسوية أخرى لا يُسوّى مرة ثانية، ولو لم تُرحَّل بعد.
    with refused("CUSTODY_EXCEEDED") as caught:
        draft_settlement(funded, row_, [(FUEL, 1500000), (FUEL, 500001)])
    assert caught.value.details["balance"] == "2000000.00"
    exact = submitted_settlement(funded, row_, [(FUEL, 1500000), (FUEL, 500000)])
    finish(funded, exact)
    assert held(row_) == D("3000000")


def test_R12_counts_a_returned_settlement_and_reads_the_balance_of_its_own_custodian(funded):
    row_ = funded.cashier
    other = custodian(funded, "أمين آخر", on=new_account(funded))
    issue(funded, other, 100000, ceiling=100000)
    with refused("CUSTODY_EXCEEDED"):
        draft_settlement(funded, other, [(FUEL, 100001)])
    voucher = submitted_settlement(funded, row_, [(FUEL, 1500000)] * 3)
    services.return_voucher(funded.fm, voucher.pk, reason="فاتورة ناقصة", version=voucher.version)
    # المُرجَعة ما زالت عند المُعدّ ومالها خرج: مبلغها ليس متاحاً لتسوية أخرى.
    with refused("CUSTODY_EXCEEDED"):
        draft_settlement(funded, row_, [(FUEL, 500001)])
    # وهي نفسها تُعاد بمبلغ آخر.
    body = settlement_body(row_, [(FUEL, 1500000)] * 3 + [(FUEL, 500000)])
    services.update_voucher(funded.clerk, voucher.pk, body)
    finish(funded, services.submit(funded.clerk, voucher.pk))
    assert held(row_) == D("0")


def test_R12_is_checked_again_when_posting(funded):
    """رصيد نقص بعد الإرسال (قيد عكسي مثلاً): الترحيل يقرأ الدفتر والقفل مأخوذ."""
    from tests.factories import entry, line

    row_ = funded.cashier
    voucher = advance(funded, submitted_settlement(funded, row_, [(FUEL, 1000000)]))
    entry(
        funded.fm,
        [line("11104", debit=4500000), line("11201", credit=4500000, payee=row_.payee)],
        source="CUSTODY_ISSUE",
    )
    with refused("CUSTODY_EXCEEDED"):
        services.pay(funded.treasurer, voucher.pk, version=voucher.version)


# ---------- R43 ----------


def test_R43_line_stays_within_the_transaction_limit(funded):
    row_ = funded.cashier
    with refused("CUSTODY_TXN_LIMIT") as caught:
        draft_settlement(funded, row_, [(FUEL, 100), (FUEL, 1500001)])
    assert caught.value.details == {"limit": "1500000.00", "line": 2}
    # الحد لكل عملية لا لمجموع السند.
    assert submitted_settlement(funded, row_, [(FUEL, 1500000)] * 2).status == "IN_APPROVAL"


def test_R43_account_belongs_to_an_allowed_item(funded):
    row_ = funded.cashier
    with refused("CUSTODY_ITEM_NOT_ALLOWED") as caught:
        draft_settlement(funded, row_, [(PRINTS, 1000)])
    assert caught.value.details == {"account": PRINTS, "line": 1}
    update(
        funded,
        row_,
        allowed_items=[account(code).budget_item_id for code in (ELECTRICITY, FUEL, PRINTS)],
    )
    assert submitted_settlement(funded, row_, [(PRINTS, 1000)]).pk


@pytest.mark.parametrize("code", ["52101", "52204", "54208", "54210", "54211", "11301", "41101"])
def test_R43_settlement_takes_expense_accounts_only(funded, code):
    with refused("ACCOUNT_NOT_ALLOWED"):
        services.create_voucher(funded.clerk, settlement_body(funded.cashier, [(code, 10)]))


def test_R43_limits_changed_after_submission_do_not_strand_the_settlement(funded):
    """المال خرج بالحدود التي كانت سارية. تخفيضها بعد الإرسال لا يحبس ترحيل التسوية."""
    row_ = funded.cashier
    voucher = submitted_settlement(funded, row_, [(FUEL, 1500000)])
    update(funded, row_, per_txn_limit=D("1000"))
    assert finish(funded, voucher).status == VoucherStatus.PAID
    with refused("CUSTODY_TXN_LIMIT"):
        draft_settlement(funded, row_, [(FUEL, 1001)])


# ---------- السقف والاستعاضة ----------


def test_ceiling_rises_only_when_its_voucher_is_paid(funded):
    row_ = funded.cashier
    with refused("CUSTODY_CEILING_NOT_RAISED"):
        services.create_voucher(funded.clerk, issue_body(row_, 1000, ceiling=5000000))
    # السقف الجديد يتسع للرصيد وما يُصرف.
    with refused("CUSTODY_CEILING_EXCEEDED"):
        services.create_voucher(funded.clerk, issue_body(row_, 1000001, ceiling=6000000))
    voucher = submitted_issue(funded, row_, 1000000, ceiling=6500000)
    assert tuple(services.current_snapshot(voucher)["route"]) == FULL
    voucher = advance(funded, voucher)
    assert _ceiling(row_) == D("5000000")
    services.pay(funded.treasurer, voucher.pk, version=voucher.version)
    assert (_ceiling(row_), held(row_)) == (D("6500000"), D("6000000"))


def test_cancelled_issue_leaves_the_ceiling(funded):
    voucher = submitted_issue(funded, funded.cashier, 1000000, ceiling=6000000)
    services.cancel(funded.clerk, voucher.pk)
    assert _ceiling(funded.cashier) == D("5000000")


def test_replenishment_refills_up_to_the_ceiling_and_never_past_it(funded):
    row_ = funded.cashier
    # بلا سقف جديد ولا تسوية: لا يُعرف غرض السند، فلا يُرسل.
    draft = services.create_voucher(funded.clerk, issue_body(row_, 1000))
    with refused("CUSTODY_CEILING_REQUIRED"):
        services.submit(funded.clerk, draft.pk)
    pending = submitted_settlement(funded, row_, [(FUEL, 1000000)])
    with refused("REPLENISH_INVALID"):
        services.create_voucher(funded.clerk, issue_body(row_, 1000, settlement=pending))
    first = finish(funded, pending)
    second = settle(funded, row_, [(FUEL, 500000)])
    with refused("CUSTODY_CEILING_EXCEEDED") as caught:
        services.create_voucher(funded.clerk, issue_body(row_, 1500001, settlement=first))
    assert caught.value.details["room"] == "1500000.00"
    with refused("CUSTODY_ISSUE_AMBIGUOUS"):
        services.create_voucher(
            funded.clerk, issue_body(row_, 1000, settlement=first, ceiling=6000000)
        )

    refill = submitted_issue(funded, row_, 1000000, settlement=first)
    # الاستعاضة بمسار التسوية، ولكل تسوية استعاضة واحدة قائمة.
    assert tuple(services.current_snapshot(refill)["route"]) == MEDIUM
    with refused("REPLENISH_USED"):
        services.create_voucher(funded.clerk, issue_body(row_, 10, settlement=first))
    # ما ينتظر الصرف يُحسب في السقف.
    with refused("CUSTODY_CEILING_EXCEEDED"):
        services.create_voucher(funded.clerk, issue_body(row_, 500001, settlement=second))
    finish(funded, refill)
    assert (held(row_), _ceiling(row_)) == (D("4500000"), D("5000000"))
    finish(funded, submitted_issue(funded, row_, 500000, settlement=second))
    assert held(row_) == D("5000000")


def test_replenishment_of_a_cancelled_voucher_can_be_issued_again(funded):
    row_ = funded.cashier
    settlement = settle(funded, row_, [(FUEL, 1000000)])
    refill = submitted_issue(funded, row_, 1000000, settlement=settlement)
    services.cancel(funded.clerk, refill.pk)
    assert finish(funded, submitted_issue(funded, row_, 1000000, settlement=settlement)).number


def test_issue_line_is_the_custodian_account_in_his_name(cashier):
    row_ = cashier.cashier
    stranger = payee(cashier.clerk, "شخص آخر", "STAFF")
    body = issue_body(row_, 1000, ceiling=5000)
    body["lines"][0]["payee"] = stranger.pk
    with refused("CUSTODIAN_LINE_MISMATCH"):
        services.create_voucher(cashier.clerk, body)
    body = issue_body(row_, 1000, ceiling=5000)
    body["lines"] = [body["lines"][0]] * 2
    with refused("CUSTODY_SINGLE_LINE"):
        services.create_voucher(cashier.clerk, body)
    other = new_account(cashier)
    body = issue_body(row_, 1000, ceiling=5000)
    body["lines"][0]["account"] = other.pk
    with refused("CUSTODIAN_LINE_MISMATCH"):
        services.create_voucher(cashier.clerk, body)
    body = issue_body(row_, 1000, ceiling=5000)
    del body["custodian"]
    voucher = services.create_voucher(cashier.clerk, body)
    with refused("CUSTODIAN_REQUIRED"):
        services.submit(cashier.clerk, voucher.pk)


def test_custody_fields_belong_to_custody_vouchers(funded):
    from tests.vouchers.flow import payment_body

    for extra in (
        {"custodian": funded.cashier.pk},
        {"new_custody_ceiling": D("10")},
        {"cash_returned": D("10")},
    ):
        with refused("CUSTODY_FIELDS_NOT_ALLOWED"):
            services.create_voucher(funded.clerk, payment_body(**extra))
    with refused("CUSTODY_FIELDS_NOT_ALLOWED"):
        services.create_voucher(
            funded.clerk,
            settlement_body(funded.cashier, [(FUEL, 10)], new_custody_ceiling=D("10")),
        )
    with refused("ACCOUNT_NOT_ALLOWED"):
        services.create_voucher(
            funded.clerk, payment_body([row("11201", 10, payee=funded.cashier.payee)])
        )
    # العهدة لا تُعدّها إلا موظف المصروفات.
    with refused("PERMISSION_DENIED"):
        services.create_voucher(funded.fm, settlement_body(funded.cashier, [(FUEL, 10)]))


# ---------- الأعمار ----------


def test_statement_ages_the_oldest_money_first(cashier):
    """المسوّى يُطرح من أقدم ما صُرف: 0 إلى 30، 31 إلى 60، 61 إلى 90، أكثر من 90."""
    row_ = cashier.cashier
    start = time.today()
    issue(cashier, row_, 1000, ceiling=1000)
    cashier.clock.days(31)
    issue(cashier, row_, 500, ceiling=1500)
    settle(cashier, row_, [(FUEL, 300)])
    assert standing.aging(row_).buckets == {
        "D30": D("500"),
        "D60": D("700"),
        "D90": D("0"),
        "OVER": D("0"),
    }
    # بتاريخ سابق: كما كانت يومها.
    then = standing.aging(row_, as_of=start)
    assert (then.issued, then.settled, then.buckets["D30"]) == (D("1000"), D("0"), D("1000"))
    cashier.clock.days(31)
    settle(cashier, row_, [(FUEL, 800)])
    found = standing.aging(row_)
    assert (found.issued, found.settled, found.balance) == (D("1500"), D("1100"), D("400"))
    assert found.buckets == {"D30": D("0"), "D60": D("400"), "D90": D("0"), "OVER": D("0")}
    cashier.clock.days(60)
    assert standing.aging(row_).buckets["D90"] == D("0")
    assert standing.aging(row_).buckets["OVER"] == D("400")
    assert found.balance == held(row_)


@pytest.mark.parametrize(
    ("days", "bucket"),
    [(0, "D30"), (30, "D30"), (31, "D60"), (60, "D60"), (61, "D90"), (90, "D90"), (91, "OVER")],
)
def test_age_buckets_edges(days, bucket):
    assert standing._bucket(days) == bucket


# ---------- R57: التسوية تتجاوز المتاح (القسم 12.5) ----------


@pytest.fixture
def tight(desk):
    """بند الكهرباء متاحه 100,000 واحتياط 500,000، وعهدة 1,000,000."""
    from tests.budgets.helpers import approved_budget

    code = account(ELECTRICITY).budget_item.code
    approved_budget(desk, {code: 100000}, reserve=500000)
    desk.cashier = custodian(desk)
    issue(desk, desk.cashier, 1000000, ceiling=1000000)
    desk.item = code
    return desk


def _held(people, voucher):
    from core.errors import AppError

    voucher.refresh_from_db()
    with pytest.raises(AppError) as caught:
        services.approve(people.auditor, voucher.pk, version=voucher.version)
    assert caught.value.app_code == "BUDGET_EXCEEDED"
    voucher.refresh_from_db()
    assert voucher.status == VoucherStatus.ON_HOLD_BUDGET


def _live(voucher, code):
    rows = Commitment.objects.filter(
        voucher=voucher, item__code=code, status=CommitmentStatus.ACTIVE
    )
    return [(c.kind, c.version, c.amount) for c in rows]


def _at_auditor(people, voucher):
    return advance(people, voucher, until=Station.INTERNAL_AUDITOR)


def test_R57_settlement_over_the_available_blocks_the_item_until_covered(tight):
    """مثال القسم 12.5 كاملاً بتسوية عهدة حقيقية."""
    from tests.budgets.helpers import available, position, transfer
    from tests.vouchers.flow import submitted_payment

    code, row_ = tight.item, tight.cashier
    settlement = submitted_settlement(tight, row_, [(ELECTRICITY, 150000)])
    # أثرها ظهر من الإرسال، قبل أي موافقة.
    assert available(code) == D("-50000")
    assert _live(settlement, code) == [(CommitmentKind.POST_FACT, 1, D("150000"))]
    settlement = _at_auditor(tight, settlement)
    other = _at_auditor(tight, submitted_payment(tight.clerk, [row(ELECTRICITY, 10000)]))
    _held(tight, other)
    _held(tight, settlement)

    # تسوية ثانية قبل المناقلة: العجز يتجمع.
    second = submitted_settlement(tight, row_, [(ELECTRICITY, 30000)])
    assert available(code) == D("-80000")
    from tests.budgets.helpers import document

    services.cancel(
        tight.clerk,
        second.pk,
        reason="رُدّ النقد إلى العهدة",
        attachment_id=document(tight.clerk),
    )
    assert available(code) == D("-50000")

    transfer(tight, code, 50000)
    settlement.refresh_from_db()
    other.refresh_from_db()
    assert (settlement.status, other.status) == ("IN_APPROVAL", "ON_HOLD_BUDGET")
    settlement = services.approve(tight.auditor, settlement.pk, version=settlement.version)
    # حجز نشط واحد بعد التغطية.
    assert _live(settlement, code) == [(CommitmentKind.POST_FACT, 1, D("150000"))]
    _held(tight, other)

    paid = services.pay(tight.treasurer, settlement.pk, version=settlement.version)
    now = position(code)
    assert (now.spent, now.committed, now.available) == (D("150000"), D("0"), D("0"))
    assert _live(paid, code) == []
    # تكرار الصرف لا يغيّر شيئاً.
    entries = JournalEntry.objects.count()
    with refused("VOUCHER_STATE", 409):
        services.pay(tight.treasurer, paid.pk, version=paid.version)
    assert JournalEntry.objects.count() == entries
    assert position(code) == now


def test_R57_returned_settlement_keeps_its_reservation_until_replaced(tight):
    """الإرجاع لا يحرر حجزها، وإعادة تقديمها بمبلغ آخر تستبدله، وإلغاؤها بمرفق."""
    from tests.budgets.helpers import available, document
    from tests.vouchers.flow import submitted_payment

    code, row_ = tight.item, tight.cashier
    settlement = _at_auditor(tight, submitted_settlement(tight, row_, [(ELECTRICITY, 150000)]))
    services.return_voucher(
        tight.auditor, settlement.pk, reason="فاتورة ناقصة", version=settlement.version
    )
    assert available(code) == D("-50000")
    other = _at_auditor(tight, submitted_payment(tight.clerk, [row(ELECTRICITY, 10)]))
    _held(tight, other)

    services.update_voucher(
        tight.clerk, settlement.pk, settlement_body(row_, [(ELECTRICITY, 140000)])
    )
    # التعديل وحده لا يمس الحجز. الإرسال يستبدله.
    assert available(code) == D("-50000")
    settlement = services.submit(tight.clerk, settlement.pk)
    assert _live(settlement, code) == [(CommitmentKind.POST_FACT, 2, D("140000"))]
    assert available(code) == D("-40000")

    with refused("RELEASE_REASON_REQUIRED"):
        services.cancel(tight.clerk, settlement.pk)
    with refused("ATTACHMENT_REQUIRED"):
        services.cancel(tight.clerk, settlement.pk, reason="رُدّ النقد إلى العهدة")
    assert available(code) == D("-40000")
    services.cancel(
        tight.clerk,
        settlement.pk,
        reason="رُدّ النقد إلى العهدة",
        attachment_id=document(tight.clerk),
    )
    assert available(code) == D("100000")
    assert held(row_) == D("1000000")


def test_settlement_recheck_carries_its_reservation(tight):
    """D36: قاعدة الدمغة تغيّرت بين الاعتماد والصرف. نسخة جديدة، وحجزها ينتقل معها."""
    from tests.budgets.helpers import available
    from tests.vouchers.flow import revise

    code = tight.item
    settlement = advance(tight, submitted_settlement(tight, tight.cashier, [(ELECTRICITY, 60000)]))
    revise(tight, "STAMP_CUSTODY_SETTLEMENT", amount=D("2"))
    again = services.pay(tight.treasurer, settlement.pk, version=settlement.version)
    assert (again.status, again.version, again.current_station) == (
        "IN_APPROVAL",
        2,
        Station.FINANCE_MANAGER,
    )
    assert _live(again, code) == [(CommitmentKind.POST_FACT, 2, D("60000"))]
    assert available(code) == D("40000")
    paid = finish(tight, again)
    assert ("54210", D("2"), D("0"), None) in entry_lines(paid)
    assert paid.type == VoucherType.CUSTODY_SETTLEMENT
