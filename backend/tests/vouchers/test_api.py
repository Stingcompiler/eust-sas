"""السندات عبر الـ API: التاريخ (R14)، المعاينة والقيد (R64)، عدم التكرار، حدود العرض (R52)، الوارد."""

import datetime
import json

import pytest

from accounts.models import FiscalYear
from core import time
from core.errors import AppError
from core.models import IdempotencyKey, OrgSettings
from core.roles import Permission
from ledger.models import JournalEntry, JournalLine
from tests.factories import account, client_for, grant, upload
from tests.vouchers.flow import SIGNERS, advance, paid_payment, payee, row, submitted_payment
from vouchers import services
from vouchers.models import Voucher, VoucherLine
from workflow.models import ApprovalStep
from workflow.paths import Action, Station

JSON = "application/json"


def _send(client, method: str, url: str, body=None, key: str | None = None):
    headers = {"Idempotency-Key": key} if key else {}
    return getattr(client, method)(url, json.dumps(body or {}), content_type=JSON, headers=headers)


def _payment(lines=None, **fields) -> dict:
    return {
        "type": "PAYMENT",
        "description": "شراء مطبوعات للامتحانات",
        "cash_account": account("11104").pk,
        "payment_method": "CHEQUE",
        "lines": lines
        if lines is not None
        else [{"account": account("54201").pk, "amount": "1250.50", "description": "ورق"}],
        **fields,
    }


def _receipt(**fields) -> dict:
    return {
        "type": "RECEIPT",
        "description": "رسوم دراسية مودعة",
        "cash_account": account("11104").pk,
        "payment_method": "TRANSFER",
        "effective_date": time.today().isoformat(),
        "lines": [{"account": account("41101").pk, "amount": "100.00"}],
        **fields,
    }


# ---------- R14 ----------


def test_R14_dates_are_stored_as_date_and_read_in_one_explicit_form(office):
    for model, field in (
        (Voucher, "date"),
        (Voucher, "effective_date"),
        (JournalEntry, "date"),
        (JournalLine, "date"),
        (FiscalYear, "start_date"),
    ):
        assert model._meta.get_field(field).get_internal_type() == "DateField"

    revenue = client_for(office.revenue)
    today = time.today()
    # الواجهة تقرأ DD/MM/YYYY بتحليل صريح وترسل YYYY-MM-DD. غيرها لا يُخمَّن معناه.
    for wrong in (
        today.strftime("%d/%m/%Y"),
        today.strftime("%m/%d/%Y"),
        today.strftime("%d-%m-%Y"),
        f"{today.isoformat()}T00:00:00Z",
        today.strftime("%Y%m%d"),
        "اليوم",
    ):
        response = _send(revenue, "post", "/api/vouchers/", _receipt(effective_date=wrong))
        assert response.status_code == 400, wrong
        assert "effective_date" in response.json()["fields"]
    earlier = today - datetime.timedelta(days=9)
    created = _send(revenue, "post", "/api/vouchers/", _receipt(effective_date=earlier.isoformat()))
    assert created.status_code == 201, created.content
    body = created.json()
    # يوم بلا وقت ولا منطقة زمنية: لا ينزاح يوماً عند أي متصفح.
    assert (body["effective_date"], body["date"]) == (earlier.isoformat(), today.isoformat())
    assert Voucher.objects.get(pk=body["id"]).effective_date == earlier


def test_R14_voucher_day_is_the_day_in_the_college_time_zone(office):
    """قبل منتصف الليل بتوقيت الخادم وبعده بتوقيت الكلية: السند بتاريخ يوم الكلية."""
    day = time.today()
    late = datetime.datetime.combine(day, datetime.time(23, 30), tzinfo=datetime.UTC)
    office.clock.frozen.move_to(late)
    local_day = late.astimezone(time.org_tz()).date()
    assert local_day == day + datetime.timedelta(days=1) == time.today()
    voucher = submitted_payment(office.clerk)
    assert voucher.date == local_day
    voucher = services.pay(office.treasurer, advance(office, voucher).pk, version=1)
    assert voucher.effective_date == local_day == voucher.journal_entry.date


# ---------- R64 ----------


