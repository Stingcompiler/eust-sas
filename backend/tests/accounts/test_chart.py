"""R3 و R13 و R17 و R25 و R59 على الشجرة، وصلاحية MANAGE_CHART."""

import pytest
from django.db import transaction
from django.db.utils import IntegrityError

from accounts import chart_service
from accounts.models import Account
from budgets.models import BudgetItem
from core.errors import AppError
from core.models import AuditLog, FinancialPolicy
from core.roles import Permission
from tests.factories import client_for, entry, grant, post

pytestmark = pytest.mark.django_db


@pytest.fixture
def manager(staff, chart):
    grant(staff.fm, Permission.MANAGE_CHART)
    return staff.fm


def account(code: str) -> Account:
    return Account.objects.get(code=code)


def item(code: str) -> BudgetItem:
    return BudgetItem.objects.get(code=code)


def current(acc: Account, **changes) -> dict:
    """جسم التعديل كما ترسله الشاشة: القيم القائمة وما تغيّر منها."""
    body = {
        "name": acc.name,
        "payment_class": acc.payment_class,
        "requires_payee": acc.requires_payee,
        "requires_attachment": acc.requires_attachment,
        "budget_item": acc.budget_item_id,
        "budget_exempt": acc.budget_exempt,
    }
    return body | changes


def put(user, acc: Account, **changes):
    return client_for(user).put(
        f"/api/accounts/{acc.pk}/", current(acc, **changes), content_type="application/json"
    )


@pytest.fixture
def use(books):
    """حساب عليه قيد مرحَّل: مدينه 100 على الحساب، ومقابله على الخزينة ما لم يُحدَّد غيرها."""

    def post_on(code: str, *, debit=100, credit=0, counter="11101", **options) -> Account:
        acc = account(code)
        entry(books.fm, [(acc, debit, credit), (counter, credit, debit)], **options)
        return acc

    return post_on


# ---------- R3 ----------


def test_R3_only_active_level_4_accounts_accept_posting(chart):
    chart_service.require_postable(account("54201"))
    for code in ("5", "54", "542"):
        with pytest.raises(AppError) as error:
            chart_service.require_postable(account(code))
        assert error.value.app_code == "ACCOUNT_NOT_POSTABLE"
    with pytest.raises(AppError) as error:
        chart_service.require_postable(account("11302"))
    assert error.value.app_code == "ACCOUNT_INACTIVE"


def test_R3_database_refuses_postable_group_account(chart):
    with pytest.raises(IntegrityError), transaction.atomic():
        Account.objects.filter(code="542").update(is_postable=True)
    with pytest.raises(IntegrityError), transaction.atomic():
        Account.objects.filter(code="54201").update(is_postable=False)


# ---------- R13 ----------


def test_R13_account_with_entries_is_not_deleted_but_can_be_deactivated(manager, books):
    client = client_for(manager)
    created = post(
        client,
        "/api/accounts/",
        {
            "category": account("542").pk,
            "name": "حساب جديد",
            "payment_class": "PURCHASE",
            "budget_item": item("2-17").pk,
        },
    ).json()
    acc = account(created["code"])
    entry(manager, [(acc, 50, 0), (acc, 0, 50)])
    refused = client.delete(f"/api/accounts/{acc.pk}/")
    assert refused.status_code == 409 and refused.json()["code"] == "ACCOUNT_HAS_ENTRIES"
    # رصيده صفر، فيُعطَّل.
    assert post(client, f"/api/accounts/{acc.pk}/deactivate/").json()["is_active"] is False


def test_R13_unused_added_account_is_deleted_and_seeded_one_is_not(manager):
    client = client_for(manager)
    body = {"category": account("411").pk, "name": "رسوم أخرى"}
    created = post(client, "/api/accounts/", body).json()
    assert created["deletable"] is True
    assert client.delete(f"/api/accounts/{created['id']}/").status_code == 204
    assert not Account.objects.filter(pk=created["id"]).exists()
    assert AuditLog.objects.filter(action="ACCOUNT_DELETED").exists()
    seeded = client.delete(f"/api/accounts/{account('54201').pk}/")
    assert seeded.status_code == 409 and seeded.json()["code"] == "ACCOUNT_SEEDED"


