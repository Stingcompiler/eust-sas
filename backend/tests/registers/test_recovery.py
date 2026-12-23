"""استرداد الأصول ببطاقاتها (القسم 14.3، D43، R35) وقبول المرحلة 10، وفحص البطاقات في I10."""

import pytest
from django.db import IntegrityError, transaction

from accounts import fiscal_service
from accounts.models import FiscalYear, YearStatus
from core.errors import AppError
from core.invariants import check_all
from ledger import balances
from registers import assets
from registers.models import AssetRecovery, AssetStatus
from tests.budgets.helpers import approved_budget, available, item, item_of
from tests.factories import account
from tests.registers import helpers
from tests.registers.helpers import EQUIPMENT, REDUCE, RETURN, D, card, cards_of
from tests.reversal import helpers as reversals
from tests.reversal.helpers import BANK, line_of
from tests.vouchers import flow
from vouchers import reversal
from vouchers.models import Recovery, ReversalCase, ReversalStatus, VoucherStatus


def _refused(code: str):
    return pytest.raises(AppError, check=lambda error: error.app_code == code)


def _asset_balance() -> D:
    return balances.balance(account(EQUIPMENT))


def _matched() -> bool:
    return not any(row.difference for row in assets.match())


def _found() -> set[tuple[str, str]]:
    return {(row.invariant, row.subject) for row in check_all()}


def _next_year(people):
    following = fiscal_service.create_next_year(people.fm)
    people.clock.to(following.start_date.replace(day=10))
    approved_budget(people, year=following.year)
    return following


def test_R35_returning_one_of_three_names_its_card_and_leaves_the_others(office, invariants_hold):
    code = item_of(EQUIPMENT).code
    before = available(code)
    voucher = helpers.purchase(office, card(100000), card(120000), card(80000))
    first, second, third = cards_of(voucher)
    back = helpers.recover_assets(office, voucher, [(second, RETURN, None)])
    assert reversals.entry_of(back)[0] == (EQUIPMENT, D("0"), D("120000"))
    assert reversals.entry_of(back)[-1] == (BANK, D("120000"), D("0"))
    second.refresh_from_db()
    assert (second.status, second.cost) == (AssetStatus.RETURNED, D("120000"))
    assert second.changes.get().to_status == AssetStatus.RETURNED
    assert _asset_balance() == D("180000") and _matched()
    # في سنة الشراء يعود متاح البند.
    assert before - available(code) == D("180000")
    line = line_of(voucher, EQUIPMENT)
    assert (line.recovered_amount, line.recovery) == (D("120000"), Recovery.RECOVERED)
    voucher.refresh_from_db()
    assert voucher.status == VoucherStatus.PAID
    # البطاقة نفسها ثانية تُرفض، بأي نوع وأي حالة.
    for case, kind, amount, extra in (
        (ReversalCase.RECOVERED, RETURN, None, {}),
        (ReversalCase.RECOVERED, REDUCE, 5000, {}),
        (ReversalCase.NOT_RECOVERED, RETURN, None, {"debtor": _debtor(office).pk}),
    ):
        with _refused("ASSET_ALREADY_RECOVERED"):
            helpers.ask_assets(office.clerk, voucher, [(second, kind, amount)], case=case, **extra)
    # وحق الأخريين قائم: كلٌّ في طلب، ومع آخرها يُعكس السند كله.
    helpers.recover_assets(office, voucher, [(first, RETURN, None)])
    helpers.recover_assets(office, voucher, [(third, RETURN, None)])
    voucher.refresh_from_db()
    assert voucher.status == VoucherStatus.REVERSED
    assert _asset_balance() == D("0") and available(code) == before


def _debtor(people):
    return flow.payee(people.clerk, "مورّد الأجهزة")


def test_a_prior_year_device_returned_leaves_the_account_and_no_budget_effect(
    office, invariants_hold
):
    voucher = helpers.purchase(office, card(200000), card(50000))
    device, _ = cards_of(voucher)
    code = item_of(EQUIPMENT).code
    following = _next_year(office)
    FiscalYear.objects.filter(pk=voucher.fiscal_year_id).update(status=YearStatus.CLOSED)
    ceiling = available(code, year=following.year)
    back = helpers.recover_assets(office, voucher, [(device, RETURN, None)])
    assert reversals.entry_of(back) == [
        (EQUIPMENT, D("0"), D("200000")),
        (BANK, D("200000"), D("0")),
    ]
    device.refresh_from_db()
    assert device.status == AssetStatus.RETURNED
    assert _asset_balance() == D("50000") and _matched()
    assert available(code, year=following.year) == ceiling
    assert balances.balance(account("41204")) == D("0")