@pytest.mark.parametrize(
    "amount", [1250.5, 1250, "1,250.50", "1250.505", "-5", "1e3", "١٢٥٠", " ", "12 50", None]
)
def test_R64_amount_is_taken_as_plain_text_with_two_decimals_only(office, amount):
    clerk = client_for(office.clerk)
    body = _payment([{"account": account("54201").pk, "amount": amount}])
    for url in ("/api/vouchers/", "/api/vouchers/preview/"):
        response = _send(clerk, "post", url, body)
        if amount is None:
            # سطر بلا مبلغ بعد: مسودة تُحفظ ولا تُرسل.
            assert response.status_code in (200, 201)
            continue
        assert response.status_code == 400, (amount, response.content)
        assert response.json()["code"] == "VALIDATION_ERROR"
    assert not VoucherLine.objects.exclude(amount=0).exists()


def test_R64_server_preview_of_a_payment_equals_its_posted_entry_line_by_line(office):
    """ما تعرضه المعاينة قبل الإرسال هو ما يُرحَّل، والقواعد لم تتغير بينهما."""
    teacher = payee(office.clerk, "أستاذ متعاون")
    clerk = client_for(office.clerk)
    lines = [
        {"account": account("51101").pk, "amount": "400000.00", "payee": teacher.pk},
        {"account": account("51101").pk, "amount": "99999.99", "payee": teacher.pk},
        {"account": account("51106").pk, "amount": "0.01", "payee": teacher.pk},
    ]
    body = _payment(lines, cash_account=account("11101").pk, payment_method="CASH")

    preview = _send(clerk, "post", "/api/vouchers/preview/", body)
    assert preview.status_code == 200, preview.content
    preview = preview.json()
    assert (preview["gross_total"], preview["deductions_total"], preview["net_total"]) == (
        "500000.00",
        "1.00",
        "499999.00",
    )
    assert preview["payees"] == [
        {
            "payee": {"id": teacher.pk, "name": teacher.name},
            "gross": "500000.00",
            "deductions": "1.00",
            "net": "499999.00",
        }
    ]
    # دمغة واحدة للمستفيد في السند، على أول سطوره.
    assert [(d["rule_code"], d["amount"]) for d in preview["deductions"]] == [
        ("STAMP_PERSONAL", "1.00")
    ]
    assert [(n["line_no"], n["deductions"], n["net"]) for n in preview["lines"]] == [
        (1, "1.00", "399999.00"),
        (2, "0.00", "99999.99"),
        (3, "0.00", "0.01"),
    ]
    assert [(r["name"], r["borne_by"], r["amount"], r["count"]) for r in preview["rules"]] == [
        ("دمغة المدفوعات للأفراد", "PAYEE", "1.00", 1)
    ]
    # موقف كل بند يمسه السند: المطلوب مجموع سطوره على البند، من موازنة السنة المعتمدة.
    touched = {(b["item"]["code"], b["required"], b["exceeds"]) for b in preview["budget"]}
    assert touched == {
        (account("51101").budget_item.code, "499999.99", False),
        (account("51106").budget_item.code, "0.01", False),
    }
    # المعاينة تذكر ما يمنع الإرسال: المرفق ناقص.
    assert [i["code"] for i in preview["issues"]] == ["ATTACHMENT_REQUIRED"]
    assert preview["issues"][0]["blocks_save"] is False and preview["can_submit"] is False
    assert Voucher.objects.count() == 0  # المعاينة تحسب ولا تكتب

    created = _send(clerk, "post", "/api/vouchers/", body).json()
    voucher_id = created["id"]
    assert created["preview"]["entry"] == preview["entry"]
    attached = _send(
        clerk, "post", f"/api/vouchers/{voucher_id}/attachments/", {"attachment": upload(clerk)}
    )
    assert attached.status_code == 200 and attached.json()["preview"]["can_submit"] is True
    sent = _send(
        clerk,
        "post",
        f"/api/vouchers/{voucher_id}/submit/",
        {"revision": attached.json()["revision"]},
    )
    assert sent.status_code == 200, sent.content
    state = sent.json()
    for step in range(5):
        signer = client_for(getattr(office, SIGNERS[state["current_station"]]))
        state = _send(
            signer,
            "post",
            f"/api/vouchers/{voucher_id}/approve/",
            {"version": state["version"]},
            key=f"approve-voucher-{voucher_id}-{step}",
        ).json()
    assert (state["status"], state["entry"], state["number"]) == ("READY_TO_PAY", None, None)
    paid = _send(
        client_for(office.treasurer),
        "post",
        f"/api/vouchers/{voucher_id}/pay/",
        {"version": 1},
        key=f"pay-voucher-{voucher_id}",
    )
    assert paid.status_code == 200, paid.content
    paid = paid.json()
    assert (paid["status"], paid["number"], paid["year"]) == ("PAID", 1, time.today().year)

    # القيد المرحَّل يطابق المعاينة سطراً سطراً: الحساب والمدين والدائن والمستفيد والبيان.
    assert paid["entry"]["lines"] == preview["entry"]
    assert [
        (item["account"]["code"], item["debit"], item["credit"], (item["payee"] or {}).get("id"))
        for item in paid["entry"]["lines"]
    ] == [
        ("51101", "400000.00", "0.00", teacher.pk),
        ("51101", "99999.99", "0.00", teacher.pk),
        ("51106", "0.01", "0.00", teacher.pk),
        ("11101", "0.00", "499999.00", None),
        ("21105", "0.00", "1.00", teacher.pk),
    ]
    assert paid["net_total"] == preview["net_total"]
    posted = JournalEntry.objects.get(voucher_id=voucher_id)
    assert [
        (item.account.code, f"{item.debit:.2f}", f"{item.credit:.2f}")
        for item in posted.lines.order_by("line_no")
    ] == [(item["account"]["code"], item["debit"], item["credit"]) for item in preview["entry"]]
    # كل مبلغ في الرد نص، لا رقم.
    for name in ("gross_total", "deductions_total", "net_total"):
        assert isinstance(paid[name], str)
    assert all(
        isinstance(item[side], str)
        for item in paid["entry"]["lines"]
        for side in ("debit", "credit")
    )


