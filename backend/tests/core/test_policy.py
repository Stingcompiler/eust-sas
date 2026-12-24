"""السياسة المالية: طلب من حامل SET_FINANCIAL_POLICY وتأكيد العميد (القسم 4.1)."""

from decimal import Decimal

import pytest

from accounts.models import Account
from core.models import FinancialPolicy, PolicyChange
from core.roles import Permission
from tests.factories import client_for, grant, post

pytestmark = pytest.mark.django_db
URL = "/api/financial-policy/changes/"


def test_policy_change_takes_effect_only_after_the_dean_confirms(staff, chart):
    grant(staff.vice, Permission.SET_FINANCIAL_POLICY)
    vice = client_for(staff.vice)
    reserve = Account.objects.get(code="11103")
    body = {
        "budget_warning_threshold": "0.90",
        "reserve_cash_account": reserve.pk,
        "advance_stamp": False,  # لم يتغير، فلا يدخل الطلب
    }
    pending = post(vice, URL, body)
    assert pending.status_code == 201, pending.content
    lines = pending.json()["pending"]["lines"]
    assert (
        len(lines) == 2
        and "من \u206680%\u2069 إلى \u206690%\u2069" in lines[0]
        and "11103" in lines[1]
    )
    assert FinancialPolicy.load().budget_warning_threshold == Decimal("0.80")
    assert post(vice, URL, {"advance_stamp": True}).json()["code"] == "REQUEST_PENDING"
    change = PolicyChange.objects.get()
    dean = client_for(staff.dean)
    assert dean.get("/api/confirmations/").json()["items"][0]["kind"] == "POLICY"
    for person in (staff.vice, staff.fm, staff.admin):
        assert post(client_for(person), f"{URL}{change.pk}/confirm/").status_code == 403
    assert post(dean, f"{URL}{change.pk}/confirm/").status_code == 200
    policy = FinancialPolicy.load()
    assert policy.budget_warning_threshold == Decimal("0.90")
    assert policy.reserve_cash_account == reserve
    assert vice.get("/api/financial-policy/").json()["history"][0]["status"] == "ACTIVE"


def test_policy_change_rules(staff, chart):
    fm = client_for(staff.fm)
    assert post(fm, URL, {"advance_stamp": True}).status_code == 403
    grant(staff.fm, Permission.SET_FINANCIAL_POLICY)
    assert post(fm, URL, {"advance_stamp": False}).json()["code"] == "NO_CHANGE"
    # حساب بعملة أجنبية، وغير نقدي، ومعطَّل.
    for code in ("11105", "54201", "11106"):
        body = {"reserve_cash_account": Account.objects.get(code=code).pk}
        assert post(fm, URL, body).json()["code"] == "RESERVE_ACCOUNT_INVALID", code
    assert post(fm, URL, {"budget_warning_threshold": "1.50"}).status_code == 400
    # تاريخ البدء ومسار التسوية لا يتغيران من هنا.
    ignored = post(fm, URL, {"custody_settlement_path": "FULL", "go_live_date": "2030-01-01"})
    assert ignored.json()["code"] == "NO_CHANGE"
    change = post(fm, URL, {"overtime_mode": "SEPARATE_VOUCHER"}).json()["pending"]
    post(client_for(staff.dean), f"{URL}{change['id']}/reject/", {"note": "لا"})
    assert FinancialPolicy.load().overtime_mode == "IN_PAYROLL"