def test_a_prior_year_device_kept_credits_41204_and_keeps_its_cost(office, invariants_hold):
    voucher = helpers.purchase(office, card(200000))
    device = cards_of(voucher)[0]
    code = item_of(EQUIPMENT).code
    following = _next_year(office)
    ceiling = available(code, year=following.year)
    back = helpers.recover_assets(office, voucher, [(device, REDUCE, 20000)])
    assert reversals.entry_of(back) == [
        ("41204", D("0"), D("20000")),
        (BANK, D("20000"), D("0")),
    ]
    device.refresh_from_db()
    assert (device.status, device.cost) == (AssetStatus.IN_USE, D("200000"))
    assert _asset_balance() == D("200000") and _matched()
    assert available(code, year=following.year) == ceiling
    assert check_all() == []
    # ويصح بعد إقفال السنة كذلك.
    FiscalYear.objects.filter(pk=voucher.fiscal_year_id).update(status=YearStatus.CLOSED)
    assert check_all() == []


def test_I10_fails_on_a_kept_device_with_a_lost_link_a_double_record_or_an_item(
    office, monkeypatch, invariants_hold
):
    """سطور القيود محمية من التعديل، فيُصنع الخلل عند كتابتها داخل معاملة تتراجع."""
    voucher = _paid_now(office)
    device = cards_of(voucher)[0]
    line = line_of(voucher, EQUIPMENT)
    code = item_of(EQUIPMENT).code
    _next_year(office)
    request = reversals.approved(
        office, helpers.ask_assets(office.clerk, voucher, [(device, REDUCE, 20000)])
    )
    assert check_all() == []

    # ربط سطر الاسترداد بسطره مفقود.
    real = reversal.Line
    with transaction.atomic():
        monkeypatch.setattr(reversal, "Line", lambda **v: real(**{**v, "voucher_line": None}))
        reversal.receive(office.treasurer, request.pk, version=request.version)
        monkeypatch.setattr(reversal, "Line", real)
        assert ("I10", f"VoucherLine#{line.pk}") in _found()
        transaction.set_rollback(True)

    back = reversal.receive(office.treasurer, request.pk, version=request.version)
    assert check_all() == []

    # سُجّل الاسترداد مرتين على البطاقة نفسها.
    with transaction.atomic():
        second = _paid_now(office)
        other = helpers.recover_assets(office, second, [(cards_of(second)[0], REDUCE, 20000)])
        AssetRecovery.objects.filter(request=other).update(
            asset=device, voucher_line=line, journal_entry=None
        )
        assert ("I10", f"FixedAsset#{device.pk}") in _found()
        transaction.set_rollback(True)

    # سطر على 41204 يحمل بنداً.
    with transaction.atomic():
        credit = back.journal_entry.lines.get(account__code="41204")
        credit.pk, credit.line_no, credit.budget_item = None, 90, item(code)
        credit.save(force_insert=True)
        assert any(row.invariant == "I10" and "بند" in row.message for row in check_all())
        transaction.set_rollback(True)


def _paid_now(people):
    return helpers.purchase(people, card(200000))


def test_the_same_reduction_in_the_purchase_year_lowers_the_card_and_frees_the_item(
    office, invariants_hold
):
    voucher = helpers.purchase(office, card(200000))
    device = cards_of(voucher)[0]
    code = item_of(EQUIPMENT).code
    before = available(code)
    back = helpers.recover_assets(office, voucher, [(device, REDUCE, 20000)])
    assert reversals.entry_of(back)[0] == (EQUIPMENT, D("0"), D("20000"))
    device.refresh_from_db()
    assert (device.status, device.cost) == (AssetStatus.IN_USE, D("180000"))
    assert _asset_balance() == D("180000") and _matched()
    assert available(code) - before == D("20000")


def test_R35_two_equal_devices_each_take_their_own_right_once(office, invariants_hold):
    """سطر واحد لجهازين متساويين: 20,000 لكل منهما على حدة تُقبل، ومرتان للجهاز نفسه تُرفض."""
    voucher = helpers.purchase(office, card(100000), card(100000))
    first, second = cards_of(voucher)
    # طلبان مفتوحان لبطاقتين مختلفتين لا يتزاحمان، وللبطاقة نفسها يُرفض الثاني.
    one = helpers.ask_assets(office.clerk, voucher, [(first, REDUCE, 20000)])
    with _refused("REVERSAL_PENDING"):
        helpers.ask_assets(office.clerk, voucher, [(first, RETURN, None)])
    two = helpers.ask_assets(office.clerk, voucher, [(second, REDUCE, 20000)])
    # تلاعب: الطلب الثاني يشير إلى الجهاز الأول. يُرفض عند الترحيل والبطاقة مقفلة.
    two = reversals.approved(office, two)
    reversals.finish(office, one)
    AssetRecovery.objects.filter(request=two).update(asset=first)
    with flow.refused("ASSET_ALREADY_RECOVERED"):
        reversal.receive(office.treasurer, two.pk, version=two.version)
    AssetRecovery.objects.filter(request=two).update(asset=second)
    reversal.receive(office.treasurer, two.pk, version=two.version)
    assert _asset_balance() == D("160000") and check_all() == []
    # أُدخل مباشرة مرتين للجهاز نفسه: الإجمالي واحد، وI10 يكشفه.
    record = AssetRecovery.objects.get(request=two)
    with pytest.raises(IntegrityError), transaction.atomic():
        AssetRecovery.objects.filter(pk=record.pk).update(asset=first)
    AssetRecovery.objects.filter(pk=record.pk).update(asset=first, journal_entry=None)
    assert ("I10", f"FixedAsset#{first.pk}") in _found()
    assert "استُردت البطاقة أكثر من مرة." in {row.message for row in check_all()}
    AssetRecovery.objects.filter(pk=record.pk).update(
        asset=second, journal_entry=record.journal_entry
    )