def test_R64_preview_reports_what_blocks_saving_before_anything_is_saved(office):
    clerk = client_for(office.clerk)
    blocked = _send(
        clerk,
        "post",
        "/api/vouchers/preview/",
        _payment([{"account": account("54211").pk, "amount": "50000.00"}]),
    ).json()
    issue = next(i for i in blocked["issues"] if i["code"] == "ACCOUNT_NOT_ALLOWED")
    assert (issue["blocks_save"], issue["field"], issue["line"]) == (True, "account", 1)
    assert blocked["can_submit"] is False
    # المعاينة لمُعدّ النوع وحده.
    assert (
        _send(
            client_for(office.treasurer), "post", "/api/vouchers/preview/", _payment()
        ).status_code
        == 403
    )


# ---------- عدم التكرار (ARCHITECTURE 3.4) ----------


def test_approval_resent_with_the_same_key_after_a_lost_reply_runs_once(office):
    voucher = submitted_payment(office.clerk)
    vice = client_for(office.vice)
    url = f"/api/vouchers/{voucher.pk}/approve/"
    missing = _send(vice, "post", url, {"version": 1})
    assert (missing.status_code, missing.json()["code"]) == (400, "IDEMPOTENCY_KEY_REQUIRED")
    assert _send(vice, "post", url, {"version": 1}, key="short").json()["code"] == (
        "IDEMPOTENCY_KEY_INVALID"
    )

    first = _send(vice, "post", url, {"version": 1}, key="approve-attempt-0001")
    assert first.status_code == 200 and "Idempotent-Replay" not in first.headers
    # انقطع الاتصال قبل وصول الرد، فأعاد المستخدم الطلب بالمفتاح نفسه.
    again = _send(vice, "post", url, {"version": 1}, key="approve-attempt-0001")
    assert again.status_code == 200 and again.headers["Idempotent-Replay"] == "true"
    assert again.json() == first.json()
    assert again.json()["current_station"] == Station.DEAN
    assert ApprovalStep.objects.filter(voucher=voucher, action=Action.APPROVE).count() == 1
    assert IdempotencyKey.objects.filter(user=office.vice).count() == 1

    # المفتاح نفسه لطلب آخر يُرفض، ولا ينفّذ شيئاً.
    other = submitted_payment(office.clerk)
    reused = _send(
        vice,
        "post",
        f"/api/vouchers/{other.pk}/approve/",
        {"version": 1},
        key="approve-attempt-0001",
    )
    assert (reused.status_code, reused.json()["code"]) == (409, "IDEMPOTENCY_KEY_REUSED")
    other.refresh_from_db()
    assert other.current_station == Station.VICE_DEAN_1
    # رد الخطأ لا يُحفظ: الطلب المرفوض يُعاد بمفتاحه بعد زوال سببه.
    dean = client_for(office.dean)
    early = _send(
        dean, "post", f"/api/vouchers/{other.pk}/approve/", {"version": 1}, key="dean-attempt-0001"
    )
    assert early.status_code == 403
    services.approve(office.vice, other.pk, version=1)
    later = _send(
        dean, "post", f"/api/vouchers/{other.pk}/approve/", {"version": 1}, key="dean-attempt-0001"
    )
    assert later.status_code == 200 and later.json()["current_station"] == Station.VICE_DEAN_2


