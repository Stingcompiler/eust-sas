"""الأرصدة الافتتاحية: الخطوة 3 من القسم المالي في المعالج (القسم 19.1 و8.6)."""

import datetime
from decimal import Decimal

import pytest

from accounts import fiscal_service
from core import time
from core.errors import AppError
from core.invariants import check_all
from core.models import AuditLog
from ledger import balances
from ledger.models import JournalEntry
from tests.factories import account, client_for, entry, line
from tests.payroll.helpers import hire
from tests.vouchers.flow import (
    SIGNERS,
    attach,
    journal_body,
    payee,
    receipt,
    receipt_body,
    refused,
    row,
)
from vouchers import opening, services
from vouchers.models import JournalPurpose, Voucher, VoucherStatus
from workflow.paths import Station


def _rows(*pairs, **extra):
    return [{"account": account(code).pk, "amount": Decimal(str(amount))} for code, amount in pairs]


def _lines(voucher):
    return {
        (item.account.code, item.debit, item.credit, item.payee_id)
        for item in voucher.lines.select_related("account")
    }


def test_wizard_generates_the_opening_entry_each_account_on_its_natural_side(office):
    debtor = hire(office, "صاحب سلفة قائمة").payee
    rows = _rows(("11104", 50000), ("11101", 2000), ("21201", 700), ("21105", 500))
    month = time.today().replace(day=1)
    rows.append(
        {
            "account": account("11301").pk,
            "amount": Decimal("300"),
            "payee": debtor.pk,
            "schedule": [{"month": month, "amount": Decimal("300")}],
        }
    )
    rows.append(
        {
            "account": account("11105").pk,
            "fc_amount": Decimal("100"),
            "fx_rate": Decimal("2.5"),
            # مبلغ يرسله العميل لحساب بعملة أجنبية لا يُعتمد: القيمة يحسبها الخادم.
            "amount": Decimal("999999"),
        }
    )
    voucher = opening.save(office.fm, rows)
    assert (voucher.type, voucher.journal_purpose, voucher.status) == (
        "JOURNAL",
        "OPENING",
        "DRAFT",
    )
    assert voucher.effective_date == time.today().replace(month=1, day=1)
    assert _lines(voucher) == {
        ("11104", Decimal("50000"), Decimal("0"), None),
        ("11101", Decimal("2000"), Decimal("0"), None),
        ("11301", Decimal("300"), Decimal("0"), debtor.pk),
        ("11105", Decimal("250"), Decimal("0"), None),
        # الرصيد الافتتاحي للحسابين 21201 و21105 يولّده المعالج.
        ("21201", Decimal("0"), Decimal("700"), None),
        ("21105", Decimal("0"), Decimal("500"), None),
        # والفرق على 31101.
        ("31101", Decimal("0"), Decimal("51350"), None),
    }
    usd = voucher.lines.get(account__code="11105")
    assert (usd.fc_amount, usd.fx_rate) == (Decimal("100"), Decimal("2.5"))
    assert voucher.gross_total == Decimal("52550")
    assert AuditLog.objects.filter(action="OPENING_SAVED", object_id=voucher.pk).count() == 1

    # يُرسله المدير المالي ويؤكده المراجع الداخلي: لا قيد قبل تأكيده.
    voucher = services.submit(office.fm, voucher.pk)
    assert services.current_snapshot(voucher)["route"] == [
        Station.PREPARER,
        Station.INTERNAL_AUDITOR,
    ]
    assert JournalEntry.objects.count() == 0
    with refused("PERMISSION_DENIED", 403):
        services.confirm(office.fm, voucher.pk, version=1)
    voucher = services.confirm(office.auditor, voucher.pk, version=1)
    entry = voucher.journal_entry
    assert (voucher.status, voucher.number) == (VoucherStatus.PAID, 1)
    assert (entry.source, entry.date) == ("OPENING", voucher.effective_date)
    assert balances.balance(account("21201")) == Decimal("700")
    assert balances.balance(account("21105")) == Decimal("500")
    assert balances.balance(account("31101")) == Decimal("51350")
    assert balances.balance(account("11301"), payee=debtor) == Decimal("300")
    posted = entry.lines.get(account__code="11105")
    assert (posted.fc_amount, posted.fx_rate, posted.debit) == (
        Decimal("100"),
        Decimal("2.5"),
        Decimal("250"),
    )
    assert balances.trial_balance().balanced
    assert check_all() == []