@pytest.mark.parametrize(
    "change",
    [
        {"currency": "USD"},
        {"normal_balance": "CREDIT"},
        {"code": "11199"},
        {"type": "EXPENSE", "parent": None},
    ],
)
def test_R13_type_nature_and_currency_are_frozen_by_the_database(use, change):
    """لا مسار في الـ API يغيّرها، والمحفّز يرفضها من أي كود."""
    if "parent" in change:
        change = {"type": "EXPENSE"}
    unused = account("11103")
    if "type" not in change:
        with transaction.atomic():
            Account.objects.filter(pk=unused.pk).update(**change)
            transaction.set_rollback(True)
    used = use("11102")
    with pytest.raises(IntegrityError), transaction.atomic():
        Account.objects.filter(pk=used.pk).update(**change)
    # الاسم يبقى قابلاً للتعديل.
    Account.objects.filter(pk=used.pk).update(name="بنك باسم جديد")


def test_R13_api_ignores_code_type_nature_and_currency(manager, use):
    acc = use("54201")
    response = put(
        manager, acc, code="99999", type="ASSET", normal_balance="CREDIT", currency="USD", name="م"
    )
    assert response.status_code == 200
    fresh = account("54201")
    assert (fresh.type, fresh.normal_balance, fresh.currency) == ("EXPENSE", "DEBIT", "")
    assert fresh.name == "م"


def test_R13_payee_requirement_is_frozen_after_entries(manager, use):
    acc = use("54201")
    response = put(manager, acc, requires_payee=True)
    assert response.status_code == 409 and response.json()["code"] == "ACCOUNT_HAS_ENTRIES"


# ---------- R17 ----------


def test_R17_new_account_takes_the_next_code_in_its_category(manager):
    client = client_for(manager)
    category = account("111")
    suggestion = client.get(f"/api/accounts/suggest/?category={category.pk}").json()
    assert suggestion["code"] == "11107"
    assert [kind["value"] for kind in suggestion["kinds"]] == ["BANK", "CASH"]
    body = {"category": category.pk, "name": "بنك جديد", "kind": "BANK"}
    created = post(client, "/api/accounts/", body)
    assert created.status_code == 201, created.content
    data = created.json()
    assert data["code"] == "11107" and data["level"] == 4 and data["is_postable"]
    assert data["type"] == "ASSET" and data["normal_balance"] == "DEBIT"
    assert post(client, "/api/accounts/", body).json()["code"] == "11108"


def test_blank_currency_means_the_base_currency(manager):
    """الواجهة ترسل العملة فارغة للعملة الأساسية."""
    body = {"category": account("111").pk, "name": "بنك جديد", "kind": "BANK", "currency": ""}
    created = post(client_for(manager), "/api/accounts/", body)
    assert created.status_code == 201 and created.json()["currency"] == ""
    refused = post(client_for(manager), "/api/accounts/", body | {"currency": "usd1"})
    assert refused.status_code == 400 and "currency" in refused.json()["fields"]


def test_R17_posting_account_only_under_a_level_3_category(manager):
    client = client_for(manager)
    for code in ("1", "11", "11101"):
        response = post(client, "/api/accounts/", {"category": account(code).pk, "name": "x"})
        assert response.status_code == 400
        assert response.json()["code"] == "CATEGORY_INVALID", code