def test_pay_and_confirm_resent_with_the_same_key_post_one_entry_and_take_one_number(office):
    voucher = advance(office, submitted_payment(office.clerk))
    treasurer = client_for(office.treasurer)
    url = f"/api/vouchers/{voucher.pk}/pay/"
    first = _send(treasurer, "post", url, {"version": 1}, key="pay-attempt-000001")
    again = _send(treasurer, "post", url, {"version": 1}, key="pay-attempt-000001")
    assert first.status_code == again.status_code == 200 and again.json() == first.json()
    assert again.headers["Idempotent-Replay"] == "true"
    assert JournalEntry.objects.count() == 1 and first.json()["number"] == 1
    # مفتاح جديد على سند صُرف: يُرفض لأن حالته تغيّرت، ولا قيد ثانياً.
    fresh = _send(treasurer, "post", url, {"version": 1}, key="pay-attempt-000002")
    assert (fresh.status_code, fresh.json()["code"]) == (409, "VOUCHER_STATE")

    revenue = client_for(office.revenue)
    made = _send(revenue, "post", "/api/vouchers/", _receipt()).json()
    receipt_id = made["id"]
    _send(revenue, "post", f"/api/vouchers/{receipt_id}/submit/", {"revision": made["revision"]})
    fm = client_for(office.fm)
    url = f"/api/vouchers/{receipt_id}/confirm/"
    assert _send(fm, "post", url, {"version": 1}).json()["code"] == "IDEMPOTENCY_KEY_REQUIRED"
    first = _send(fm, "post", url, {"version": 1}, key="confirm-attempt-01")
    again = _send(fm, "post", url, {"version": 1}, key="confirm-attempt-01")
    assert first.json() == again.json() and first.json()["status"] == "PAID"
    assert JournalEntry.objects.count() == 2


# ---------- حدود العرض (القسم 17.4، R52) ----------


def test_finance_manager_opens_an_invoice_voucher_by_role_and_viewer_needs_view_details(office):
    clerk = client_for(office.clerk)
    created = _send(clerk, "post", "/api/vouchers/", _payment()).json()
    invoice = upload(clerk, name="invoice.pdf")
    _send(clerk, "post", f"/api/vouchers/{created['id']}/attachments/", {"attachment": invoice})
    voucher = services.submit(office.clerk, created["id"])
    voucher = services.pay(office.treasurer, advance(office, voucher).pk, version=1)
    url, file_url = f"/api/vouchers/{voucher.pk}/", f"/files/{invoice}/"

    # الأدوار الأربعة بحكم أدوارها، والمُعدّ، وأمين الخزينة في مسار السند.
    for user in (
        office.fm,
        office.dean,
        office.vice,
        office.auditor,
        office.clerk,
        office.treasurer,
    ):
        opened = client_for(user).get(url)
        assert opened.status_code == 200, user.username
        assert opened.json()["attachments"][0]["id"] == invoice
        assert client_for(user).get(file_url).status_code == 200, user.username

    viewer = client_for(office.viewer)
    assert viewer.get(url).status_code == 404
    assert viewer.get(file_url).status_code in (403, 404)
    assert viewer.get("/api/vouchers/").status_code == 403
    assert viewer.get(f"/api/vouchers/{voucher.pk}/print/").status_code == 404
    assert viewer.get(f"/api/vouchers/{voucher.pk}/versions/1/").status_code == 404
    grant(office.viewer, Permission.VIEW_DETAILS)
    assert viewer.get(url).status_code == 200
    assert viewer.get(file_url).status_code == 200
    assert [v["id"] for v in viewer.get("/api/vouchers/").json()["results"]] == [voucher.pk]
    assert viewer.get(url).json()["actions"] == []
    # يفتح ولا يكتب.
    denied = _send(viewer, "post", "/api/vouchers/", _payment())
    assert (denied.status_code, denied.json()["code"]) == (403, "FINANCIAL_WRITE_DENIED")

    # محاسب لم يُعدّ السند، ومحصّل الإيرادات، ومدير النظام: لا يفتحونه.
    for user in (office.clerk2, office.revenue, office.admin):
        assert client_for(user).get(url).status_code == 404, user.username
        assert client_for(user).get(file_url).status_code in (403, 404), user.username
    assert client_for(office.admin).get("/api/vouchers/").status_code == 403
    assert client_for(office.clerk2).get("/api/vouchers/").json()["results"] == []


