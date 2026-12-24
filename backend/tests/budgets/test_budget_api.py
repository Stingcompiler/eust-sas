"""منافذ الموازنة والاحتياط وتقرير الأداء: الأشكال، حدود الاطلاع، وثبات التعليق مع رد 409."""

import json
from decimal import Decimal

from budgets.models import Budget, ReserveTransfer
from core import time
from ledger.models import JournalEntry
from tests.budgets.helpers import WIDE, approved_budget, available, item, reserve_item, transfer
from tests.factories import PDF_BYTES, client_for, upload
from tests.vouchers.flow import advance, paid_payment, row, submitted_payment
from vouchers.models import Voucher, VoucherStatus
from workflow.paths import Station

D = Decimal
JSON = "application/json"
PRINTS = "2-17"


def _send(client, method: str, url: str, body=None, key: str | None = None):
    headers = {"Idempotency-Key": key} if key else {}
    return getattr(client, method)(url, json.dumps(body or {}), content_type=JSON, headers=headers)


def _year() -> int:
    return time.today().year


def _doc(client, tag: str) -> int:
    return upload(client, content=PDF_BYTES + tag.encode())


def _find(report: dict, code: str) -> dict:
    for chapter in report["chapters"]:
        for section in chapter["sections"]:
            for line in section.get("items", section.get("lines", [])):
                if line["item"]["code"] == code:
                    return line
    raise AssertionError(code)


# ---------- الإدخال والتأكيد ----------


def test_budget_is_entered_submitted_and_confirmed_over_the_api(desk):
    vice, dean = client_for(desk.vice), client_for(desk.dean)
    url = f"/api/budgets/{_year()}/"
    listed = vice.get("/api/budgets/").json()
    assert [(y["year"], y["status"], y["can_create"]) for y in listed] == [(_year(), None, True)]
    assert dean.get("/api/budgets/").json()[0]["can_create"] is False
    assert vice.get(url).status_code == 404

    # المنشئ الوكيل وحده، والمبالغ نصوص.
    assert _send(dean, "post", "/api/budgets/", {"year": _year()}).status_code == 403
    created = _send(vice, "post", "/api/budgets/", {"year": _year()})
    assert created.status_code == 201, created.content
    body = created.json()
    assert (body["status"], body["can_edit"], body["can_submit"], body["pre_golive"]) == (
        "DRAFT",
        True,
        False,
        False,
    )
    assert [b["code"] for b in body["blockers"]] == ["BUDGET_DOCUMENT_REQUIRED", "BUDGET_EMPTY"]
    assert _find(body, PRINTS)["ceiling"] == "0.00"

    lines = [
        {"item": item(PRINTS).pk, "ceiling": "5000000.00"},
        {"item": reserve_item().pk, "ceiling": "250000.00"},
    ]
    assert (
        _send(vice, "put", url, {"lines": [{"item": item(PRINTS).pk, "ceiling": 5}]}).status_code
        == 400
    )
    saved = _send(vice, "put", url, {"lines": lines, "document": _doc(vice, "committee")})
    assert saved.status_code == 200, saved.content
    body = saved.json()
    assert (body["totals"]["expenses"], body["totals"]["reserve"], body["totals"]["total"]) == (
        "5000000.00",
        "250000.00",
        "5250000.00",
    )
    assert body["can_submit"] is True and body["document"]["original_name"]
    assert _send(dean, "put", url, {"lines": lines}).status_code == 403

    assert _send(dean, "post", f"{url}submit/").status_code == 403
    # لوحة الوكيل تذكّره بنصيبه من الإعداد حتى يرسلها، لا حتى يؤكدها العميد.
    setup = "/api/financial-setup/"
    assert vice.get(setup).json()["budget_submitted"] is False
    assert _send(vice, "post", f"{url}submit/").json()["status"] == "PENDING_DEAN"
    status = vice.get(setup).json()
    assert (status["budget_submitted"], status["budget_approved"]) == (True, False)
    pending = dean.get("/api/budgets/pending/").json()
    assert [(p["kind"], p["year"], p["action"], p["amount"]) for p in pending] == [
        ("BUDGET", _year(), "CONFIRM", "5250000.00")
    ]
    assert vice.get("/api/budgets/pending/").json() == []

    # التأكيد يولّد قيد التخصيص: يحمل مفتاح عدم التكرار، وتكراره لا يولّد قيداً ثانياً.
    assert _send(dean, "post", f"{url}confirm/").json()["code"] == "IDEMPOTENCY_KEY_REQUIRED"
    assert _send(vice, "post", f"{url}confirm/", key="budget-confirm-1").status_code == 403
    for _ in range(2):
        confirmed = _send(dean, "post", f"{url}confirm/", key="budget-confirm-2")
        assert confirmed.status_code == 200, confirmed.content
    body = confirmed.json()
    assert (body["status"], body["confirmed_by"], body["can_edit"]) == (
        "APPROVED",
        desk.dean.full_name,
        False,
    )
    assert JournalEntry.objects.filter(source="RESERVE_EARMARK").count() == 1
    assert body["earmark_entry"] == JournalEntry.objects.get().number
    assert _send(vice, "put", url, {"lines": lines}).json()["code"] == "BUDGET_LOCKED"
    assert dean.get("/api/budgets/pending/").json() == []