@pytest.mark.parametrize(
    "values",
    [
        {"code": "54299", "parent": "541"},  # الرمز لا يبدأ برمز فئته
        {"code": "5429", "parent": "542"},  # ليس خمسة أرقام
        {"code": "54299", "parent": "54"},  # تحت المستوى الثاني
        {"code": "54299", "parent": "542", "type": "ASSET"},  # نوع غير نوع الفئة
        {"code": "54299", "parent": None},
    ],
)
def test_R17_database_refuses_a_broken_tree(chart, values):
    parent = account(values["parent"]) if values["parent"] else None
    with pytest.raises(IntegrityError), transaction.atomic():
        Account.objects.create(
            code=values["code"],
            name="x",
            parent=parent,
            level=4,
            type=values.get("type", "EXPENSE"),
            normal_balance="DEBIT",
            is_postable=True,
        )


def test_R17_group_accounts_are_fixed(manager):
    response = put(manager, account("542"), name="اسم آخر")
    assert response.status_code == 400 and response.json()["code"] == "ACCOUNT_IS_GROUP"


def test_R17_full_category_is_refused(manager):
    Account.objects.create(
        code="41299", name="x", parent=account("412"), level=4, type="REVENUE",
        normal_balance="CREDIT", is_postable=True,
    )  # fmt: skip
    body = {"category": account("412").pk, "name": "x"}
    assert post(client_for(manager), "/api/accounts/", body).json()["code"] == "CATEGORY_FULL"


# ---------- R25 ----------


def test_R25_new_spending_account_needs_an_item_or_exemption(manager):
    client = client_for(manager)
    for code, name in (("542", "مصروف"), ("121", "أصل")):
        body = {"category": account(code).pk, "name": name, "payment_class": "PURCHASE"}
        refused = post(client, "/api/accounts/", body)
        assert refused.json()["code"] == "BUDGET_LINK_REQUIRED"
        linked = post(client, "/api/accounts/", body | {"budget_item": item("2-17").pk})
        assert linked.status_code == 201 and linked.json()["budget_item"]["code"] == "2-17"
        exempt = post(client, "/api/accounts/", body | {"budget_exempt": True})
        assert exempt.status_code == 201 and exempt.json()["budget_exempt"]
    asset = Account.objects.filter(parent__code="121").last()
    assert asset.kind == "FIXED_ASSET"
    assert not chart_service.unlinked_accounts().exists()


def test_R25_link_rules(manager):
    acc = account("54201")
    assert put(manager, acc, budget_item=None).json()["code"] == "BUDGET_LINK_REQUIRED"
    both = put(manager, acc, budget_exempt=True)
    assert both.json()["code"] == "BUDGET_LINK_CONFLICT"
    assert put(manager, acc, budget_item=item("1-03").pk).json()["code"] == "BUDGET_ITEM_RESERVE"
    BudgetItem.objects.filter(code="2-18").update(is_active=False)
    assert put(manager, acc, budget_item=item("2-18").pk).json()["code"] == "BUDGET_ITEM_INACTIVE"
    bank = put(manager, account("11102"), budget_item=item("2-17").pk)
    assert bank.json()["code"] == "BUDGET_LINK_NOT_ALLOWED"
    moved = put(manager, acc, budget_item=item("2-20").pk)
    assert moved.status_code == 200 and moved.json()["budget_item"]["code"] == "2-20"
    log = AuditLog.objects.get(action="ACCOUNT_UPDATED")
    assert log.before["budget_item"] != log.after["budget_item"] == "2-20"


def test_R25_reserved_expense_account_is_linked_before_activation(manager):
    acc = account("54301")
    client = client_for(manager)
    refused = post(client, f"/api/accounts/{acc.pk}/activate/")
    assert refused.json()["code"] == "BUDGET_LINK_REQUIRED"
    assert put(manager, acc, name="مصروف الإهلاك السنوي").status_code == 200
    linked = put(manager, acc, budget_exempt=True)
    assert linked.status_code == 200, linked.content
    assert post(client, f"/api/accounts/{acc.pk}/activate/").json()["is_active"] is True


# ---------- الخصائص ----------