def test_voucher_list_filters_and_the_cashier_sees_cash_receipts_only(office):
    paid = paid_payment(office, [row("54201", 300)])
    draft = services.create_voucher(
        office.clerk2, {"type": "PAYMENT", "description": "مسودة لم تُرسل بعد", "lines": []}
    )
    revenue = client_for(office.revenue)
    cash = _send(
        revenue,
        "post",
        "/api/vouchers/",
        _receipt(cash_account=account("11101").pk, payment_method="CASH"),
    ).json()
    bank = _send(revenue, "post", "/api/vouchers/", _receipt()).json()

    fm = client_for(office.fm)
    listed = fm.get("/api/vouchers/").json()["results"]
    assert [v["id"] for v in listed] == [bank["id"], cash["id"], draft.pk, paid.pk]
    assert [
        v["id"] for v in fm.get("/api/vouchers/?type=PAYMENT&status=PAID").json()["results"]
    ] == [paid.pk]
    assert [v["id"] for v in fm.get("/api/vouchers/?q=مسودة").json()["results"]] == [draft.pk]
    assert [v["id"] for v in fm.get("/api/vouchers/?q=1&type=PAYMENT").json()["results"]] == [
        paid.pk
    ]
    assert fm.get("/api/vouchers/?status=NOPE").status_code == 400
    row_paid = next(v for v in listed if v["id"] == paid.pk)
    assert (row_paid["number"], row_paid["year"], row_paid["net_total"]) == (
        1,
        time.today().year,
        "300.00",
    )
    assert (row_paid["type_label"], row_paid["status_label"]) == ("سند صرف", "مرحَّل")
    # أمين الخزينة: سندات الصرف وسند القبض النقدي، لا القبض البنكي.
    seen = {v["id"] for v in client_for(office.treasurer).get("/api/vouchers/").json()["results"]}
    assert seen == {paid.pk, draft.pk, cash["id"]}
    mine = client_for(office.clerk).get("/api/vouchers/?mine=true").json()["results"]
    assert [v["id"] for v in mine] == [paid.pk]


# ---------- صندوق الوارد والطباعة والخيارات ----------


def test_inbox_lists_waiting_vouchers_oldest_first_and_bulk_approval_isolates_each(office):
    first = submitted_payment(office.clerk)
    office.clock.days(2)
    second = submitted_payment(office.clerk)
    third = submitted_payment(office.clerk2)
    vice = client_for(office.vice)
    inbox = vice.get("/api/inbox/").json()["results"]
    assert [v["id"] for v in inbox] == [first.pk, second.pk, third.pk]
    assert [v["age_days"] for v in inbox] == [2, 0, 0]
    assert inbox[0]["actions"] == ["APPROVE", "RETURN"]
    assert inbox[0]["current_station_label"] == "الوكيل (الأولى)"
    assert client_for(office.admin).get("/api/inbox/").status_code == 403
    assert client_for(office.dean).get("/api/inbox/").json()["results"] == []

    # الثاني تغيّر منذ فُتح الصندوق: يُرفض وحده، والباقيان يُوافق عليهما.
    services.return_voucher(office.vice, second.pk, reason="مرفق غير مقروء", version=1)
    services.submit(office.clerk, second.pk)
    items = {"items": [{"id": v.pk, "version": 1} for v in (first, second, third)]}
    response = _send(vice, "post", "/api/inbox/approve/", items, key="bulk-attempt-0001")
    assert response.status_code == 200, response.content
    body = response.json()
    assert (body["approved"], body["refused"]) == (2, 1)
    assert [(r["id"], r["ok"], r["code"]) for r in body["results"]] == [
        (first.pk, True, ""),
        (second.pk, False, "VOUCHER_CHANGED"),
        (third.pk, True, ""),
    ]
    assert body["results"][0]["current_station"] == Station.DEAN
    # إعادة الطلب بمفتاحه: ما نُفّذ لا يُنفَّذ مرة ثانية.
    again = _send(vice, "post", "/api/inbox/approve/", items, key="bulk-attempt-0001").json()
    assert [(r["id"], r["ok"]) for r in again["results"]] == [
        (first.pk, True),
        (second.pk, False),
        (third.pk, True),
    ]
    approvals = ApprovalStep.objects.filter(action=Action.APPROVE, actor=office.vice)
    assert sorted(approvals.values_list("voucher_id", flat=True)) == [first.pk, third.pk]
    assert [v["id"] for v in vice.get("/api/inbox/").json()["results"]] == [second.pk]
    assert (
        _send(
            vice, "post", "/api/inbox/approve/", {"items": []}, key="bulk-attempt-0002"
        ).status_code
        == 400
    )
    # المُعدّ يرى ما أُعيد إليه.
    services.return_voucher(office.vice, second.pk, reason="ما زال غير مقروء", version=2)
    returned = client_for(office.clerk).get("/api/inbox/").json()["results"]
    assert [(v["id"], v["status"], v["actions"]) for v in returned] == [
        (second.pk, "RETURNED", ["EDIT", "SUBMIT", "CANCEL"])
    ]


