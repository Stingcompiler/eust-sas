"""مسارات طلبات العكس وصلاحياتها (القسمان 14.3 و17.4)."""

import json

from core.roles import Role
from tests.factories import UserFactory, account, client_for
from tests.reversal.helpers import BANK, line_of
from tests.vouchers import flow
from vouchers.models import ReversalRequest

PRINTS, STATIONERY = "54201", "54202"


def _no_float(value) -> bool:
    if isinstance(value, dict):
        return all(_no_float(item) for item in value.values())
    if isinstance(value, list):
        return all(_no_float(item) for item in value)
    return not isinstance(value, float)


def _post(client, url: str, body: dict, key: str | None = None):
    extra = {"HTTP_IDEMPOTENCY_KEY": key} if key else {}
    return client.post(url, json.dumps(body), content_type="application/json", **extra)


def test_reversal_from_request_to_receipt_over_the_api(office):
    voucher = flow.paid_payment(
        office, [flow.row(PRINTS, 60000), flow.row(STATIONERY, 40000)], cash=BANK
    )
    clerk = client_for(office.clerk)
    detail = clerk.get(f"/api/vouchers/{voucher.pk}/").json()
    assert "REVERSE" in detail["actions"] and detail["reversals"] == []
    assert (
        "REVERSE" not in client_for(office.fm).get(f"/api/vouchers/{voucher.pk}/").json()["actions"]
    )

    options = clerk.get(f"/api/vouchers/{voucher.pk}/reversal-options/").json()
    assert (options["can_request"], options["blocked_reason"]) == (True, "")
    assert [row["value"] for row in options["cases"]] == [
        "RECLASSIFY",
        "RECOVERED",
        "NOT_RECOVERED",
    ]
    first, second = options["lines"]
    assert (first["account"]["code"], first["amount"], first["can_recover"]) == (
        PRINTS,
        "60000.00",
        True,
    )
    assert first["can_reclassify"] and second["pending_request"] is None
    codes = [row["code"] for row in options["target_accounts"]]
    assert STATIONERY in codes and "54208" not in codes and "12104" not in codes
    assert BANK in [row["code"] for row in options["cash_accounts"]]
    assert "11105" not in [row["code"] for row in options["cash_accounts"]]

    url = f"/api/vouchers/{voucher.pk}/reversals/"
    body = {
        "case": "RECOVERED",
        "scope": "LINES",
        "reason": "فاتورة مكررة ردّ المورّد قيمتها",
        "lines": [{"line": first["id"], "amount": "60000.00"}],
        "recovered_to_account": account(BANK).pk,
    }
    # رقم JSON يُرفض، والطلب للمُعدّ بدوره.
    wrong = {**body, "lines": [{"line": first["id"], "amount": 60000.0}]}
    assert _post(clerk, url, wrong, "ask-key-0").json()["code"] == "VALIDATION_ERROR"
    for user in (office.fm, office.auditor, office.treasurer, office.revenue):
        assert _post(client_for(user), url, body, "ask-key-x").status_code == 403, user.username
    assert clerk.post(url, json.dumps(body), content_type="application/json").status_code == 400
    made = _post(clerk, url, body, "ask-key-1")
    again = _post(clerk, url, body, "ask-key-1")
    assert (made.status_code, made.json()) == (201, again.json())
    assert ReversalRequest.objects.count() == 1
    request = made.json()
    assert (request["status"], request["amount"], request["net_amount"]) == (
        "REQUESTED",
        "60000.00",
        None,
    )
    assert request["actions"] == ["WITHDRAW"] and request["entry"] is None
    assert _no_float(request)
    item = f"/api/reversals/{request['id']}/"
    options = clerk.get(f"/api/vouchers/{voucher.pk}/reversal-options/").json()
    assert options["lines"][0]["pending_request"] == request["id"]
    assert not options["lines"][0]["can_recover"]

    # صندوق كل محطة، والموافقتان بترتيبهما.
    manager, auditor, treasurer = (
        client_for(office.fm),
        client_for(office.auditor),
        client_for(office.treasurer),
    )

    def waiting(client):
        return [row["id"] for row in client.get("/api/reversals/?waiting=true").json()["results"]]

    assert (waiting(manager), waiting(auditor), waiting(treasurer)) == ([request["id"]], [], [])
    assert manager.get(item).json()["actions"] == ["APPROVE", "REJECT"]
    version = {"version": request["version"]}
    assert _post(auditor, item + "approve/", version, "approve-key-a").status_code == 403
    assert _post(clerk, item + "approve/", version, "approve-key-c").status_code == 403
    approved = _post(manager, item + "approve/", version, "approve-key-1")
    assert (approved.status_code, approved.json()["status"]) == (200, "FM_APPROVED")
    assert approved.json()["fm_approved_by"] == office.fm.full_name
    version = {"version": approved.json()["version"]}
    assert waiting(auditor) == [request["id"]]
    approved = _post(auditor, item + "approve/", version, "approve-key-2")
    assert approved.json()["status"] == "AUDITOR_APPROVED"
    assert approved.json()["entry"] is None
    version = {"version": approved.json()["version"]}
    assert waiting(treasurer) == [request["id"]]
    assert treasurer.get(item).json()["actions"] == ["RECEIVE"]
    assert _post(manager, item + "receive/", version, "receive-key-x").status_code == 403
    received = _post(treasurer, item + "receive/", version, "receive-key-1")
    replay = _post(treasurer, item + "receive/", version, "receive-key-1")
    assert (received.status_code, received.json()) == (200, replay.json())
    done = received.json()
    assert (done["status"], done["net_amount"], done["received_by"]) == (
        "POSTED",
        "60000.00",
        office.treasurer.full_name,
    )
    # إيصال الاستلام يُطبع من القيد العكسي.
    assert [
        (row["account"]["code"], row["debit"], row["credit"]) for row in done["entry"]["lines"]
    ] == [
        (PRINTS, "0.00", "60000.00"),
        (BANK, "60000.00", "0.00"),
    ]
    assert (done["entry"]["source"], done["actions"]) == ("REVERSAL", [])

    detail = clerk.get(f"/api/vouchers/{voucher.pk}/").json()
    assert [(row["id"], row["status"]) for row in detail["reversals"]] == [
        (request["id"], "POSTED")
    ]
    line = detail["lines"][0]
    assert (line["recovery"], line["recovered_amount"], line["reclassified"]) == (
        "RECOVERED",
        "60000.00",
        False,
    )
    assert line["bearing_account"]["code"] == PRINTS
    listed = manager.get(f"/api/reversals/?voucher={voucher.pk}&status=POSTED").json()["results"]
    assert [row["id"] for row in listed] == [request["id"]]