def test_opening_with_more_liabilities_than_assets_puts_the_difference_on_the_debit_side(office):
    voucher = opening.save(office.fm, _rows(("11101", 100), ("21105", 400)))
    assert ("31101", Decimal("300"), Decimal("0"), None) in _lines(voucher)
    # الحفظ من جديد يبدّل السطور ما دام القيد مسودة.
    again = opening.save(office.fm, _rows(("11101", 400), ("21105", 400)))
    assert again.pk == voucher.pk
    assert _lines(again) == {
        ("11101", Decimal("400"), Decimal("0"), None),
        ("21105", Decimal("0"), Decimal("400"), None),
    }
    assert Voucher.objects.filter(journal_purpose=JournalPurpose.OPENING).count() == 1


def test_opening_takes_assets_and_liabilities_only_and_is_entered_by_finance_manager(office):
    debtor = hire(office, "صاحب سلفة").payee
    cases = [
        (_rows(("41101", 10)), "ACCOUNT_NOT_ALLOWED"),
        (_rows(("54201", 10)), "ACCOUNT_NOT_ALLOWED"),
        (_rows(("31101", 10)), "ACCOUNT_NOT_ALLOWED"),
        (_rows(("31103", 10)), "ACCOUNT_NOT_ALLOWED"),
        (_rows(("11106", 10)), "ACCOUNT_INACTIVE"),
        (_rows(("11104", 10), ("11104", 5)), "OPENING_DUPLICATE"),
        (_rows(("11301", 10)), "PAYEE_REQUIRED"),
        (_rows(("11104", 0)), "AMOUNT_INVALID"),
        ([{"account": account("11105").pk, "amount": Decimal("10")}], "FC_FIELDS_REQUIRED"),
        ([{"account": 999999, "amount": Decimal("10")}], "NOT_FOUND"),
        ([], "LINES_REQUIRED"),
    ]
    for rows, code in cases:
        with refused(code):
            opening.save(office.fm, rows)
    # مستفيدان على الحساب نفسه سطران، لا تكرار.
    other = hire(office, "صاحب سلفة ثانٍ").payee
    rows = [
        {"account": account("11301").pk, "amount": Decimal("10"), "payee": debtor.pk},
        {"account": account("11301").pk, "amount": Decimal("20"), "payee": other.pk},
    ]
    assert opening.save(office.fm, rows).lines.count() == 3
    # السلفة للموظفين وحدهم: من ليس في سجل الموظفين لا يُدخل له رصيد سلفة.
    stranger = payee(office.clerk, "مورد")
    with refused("ADVANCE_NOT_EMPLOYEE"):
        opening.save(office.fm, [{**rows[0], "payee": stranger.pk}])
    for user in (office.clerk, office.auditor, office.dean, office.admin, office.viewer):
        with refused("PERMISSION_DENIED", 403):
            opening.save(user, _rows(("11104", 10)))
    assert not Voucher.objects.filter(status=VoucherStatus.PAID).exists()


def test_opening_is_entered_once_and_changed_only_from_the_wizard(office):
    voucher = opening.save(office.fm, _rows(("11104", 1000)))
    # لا يُعدَّل من نموذج القيد اليدوي، ولا يُكتب قيد افتتاحي بيد.
    with refused("OPENING_FROM_WIZARD", 409):
        services.update_voucher(
            office.fm,
            voucher.pk,
            journal_body(JournalPurpose.OPENING, [row("11104", debit=5)]),
        )
    with refused("PURPOSE_NOT_MANUAL"):
        services.create_voucher(
            office.fm,
            journal_body(
                JournalPurpose.OPENING,
                [row("11104", debit=5), row("31101", credit=5)],
                effective_date=voucher.effective_date,
            ),
        )
    voucher = services.submit(office.fm, voucher.pk)
    with refused("OPENING_LOCKED", 409):
        opening.save(office.fm, _rows(("11104", 2000)))
    # المراجع يُرجعه: يعود قابلاً للتعديل من المعالج، ويُرسل نسخة ثانية.
    services.return_voucher(
        office.auditor, voucher.pk, reason="رصيد البنك لا يطابق الكشف", version=1
    )
    voucher = opening.save(office.fm, _rows(("11104", 2000)))
    voucher = services.submit(office.fm, voucher.pk)
    assert voucher.version == 2
    voucher = services.confirm(office.auditor, voucher.pk, version=2)
    assert balances.balance(account("11104")) == Decimal("2000")
    with refused("OPENING_LOCKED", 409):
        opening.save(office.fm, _rows(("11104", 3000)))
    assert JournalEntry.objects.filter(source="OPENING").count() == 1


