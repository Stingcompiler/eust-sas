import pytest

from accounts.models import Payee
from core.models import AuditLog
from core.text import normalize_arabic
from tests.factories import client_for, post

pytestmark = pytest.mark.django_db


def add(user, name, kind="OTHER", **extra):
    return post(client_for(user), "/api/payees/", {"name": name, "kind": kind, **extra})


def test_arabic_normalization():
    assert normalize_arabic("  أحمد   مُصطفى ") == normalize_arabic("احمد مصطفي")
    assert normalize_arabic("فاطمة إدريس آدم") == "فاطمه ادريس ادم"


def test_similar_names_are_shown_before_adding(staff):
    first = add(staff.clerk, "أحمد مصطفى علي")
    assert first.status_code == 201
    again = add(staff.clerk, "احمد مصطفي")
    assert again.status_code == 409 and again.json()["code"] == "PAYEE_SIMILAR"
    assert again.json()["details"]["similar"] == [
        {"id": first.json()["id"], "name": "أحمد مصطفى علي"}
    ]
    assert add(staff.clerk, "أحمد عثمان").status_code == 201
    assert add(staff.clerk, "احمد مصطفي", confirm_similar=True).status_code == 201
    found = client_for(staff.clerk).get("/api/payees/", {"q": "مصطفي أحمد"}).json()["results"]
    assert len(found) == 2


def test_payee_roles(staff):
    assert add(staff.clerk, "مورّد الورق", "SUPPLIER").status_code == 201
    for person in (staff.admin, staff.viewer, staff.dean, staff.fm):
        assert add(person, "اسم آخر").status_code == 403
    for person in (staff.admin, staff.viewer):
        assert client_for(person).get("/api/payees/").status_code == 403
    assert client_for(staff.fm).get("/api/payees/").status_code == 200


def test_payee_update_and_unique_staff_number(staff):
    first = add(staff.clerk, "سارة عمر", "STAFF", staff_no="12").json()
    taken = add(staff.clerk, "خالد بشير", "STAFF", staff_no="12")
    assert taken.json()["fields"]["staff_no"]
    body = {
        "name": "سارة عمر حسن",
        "kind": "STAFF",
        "staff_no": "12",
        "phone": "",
        "is_active": False,
    }
    response = client_for(staff.clerk).put(
        f"/api/payees/{first['id']}/", body, content_type="application/json"
    )
    assert response.status_code == 200 and response.json()["is_active"] is False
    assert Payee.objects.get().search_name == "ساره عمر حسن"


def _merge(user, duplicate_id, into_id):
    return post(client_for(user), f"/api/payees/{duplicate_id}/merge/", {"into": into_id})


def test_payee_merge_keeps_the_duplicate_inactive_under_the_record_that_stays(staff):
    """دمج المكرر (القسم 6.5): لا يُحذف سجل، ولا يُمس قيد. المكرر يتبع السجل الباقي."""
    kept = add(staff.clerk, "أحمد مصطفى علي").json()["id"]
    duplicate = add(staff.clerk, "احمد مصطفي", confirm_similar=True).json()["id"]
    older = add(staff.clerk, "أحمد مصطفي ع.", confirm_similar=True).json()["id"]

    # المدير المالي وحده يدمج.
    for person in (staff.clerk, staff.auditor, staff.dean, staff.admin, staff.viewer):
        assert _merge(person, duplicate, kept).status_code == 403
    same = _merge(staff.fm, kept, kept)
    assert (same.status_code, same.json()["code"]) == (400, "PAYEE_MERGE_SAME")
    assert _merge(staff.fm, duplicate, 999999).status_code == 404

    assert _merge(staff.fm, older, duplicate).status_code == 200
    merged = _merge(staff.fm, duplicate, kept)
    assert merged.status_code == 200 and merged.json()["id"] == kept
    rows = {p.pk: p for p in Payee.objects.filter(pk__in=[kept, duplicate, older])}
    assert (rows[duplicate].merged_into_id, rows[duplicate].is_active) == (kept, False)
    # من دُمج في المكرر قبلُ يتبع السجل الباقي: السلسلة بعمق واحد.
    assert rows[older].merged_into_id == kept and rows[older].root == rows[kept]
    assert rows[kept].merged_into_id is None and rows[kept].is_active

    again = _merge(staff.fm, duplicate, kept)
    assert (again.status_code, again.json()["code"]) == (409, "PAYEE_MERGED")
    other = add(staff.clerk, "مورّد الورق", "SUPPLIER").json()["id"]
    into_merged = _merge(staff.fm, other, duplicate)
    assert into_merged.json()["code"] == "PAYEE_MERGE_TARGET"
    # المدموج لا يُعدَّل ولا يُعاد تفعيله.
    changed = client_for(staff.clerk).put(
        f"/api/payees/{duplicate}/",
        {"name": "اسم جديد", "kind": "OTHER", "is_active": True},
        content_type="application/json",
    )
    assert (changed.status_code, changed.json()["code"]) == (409, "PAYEE_MERGED")
    listed = client_for(staff.fm).get("/api/payees/", {"q": "مصطفي"}).json()["results"]
    assert {p["id"]: p["merged_into"] for p in listed}[duplicate] == kept
    logged = AuditLog.objects.filter(action="PAYEE_MERGED").order_by("id").last()
    assert (logged.object_id, logged.after["into"], logged.after["followers"]) == (
        str(duplicate),
        kept,
        [older],
    )
