"""قواعد الاستقطاع بياناتٍ لها تاريخ سريان (القسم 4.6، D18): الزرع والنسخ والشرائح والصلاحية."""

import datetime
import json
from decimal import Decimal

import pytest
from django.core.management import call_command
from django.db import InternalError, ProgrammingError, connection, transaction

from core import time
from core.models import AuditLog, FinancialPolicy
from core.roles import Permission
from deductions import engine, rule_service
from deductions.models import DeductionRule, TaxBracket
from tests.factories import client_for, grant
from tests.vouchers.flow import paid_payment, payee, refused, revise, row, submitted_payment

DAY = datetime.timedelta(days=1)
D = Decimal
URL = "/api/deduction-rules/"


def _send(client, method, url, body=None):
    return getattr(client, method)(url, json.dumps(body or {}), content_type="application/json")


def _bracket(start, end, rate, fixed=0) -> dict:
    return {
        "from_amount": D(start),
        "to_amount": D(end) if end is not None else None,
        "rate": D(rate),
        "fixed_amount": D(fixed),
    }


def _latest(code: str) -> DeductionRule:
    return DeductionRule.objects.get(code=code, effective_to__isnull=True)


# ---------- الزرع ----------


def test_D18_seeded_rules_match_section_9_1_and_reseeding_touches_nothing(office):
    found = {
        rule.code: (
            rule.applies_to[0],
            rule.rate or rule.amount,
            rule.borne_by,
            rule.liability_account.code,
            rule.expense_account.code if rule.expense_account else None,
            rule.per,
            rule.is_active,
        )
        for rule in DeductionRule.objects.select_related("liability_account", "expense_account")
    }
    assert found == {
        "SOC_INS_EMPLOYEE": ("PAYROLL", 8, "PAYEE", "21103", None, "EMPLOYEE", True),
        "SOC_INS_COLLEGE": ("PAYROLL", 17, "COLLEGE", "21103", "52104", "EMPLOYEE", True),
        "INCOME_TAX": ("PAYROLL", None, "PAYEE", "21104", None, "EMPLOYEE", False),
        "STAMP_SALARY": ("PAYROLL", 1, "PAYEE", "21105", None, "EMPLOYEE", True),
        "STAMP_PERSONAL": ("PERSONAL", 1, "PAYEE", "21105", None, "PAYEE", True),
        "STAMP_PURCHASE": ("PURCHASE", 1, "COLLEGE", "21105", "54210", "VOUCHER", True),
        "STAMP_FEE_REFUND": ("FEE_REFUND", 1, "PAYEE", "21105", None, "PAYEE", True),
        "STAMP_CUSTODY_SETTLEMENT": (
            "CUSTODY_SETTLEMENT",
            1,
            "COLLEGE",
            "21105",
            "54210",
            "VOUCHER",
            True,
        ),
        "STAMP_ADVANCE": ("ADVANCE", 1, "PAYEE", "21105", None, "VOUCHER", True),
        "INCENTIVE_WITHHOLDING": ("PERSONAL", 5, "PAYEE", "21106", None, "PAYEE", False),
    }
    # لا تاريخ مكتوب في الزرع (D12): المزروعة سارية منذ البداية.
    assert not DeductionRule.objects.exclude(effective_from__isnull=True).exists()
    assert not TaxBracket.objects.exists()

    revise(office, "STAMP_PERSONAL", amount=D(2))
    call_command("seed_deduction_rules", verbosity=0)
    assert DeductionRule.objects.count() == 11
    assert _latest("STAMP_PERSONAL").amount == 2


# ---------- النسخ وتاريخ السريان ----------


def test_D18_change_is_a_new_version_and_the_old_one_ends_the_day_before(office):
    old = _latest("SOC_INS_EMPLOYEE")
    start = time.today() + 5 * DAY
    new = revise(office, "SOC_INS_EMPLOYEE", rate=D("9.25"), on=start)
    old.refresh_from_db()
    assert (old.rate, old.effective_to) == (8, start - DAY)
    assert (new.rate, new.effective_from, new.effective_to) == (D("9.25"), start, None)
    for day, rate in ((start - DAY, 8), (start, D("9.25")), (start + 400 * DAY, D("9.25"))):
        [employee] = [r for r in engine.rules_for({"PAYROLL"}, day) if r.code == "SOC_INS_EMPLOYEE"]
        assert engine.amount_of(employee, D(100000)) == 1000 * rate
    log = AuditLog.objects.get(action="DEDUCTION_RULE_REVISED")
    assert (log.before["rate"], log.after["rate"], log.user) == ("8", "9.25", office.fm)