def test_dean_returns_the_budget_with_a_note_over_the_api(desk):
    from budgets import budget_service
    from tests.budgets.helpers import draft_budget

    draft_budget(desk)
    budget_service.submit_budget(desk.vice, _year())
    dean = client_for(desk.dean)
    url = f"/api/budgets/{_year()}/return/"
    assert _send(dean, "post", url, key="budget-return-1").json()["code"] == "NOTE_REQUIRED"
    returned = _send(dean, "post", url, {"note": "راجع سقف الفصل الثاني"}, key="budget-return-2")
    assert (returned.json()["status"], returned.json()["note"]) == (
        "DRAFT",
        "راجع سقف الفصل الثاني",
    )
    assert (
        _send(dean, "post", f"/api/budgets/{_year()}/approve/", key="budget-x-12345").status_code
        == 404
    )


# ---------- التعليق على الموازنة عبر المنفذ ----------


def test_R22_hold_is_kept_when_the_approve_endpoint_answers_409(desk):
    """الرد 409 بمبلغ التجاوز، والسند يبقى `ON_HOLD_BUDGET` بعد الطلب: التعليق لا يتراجع مع الرفض."""
    approved_budget(desk, {PRINTS: 1000}, reserve=5000)
    voucher = advance(
        desk, submitted_payment(desk.clerk, [row("54201", 1300)]), until=Station.INTERNAL_AUDITOR
    )
    auditor = client_for(desk.auditor)
    url = f"/api/vouchers/{voucher.pk}/approve/"
    refused = _send(auditor, "post", url, {"version": voucher.version}, key="approve-held-1")
    assert refused.status_code == 409, refused.content
    body = refused.json()
    assert (body["code"], body["details"]["held"]) == ("BUDGET_EXCEEDED", True)
    assert [(o["item"]["code"], o["overrun"]) for o in body["details"]["overruns"]] == [
        (PRINTS, "300.00")
    ]
    voucher.refresh_from_db()
    assert voucher.status == VoucherStatus.ON_HOLD_BUDGET

    shown = auditor.get(f"/api/vouchers/{voucher.pk}/").json()
    assert shown["status"] == "ON_HOLD_BUDGET" and "APPROVE" in shown["actions"]
    position = {b["item"]["code"]: b for b in shown["preview"]["budget"]}[PRINTS]
    assert (position["available"], position["required"], position["overrun"]) == (
        "1000.00",
        "1300.00",
        "300.00",
    )
    assert position["exceeds"] is True and position["approved"] is True

    # الموافقة الجماعية تعرض التعليق في نتيجة السند ولا توقف غيره.
    other = advance(
        desk, submitted_payment(desk.clerk, [row("54202", 10)]), until=Station.INTERNAL_AUDITOR
    )
    items = [{"id": v.pk, "version": v.version} for v in (voucher, other)]
    bulk = _send(auditor, "post", "/api/inbox/approve/", {"items": items}, key="bulk-held-1").json()
    assert [(r["ok"], r["code"], r["status"]) for r in bulk["results"]] == [
        (False, "BUDGET_EXCEEDED", "ON_HOLD_BUDGET"),
        (True, "", "READY_TO_PAY"),
    ]

    # المناقلة عبر المنفذ بمفتاحها، وتكرار الطلب لا ينفّذها مرتين.
    minutes = _doc(auditor, "minutes")
    payload = {
        "to_item": item(PRINTS).pk,
        "amount": "300.00",
        "meeting_date": time.today().isoformat(),
        "attendees": "العميد والوكيل والمدير المالي",
        "minutes": minutes,
        "held_voucher": voucher.pk,
    }
    target = f"/api/budgets/{_year()}/transfers/"
    assert (
        _send(client_for(desk.fm), "post", target, payload, key="transfer-fm-1").status_code == 403
    )
    for _ in range(2):
        made = _send(auditor, "post", target, payload, key="transfer-auditor-1")
        assert made.status_code == 201, made.content
    assert (made.json()["status"], made.json()["amount"]) == ("EXECUTED", "300.00")
    assert ReserveTransfer.objects.count() == 1
    assert available(PRINTS) == D("1300")
    passed = _send(auditor, "post", url, {"version": voucher.version}, key="approve-held-2")
    assert passed.status_code == 200 and passed.json()["status"] == "READY_TO_PAY"