def test_personal_class_forces_payee_and_salary_forces_payroll_only(manager):
    client = client_for(manager)
    base = {"category": account("522").pk, "name": "x", "budget_item": item("2-08").pk}
    personal = post(client, "/api/accounts/", base | {"payment_class": "PERSONAL"}).json()
    assert personal["requires_payee"] is True and personal["payroll_only"] is False
    salary = post(client, "/api/accounts/", base | {"payment_class": "SALARY"}).json()
    assert salary["payroll_only"] is True
    for refused in ("NONE", "FEE_REFUND"):
        response = post(client, "/api/accounts/", base | {"payment_class": refused})
        assert response.json()["code"] == "PAYMENT_CLASS_REQUIRED"


def test_flags_of_system_and_balance_sheet_accounts_are_fixed(manager):
    for code, change in (
        ("52104", {"requires_attachment": True}),
        ("41901", {"payment_class": "NONE"}),
        ("21102", {"requires_payee": False}),
    ):
        response = put(manager, account(code), **change)
        assert response.json()["code"] == "ACCOUNT_FLAGS_LOCKED", code
    renamed = put(manager, account("11102"), name="  بنك   آخر ")
    assert renamed.json()["name"] == "بنك آخر"


def test_new_deduction_from_revenue_account_keeps_the_category_nature(manager):
    body = {"category": account("419").pk, "name": "خصم رسوم"}
    created = post(client_for(manager), "/api/accounts/", body).json()
    assert created["type"] == "REVENUE" and created["normal_balance"] == "DEBIT"


# ---------- R59 ----------


def test_R59_account_with_a_balance_in_an_open_year_is_not_deactivated(manager, use):
    client = client_for(manager)
    for code in ("11102", "54201"):
        acc = use(code)
        refused = post(client, f"/api/accounts/{acc.pk}/deactivate/")
        assert refused.status_code == 409 and refused.json()["code"] == "ACCOUNT_HAS_BALANCE"
    # قيد الإقفال المبدئي لا يفتح التعطيل قبل الإقفال النهائي.
    use("54201", debit=0, credit=100, counter="31102", source="CLOSING")
    path = f"/api/accounts/{account('54201').pk}/deactivate/"
    assert post(client, path).json()["code"] == "ACCOUNT_HAS_BALANCE"


def test_R59_system_and_reserve_accounts_are_not_deactivated(manager):
    client = client_for(manager)
    system = post(client, f"/api/accounts/{account('31102').pk}/deactivate/")
    assert system.json()["code"] == "ACCOUNT_SYSTEM"
    FinancialPolicy.load()
    FinancialPolicy.objects.update(reserve_cash_account=account("11103"))
    reserve = post(client, f"/api/accounts/{account('11103').pk}/deactivate/")
    assert reserve.json()["code"] == "ACCOUNT_IN_POLICY"


# ---------- الصلاحية ----------


def test_chart_changes_need_manage_chart(staff, chart):
    body = {"category": account("411").pk, "name": "x"}
    # المدير المالي بلا المنحة، وغيره من الأدوار، ومدير النظام والقراءة.
    for person in (staff.fm, staff.dean, staff.clerk, staff.admin, staff.viewer, staff.fm_deputy):
        assert post(client_for(person), "/api/accounts/", body).status_code == 403
        assert put(person, account("54201"), name="x").status_code == 403
    assert client_for(staff.admin).get("/api/accounts/").status_code == 403
    for person in (staff.fm, staff.clerk, staff.viewer):
        listing = client_for(person).get("/api/accounts/").json()
        assert listing["can_manage"] is False and len(listing["accounts"]) == 138
    grant(staff.fm, Permission.MANAGE_CHART)
    assert client_for(staff.fm).get("/api/accounts/").json()["can_manage"] is True
    assert post(client_for(staff.fm), "/api/accounts/", body).status_code == 201


def test_chart_list_does_not_query_per_account(staff, chart, django_assert_max_num_queries):
    client = client_for(staff.fm)
    with django_assert_max_num_queries(15):
        assert client.get("/api/accounts/").status_code == 200