def test_R26_new_version_starts_after_the_last_posting_it_would_touch(office):
    paid_payment(office, [row("54201", 1000)])
    posted = time.today()
    office.clock.days(2)
    with refused("RULE_DATE_POSTED") as caught:
        revise(office, "STAMP_PURCHASE", amount=D(2), on=posted)
    assert f"{posted:%d/%m/%Y}" in caught.value.message
    revise(office, "STAMP_PURCHASE", amount=D(2), on=posted + DAY)
    # قاعدة المرتبات لا يمسها سند صرف.
    revise(office, "SOC_INS_EMPLOYEE", rate=D(9), on=posted)


def test_D18_versions_are_ordered_and_stale_or_empty_changes_are_refused(office):
    first = _latest("STAMP_PERSONAL")
    start = time.today() + 10 * DAY
    revise(office, "STAMP_PERSONAL", amount=D(2), on=start)
    with refused("RULE_DATE_NOT_AFTER_LAST"):
        revise(office, "STAMP_PERSONAL", amount=D(3), on=start)
    with refused("RULE_UNCHANGED"):
        revise(office, "STAMP_PERSONAL", amount=D(2), on=start + DAY)
    # من فتح النسخة القديمة لا يكتب فوق ما أُضيف بعدها.
    with refused("RULE_CHANGED", 409):
        rule_service.revise(
            office.fm,
            "STAMP_PERSONAL",
            based_on=first.pk,
            effective_from=start + DAY,
            is_active=True,
            amount=D(7),
        )


def test_D18_value_must_fit_the_way_the_rule_is_computed(office):
    for code, values in (
        ("STAMP_PERSONAL", {}),
        ("STAMP_PERSONAL", {"amount": D(0)}),
        ("STAMP_PERSONAL", {"amount": D(1), "rate": D(5)}),
        ("SOC_INS_EMPLOYEE", {"rate": D(0)}),
        ("SOC_INS_EMPLOYEE", {"rate": D(101)}),
        ("SOC_INS_EMPLOYEE", {"rate": D(8), "brackets": [_bracket(0, None, 5)]}),
    ):
        with refused("VALIDATION_ERROR"):
            revise(office, code, **values)
    # دمغة السلفة تُوقف من السياسة المالية لا من هنا (القسم 9.2).
    with refused("RULE_FOLLOWS_POLICY"):
        revise(office, "STAMP_ADVANCE", amount=D(1), is_active=False)


def test_D18_future_version_can_be_withdrawn_and_a_started_one_cannot(office):
    start = time.today() + 5 * DAY
    future = revise(office, "STAMP_PERSONAL", amount=D(2), on=start)
    rule_service.withdraw(office.fm, future.pk)
    assert _latest("STAMP_PERSONAL").amount == 1
    assert AuditLog.objects.filter(action="DEDUCTION_RULE_WITHDRAWN").exists()

    started = revise(office, "STAMP_PERSONAL", amount=D(2))
    last = revise(office, "STAMP_PERSONAL", amount=D(3), on=start)
    revise(office, "STAMP_PERSONAL", amount=D(4), on=start + DAY)
    with refused("RULE_VERSION_STARTED", 409):
        rule_service.withdraw(office.fm, started.pk)
    with refused("RULE_VERSION_NOT_LAST", 409):
        rule_service.withdraw(office.fm, last.pk)


# ---------- شرائح الضريبة (D21) ----------


def test_D21_brackets_are_contiguous_and_required_before_activation(office):
    with refused("BRACKETS_REQUIRED"):
        revise(office, "INCOME_TAX")
    for wrong in (
        [_bracket(0, 1000, 0)],  # الأخيرة بلا حد أعلى
        [_bracket(0, None, 0), _bracket(1000, None, 5)],  # حد أعلى ناقص
        [_bracket(0, 1000, 0), _bracket(1500, None, 5)],  # فجوة
        [_bracket(0, 1000, 0), _bracket(900, None, 5)],  # تداخل
        [_bracket(500, 500, 0), _bracket(500, None, 5)],  # شريحة بلا مدى
    ):
        with refused("BRACKETS_INVALID"):
            revise(office, "INCOME_TAX", brackets=wrong)