# ---------- تقرير الأداء والاحتياط ----------


def test_performance_report_shows_every_figure_of_the_item(desk):
    approved_budget(desk, {PRINTS: 5000000}, reserve=1000000)
    paid_payment(desk, [row("54201", 4800000)])
    held = advance(
        desk, submitted_payment(desk.clerk, [row("54201", 500000)]), until=Station.INTERNAL_AUDITOR
    )
    auditor = client_for(desk.auditor)
    _send(
        auditor,
        "post",
        f"/api/vouchers/{held.pk}/approve/",
        {"version": held.version},
        key="rep-hold-1",
    )
    advance(desk, submitted_payment(desk.clerk, [row("54201", 150000)]))
    transfer(desk, PRINTS, 100000)

    url = f"/api/budgets/{_year()}/report/"
    report = client_for(desk.viewer).get(url)
    assert report.status_code == 200, report.content
    report = report.json()
    assert (report["year"], report["year_to_date"], report["date_to"]) == (
        _year(),
        True,
        time.today().isoformat(),
    )
    line = _find(report, PRINTS)
    assert {
        key: line[key] for key in ("approved", "covered", "effective", "actual", "committed")
    } == {
        "approved": "5000000.00",
        "covered": "100000.00",
        "effective": "5100000.00",
        "actual": "4800000.00",
        "committed": "150000.00",
    }
    assert (line["available"], line["ratio"], line["status"]) == ("150000.00", "94.1", "HELD")
    assert [(h["voucher"], h["overrun"]) for h in line["held"]] == [(held.pk, "350000.00")]
    # بند الدمغة: فعلي 1 وحجز 1، ضمن المتاح.
    stamp = _find(report, "2-40")
    assert (stamp["actual"], stamp["committed"], stamp["status"]) == ("1.00", "1.00", "OK")

    reserve = report["reserve"]
    assert (reserve["approved"], reserve["covered"], reserve["available"], reserve["status"]) == (
        "1000000.00",
        "-100000.00",
        "900000.00",
        "RESERVE",
    )
    total, grand = report["items_total"], report["grand_total"]
    assert (total["actual"], total["committed"]) == ("4800001.00", "150001.00")
    # المغطّى من الاحتياط يخرج منه ويدخل البنود: مجموعه العام صفر.
    assert (total["covered"], grand["covered"]) == ("100000.00", "0.00")
    assert D(grand["approved"]) == D(total["approved"]) + D("1000000")
    assert (report["transfers_count"], report["held_count"]) == (1, 1)

    # شهر لا حركة فيه: فعلي المدى صفر، والمتاح موقف البند حتى نهايته.
    quiet = client_for(desk.dean).get(url, {"month": 1}).json()
    january = _find(quiet, PRINTS)
    assert (quiet["year_to_date"], january["actual"], january["covered"]) == (True, "0.00", "0.00")
    month = client_for(desk.dean).get(url, {"month": time.today().month}).json()
    assert month["year_to_date"] is False
    assert _find(month, PRINTS)["actual"] == "4800000.00"
    span = {"date_from": time.today().isoformat(), "date_to": time.today().isoformat()}
    assert _find(client_for(desk.fm).get(url, span).json(), PRINTS)["actual"] == "4800000.00"
    backwards = {"date_from": time.today().isoformat(), "date_to": f"{_year()}-01-05"}
    assert client_for(desk.fm).get(url, backwards).status_code == 400


def test_budget_reads_are_for_oversight_roles_and_the_viewer(desk):
    approved_budget(desk, reserve=1000)
    year = _year()
    urls = [
        "/api/budgets/",
        f"/api/budgets/{year}/",
        f"/api/budgets/{year}/report/",
        f"/api/budgets/{year}/reserve/",
    ]
    for reader in (desk.dean, desk.vice, desk.fm, desk.auditor, desk.viewer):
        client = client_for(reader)
        for url in urls:
            assert client.get(url).status_code == 200, (reader.username, url)
    for other in (desk.admin, desk.clerk, desk.treasurer):
        client = client_for(other)
        for url in urls:
            assert client.get(url).status_code == 403, (other.username, url)


def test_report_needs_an_approved_budget(desk):
    from tests.budgets.helpers import draft_budget

    dean = client_for(desk.dean)
    assert dean.get(f"/api/budgets/{_year()}/report/").status_code == 404
    draft_budget(desk)
    refused = dean.get(f"/api/budgets/{_year()}/report/")
    assert (refused.status_code, refused.json()["code"]) == (409, "BUDGET_NOT_APPROVED")
    reserve = dean.get(f"/api/budgets/{_year()}/reserve/").json()
    assert (reserve["approved"], reserve["can_transfer"]) == (False, False)