def test_voucher_return_cancel_and_version_through_the_api(office):
    voucher = submitted_payment(office.clerk)
    vice, clerk = client_for(office.vice), client_for(office.clerk)
    blank = _send(vice, "post", f"/api/vouchers/{voucher.pk}/return/", {"version": 1, "reason": ""})
    assert blank.status_code == 400
    returned = _send(
        vice, "post", f"/api/vouchers/{voucher.pk}/return/", {"version": 1, "reason": "المبلغ خطأ"}
    )
    assert returned.status_code == 200 and returned.json()["status"] == "RETURNED"
    updated = _send(
        clerk,
        "put",
        f"/api/vouchers/{voucher.pk}/",
        {
            **_payment([{"account": account("54201").pk, "amount": "75.00"}]),
            "revision": returned.json()["revision"],
        },
    )
    assert updated.status_code == 200 and updated.json()["net_total"] == "75.00"
    resent = _send(
        clerk,
        "post",
        f"/api/vouchers/{voucher.pk}/submit/",
        {"revision": updated.json()["revision"]},
    ).json()
    assert (resent["version"], resent["current_station"]) == (2, Station.VICE_DEAN_1)
    assert [v["version"] for v in resent["versions"]] == [1, 2]
    route = {r["station"]: r["state"] for r in resent["route"]}
    assert route[Station.PREPARER] == "DONE" and route[Station.VICE_DEAN_1] == "CURRENT"
    assert route[Station.TREASURER] == "PENDING"

    first = vice.get(f"/api/vouchers/{voucher.pk}/versions/1/")
    assert first.status_code == 200
    first = first.json()
    assert (first["is_current"], first["snapshot"]["totals"]["net"]) == (False, "1000.00")
    assert [s["action"] for s in first["steps"]] == ["SUBMIT", "RETURN"]
    assert vice.get(f"/api/vouchers/{voucher.pk}/versions/9/").status_code == 404

    cancelled = _send(clerk, "post", f"/api/vouchers/{voucher.pk}/cancel/")
    assert cancelled.status_code == 200 and cancelled.json()["status"] == "CANCELLED"
    draft = _send(clerk, "post", "/api/vouchers/", _payment()).json()
    attachment = upload(clerk)
    _send(clerk, "post", f"/api/vouchers/{draft['id']}/attachments/", {"attachment": attachment})
    removed = clerk.delete(f"/api/vouchers/{draft['id']}/attachments/?attachment={attachment}")
    assert removed.status_code == 200 and removed.json()["attachments"] == []
    assert clerk.delete(f"/api/vouchers/{draft['id']}/").status_code == 204
    assert not Voucher.objects.filter(pk=draft["id"]).exists()


