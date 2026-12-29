"""مسارات مطابقة البنك والعملة الأجنبية وتقارير التسويات، وصلاحياتها (الأقسام 13 و14 و17.4)."""

import json

from accounts.models import Period
from banking.models import BankReconciliation
from core import time
from core.roles import Permission
from ledger import balances
from tests.banking import helpers
from tests.banking.helpers import day
from tests.factories import account, client_for, grant, post, upload
from tests.vouchers import flow
from vouchers.models import Voucher, VoucherStatus

BANK = "11104"
READS = (
    "/api/banking/",
    "/api/reports/overruns/",
    "/api/reports/deductions-due/",
    "/api/reports/fc-treasury/",
    "/api/reports/receivables/",
)


def _no_float(value) -> bool:
    """لا float في الرد: كل مبلغ نص (ARCHITECTURE 3.1)."""
    if isinstance(value, dict):
        return all(_no_float(item) for item in value.values())
    if isinstance(value, list):
        return all(_no_float(item) for item in value)
    return not isinstance(value, float)


def _send(client, method: str, url: str, body: dict, key: str | None = None):
    extra = {"HTTP_IDEMPOTENCY_KEY": key} if key else {}
    call = getattr(client, method)
    return call(url, json.dumps(body), content_type="application/json", **extra)


def _month_of(body: dict, code: str, month: int) -> dict:
    row = next(row for row in body["accounts"] if row["account"]["code"] == code)
    return next(item for item in row["months"] if item["month"] == month)


def test_settlement_screens_are_opened_by_those_who_may_read_them(office):
    allowed = {
        "/api/banking/": ("dean", "vice", "fm", "auditor", "treasurer", "clerk"),
        "/api/reports/overruns/": ("dean", "vice", "fm", "auditor", "viewer"),
        "/api/reports/deductions-due/": ("dean", "vice", "fm", "auditor", "viewer", "clerk"),
        "/api/reports/fc-treasury/": (
            "dean",
            "vice",
            "fm",
            "auditor",
            "viewer",
            "treasurer",
            "clerk",
        ),
        "/api/reports/receivables/": (
            "dean",
            "vice",
            "fm",
            "auditor",
            "clerk",
            "revenue",
            "payroll",
        ),
    }
    everyone = (
        "dean",
        "vice",
        "fm",
        "auditor",
        "treasurer",
        "clerk",
        "revenue",
        "payroll",
        "viewer",
        "admin",
    )
    for name in everyone:
        client = client_for(getattr(office, name))
        for path in READS:
            response = client.get(path)
            expected = 200 if name in allowed[path] else 403
            assert response.status_code == expected, (name, path)
            assert _no_float(response.json())
    # المشاهد بصلاحية التفاصيل يفتح المطابقات، وبصلاحية المرتبات يرى السلف.
    viewer = client_for(office.viewer)
    grant(office.viewer, Permission.VIEW_DETAILS)
    assert viewer.get("/api/banking/").status_code == 200
    sections = viewer.get("/api/reports/receivables/").json()["sections"]
    assert [row["account"]["code"] for row in sections] == ["11303"]
    grant(office.viewer, Permission.VIEW_PAYROLL)
    sections = viewer.get("/api/reports/receivables/").json()["sections"]
    assert [row["account"]["code"] for row in sections] == ["11303", "11301"]
    # معدّ الرواتب يرى السلف وحدها.
    sections = client_for(office.payroll).get("/api/reports/receivables/").json()["sections"]
    assert [row["account"]["code"] for row in sections] == ["11301"]