def test_reserve_screen_and_supplement_over_the_api(desk):
    from budgets import control

    approved_budget(desk, {PRINTS: 100000}, reserve=20000)
    owner = advance(
        desk, submitted_payment(desk.clerk, [row("54201", 150000)]), until=Station.INTERNAL_AUDITOR
    )
    control.replace_post_fact(owner, control.year_of(time.today()), {item(PRINTS).pk: D("150000")})
    vice, dean, auditor = client_for(desk.vice), client_for(desk.dean), client_for(desk.auditor)
    url = f"/api/budgets/{_year()}/reserve/"
    screen = auditor.get(url).json()
    assert (screen["ceiling"], screen["available"], screen["transferred"]) == (
        "20000.00",
        "20000.00",
        "0.00",
    )
    assert [(d["item"]["code"], d["amount"]) for d in screen["deficits"]] == [(PRINTS, "50000.00")]
    assert (screen["can_transfer"], screen["can_supplement"]) == (True, False)
    assert vice.get(url).json()["can_supplement"] is True

    target = f"/api/budgets/{_year()}/supplements/"
    payload = {"amount": "30000.00", "decision": _doc(vice, "decision")}
    assert _send(dean, "post", target, payload).status_code == 403
    made = _send(vice, "post", target, payload)
    assert made.status_code == 201, made.content
    row_id = made.json()["id"]
    assert (made.json()["status"], made.json()["can_decide"]) == ("PENDING_DEAN", False)
    pending = dean.get("/api/budgets/pending/").json()
    assert [(p["kind"], p["id"], p["amount"]) for p in pending] == [
        ("RESERVE_SUPPLEMENT", row_id, "30000.00")
    ]
    action = f"/api/reserve-supplements/{row_id}/confirm/"
    assert _send(vice, "post", action, key="supplement-vice-1").status_code == 403
    done = _send(dean, "post", action, key="supplement-dean-1")
    assert done.status_code == 200 and done.json()["status"] == "APPROVED"
    screen = auditor.get(url).json()
    assert (screen["supplements"], screen["available"]) == ("30000.00", "50000.00")
    assert [s["status"] for s in screen["supplement_requests"]] == ["APPROVED"]
    assert Budget.objects.count() == 1 and Voucher.objects.count() == 1
    assert available("2-16") == WIDE


def test_committee_confirms_and_the_auditor_executes_over_the_api(desk):
    from core.models import FinancialPolicy

    policy = FinancialPolicy.load()
    policy.reserve_transfer_member_confirmation = True
    policy.save()
    approved_budget(desk, {PRINTS: 1000}, reserve=5000)
    pending = transfer(desk, PRINTS, 400)
    auditor = client_for(desk.auditor)
    url = f"/api/reserve-transfers/{pending.pk}/"

    screen = auditor.get(f"/api/budgets/{_year()}/reserve/").json()
    shown = screen["transfers"][0]
    assert (shown["status"], shown["can_execute"], shown["can_withdraw"]) == (
        "PENDING_MEMBERS",
        False,
        True,
    )
    assert shown["waiting"] == ["العميد", "الوكيل", "المدير المالي"]
    assert screen["member_confirmation"] is True
    early = _send(auditor, "post", f"{url}execute/", key="transfer-exec-1")
    assert (early.status_code, early.json()["code"]) == (409, "TRANSFER_AWAITING_MEMBERS")
    assert _send(auditor, "post", f"{url}confirm/", key="transfer-conf-0").status_code == 403

    for index, who in enumerate((desk.dean, desk.vice, desk.fm)):
        client = client_for(who)
        mine = client.get("/api/budgets/pending/").json()
        assert [(p["kind"], p["id"], p["action"]) for p in mine] == [
            ("RESERVE_TRANSFER", pending.pk, "CONFIRM")
        ]
        done = _send(client, "post", f"{url}confirm/", key=f"transfer-conf-{index + 1}")
        assert done.status_code == 200, done.content
        assert client.get("/api/budgets/pending/").json() == []
    assert [(p["id"], p["action"]) for p in auditor.get("/api/budgets/pending/").json()] == [
        (pending.pk, "EXECUTE")
    ]
    assert (
        _send(client_for(desk.fm), "post", f"{url}execute/", key="transfer-exec-2").status_code
        == 403
    )
    done = _send(auditor, "post", f"{url}execute/", key="transfer-exec-3")
    assert done.status_code == 200 and done.json()["status"] == "EXECUTED"
    assert [c["label"] for c in done.json()["confirmations"]] == [
        "العميد",
        "الوكيل",
        "المدير المالي",
    ]
    assert available(PRINTS) == D("1400")
    assert _send(auditor, "post", f"{url}cancel/", key="transfer-exec-4").status_code == 404