def test_opening_with_a_fixed_asset_is_saved_and_needs_its_document_before_sending(office):
    """R19 يسري على القيد الافتتاحي: أصل ثابت يلزمه مرفق عند الإرسال، لا عند حفظ الأرصدة."""
    rows = _rows(("12101", 9000), ("11104", 1000))
    rows[0]["assets"] = [{"description": "أجهزة قائمة", "cost": Decimal("9000")}]
    voucher = opening.save(office.fm, rows)
    with refused("ATTACHMENT_REQUIRED"):
        services.submit(office.fm, voucher.pk)
    attach(office.fm, voucher)
    assert services.submit(office.fm, voucher.pk).status == VoucherStatus.IN_APPROVAL


def test_opening_needs_the_go_live_date_first(staff, chart, clock):
    with pytest.raises(AppError) as caught:
        opening.save(staff.fm, _rows(("11104", 10)))
    assert caught.value.app_code == "GO_LIVE_REQUIRED"


def test_R48_opening_balances_changed_in_another_window_are_not_saved_over_or_sent(office):
    """نافذتان على معالج الأرصدة: ما حفظته الثانية لا تمحوه الأولى، ولا ترسل الأولى ما لم تره."""
    fm = client_for(office.fm)
    url = "/api/financial-setup/opening/"

    def save(amount: str, revision=None, shown=None):
        body = {"rows": [{"account": account("11104").pk, "amount": amount}], "voucher": shown}
        if revision is not None:
            body["revision"] = revision
        return fm.put(url, body, content_type="application/json")

    assert fm.get(url).json()["voucher"] is None
    # لا قيد بعد: الشاشة تقول إنها لم ترَ قيداً (0). الطلب الذي لا يقول شيئاً يُرفض.
    assert save("1000.00").status_code == 400
    assert opening.current() is None
    first = save("1000.00", 0)
    assert first.status_code == 200, first.content
    seen = first.json()["voucher"]["revision"]
    shown = first.json()["voucher"]["id"]
    assert seen >= 1
    # نافذة أخرى لم ترَ القيد الذي نشأ لا تحفظ فوقه.
    late = save("7000.00", 0)
    assert late.status_code == 409, late.content
    assert (late.json()["code"], late.json()["details"]) == (
        "VOUCHER_DRAFT_CHANGED",
        {"revision": seen},
    )

    # النافذة الثانية تحفظ 9,000 بما رأته، والأولى ما زالت على 1,000: لا حفظ ولا إرسال.
    second = save("9000.00", seen, shown)
    assert second.status_code == 200, second.content
    latest = second.json()["voucher"]["revision"]
    assert latest > seen
    submit = f"/api/vouchers/{second.json()['voucher']['id']}/submit/"
    stale = save("1000.00", seen, shown)
    sent = fm.post(submit, {"revision": seen}, content_type="application/json")
    for reply in (stale, sent):
        assert reply.status_code == 409, reply.content
        error = reply.json()
        assert (error["code"], error["details"]) == ("VOUCHER_DRAFT_CHANGED", {"revision": latest})
    assert save("1000.00").status_code == 400
    assert fm.post(submit, {}, content_type="application/json").status_code == 400
    shown = fm.get(url).json()
    assert (shown["rows"][0]["amount"], shown["voucher"]["revision"]) == ("9000.00", latest)
    assert shown["voucher"]["status"] == "DRAFT"
    # الخدمات الداخلية (الزرع والسيناريو) لا نافذة لها، فلا رقم يُطلب منها.
    assert opening.save(office.fm, _rows(("11104", 5))).revision > latest