def test_an_asset_request_names_cards_and_takes_no_typed_amount(office, invariants_hold):
    voucher = helpers.purchase(office, card(100000), card(50000))
    first, second = cards_of(voucher)
    line = line_of(voucher, EQUIPMENT)
    with _refused("ASSET_CARDS_REQUIRED"):
        reversals.ask(office.clerk, voucher, ReversalCase.RECOVERED, [(line, 5000)])
    for shares, code in (
        ([(first, REDUCE, 100000)], "RECOVERY_AMOUNT_INVALID"),
        ([(first, REDUCE, None)], "RECOVERY_AMOUNT_INVALID"),
        ([(first, RETURN, None), (first, REDUCE, 1)], "ASSET_NOT_OF_LINE"),
    ):
        with _refused(code):
            helpers.ask_assets(office.clerk, voucher, shares)
    stranger = cards_of(helpers.purchase(office, card(10)))[0]
    with _refused("ASSET_NOT_OF_LINE"):
        helpers.ask_assets(office.clerk, voucher, [(stranger, RETURN, None)])
    # أُعيد أحدهما وبقي الآخر بتخفيض، في طلب واحد.
    request = helpers.recover_assets(
        office, voucher, [(first, RETURN, None), (second, REDUCE, 10000)]
    )
    assert request.lines.get().amount == D("110000")
    assert _asset_balance() == D("40010") and _matched()


def test_whole_reversal_returns_every_card_and_a_debtor_can_carry_it(office, invariants_hold):
    voucher = helpers.purchase(office, card(100000), card(50000))
    supplier = _debtor(office)
    request = reversals.charge_debtor(office, voucher, debtor=supplier.pk)
    assert request.status == ReversalStatus.POSTED
    assert {c.status for c in cards_of(voucher)} == {AssetStatus.RETURNED}
    voucher.refresh_from_db()
    assert voucher.status == VoucherStatus.REVERSED
    assert _asset_balance() == D("0")
    assert balances.balance(account("11303"), payee=supplier) == D("150000")


def test_a_mixed_voucher_keeps_the_rule_of_its_other_lines(office, invariants_hold):
    """سطر المصروف حقّه للسطر كما كان، وسطر الأصل لبطاقاته، في السند نفسه."""
    voucher = helpers.purchase(
        office, card(100000), card(50000), extra_rows=[flow.row("54201", 30000)]
    )
    prints = line_of(voucher, "54201")
    first, _ = cards_of(voucher)
    helpers.recover_assets(office, voucher, [(first, RETURN, None)])
    reversals.recover(office, voucher, [(prints, 10000)])
    with _refused("LINE_ALREADY_RECOVERED"):
        reversals.ask(office.clerk, voucher, ReversalCase.RECOVERED, [(prints, 20000)])
    assert _asset_balance() == D("50000")


def test_R56_an_asset_line_moves_to_another_asset_account_with_its_cards(office, invariants_hold):
    voucher = helpers.purchase(office, card(100000), card(50000))
    first, second = cards_of(voucher)
    for case, target in ((EQUIPMENT, "54201"),):
        with _refused("RECLASSIFY_ASSET_KIND"):
            reversals.reclassify(office, voucher, case, target)
    expense = flow.paid_payment(office, [flow.row("54201", 700)])
    with _refused("RECLASSIFY_ASSET_KIND"):
        reversals.reclassify(office, expense, "54201", EQUIPMENT)
    reversals.reclassify(office, voucher, EQUIPMENT, "12102")
    assert _asset_balance() == D("0") and _matched()
    # الاسترداد بعدها يعكس الحساب الذي يحمل السطر الآن.
    back = helpers.recover_assets(office, voucher, [(first, RETURN, None)])
    assert reversals.entry_of(back)[0] == ("12102", D("0"), D("100000"))
    second.refresh_from_db()
    assert second.account.code == "12102" and _matched()


def test_a_disposed_device_is_not_returned_but_its_price_can_be_reduced(office, invariants_hold):
    voucher = helpers.purchase(office, card(100000))
    device = cards_of(voucher)[0]
    assets.dispose_asset(office.fm, device.pk, attachment=helpers.document(office.fm))
    with _refused("ASSET_STATE"):
        helpers.ask_assets(office.clerk, voucher, [(device, RETURN, None)])
    helpers.recover_assets(office, voucher, [(device, REDUCE, 10000)])
    device.refresh_from_db()
    assert (device.status, device.cost) == (AssetStatus.DISPOSED, D("90000"))