def test_print_data_and_form_options_come_from_the_server(office):
    settings = OrgSettings.load()
    settings.name = "كلية الاختبار"
    settings.save()
    voucher = paid_payment(office, [row("54201", 300)])
    printed = client_for(office.fm).get(f"/api/vouchers/{voucher.pk}/print/")
    assert printed.status_code == 200, printed.content
    printed = printed.json()
    assert printed["org"]["name"] == "كلية الاختبار"
    assert printed["printed_by"] == office.fm.full_name
    assert (printed["voucher"]["number"], printed["voucher"]["payment_order_no"]) == (1, 1)
    signers = [r["signer"] for r in printed["voucher"]["route"]]
    assert signers == [
        office.clerk.full_name,
        office.vice.full_name,
        office.dean.full_name,
        office.vice.full_name,
        office.fm.full_name,
        office.auditor.full_name,
        office.treasurer.full_name,
    ]

    options = client_for(office.clerk).get("/api/vouchers/options/?type=PAYMENT").json()
    assert [t["value"] for t in options["types"]] == [
        "PAYMENT",
        "TRANSFER",
        "ADVANCE",
        "CUSTODY_ISSUE",
        "CUSTODY_SETTLEMENT",
        "BANK_CHARGE",
        "FC_CONVERSION",
    ]
    line_codes = {a["code"] for a in options["line_accounts"]}
    assert "54201" in line_codes and "54211" not in line_codes
    assert {a["code"] for a in options["cash_accounts"]} == {
        "11101",
        "11102",
        "11103",
        "11104",
        "11105",
    }
    printing = next(a for a in options["line_accounts"] if a["code"] == "54201")
    assert (printing["requires_attachment"], printing["payment_class"]) == (True, "PURCHASE")
    fm_options = (
        client_for(office.fm).get("/api/vouchers/options/?type=JOURNAL&purpose=WRITE_OFF").json()
    )
    assert [t["value"] for t in fm_options["types"]] == ["JOURNAL"]
    assert {a["code"] for a in fm_options["line_accounts"]} == {"54211", "11303"}
    assert [p["value"] for p in fm_options["purposes"]] == [
        "YEAR_END_ADJUSTMENT",
        "WRITE_OFF",
        "CASH_CORRECTION",
    ]
    assert (
        client_for(office.revenue).get("/api/vouchers/options/").json()["types"][0]["value"]
        == "RECEIPT"
    )
    assert client_for(office.admin).get("/api/vouchers/options/").status_code == 403


# ---------- المسودة كما رآها مُعدّها (المراجعة 02) ----------


def _amount(value: str) -> dict:
    return _payment([{"account": account("54201").pk, "amount": value}])


def test_R48_stale_window_can_neither_save_nor_send_a_draft_changed_elsewhere(office):
    """نافذتان على مسودة واحدة: الأولى تعرض 1,000، والثانية حفظت 9,000. الأولى لا ترسل ما لم تره."""
    clerk = client_for(office.clerk)
    draft = _send(clerk, "post", "/api/vouchers/", _amount("1000.00")).json()
    url = f"/api/vouchers/{draft['id']}/"
    seen = draft["revision"]
    assert seen == 1
    attached = _send(clerk, "post", f"{url}attachments/", {"attachment": upload(clerk)}).json()
    first = attached["revision"]
    assert first > seen

    # النافذة الثانية تحفظ 9,000 بما رأته.
    second = _send(clerk, "put", url, {**_amount("9000.00"), "revision": first})
    assert second.status_code == 200
    latest = second.json()["revision"]
    assert latest > first

    # الأولى ما زالت على 1,000: لا إرسال ولا حفظ، ولا نسخة اعتماد ولا خطوة.
    for method, target, body in (
        ("post", f"{url}submit/", {"revision": first}),
        ("put", url, {**_amount("1000.00"), "revision": first}),
    ):
        refused = _send(clerk, method, target, body)
        assert refused.status_code == 409, refused.content
        error = refused.json()
        assert (error["code"], error["details"]) == ("VOUCHER_DRAFT_CHANGED", {"revision": latest})
    voucher = Voucher.objects.get(pk=draft["id"])
    assert (voucher.status, voucher.net_total) == ("DRAFT", 9000)
    assert not voucher.versions.exists() and not ApprovalStep.objects.filter(voucher=voucher)

    # بعد قراءة ما تغيّر تُرسل 9,000 مرة واحدة.
    shown = clerk.get(url).json()
    assert (shown["revision"], shown["net_total"]) == (latest, "9000.00")
    sent = _send(clerk, "post", f"{url}submit/", {"revision": latest})
    assert sent.status_code == 200 and sent.json()["status"] == "IN_APPROVAL"
    again = _send(clerk, "post", f"{url}submit/", {"revision": latest})
    assert again.status_code == 409 and again.json()["code"] == "VOUCHER_STATE"
    assert voucher.versions.count() == 1