def test_reversal_is_rejected_with_a_reason_or_withdrawn_by_its_requester(office):
    voucher = flow.paid_payment(office, [flow.row(PRINTS, 60000)], cash=BANK)
    clerk, manager = client_for(office.clerk), client_for(office.fm)
    url = f"/api/vouchers/{voucher.pk}/reversals/"
    body = {
        "case": "RECLASSIFY",
        "scope": "WHOLE",
        "reason": "قُيّدت على حساب غير حسابها",
        "target_account": account(STATIONERY).pk,
    }
    first = _post(clerk, url, body, "ask-key-1").json()
    item = f"/api/reversals/{first['id']}/"
    assert first["target_account"]["code"] == STATIONERY
    refused = _post(manager, item + "reject/", {"version": first["version"], "reason": " "})
    assert refused.status_code == 400
    for user in (office.auditor, office.treasurer):
        denied = _post(
            client_for(user), item + "reject/", {"version": first["version"], "reason": "لا يصح"}
        )
        assert denied.status_code == 403, user.username
    rejected = _post(
        manager, item + "reject/", {"version": first["version"], "reason": "الحساب الأول صحيح"}
    )
    assert (rejected.status_code, rejected.json()["status"]) == (200, "REJECTED")
    assert rejected.json()["rejected_by"] == office.fm.full_name
    # رُفض فتحرر السطر، ومقدّم الطلب الثاني يسحبه.
    second = _post(clerk, url, body, "ask-key-2").json()
    assert second["status"] == "REQUESTED"
    item = f"/api/reversals/{second['id']}/"
    withdrawn = _post(clerk, item + "reject/", {"version": second["version"], "reason": "طلب خطأ"})
    assert (withdrawn.json()["status"], withdrawn.json()["rejected_by"]) == (
        "REJECTED",
        office.clerk.full_name,
    )
    assert line_of(voucher, PRINTS).reclassified is False


def test_reversal_requests_follow_the_reading_limits(office):
    voucher = flow.paid_payment(office, [flow.row(PRINTS, 60000)], cash=BANK)
    clerk = client_for(office.clerk)
    made = _post(
        clerk,
        f"/api/vouchers/{voucher.pk}/reversals/",
        {
            "case": "NOT_RECOVERED",
            "scope": "WHOLE",
            "reason": "لم يرد المورّد المبلغ",
            "debtor": flow.payee(office.clerk, "المورّد").pk,
        },
        "ask-key-1",
    ).json()
    item = f"/api/reversals/{made['id']}/"
    for user, status in (
        (office.fm, 200),
        (office.auditor, 200),
        (office.dean, 200),
        (office.clerk, 200),
        # ليس استرداداً نقدياً: لا شأن لأمين الخزينة به، لكنه محطة سنده.
        (office.treasurer, 200),
        (office.revenue, 404),
        (office.payroll, 404),
        (office.viewer, 404),
        (office.admin, 404),
    ):
        assert client_for(user).get(item).status_code == status, user.username
    assert client_for(office.revenue).get("/api/reversals/").json()["results"] == []
    assert (
        client_for(office.revenue).get(f"/api/vouchers/{voucher.pk}/reversal-options/").status_code
        == 404
    )
    # محاسب آخر بدوره يفتح خيارات عكس سند لم يُعدّه.
    other = client_for(office.clerk2).get(f"/api/vouchers/{voucher.pk}/reversal-options/")
    assert other.status_code == 200
    assert other.json()["lines"][0]["pending_request"] == made["id"]


def test_R52_a_colleague_opens_only_what_can_be_reversed(office):
    """سند قبض زميل لا يُعكس بطلب، فلا تُفتح سطوره من شاشة العكس (السؤال 290)."""
    receipt = flow.receipt(office, [flow.row("41101", 70000)])
    other = UserFactory(username="revenue2", role=Role.REVENUE_CLERK)
    url = f"/api/vouchers/{receipt.pk}/reversal-options/"
    assert client_for(other).get(url).status_code == 404
    # من يقرأ السند أصلاً يُقال له لماذا لا يُعكس.
    for reader in (office.revenue, office.fm):
        body = client_for(reader).get(url).json()
        assert body["can_request"] is False and body["blocked_reason"]