@pytest.mark.parametrize(
    ("base", "tax"),
    [(0, 0), (999, 0), (1000, 0), (1001, "0.05"), (3000, 100), (3000.5, "100.05"), (5000, 300)],
)
def test_D21_tax_is_the_fixed_amount_plus_the_rate_on_the_excess(office, base, tax):
    """ما دون الحد بلا ضريبة، وما فوقه بنسبة شريحته على الزائد. الأرقام مثال للاختبار."""
    rule = revise(
        office,
        "INCOME_TAX",
        brackets=[_bracket(3000, None, 10, 100), _bracket(1000, 3000, 5)],
    )
    assert engine.amount_of(rule, D(str(base))) == D(str(tax))


# ---------- حماية قاعدة البيانات ----------


def test_D18_database_refuses_editing_or_deleting_a_saved_version(office):
    rule = revise(office, "INCOME_TAX", brackets=[_bracket(1000, None, 5)])
    revise(office, "INCOME_TAX", brackets=[_bracket(2000, None, 5)], on=time.today() + DAY)
    seeded = DeductionRule.objects.get(code="STAMP_SALARY")
    for statement, pk in (
        ("UPDATE deductions_deductionrule SET amount = 5 WHERE id = %s", seeded.pk),
        ("DELETE FROM deductions_deductionrule WHERE id = %s", seeded.pk),
        ("UPDATE deductions_taxbracket SET rate = 1 WHERE rule_id = %s", rule.pk),
        ("DELETE FROM deductions_taxbracket WHERE rule_id = %s", rule.pk),
    ):
        with (
            pytest.raises((ProgrammingError, InternalError)),
            transaction.atomic(),
            connection.cursor() as cursor,
        ):
            cursor.execute(statement, [pk])


# ---------- الـ API والصلاحية ----------


def test_R31_only_the_granted_holder_changes_rules_and_oversight_reads_them(office):
    body = {
        "based_on": _latest("STAMP_PERSONAL").pk,
        "effective_from": time.today().isoformat(),
        "is_active": True,
        "amount": "2.00",
    }
    url = f"{URL}STAMP_PERSONAL/versions/"
    # بلا منح لا أحد، ومدير النظام لا يقرأ ولا يكتب.
    for person in (office.admin, office.fm, office.auditor, office.dean, office.clerk):
        assert _send(client_for(person), "post", url, body).status_code == 403
    for person, status in (
        (office.dean, 200),
        (office.vice, 200),
        (office.auditor, 200),
        (office.admin, 403),
        (office.clerk, 403),
        (office.viewer, 403),
    ):
        assert client_for(person).get(URL).status_code == status
    grant(office.auditor, Permission.SET_DEDUCTION_RULES)
    client = client_for(office.auditor)
    assert client.get(URL).json()["can_manage"] is True
    changed = _send(client, "post", url, body)
    assert changed.status_code == 201, changed.content
    [rule] = [r for r in changed.json()["rules"] if r["code"] == "STAMP_PERSONAL"]
    assert (rule["current"]["amount"], rule["next"]) == ("2.00", None)
    assert [v["effective_to"] for v in rule["versions"]] == [
        None,
        (time.today() - DAY).isoformat(),
    ]


