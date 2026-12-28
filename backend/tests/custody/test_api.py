"""مسارات العهد وصلاحياتها (القسمان 11 و17.4)."""

import json

import pytest

from core import time
from core.roles import Permission
from custody.models import Custodian, CustodyCount
from tests.custody.helpers import (
    ELECTRICITY,
    FUEL,
    issue,
    items,
    new_account,
    settle,
    submitted_settlement,
)
from tests.factories import account, client_for, grant, post, upload
from tests.vouchers.flow import payee, receipt
from vouchers import opening, services

READS = ("/api/custody/custodians/", "/api/custody/counts/", "/api/custody/path/")


def _put(client, url, body):
    return client.put(url, body, content_type="application/json")


def _no_float(value) -> bool:
    """لا float في الرد: كل مبلغ نص (ARCHITECTURE 3.1)."""
    if isinstance(value, dict):
        return all(_no_float(item) for item in value.values())
    if isinstance(value, list):
        return all(_no_float(item) for item in value)
    return not isinstance(value, float)


def test_custody_is_read_by_oversight_treasurer_and_viewer_with_details(funded):
    paths = [*READS, f"/api/custody/custodians/{funded.cashier.pk}/statement/"]
    for user in (funded.dean, funded.vice, funded.fm, funded.auditor, funded.treasurer):
        client = client_for(user)
        for path in paths:
            response = client.get(path)
            assert response.status_code == 200, (user.username, path)
            assert _no_float(response.json())
    for user in (funded.clerk, funded.revenue, funded.payroll, funded.viewer, funded.admin):
        client = client_for(user)
        for path in paths:
            assert client.get(path).status_code == 403, (user.username, path)
    grant(funded.viewer, Permission.VIEW_DETAILS)
    viewer = client_for(funded.viewer)
    for path in paths:
        assert viewer.get(path).status_code == 200, path
    # البند في القائمة لمن يفتحه وحده.
    for user, shown in ((funded.treasurer, True), (funded.viewer, True), (funded.clerk, False)):
        nav = client_for(user).get("/api/auth/me/").json()["nav"]
        assert ("custody" in [i["key"] for group in nav for i in group["items"]]) is shown


def test_custody_writes_are_checked_in_the_api(funded):
    row = funded.cashier
    limits = {
        "account": row.account_id,
        "per_txn_limit": "10.00",
        "allowed_items": items(FUEL),
    }
    decision = post(client_for(funded.vice), "/api/custody/path/", {"chosen_path": "FULL"})
    assert decision.status_code == 201
    decision = decision.json()["pending"]["id"]
    count = {"custodian": row.pk, "cash_counted": "5000000.00", "receipts_total": "0.00"}
    writes = {
        "limits": ("put", f"/api/custody/custodians/{row.pk}/", {**limits, "is_active": True}),
        "create": ("post", "/api/custody/custodians/", {**limits, "payee": row.payee_id}),
        "count": ("post", "/api/custody/counts/", count),
        "path": ("post", "/api/custody/path/", {"chosen_path": "FULL"}),
        "decide": ("post", f"/api/custody/path-decisions/{decision}/confirm/", {}),
    }
    # `fm` منحته الأدوات صلاحية الحدود، فلا يُختبر عليه منعها.
    may = {
        "dean": {"decide"},
        "vice": {"path"},
        "auditor": {"count"},
        "fm": {"limits", "create"},
    }
    for name in ("dean", "vice", "auditor", "fm", "treasurer", "clerk", "viewer", "admin"):
        client = client_for(getattr(funded, name))
        for key, (method, path, body) in writes.items():
            if key in may.get(name, ()):
                continue
            response = getattr(client, method)(
                path, body, content_type="application/json", HTTP_IDEMPOTENCY_KEY=f"k-{name}-{key}"
            )
            assert response.status_code == 403, (name, key, response.content)
    assert CustodyCount.objects.count() == 0


def test_custodian_is_registered_and_limited_over_the_api(office):
    grant(office.fm, Permission.MANAGE_CUSTODY_LIMITS)
    client = client_for(office.fm)
    page = client.get("/api/custody/custodians/").json()
    assert (page["can_manage"], page["can_count"], page["custodians"]) == (True, False, [])
    assert [row["code"] for row in page["free_accounts"]] == ["11201"]
    assert not any(row["code"] == "2-99" for row in page["items"])
    person = payee(office.clerk, "أمين", "STAFF")
    body = {
        "payee": person.pk,
        "account": account("11201").pk,
        "per_txn_limit": "1500.5",
        "allowed_items": items(FUEL, ELECTRICITY),
    }
    created = post(client, "/api/custody/custodians/", body)
    assert created.status_code == 201, created.content
    row = created.json()
    assert (row["ceiling"], row["per_txn_limit"], row["balance"]) == ("0.00", "1500.50", "0.00")
    assert row["can_set_ceiling"] is False
    # رقم JSON لا يُقبل مبلغاً.
    assert (
        _put(
            client,
            f"/api/custody/custodians/{row['id']}/",
            {**body, "is_active": True, "per_txn_limit": 10},
        ).status_code
        == 400
    )
    refused = _put(
        client,
        f"/api/custody/custodians/{row['id']}/",
        {**body, "is_active": True, "ceiling": "100.00"},
    )
    assert (refused.status_code, refused.json()["code"]) == (409, "CUSTODY_CEILING_BY_VOUCHER")


