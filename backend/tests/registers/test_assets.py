"""سجل الأصول (القسم 16.2، D32): R40، ودورة البطاقة مع سندها، والافتتاح، والمطابقة، والاستبعاد."""

import pytest

from core.errors import AppError
from core.invariants import check_all
from core.models import AuditLog
from core.time import today
from ledger import balances
from registers import assets
from registers.models import AssetStatus, FixedAsset
from tests.factories import account, entry
from tests.registers import helpers
from tests.registers.helpers import EQUIPMENT, D, card, cards_of
from tests.vouchers import flow
from vouchers import opening, services


def _refused(code: str):
    return pytest.raises(AppError, check=lambda error: error.app_code == code)


def _difference(code: str = EQUIPMENT) -> D:
    return next(row.difference for row in assets.match() if row.account.code == code)


def test_R40_an_asset_line_is_not_sent_until_its_cards_equal_it(office, invariants_hold):
    voucher = flow.draft_payment(office.clerk, [flow.row(EQUIPMENT, 300000)])
    with flow.refused("ASSET_CARDS_MISMATCH"):
        services.submit(office.clerk, voucher.pk)
    rows = [helpers.asset_row(card(100000), card(150000), amount=300000)]
    voucher = services.update_voucher(office.clerk, voucher.pk, flow.payment_body(rows))
    with flow.refused("ASSET_CARDS_MISMATCH"):
        services.submit(office.clerk, voucher.pk)
    rows = [helpers.asset_row(card(100000), card(200000))]
    voucher = services.update_voucher(office.clerk, voucher.pk, flow.payment_body(rows))
    # الحفظ يستبدل البطاقات ولا يكررها.
    assert [c.cost for c in cards_of(voucher)] == [D("100000"), D("200000")]
    services.submit(office.clerk, voucher.pk)
    for rows, code in (
        ([flow.row("54201", 100, assets=[card(100)])], "ASSET_CARDS_NOT_ALLOWED"),
        ([helpers.asset_row(card(100, ""))], "ASSET_CARD_INCOMPLETE"),
        ([helpers.asset_row(card(0), amount=100)], "ASSET_CARD_INCOMPLETE"),
    ):
        with flow.refused(code):
            services.create_voucher(office.clerk, flow.payment_body(rows))


def test_three_cards_take_effect_with_the_payment_and_match_the_account(office, invariants_hold):
    rows = [helpers.asset_row(card(100000), card(120000), card(80000, serial_no="SN-3"))]
    voucher = flow.advance(office, flow.submitted_payment(office.clerk, rows))
    # معلَّقة حتى الصرف: لا تدخل المطابقة.
    assert {c.status for c in cards_of(voucher)} == {AssetStatus.PENDING}
    assert _difference() == 0 and check_all() == []
    office.clock.days(3)
    services.pay(office.treasurer, voucher.pk, version=voucher.version)
    assert {(c.status, c.acquired_on) for c in cards_of(voucher)} == {(AssetStatus.IN_USE, today())}
    row = next(row for row in assets.match() if row.account.code == EQUIPMENT)
    assert (row.count, row.cards, row.ledger, row.difference) == (
        3,
        D("300000"),
        D("300000"),
        D("0"),
    )


def test_I7_ignores_the_card_of_an_unpaid_or_cancelled_purchase(office):
    voucher = flow.submitted_payment(office.clerk, [helpers.asset_row(card(90000))])
    assert check_all() == []
    services.cancel(office.clerk, voucher.pk, reason="أُلغي طلب الشراء")
    assert not FixedAsset.objects.exists() and check_all() == []
    # ما اعتُمد باقٍ في لقطة النسخة.
    snapshot = voucher.versions.get(version=1).snapshot
    assert [row["cost"] for row in snapshot["assets"]] == ["90000.00"]
    # وحذف المسودة يحذف بطاقاتها.
    draft = flow.draft_payment(office.clerk, [helpers.asset_row(card(500))])
    services.delete_draft(office.clerk, draft.pk)
    assert not FixedAsset.objects.exists()
    paid = helpers.purchase(office, card(90000))
    assert check_all() == []
    FixedAsset.objects.filter(voucher_line__voucher=paid).update(status=AssetStatus.PENDING)
    assert [(v.invariant, v.subject) for v in check_all()] == [("I7", f"Account#{EQUIPMENT}")]