def test_q292_vice_dean_and_finance_manager_both_set_the_stamp_once_granted(office):
    """السؤال 292: الوكيل والمدير المالي يضبطان الدمغة، كل منهما بمنح يخصه."""
    url = f"{URL}STAMP_PURCHASE/versions/"
    body = {
        "based_on": _latest("STAMP_PURCHASE").pk,
        "effective_from": time.today().isoformat(),
        "is_active": True,
        "amount": "2.00",
    }
    vice, fm = client_for(office.vice), client_for(office.fm)
    # الدور وحده لا يكفي.
    assert vice.get(URL).json()["can_manage"] is False
    assert _send(vice, "post", url, body).status_code == 403
    grant(office.vice, Permission.SET_DEDUCTION_RULES)
    grant(office.fm, Permission.SET_DEDUCTION_RULES)
    assert vice.get(URL).json()["can_manage"] is True
    changed = _send(vice, "post", url, body)
    assert changed.status_code == 201, changed.content
    [rule] = [r for r in changed.json()["rules"] if r["code"] == "STAMP_PURCHASE"]
    assert rule["current"]["amount"] == "2.00"
    assert rule["current"]["created_by"] == office.vice.full_name
    # والمدير المالي بعده يوقفها من الغد.
    later = {
        "based_on": rule["current"]["id"],
        "effective_from": (time.today() + DAY).isoformat(),
        "is_active": False,
        "amount": "2.00",
    }
    stopped = _send(fm, "post", url, later)
    assert stopped.status_code == 201, stopped.content
    [rule] = [r for r in stopped.json()["rules"] if r["code"] == "STAMP_PURCHASE"]
    assert (rule["is_active"], rule["next"]["is_active"]) == (True, False)


def test_deduction_rules_api_shows_labels_effect_and_text_numbers(office):
    submitted_payment(office.clerk, [row("54201", 1000), row("54202", 500)])
    person = payee(office.clerk, "موظف")
    paid_payment(office, [row("52201", 1000, payee=person)])
    grant(office.fm, Permission.SET_DEDUCTION_RULES)
    client = client_for(office.fm)
    rules = {r["code"]: r for r in client.get(URL).json()["rules"]}
    assert list(rules)[0] == "SOC_INS_EMPLOYEE" and len(rules) == 10
    assert (rules["STAMP_PURCHASE"]["waiting_vouchers"], rules["STAMP_PURCHASE"]["per_label"]) == (
        1,
        "السند",
    )
    assert rules["STAMP_PERSONAL"]["waiting_vouchers"] == 0
    assert rules["STAMP_PERSONAL"]["last_posted"] == time.today().isoformat()
    assert rules["SOC_INS_COLLEGE"]["current"]["rate"] == "17"
    assert rules["SOC_INS_COLLEGE"]["base_label"] == "وعاء التأمين"
    # دمغة السلفة: حالتها من السياسة المالية.
    stamp = rules["STAMP_ADVANCE"]
    assert (stamp["is_active"], stamp["follows_policy"]) == (False, True)

    url = f"{URL}INCOME_TAX/versions/"
    body = {
        "based_on": rules["INCOME_TAX"]["current"]["id"],
        "effective_from": (time.today() + DAY).isoformat(),
        "is_active": True,
        "brackets": [{"from_amount": "1000.00", "rate": "7.5"}],
    }
    # النسبة والمبلغ نصان في الطلب كما في الرد.
    wrong = {**body, "brackets": [{"from_amount": "1000.00", "rate": 7.5}]}
    assert _send(client, "post", url, wrong).status_code == 400
    saved = _send(client, "post", url, body)
    assert saved.status_code == 201, saved.content
    [tax] = [r for r in saved.json()["rules"] if r["code"] == "INCOME_TAX"]
    assert tax["next"]["brackets"] == [
        {"from_amount": "1000.00", "to_amount": None, "rate": "7.5", "fixed_amount": "0.00"}
    ]
    withdrawn = _send(client, "delete", f"/api/deduction-rule-versions/{tax['next']['id']}/")
    assert withdrawn.status_code == 200
    [tax] = [r for r in withdrawn.json()["rules"] if r["code"] == "INCOME_TAX"]
    assert tax["next"] is None and not TaxBracket.objects.exists()


def test_wizard_step_four_is_confirmed_by_the_permission_holder(office):
    client = client_for(office.fm)
    status = client.get("/api/financial-setup/").json()
    assert (status["can_set_deductions"], status["deductions_reviewed_at"]) == (False, None)
    url = "/api/financial-setup/deductions-reviewed/"
    assert _send(client, "post", url).status_code == 403
    grant(office.fm, Permission.SET_DEDUCTION_RULES)
    assert _send(client, "post", url).status_code == 204
    status = client.get("/api/financial-setup/").json()
    assert status["can_set_deductions"] is True and status["deductions_reviewed_at"]
    assert FinancialPolicy.load().deductions_reviewed_at is not None