def test_options_give_the_preparer_what_a_custody_voucher_needs(funded):
    row = funded.cashier
    settled = settle(funded, row, [(FUEL, 1000000)])
    waiting = submitted_settlement(funded, row, [(FUEL, 500000)])
    client = client_for(funded.clerk)
    (option,) = client.get("/api/custody/options/").json()
    assert option["id"] == row.pk
    assert (option["balance"], option["unsettled"], option["room"]) == (
        "4000000.00",
        "3500000.00",
        "1000000.00",
    )
    # كل حساب مسموح مربوط ببند من بنود العهدة.
    assert {account(FUEL).pk, account(ELECTRICITY).pk} <= set(option["accounts"])
    assert account("54201").pk not in option["accounts"]
    assert [s["id"] for s in option["open_settlements"]] == [settled.pk]
    # السند الذي يُعدَّل لا يُحسب على نفسه.
    (own,) = client.get(f"/api/custody/options/?voucher={waiting.pk}").json()
    assert own["unsettled"] == "4000000.00"
    assert client_for(funded.viewer).get("/api/custody/options/").status_code == 403


def test_settlement_through_the_api_and_its_cancellation(funded):
    row = funded.cashier
    client = client_for(funded.clerk)
    types = client.get("/api/vouchers/options/?type=CUSTODY_SETTLEMENT").json()
    paths = {t["value"]: t["path"] for t in types["types"]}
    assert (paths["CUSTODY_ISSUE"], paths["CUSTODY_SETTLEMENT"]) == ("FULL", "MEDIUM")
    codes = {a["code"] for a in types["line_accounts"]}
    assert FUEL in codes and not codes & {"52101", "52204", "54208", "54210", "54211"}

    body = {
        "type": "CUSTODY_SETTLEMENT",
        "description": "تسوية وقود",
        "custodian": row.pk,
        "cash_returned": "100.00",
        "cash_account": account("11101").pk,
        "lines": [{"account": account(FUEL).pk, "amount": "900.00"}],
    }
    preview = post(client, "/api/vouchers/preview/", body).json()
    assert (preview["gross_total"], preview["college_cost"]) == ("1000.00", "1001.00")
    assert [line["account"]["code"] for line in preview["entry"]] == [
        FUEL,
        "54210",
        "11101",
        "11201",
        "21105",
    ]
    created = post(client, "/api/vouchers/", body).json()
    assert created["custodian"]["name"] == row.payee.name
    assert (created["cash_returned"], created["path"]) == ("100.00", "MEDIUM")
    assert created["cancel_needs_proof"] is False
    pk = created["id"]
    attached = post(client, f"/api/vouchers/{pk}/attachments/", {"attachment": upload(client)})
    seen = {"revision": attached.json()["revision"]}
    sent = post(client, f"/api/vouchers/{pk}/submit/", seen).json()
    assert (sent["status"], sent["cancel_needs_proof"]) == ("IN_APPROVAL", True)

    bare = post(client, f"/api/vouchers/{pk}/cancel/")
    assert (bare.status_code, bare.json()["code"]) == (400, "RELEASE_REASON_REQUIRED")
    unproven = post(client, f"/api/vouchers/{pk}/cancel/", {"reason": "رُدّ النقد إلى العهدة"})
    assert unproven.json()["code"] == "ATTACHMENT_REQUIRED"
    proof = upload(client, content=b"%PDF-1.4 proof\n")
    done = post(
        client,
        f"/api/vouchers/{pk}/cancel/",
        {"reason": "رُدّ النقد إلى العهدة", "attachment": proof},
    )
    assert (done.status_code, done.json()["status"]) == (200, "CANCELLED")


