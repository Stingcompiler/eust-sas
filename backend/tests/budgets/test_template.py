"""تعديل قالب الموازنة لا يسري إلا بتأكيد العميد (القسم 6)."""

import pytest

from accounts.models import Account
from budgets.models import BudgetItem, BudgetSection
from core.models import AuditLog
from core.roles import Permission
from tests.factories import client_for, grant, post

pytestmark = pytest.mark.django_db


@pytest.fixture
def manager(staff, chart):
    grant(staff.fm, Permission.MANAGE_CHART)
    return client_for(staff.fm)


def request(client, **body):
    return post(client, "/api/budget-item-changes/", body)


def test_new_item_takes_effect_only_after_the_dean_confirms(staff, manager):
    section = BudgetSection.objects.get(chapter__no=2, order=5)
    change = request(manager, action="ADD", section=section.pk, name="بند جديد")
    assert change.status_code == 201 and BudgetItem.objects.count() == 59
    dean = client_for(staff.dean)
    inbox = dean.get("/api/confirmations/").json()["items"]
    assert [(i["kind"], i["id"]) for i in inbox] == [("BUDGET_ITEM", change.json()["id"])]
    path = f"/api/budget-item-changes/{change.json()['id']}/confirm/"
    for person in (staff.fm, staff.vice, staff.admin, staff.dean_deputy):
        assert post(client_for(person), path).status_code == 403
    assert post(dean, path).json()["code"] == "2-46"
    item = BudgetItem.objects.get(code="2-46")
    assert item.name == "بند جديد" and item.section == section
    assert post(dean, path).status_code == 409
    assert AuditLog.objects.filter(action="BUDGET_ITEM_CHANGE_CONFIRMED").exists()


def test_disabling_an_item_needs_its_accounts_moved_first(staff, manager):
    item = BudgetItem.objects.get(code="2-45")
    linked = request(manager, action="DISABLE", item=item.pk)
    assert linked.status_code == 409 and linked.json()["details"]["accounts"] == ["54106"]
    Account.objects.filter(code="54106").update(budget_item=BudgetItem.objects.get(code="2-44"))
    change = request(manager, action="DISABLE", item=item.pk).json()
    assert request(manager, action="DISABLE", item=item.pk).json()["code"] == "REQUEST_PENDING"
    # رُبط به حساب بعد الطلب: يُرفض عند التأكيد.
    Account.objects.filter(code="54106").update(budget_item=item)
    dean = client_for(staff.dean)
    path = f"/api/budget-item-changes/{change['id']}/confirm/"
    assert post(dean, path).json()["code"] == "ITEM_HAS_ACCOUNTS"
    Account.objects.filter(code="54106").update(budget_item=BudgetItem.objects.get(code="2-44"))
    assert post(dean, path).status_code == 200
    item.refresh_from_db()
    assert item.is_active is False


def test_rejected_change_leaves_the_template(staff, manager):
    reserve = BudgetItem.objects.get(is_reserve=True)
    assert request(manager, action="DISABLE", item=reserve.pk).json()["code"] == "ITEM_RESERVE"
    section = BudgetSection.objects.first()
    change = request(manager, action="ADD", section=section.pk, name="x").json()
    path = f"/api/budget-item-changes/{change['id']}/reject/"
    assert post(client_for(staff.dean), path).json()["status"] == "REJECTED"
    assert BudgetItem.objects.count() == 59


def test_template_change_needs_manage_chart(staff, chart):
    section = BudgetSection.objects.first()
    for person in (staff.fm, staff.vice, staff.dean, staff.admin):
        response = request(client_for(person), action="ADD", section=section.pk, name="x")
        assert response.status_code == 403
    assert client_for(staff.admin).get("/api/budget-items/").status_code == 403
    body = client_for(staff.vice).get("/api/budget-items/").json()
    assert body["can_manage"] is False
    assert sum(len(s["items"]) for c in body["chapters"] for s in c["sections"]) == 59
