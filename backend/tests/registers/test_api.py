"""مسارات السجلات وصلاحياتها (القسم 17.4، R52): الأشكال، والمبالغ نصوص، ومن يفتح ماذا."""

import json
import uuid

from core.models import Attachment
from tests.factories import account, client_for
from tests.registers import helpers
from tests.registers.helpers import EQUIPMENT, card, cards_of, month
from tests.reversal.helpers import line_of
from tests.vouchers import flow


def _key(name: str) -> str:
    return str(uuid.uuid5(uuid.NAMESPACE_OID, name))


def _send(client, method: str, url: str, body: dict | None = None, key: str | None = None):
    extra = {"HTTP_IDEMPOTENCY_KEY": key} if key else {}
    return getattr(client, method)(
        url, json.dumps(body or {}), content_type="application/json", **extra
    )


def test_lease_from_entry_to_report_over_the_api(office):
    helpers.allow_leases(office)
    renter = helpers.tenant(office)
    revenue, fm = client_for(office.revenue), client_for(office.fm)
    place = _send(revenue, "post", "/api/premises/", {"name": "بوفيه الطلاب", "location": "الساحة"})
    assert place.status_code == 201
    assert (
        _send(revenue, "post", "/api/premises/", {"name": "بوفيه  الطلاب"}).json()["code"]
        == "PREMISES_EXISTS"
    )
    body = {
        "tenant": renter.pk,
        "premises": place.json()["id"],
        "monthly_rent": "50000.00",
        "start_date": month(-5).isoformat(),
        "end_date": helpers.month_end(month()).isoformat(),
        "due_day": 1,
        "deposit_amount": "100000.00",
        "attachment": helpers.document(office.revenue),
    }
    made = _send(revenue, "post", "/api/leases/", body)
    assert made.status_code == 201, made.json()
    lease = made.json()
    assert lease["status"] == "PENDING_FM" and lease["actions"] == ["WITHDRAW"]
    url = f"/api/leases/{lease['id']}/"
    assert fm.get(url).json()["actions"] == ["CONFIRM", "REJECT"]
    done = _send(fm, "post", f"{url}confirm/", key=_key("lease-1")).json()
    assert (done["status"], done["confirmed_by"]) == ("ACTIVE", office.fm.full_name)
    assert _send(fm, "post", f"{url}confirm/", key=_key("lease-1")).status_code == 200
    options = revenue.get("/api/leases/options/").json()
    assert options[0]["months"][0] == {
        "month": month(-5).isoformat(),
        "due_on": month(-5).isoformat(),
        "remaining": "50000.00",
    }
    receipt = {
        "type": "RECEIPT",
        "description": "إيجار البوفيه",
        "cash_account": account("11104").pk,
        "payment_method": "TRANSFER",
        "reference_no": "",
        "effective_date": month().isoformat(),
        "lines": [
            {
                "account": account("41202").pk,
                "amount": "50000.00",
                "lease": lease["id"],
                "rent_month": month(-5).isoformat(),
            }
        ],
    }
    saved = _send(revenue, "post", "/api/vouchers/", receipt)
    assert saved.status_code == 201, saved.json()
    line = saved.json()["lines"][0]
    assert line["lease"]["tenant"] == renter.name and line["rent_month"] == month(-5).isoformat()
    report = fm.get("/api/leases/").json()
    assert report["totals"] == {
        "due": "300000.00",
        "paid": "0.00",
        "overdue": "300000.00",
        "deposit_held": "0.00",
    }
    assert report["rows"][0]["overdue_months"] == 6 and not report["can_create"]


def test_R52_registers_open_only_for_who_works_on_them(office):
    lease = helpers.active_lease(office)
    asset = cards_of(helpers.purchase(office, card(1000)))[0]
    open_to = {
        "leases": {"revenue", "fm", "auditor", "dean", "vice"},
        "assets": {"clerk", "fm", "auditor", "dean", "vice"},
    }
    urls = {
        "leases": ("/api/leases/", f"/api/leases/{lease.pk}/", "/api/premises/"),
        "assets": ("/api/assets/", f"/api/assets/{asset.pk}/", "/api/assets/match/"),
    }
    names = ("revenue", "clerk", "fm", "auditor", "dean", "vice", "treasurer", "viewer", "admin")
    for name in names:
        client = client_for(getattr(office, name))
        nav = client.get("/api/auth/me/").json()["nav"]
        shown = {item["key"] for group in nav for item in group["items"]}
        for key, paths in urls.items():
            allowed = name in open_to[key]
            assert (key in shown) == allowed, (name, key)
            for path in paths:
                assert client.get(path).status_code == (200 if allowed else 403), (name, path)
    # صورة العقد كذلك.
    image = Attachment.objects.get(pk=lease.attachment_id)
    assert client_for(office.revenue).get(f"/files/{image.pk}/").status_code == 200
    assert client_for(office.treasurer).get(f"/files/{image.pk}/").status_code in (403, 404)