def test_opening_cards_equal_the_opening_balance_and_take_effect_with_it(office, invariants_hold):
    row = {"account": account(EQUIPMENT).pk, "amount": D("500000")}
    voucher = opening.save(office.fm, [row])
    flow.attach(office.fm, voucher)
    with flow.refused("ASSET_CARDS_MISMATCH"):
        services.submit(office.fm, voucher.pk)
    bought = today().replace(year=today().year - 3)
    cards = [card(300000, "مولّد", acquired_on=bought), card(200000, "طابعة")]
    voucher = opening.save(office.fm, [{**row, "assets": cards}])
    voucher = services.submit(office.fm, voucher.pk)
    assert _difference() == 0
    services.confirm(office.auditor, voucher.pk, version=voucher.version)
    found = cards_of(voucher)
    assert {c.status for c in found} == {AssetStatus.IN_USE}
    # تاريخ الاقتناء كما أُدخل، لا تاريخ القيد الافتتاحي.
    assert [c.acquired_on for c in found] == [bought, None]
    assert balances.balance(account(EQUIPMENT)) == D("500000") and _difference() == 0


def test_any_difference_from_the_ledger_shows_in_the_match_and_breaks_I7(office):
    helpers.purchase(office, card(100000))
    entry(office.fm, [(EQUIPMENT, 7000, 0), ("11104", 0, 7000)])
    assert _difference() == D("7000")
    assert [(v.invariant, v.subject) for v in check_all()] == [("I7", f"Account#{EQUIPMENT}")]


def test_moves_and_status_are_recorded_with_their_dates(office, invariants_hold):
    voucher = helpers.purchase(office, card(100000, location="المكتبة", keeper="أمين المكتبة"))
    asset = cards_of(voucher)[0]
    office.clock.days(10)
    with _refused("PERMISSION_DENIED"):
        assets.update_asset(
            office.revenue, asset.pk, location="المعمل", keeper="", status=AssetStatus.IN_USE
        )
    same = {"location": "المكتبة", "keeper": "أمين المكتبة", "status": AssetStatus.IN_USE}
    with _refused("ASSET_UNCHANGED"):
        assets.update_asset(office.clerk, asset.pk, **same)
    asset = assets.update_asset(
        office.clerk,
        asset.pk,
        location="المعمل",
        keeper="فني المعمل",
        status=AssetStatus.DAMAGED,
        changed_on=today().replace(day=today().day - 2),
        note="كُسرت الشاشة",
    )
    change = asset.changes.get()
    assert (change.from_location, change.to_location) == ("المكتبة", "المعمل")
    assert (change.from_status, change.to_status) == (AssetStatus.IN_USE, AssetStatus.DAMAGED)
    assert change.changed_on.day == today().day - 2
    for fields, code in (
        ({"changed_on": today().replace(month=today().month + 1)}, "DATE_FUTURE"),
        ({"changed_on": voucher.effective_date.replace(day=1)}, "DATE_BEFORE_ACQUIRED"),
        ({"changed_on": voucher.effective_date}, "DATE_BEFORE_LAST_CHANGE"),
        ({"status": AssetStatus.DISPOSED}, "ASSET_STATUS_NOT_ALLOWED"),
        ({"status": AssetStatus.RETURNED}, "ASSET_STATUS_NOT_ALLOWED"),
    ):
        with _refused(code):
            assets.update_asset(office.clerk, asset.pk, **{**same, **fields})
    # التالف باقٍ في المطابقة.
    assert _difference() == 0


def test_disposal_needs_its_decision_and_has_no_accounting_effect(office, invariants_hold):
    voucher = helpers.purchase(office, card(100000))
    asset = cards_of(voucher)[0]
    with _refused("ATTACHMENT_REQUIRED"):
        assets.dispose_asset(office.fm, asset.pk, attachment=None)
    with _refused("PERMISSION_DENIED"):
        assets.dispose_asset(office.clerk, asset.pk, attachment=helpers.document(office.clerk))
    decision = helpers.document(office.fm)
    with flow.refused("ATTACHMENT_REQUIRED"):
        assets.dispose_asset(office.fm, asset.pk, attachment=None)
    asset = assets.dispose_asset(office.fm, asset.pk, attachment=decision, note="خارج الخدمة")
    assert (asset.status, asset.disposal_decision_id) == (AssetStatus.DISPOSED, decision)
    assert balances.balance(account(EQUIPMENT)) == D("100000") and _difference() == 0
    assert AuditLog.objects.filter(action="ASSET_DISPOSED", object_id=str(asset.pk)).exists()
    # نهائي.
    with _refused("ASSET_STATE"):
        assets.update_asset(office.fm, asset.pk, location="", keeper="", status=AssetStatus.IN_USE)