def test_statement_shows_movements_ages_and_their_vouchers(funded):
    row = funded.cashier
    settled = settle(funded, row, [(FUEL, 1000000)])
    waiting = submitted_settlement(funded, row, [(FUEL, 250000)])
    receipt(funded)
    url = f"/api/custody/custodians/{row.pk}/statement/"
    body = client_for(funded.treasurer).get(url).json()
    assert (body["issued"], body["settled"], body["unsettled"]) == (
        "5000000.00",
        "1000000.00",
        "4000000.00",
    )
    assert body["pending_settlements"] == f"{waiting.gross_total:.2f}"
    assert [(b["key"], b["amount"]) for b in body["buckets"]] == [
        ("D30", "4000000.00"),
        ("D60", "0.00"),
        ("D90", "0.00"),
        ("OVER", "0.00"),
    ]
    assert [(r["source_label"], r["balance"]) for r in body["lines"]] == [
        ("صرف عهدة", "5000000.00"),
        ("تسوية عهدة", "4000000.00"),
    ]
    assert body["lines"][1]["voucher"] == settled.pk
    assert client_for(funded.fm).get("/api/custody/custodians/999999/statement/").status_code == 404


def test_statement_of_an_opening_balance(desk):
    from tests.custody.helpers import custodian

    person = payee(desk.clerk, "أمين قائم", "STAFF")
    voucher = opening.save(
        desk.fm, [{"account": account("11201").pk, "amount": 700, "payee": person.pk}]
    )
    voucher = services.submit(desk.fm, voucher.pk)
    services.confirm(desk.auditor, voucher.pk, version=voucher.version)
    row = custodian(desk, payee=person)
    listed = client_for(desk.fm).get("/api/custody/custodians/").json()["custodians"][0]
    assert (listed["balance"], listed["can_set_ceiling"]) == ("700.00", True)
    url = f"/api/custody/custodians/{row.pk}/statement/"
    (line,) = client_for(desk.fm).get(url).json()["lines"]
    assert (line["source_label"], line["issued"], line["voucher"]) == (
        "رصيد افتتاحي",
        "700.00",
        voucher.pk,
    )


def test_count_over_the_api_is_recorded_once_per_key(funded):
    client = client_for(funded.auditor)
    body = {"custodian": funded.cashier.pk, "cash_counted": "4999000.00", "receipts_total": "0.00"}
    seen = post(client, "/api/custody/counts/preview/", body).json()
    assert seen == {
        "expected": "5000000.00",
        "difference": "-1000.00",
        "pending_settlements": "0.00",
        "note_required": True,
    }

    def save(key, **extra):
        return client.post(
            "/api/custody/counts/",
            json.dumps({**body, **extra}),
            content_type="application/json",
            HTTP_IDEMPOTENCY_KEY=key,
        )

    assert save("count-key-0").json()["code"] == "COUNT_NOTE_REQUIRED"
    first = save("count-key-1", note="نقص يُحقَّق فيه")
    again = save("count-key-1", note="نقص يُحقَّق فيه")
    assert (first.status_code, first.json()) == (201, again.json())
    assert CustodyCount.objects.count() == 1
    (listed,) = client.get(f"/api/custody/counts/?custodian={funded.cashier.pk}").json()["results"]
    assert (listed["difference"], listed["counted_by"]) == ("-1000.00", funded.auditor.full_name)


def test_path_decision_reaches_the_dean_confirmations(funded):
    vice, dean = client_for(funded.vice), client_for(funded.dean)
    asked = post(vice, "/api/custody/path/", {"chosen_path": "FULL", "note": "مبالغ كبيرة"}).json()
    assert (asked["current"], asked["pending"]["chosen_path"]) == ("MEDIUM", "FULL")
    (item,) = [i for i in dean.get("/api/confirmations/").json()["items"]]
    assert (item["kind"], item["subject"]) == ("CUSTODY_PATH", "المسار الكامل")
    done = post(dean, f"/api/custody/path-decisions/{item['id']}/confirm/").json()
    assert (done["current"], done["pending"]) == ("FULL", None)
    assert done["history"][0]["confirmed_by"] == funded.dean.full_name
    assert post(dean, f"/api/custody/path-decisions/{item['id']}/later/").status_code == 404


def test_setup_status_counts_active_custodians(funded):
    body = client_for(funded.fm).get("/api/financial-setup/").json()
    assert (body["custodians"], body["can_manage_custody"]) == (1, True)
    Custodian.objects.update(is_active=False)
    assert client_for(funded.vice).get("/api/financial-setup/").json()["custodians"] == 0


@pytest.mark.parametrize("extra", [0, 1])
def test_statement_pages_belong_to_one_custodian(funded, extra):
    """رصيد أمين لا يدخل كشف غيره."""
    from tests.custody.helpers import custodian

    other = custodian(funded, "أمين ثان", on=new_account(funded))
    issue(funded, other, 100 + extra, ceiling=1000)
    url = f"/api/custody/custodians/{other.pk}/statement/?date_to={time.today()}"
    assert client_for(funded.fm).get(url).json()["unsettled"] == f"{100 + extra}.00"