def test_asset_cards_travel_with_the_voucher_and_the_reversal_request(office):
    clerk = client_for(office.clerk)
    body = {
        "type": "PAYMENT",
        "description": "أجهزة المعمل",
        "cash_account": account("11104").pk,
        "payment_method": "CHEQUE",
        "lines": [
            {
                "account": account(EQUIPMENT).pk,
                "amount": "300.00",
                "assets": [
                    {"description": "شاشة", "cost": "100.00", "serial_no": "S-1"},
                    {"description": "حاسوب", "cost": "200.00", "location": "المعمل"},
                ],
            }
        ],
    }
    saved = _send(clerk, "post", "/api/vouchers/", body).json()
    cards = saved["lines"][0]["assets"]
    assert [(c["description"], c["cost"], c["status"]) for c in cards] == [
        ("شاشة", "100.00", "PENDING"),
        ("حاسوب", "200.00", "PENDING"),
    ]
    voucher = helpers.purchase(office, card(100000, "طابعة"), card(50000, "ماسح"))
    first, second = cards_of(voucher)
    options = clerk.get(f"/api/vouchers/{voucher.pk}/reversal-options/").json()
    line = options["lines"][0]
    assert line["is_asset"] and line["can_recover"]
    assert [(c["id"], c["cost"], c["can_return"]) for c in line["assets"]] == [
        (first.pk, "100000.00", True),
        (second.pk, "50000.00", True),
    ]
    assert EQUIPMENT in [a["code"] for a in options["asset_accounts"]]
    request = {
        "case": "RECOVERED",
        "scope": "LINES",
        "reason": "الطابعة معيبة",
        "recovered_to_account": account("11104").pk,
        "lines": [
            {
                "line": line_of(voucher, EQUIPMENT).pk,
                "assets": [{"asset": first.pk, "kind": "RETURN"}],
            }
        ],
    }
    made = _send(clerk, "post", f"/api/vouchers/{voucher.pk}/reversals/", request, key=_key("r-1"))
    assert made.status_code == 201, made.json()
    row = made.json()["lines"][0]
    assert row["amount"] == "100000.00"
    assert [(a["asset"], a["kind"], a["amount"]) for a in row["assets"]] == [
        (first.pk, "RETURN", "100000.00")
    ]
    after = clerk.get(f"/api/vouchers/{voucher.pk}/reversal-options/").json()["lines"][0]
    assert [c["can_return"] for c in after["assets"]] == [False, True]


def test_asset_register_search_change_and_disposal_over_the_api(office):
    helpers.purchase(office, card(1000, "مكيف", location="القاعة 1"), card(2000, "مولّد"))
    # بطاقة مسودة لا تظهر إلا بحالتها.
    flow.draft_payment(office.clerk, [helpers.asset_row(card(5, "مسودة"))])
    clerk, fm = client_for(office.clerk), client_for(office.fm)
    rows = clerk.get("/api/assets/").json()["results"]
    assert {row["description"] for row in rows} == {"مكيف", "مولّد"}
    pending = clerk.get("/api/assets/?status=PENDING").json()["results"]
    assert [row["description"] for row in pending] == ["مسودة"]
    found = clerk.get("/api/assets/", {"q": "القاعة"}).json()["results"]
    url = f"/api/assets/{found[0]['id']}/"
    assert clerk.get(url).json()["actions"] == ["UPDATE"]
    moved = _send(clerk, "put", url, {"location": "القاعة 2", "keeper": "", "status": "IN_USE"})
    assert moved.status_code == 200, moved.json()
    assert moved.json()["changes"][0]["to_location"] == "القاعة 2"
    decision = helpers.document(office.fm)
    gone = _send(fm, "post", f"{url}dispose/", {"attachment": decision}, key=_key("d-1")).json()
    assert gone["status"] == "DISPOSED" and gone["actions"] == []
    match = fm.get("/api/assets/match/").json()
    assert match["matched"] and match["cards_total"] == match["ledger_total"] == "3000.00"


def test_R52_a_deposit_refund_shows_the_clerk_no_rent(office):
    """القابض يرى الإيجار، ومن يردّ التأمين يرى ما بقي تأمينه وحده (السؤال 290)."""
    held = helpers.active_lease(office)
    helpers.pay_deposit(office, held)
    helpers.active_lease(office, helpers.tenant(office, "كشك"))
    url = "/api/leases/options/"
    for reader in (office.revenue, office.fm, office.auditor):
        rows = client_for(reader).get(url).json()
        assert len(rows) == 2 and all(row["months"] for row in rows)
    clerk = client_for(office.clerk).get(url)
    assert "monthly_rent" not in clerk.json()[0]
    assert [(row["id"], row["months"]) for row in clerk.json()] == [(held.pk, [])]
    for stranger in (office.payroll, office.treasurer, office.viewer, office.admin):
        assert client_for(stranger).get(url).status_code == 403, stranger.username
    # رُدّ التأمين كله: لا عقد يُربط به.
    flow.paid_payment(office, [flow.row("21102", 100000, payee=held.tenant.root, lease=held.pk)])
    assert client_for(office.clerk).get(url).json() == []