def test_reconciliation_through_the_api_from_opening_to_approval(office):
    office.clock.to(day(5, 20))
    helpers.deposit(office, BANK, 1000000, day(5, 20))
    cheque = flow.paid_payment(office, [flow.row("54201", 300000)], cash=BANK)
    office.clock.to(day(6, 2))
    clerk, manager = client_for(office.clerk), client_for(office.fm)

    overview = clerk.get("/api/banking/").json()
    assert (overview["can_prepare"], overview["can_approve"]) == (True, False)
    month = _month_of(overview, BANK, 5)
    assert (month["status"], month["overdue"], month["closing"]) == ("REQUIRED", True, "700000.00")
    assert _month_of(overview, BANK, 4)["status"] == "EXEMPT"
    assert _month_of(overview, "11102", 5)["status"] == "EXEMPT"

    opening = {"account": account(BANK).pk, "year": day(5).year, "month": 5}
    for user in (office.fm, office.treasurer, office.revenue, office.viewer):
        assert post(client_for(user), "/api/banking/reconciliations/", opening).status_code == 403
    created = post(clerk, "/api/banking/reconciliations/", opening)
    assert created.status_code == 201, created.content
    body = created.json()
    url = f"/api/banking/reconciliations/{body['id']}/"
    assert (body["status"], body["unexplained"], body["actions"]) == ("DRAFT", None, ["EDIT"])
    assert [row["code"] for row in body["blockers"]] == [
        "STATEMENT_BALANCE_REQUIRED",
        "STATEMENT_FILE_REQUIRED",
    ]
    deposit_line, cheque_line = body["lines"]
    assert (cheque_line["voucher"]["id"], cheque_line["credit"]) == (cheque.pk, "300000.00")
    assert not cheque_line["cleared"] and not cheque_line["carried"]

    # رقم JSON يُرفض: المبلغ نص.
    bad = _send(clerk, "put", url, {"version": body["version"], "statement_balance": 1000000.0})
    assert (bad.status_code, bad.json()["code"]) == (400, "VALIDATION_ERROR")
    saved = _send(
        clerk,
        "put",
        url,
        {
            "version": body["version"],
            "statement_balance": "1000000.00",
            "statement_file": upload(clerk, b"%PDF-1.4 statement of may\n"),
            "cleared": [deposit_line["id"]],
        },
    )
    assert saved.status_code == 200, saved.content
    body = saved.json()
    assert (body["book_balance"], body["payments_outstanding"], body["unexplained"]) == (
        "700000.00",
        "300000.00",
        "0.00",
    )
    assert body["blockers"] == [] and body["statement_file"]["mime"] == "application/pdf"
    assert _no_float(body)
    # كشف البنك المرفق يُفتح بصلاحية المطابقة.
    file_url = f"/files/{body['statement_file']['id']}/"
    assert client_for(office.treasurer).get(file_url).status_code == 200
    assert client_for(office.revenue).get(file_url).status_code == 404

    approve = url + "approve/"
    version = {"version": body["version"], "lines_key": body["lines_key"]}
    # اعتماد لا يقول ما عُرض عليه يُرفض قبل أي كتابة.
    blind = _send(manager, "post", approve, {"version": body["version"]}, "approve-key-0")
    assert (blind.status_code, blind.json()["code"]) == (400, "VALIDATION_ERROR")
    for user in (office.clerk, office.auditor, office.dean):
        refused = _send(client_for(user), "post", approve, version, "approve-key-x")
        assert refused.status_code == 403, user.username
    assert manager.get(url).json()["actions"] == ["APPROVE"]
    # وما عُرض عليه غير ما في الخادم الآن: لا اعتماد.
    unseen = _send(manager, "post", approve, {**version, "lines_key": "0" * 32}, "approve-key-00")
    assert (unseen.status_code, unseen.json()["code"]) == (409, "RECONCILIATION_CHANGED")
    assert manager.get(url).json()["status"] == "DRAFT"
    first = _send(manager, "post", approve, version, "approve-key-1")
    again = _send(manager, "post", approve, version, "approve-key-1")
    assert (first.status_code, first.json()) == (200, again.json())
    assert (first.json()["status"], first.json()["approved_by"]) == (
        "APPROVED",
        office.fm.full_name,
    )
    assert BankReconciliation.objects.get().version == body["version"] + 1
    stale = _send(manager, "post", approve, version, "approve-key-2")
    assert (stale.status_code, stale.json()["code"]) == (409, "RECONCILIATION_CHANGED")
    # الشهر التالي مطلوب بشيكه المعلَّق، ولم ينتهِ بعد فليس متأخراً.
    month = _month_of(clerk.get("/api/banking/").json(), BANK, 6)
    assert (month["status"], month["overdue"]) == ("REQUIRED", False)