def test_R48_opening_balances_deleted_and_entered_again_elsewhere_are_not_saved_over(office):
    """قيد حُذف من نافذة أخرى وأُدخل غيره: الجديد يحمل رقم مراجعة القديم، فتُعرف النافذة بقيدها."""
    fm = client_for(office.fm)
    url = "/api/financial-setup/opening/"

    def save(amount: str, revision: int, **shown):
        body = {"rows": [{"account": account("11104").pk, "amount": amount}], "revision": revision}
        return fm.put(url, {**body, **shown}, content_type="application/json")

    first = save("1000.00", 0, voucher=None).json()["voucher"]
    # النافذة الثانية تحذف المسودة وتدخل 9,000 في قيد جديد.
    assert fm.delete(f"/api/vouchers/{first['id']}/").status_code == 204
    again = save("9000.00", 0, voucher=None)
    assert again.status_code == 200, again.content
    second = again.json()["voucher"]
    assert second["id"] != first["id"]
    # الحالة التي لا يكشفها الرقم وحده.
    assert second["revision"] == first["revision"]

    # الأولى ما زالت تعرض قيدها المحذوف بـ1,000: لا تحفظ فوق ما لم تره.
    stale = save("1000.00", first["revision"], voucher=first["id"])
    assert stale.status_code == 409, stale.content
    assert (stale.json()["code"], stale.json()["details"]) == (
        "VOUCHER_DRAFT_CHANGED",
        {"revision": second["revision"]},
    )
    # وطلب لا يقول أي قيد عرض يُرفض قبل أي كتابة، ونافذة لم تعرض قيداً لا تحفظ فوق قيد قائم.
    assert save("1000.00", second["revision"]).status_code == 400
    assert save("1000.00", second["revision"], voucher=None).status_code == 409
    shown = fm.get(url).json()
    assert (shown["rows"][0]["amount"], shown["voucher"]) == ("9000.00", second)

    # من عرضت القيد القائم تحفظ عليه.
    kept = save("9500.00", second["revision"], voucher=second["id"])
    assert kept.status_code == 200, kept.content
    assert (kept.json()["voucher"]["id"], kept.json()["rows"][0]["amount"]) == (
        second["id"],
        "9500.00",
    )


def test_opening_api_shows_rows_and_generated_equity_line_with_amounts_as_text(office):
    fm = client_for(office.fm)
    empty = fm.get("/api/financial-setup/opening/").json()
    assert (empty["voucher"], empty["rows"], empty["can_edit"]) == (None, [], True)
    codes = {a["code"] for a in empty["accounts"]}
    assert {"11104", "21105", "21201", "11301", "11105"} <= codes
    assert not {"31101", "31103", "41101", "54201", "11106"} & codes
    assert fm.get("/api/financial-setup/").json()["opening_status"] is None

    body = {
        "revision": 0,
        "voucher": None,
        "rows": [
            {"account": account("11104").pk, "amount": "50000000.00"},
            {"account": account("21105").pk, "amount": "500"},
        ],
    }
    response = fm.put("/api/financial-setup/opening/", body, content_type="application/json")
    assert response.status_code == 200, response.content
    saved = response.json()
    assert [(r["account"]["code"], r["amount"], r["side"]) for r in saved["rows"]] == [
        ("11104", "50000000.00", "DEBIT"),
        ("21105", "500.00", "CREDIT"),
    ]
    assert (saved["equity_debit"], saved["equity_credit"]) == ("0.00", "49999500.00")
    assert saved["total"] == "50000000.00"
    assert saved["voucher"]["status"] == "DRAFT"
    assert saved["voucher"]["actions"] == ["EDIT", "SUBMIT", "DELETE"]
    body["revision"], body["voucher"] = saved["voucher"]["revision"], saved["voucher"]["id"]
    assert fm.get("/api/financial-setup/").json()["opening_status"] == "DRAFT"

    # مبلغ رقماً لا نصاً يُرفض، وغير المدير المالي لا يحفظ.
    body["rows"][0]["amount"] = 50000000
    refused_number = fm.put("/api/financial-setup/opening/", body, content_type="application/json")
    assert refused_number.status_code == 400
    body["rows"][0]["amount"] = "1.00"
    for user, status in ((office.auditor, 403), (office.clerk, 403), (office.admin, 403)):
        denied = client_for(user).put(
            "/api/financial-setup/opening/", body, content_type="application/json"
        )
        assert denied.status_code == status
    # الإشراف يقرأ، والمحاسب ومدير النظام لا يقرآن.
    assert (
        client_for(office.auditor).get("/api/financial-setup/opening/").json()["can_edit"] is False
    )
    for user in (office.clerk, office.admin, office.viewer):
        assert client_for(user).get("/api/financial-setup/opening/").status_code == 403