def test_R48_a_save_or_send_that_does_not_say_which_draft_it_saw_is_refused(office):
    """طلب بلا رقم المراجعة لا يُعرف ما رآه صاحبه: لا يُحفظ فوق المسودة ولا تُرسل."""
    clerk = client_for(office.clerk)
    draft = _send(clerk, "post", "/api/vouchers/", _amount("1000.00")).json()
    url = f"/api/vouchers/{draft['id']}/"
    seen = _send(clerk, "post", f"{url}attachments/", {"attachment": upload(clerk)}).json()
    for method, target, body in (
        ("put", url, _amount("9000.00")),
        ("post", f"{url}submit/", {}),
        ("post", f"{url}submit/", {"revision": None}),
    ):
        refused = _send(clerk, method, target, body)
        assert refused.status_code == 400, (target, refused.content)
        error = refused.json()
        assert error["code"] == "VALIDATION_ERROR" and "revision" in error["fields"]
    voucher = Voucher.objects.get(pk=draft["id"])
    assert (voucher.status, voucher.net_total, voucher.revision) == (
        "DRAFT",
        1000,
        seen["revision"],
    )
    assert not voucher.versions.exists() and not ApprovalStep.objects.filter(voucher=voucher)
    # الإنشاء لا مسودة قبله، فلا رقم يُطلب له.
    assert _send(clerk, "post", "/api/vouchers/", _amount("5.00")).status_code == 201


def test_R48_changing_only_an_attachment_makes_the_other_window_stale(office):
    clerk = client_for(office.clerk)
    draft = _send(clerk, "post", "/api/vouchers/", _amount("1000.00")).json()
    url = f"/api/vouchers/{draft['id']}/"
    kept, extra = upload(clerk), upload(clerk, content=b"%PDF-1.4 other\n")
    seen = _send(clerk, "post", f"{url}attachments/", {"attachment": kept}).json()["revision"]

    added = _send(clerk, "post", f"{url}attachments/", {"attachment": extra}).json()["revision"]
    assert added > seen
    refused = _send(clerk, "post", f"{url}submit/", {"revision": seen})
    assert refused.status_code == 409 and refused.json()["code"] == "VOUCHER_DRAFT_CHANGED"
    removed = clerk.delete(f"{url}attachments/?attachment={extra}").json()["revision"]
    assert removed > added
    refused = _send(clerk, "post", f"{url}submit/", {"revision": added})
    assert refused.status_code == 409 and refused.json()["details"] == {"revision": removed}
    assert _send(clerk, "post", f"{url}submit/", {"revision": removed}).status_code == 200


def test_R57_stale_window_cannot_send_a_settlement_and_reserves_nothing(desk):
    """ما خرج ماله يُحجز عند الإرسال: إرسال بمراجعة قديمة لا ينشئ حجزاً."""
    from budgets.models import Commitment
    from tests.budgets.helpers import approved_budget, item_of
    from tests.custody.helpers import (
        ELECTRICITY,
        custodian,
        draft_settlement,
        issue,
        settlement_body,
    )

    approved_budget(desk, {item_of(ELECTRICITY).code: 100000}, reserve=500000)
    holder = custodian(desk)
    issue(desk, holder, 100000, ceiling=100000)
    voucher = draft_settlement(desk, holder, [(ELECTRICITY, 1000)])
    voucher.refresh_from_db()
    seen = voucher.revision
    services.update_voucher(
        desk.clerk, voucher.pk, settlement_body(holder, [(ELECTRICITY, 9000)]), revision=seen
    )
    with pytest.raises(AppError, check=lambda error: error.app_code == "VOUCHER_DRAFT_CHANGED"):
        services.submit(desk.clerk, voucher.pk, revision=seen)
    assert not Commitment.objects.filter(voucher=voucher).exists()
    voucher.refresh_from_db()
    sent = services.submit(desk.clerk, voucher.pk, revision=voucher.revision)
    assert Commitment.objects.get(voucher=sent, item=item_of(ELECTRICITY)).amount == 9000