def test_bank_charge_is_entered_through_the_voucher_api(office):
    office.clock.to(day(5, 20))
    helpers.deposit(office, BANK, 1000000, day(5, 20))
    office.clock.to(day(6, 2))
    rec = helpers.open_month(office, BANK, 5)
    clerk = client_for(office.clerk)
    options = clerk.get("/api/vouchers/options/?type=BANK_CHARGE").json()
    assert "BANK_CHARGE" in [row["value"] for row in options["types"]]
    assert [row["code"] for row in options["line_accounts"]] == ["54208"]
    assert {row["kind"] for row in options["cash_accounts"]} == {"BANK"}
    body = {
        "type": "BANK_CHARGE",
        "description": "عمولة كشف مايو",
        "cash_account": account(BANK).pk,
        "effective_date": day(5, 31).isoformat(),
        "reconciliation": rec.pk,
        "lines": [{"account": account("54208").pk, "amount": "5500.00"}],
    }
    created = post(clerk, "/api/vouchers/", body)
    assert created.status_code == 201, created.content
    voucher = created.json()
    assert voucher["reconciliation"] == {
        "id": rec.pk,
        "account": {"id": account(BANK).pk, "code": BANK, "name": account(BANK).name},
        "year": day(5).year,
        "month": 5,
        "status": "DRAFT",
        "status_label": "مسودة",
    }
    assert (voucher["path"], voucher["preview"]["deductions"]) == ("BANK_CHARGE", [])
    detail = clerk.get(f"/api/banking/reconciliations/{rec.pk}/").json()
    assert [(row["id"], row["amount"]) for row in detail["charges"]] == [(voucher["id"], "5500.00")]


def test_fc_vouchers_carry_their_rate_and_the_server_computes_the_value(office):
    revenue, clerk = client_for(office.revenue), client_for(office.clerk)
    usd = account("11105")
    options = revenue.get("/api/vouchers/options/?type=RECEIPT").json()
    assert {"code": "11105", "currency": "USD"}.items() <= next(
        row for row in options["cash_accounts"] if row["code"] == "11105"
    ).items()
    # حسابات العملة لا تظهر لسند لا يحرّكها.
    transfer = clerk.get("/api/vouchers/options/?type=TRANSFER").json()
    assert "11105" not in [row["code"] for row in transfer["cash_accounts"]]

    body = {
        "type": "RECEIPT",
        "description": "رسوم طالب وافد بالدولار",
        "cash_account": usd.pk,
        "payment_method": "CASH",
        "effective_date": time.today().isoformat(),
        "fx_rate": "570",
        "lines": [{"fc_amount": "1000.00"}],
    }
    preview = post(revenue, "/api/vouchers/preview/", body).json()
    assert preview["fc"] == {
        "currency": "USD",
        "fc_amount": "1000.00",
        "fx_rate": "570.000000",
        "value": "570000.00",
        "exit_rate": None,
        "book": None,
        "difference": None,
    }
    assert [(row["account"]["code"], row["debit"], row["credit"]) for row in preview["entry"]] == [
        ("11105", "570000.00", "0.00"),
        ("21201", "0.00", "570000.00"),
    ]
    assert preview["entry"][0]["fc_amount"] == "1000.00"
    created = post(revenue, "/api/vouchers/", body)
    assert created.status_code == 201, created.content
    voucher = created.json()
    (line,) = voucher["lines"]
    assert (line["account"]["code"], line["amount"], line["fc_amount"]) == (
        "21201",
        "570000.00",
        "1000.00",
    )
    assert (voucher["fx_rate"], voucher["net_total"]) == ("570.000000", "570000.00")
    assert _no_float(voucher)
    # بلا سعر لا يُحفظ السند.
    missing = post(revenue, "/api/vouchers/", {**body, "fx_rate": None})
    assert (missing.status_code, missing.json()["code"]) == (400, "FX_RATE_REQUIRED")
    submitted = post(
        revenue, f"/api/vouchers/{voucher['id']}/submit/", {"revision": voucher["revision"]}
    )
    assert submitted.status_code == 200, submitted.content
    report = client_for(office.fm).get("/api/reports/fc-treasury/").json()
    assert report["accounts"][0]["fc_balance"] == "0.00"
    assert balances.fc_balance(usd) == 0