# ---------- يوم بدء التشغيل حد يومي، لا شهري (المراجعة 08) ----------


def _go_live_on(people, number: int):
    """بدء التشغيل في يوم من الشهر الجاري، والساعة بعده بيومين."""
    start = time.today().replace(day=number)
    people.clock.to(start + datetime.timedelta(days=2))
    fiscal_service.set_go_live(people.fm, start)
    return start


def _dated_receipt(on):
    return receipt_body([row("41101", 1000)], effective_date=on)


@pytest.mark.parametrize("number", [10, 1], ids=["mid-month", "first-of-month"])
def test_R5_voucher_dated_before_the_go_live_day_is_refused(desk, number):
    """ما سبق يوم البدء في الأرصدة الافتتاحية: سند بتاريخه يكرر الحركة."""
    start = _go_live_on(desk, number)
    before = start - datetime.timedelta(days=1)

    found = services.preview(desk.revenue, _dated_receipt(before)).problems
    assert [problem.code for problem in found] == ["DATE_BEFORE_GO_LIVE"]
    with refused("DATE_BEFORE_GO_LIVE"):
        services.create_voucher(desk.revenue, _dated_receipt(before))
    # خدمة الترحيل المركزية ترفضه أياً كان مصدره.
    with refused("DATE_BEFORE_GO_LIVE"):
        entry(desk.fm, [line("11104", 500, 0), line("41101", 0, 500)], date=before)
    assert not JournalEntry.objects.exists()

    # يوم البدء وما بعده يمران.
    for on in (start, start + datetime.timedelta(days=1)):
        paid = receipt(desk, [row("41101", 1000)], effective_date=on)
        assert (paid.status, paid.journal_entry.date) == (VoucherStatus.PAID, on)


def test_R5_voucher_waiting_when_the_go_live_day_moves_past_its_date_posts_nothing(desk):
    """سند أُرسل ثم صُحّح يوم البدء إلى ما بعد تاريخه: تأكيده لا يأخذ رقماً ولا يرحّل قيداً."""
    desk.clock.to(time.today().replace(day=12))
    fiscal_service.set_go_live(desk.fm, time.today().replace(day=1))
    ninth = time.today().replace(day=9)
    waiting = services.create_voucher(desk.revenue, _dated_receipt(ninth))
    waiting = services.submit(desk.revenue, waiting.pk)
    fiscal_service.set_go_live(desk.fm, time.today().replace(day=10))

    signer = getattr(desk, SIGNERS[waiting.current_station])
    with refused("DATE_BEFORE_GO_LIVE"):
        services.confirm(signer, waiting.pk, version=waiting.version)
    waiting.refresh_from_db()
    assert (waiting.number, waiting.status) == (None, VoucherStatus.IN_APPROVAL)
    assert not JournalEntry.objects.exists()


def test_opening_entry_is_posted_once_on_a_mid_month_go_live_day(desk):
    start = _go_live_on(desk, 10)
    voucher = opening.save(desk.fm, _rows(("11104", 1000)))
    voucher = services.submit(desk.fm, voucher.pk)
    voucher = services.confirm(desk.auditor, voucher.pk, version=voucher.version)
    assert (voucher.journal_entry.date, voucher.journal_entry.source) == (start, "OPENING")
    with refused("OPENING_LOCKED", 409):
        opening.save(desk.fm, _rows(("11104", 2000)))
    assert JournalEntry.objects.filter(source="OPENING").count() == 1
    assert check_all() == []