def test_period_is_closed_and_reopened_by_the_finance_manager_over_the_api(office):
    period = Period.objects.get(fiscal_year__year=day(3).year, month=3)
    url = f"/api/fiscal-periods/{period.pk}/"
    for user in (office.auditor, office.dean, office.clerk, office.admin, office.viewer):
        assert post(client_for(user), url + "close/").status_code == 403, user.username
    manager = client_for(office.fm)
    listing = manager.get("/api/fiscal-years/").json()
    assert listing["may_manage_periods"] is True
    assert (
        client_for(office.auditor).get("/api/fiscal-years/").json()["may_manage_periods"] is False
    )
    closed = post(manager, url + "close/")
    assert closed.status_code == 200, closed.content
    months = {row["month"]: row["status"] for row in closed.json()["years"][0]["periods"]}
    assert (months[3], months[4]) == ("CLOSED", "OPEN")
    assert post(manager, url + "close/").json()["code"] == "PERIOD_STATE"
    assert post(manager, url + "reopen/").status_code == 200
    assert post(manager, url + "erase/").status_code == 404
    assert post(manager, "/api/fiscal-periods/999999/close/").status_code == 404


def test_deductions_due_by_month_and_their_remittance_draft(office):
    """القسم 14.2: رصيد كل حساب استقطاع وتفصيله بالشهر، ومسودة سند توريده بلا دمغة ولا موازنة."""
    office.clock.to(day(5, 20))
    flow.paid_payment(office, [flow.row("54201", 1000)])
    office.clock.to(day(6, 2))
    flow.paid_payment(office, [flow.row("54201", 2000)])
    clerk = client_for(office.clerk)
    report = clerk.get("/api/reports/deductions-due/").json()
    stamp = next(row for row in report["sections"] if row["account"]["code"] == "21105")
    assert (stamp["balance"], stamp["pending"], stamp["can_remit"]) == ("2.00", "0.00", True)
    assert [(row["month"], row["withheld"], row["balance"]) for row in stamp["months"]] == [
        (5, "1.00", "1.00"),
        (6, "1.00", "2.00"),
    ]
    assert report["total"] == "2.00"
    idle = next(row for row in report["sections"] if row["account"]["code"] == "21103")
    assert (idle["balance"], idle["can_remit"], idle["months"]) == ("0.00", False, [])
    # الزر للمُعدّ وحده.
    assert (
        client_for(office.fm).get("/api/reports/deductions-due/").json()["sections"][2]["can_remit"]
        is False
    )
    body = {"account": account("21105").pk}
    for user in (office.fm, office.auditor, office.revenue):
        refused = post(client_for(user), "/api/reports/deductions-due/remit/", body)
        assert refused.status_code == 403, user.username
    made = post(clerk, "/api/reports/deductions-due/remit/", body)
    assert made.status_code == 201, made.content
    voucher = Voucher.objects.get(pk=made.json()["voucher"])
    (line,) = voucher.lines.all()
    assert (voucher.type, voucher.status, line.account.code, line.amount) == (
        "PAYMENT",
        VoucherStatus.DRAFT,
        "21105",
        2,
    )
    detail = clerk.get(f"/api/vouchers/{voucher.pk}/").json()
    # بلا دمغة ولا فحص موازنة.
    assert (detail["preview"]["deductions"], detail["preview"]["budget"]) == ([], [])
    # الرصيد كله في سند لم يُرحَّل: لا مسودة ثانية.
    stamp = clerk.get("/api/reports/deductions-due/").json()["sections"][2]
    assert (stamp["pending"], stamp["can_remit"]) == ("2.00", False)
    again = post(clerk, "/api/reports/deductions-due/remit/", body)
    assert (again.status_code, again.json()["code"]) == (409, "NOTHING_TO_REMIT")
    assert (
        post(clerk, "/api/reports/deductions-due/remit/", {"account": account(BANK).pk}).status_code
        == 404
    )
