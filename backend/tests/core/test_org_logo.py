"""شعار المؤسسة من داخل النظام (D8، السؤال 271)."""

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client

from core import user_service
from core.models import AuditLog, OrgSettings
from core.roles import Role
from tests.factories import PDF_BYTES, UserFactory, client_for

pytestmark = pytest.mark.django_db

PNG = b"\x89PNG\r\n\x1a\n" + b"logo-one"
JPEG = b"\xff\xd8\xff\xe0" + b"logo-two"


def image(content: bytes = PNG, name: str = "logo.png") -> SimpleUploadedFile:
    return SimpleUploadedFile(name, content, content_type="image/png")


def send(client: Client, content: bytes = PNG):
    return client.post("/api/admin/org/logo/", {"file": image(content)})


@pytest.fixture
def admin(db):
    return client_for(UserFactory(username="admin", role=Role.SYS_ADMIN))


def test_admin_sets_replaces_and_removes_the_logo(admin):
    visitor = Client()
    assert visitor.get("/api/org/public/").json()["logo"] == ""
    assert visitor.get("/api/org/logo/").status_code == 404

    first = send(admin)
    assert first.status_code == 200, first.content
    url = first.json()["logo"]
    # شاشة الدخول والقائمة تقرآن الرابط نفسه.
    assert visitor.get("/api/org/public/").json()["logo"] == url
    assert admin.get("/api/auth/me/").json()["org"]["logo"] == url
    shown = visitor.get(url)
    assert (shown.status_code, shown.content) == (200, PNG)
    assert shown["Content-Type"] == "image/png"
    assert shown["X-Content-Type-Options"] == "nosniff"
    assert "sandbox" in shown["Content-Security-Policy"]
    # لا يبقى في الجهاز (R69).
    assert shown["Cache-Control"] == "no-store"

    second = send(admin, JPEG).json()["logo"]
    assert second != url
    assert visitor.get(second)["Content-Type"] == "image/jpeg"

    removed = admin.delete("/api/admin/org/logo/")
    assert removed.status_code == 200 and removed.json()["logo"] == ""
    assert visitor.get("/api/org/logo/").status_code == 404
    actions = AuditLog.objects.filter(object_type="OrgSettings").order_by("id")
    assert list(actions.values_list("action", flat=True)) == [
        "ORG_LOGO_UPDATED",
        "ORG_LOGO_UPDATED",
        "ORG_LOGO_REMOVED",
    ]


def test_same_logo_again_changes_nothing(admin):
    send(admin)
    assert send(admin).status_code == 200
    assert AuditLog.objects.filter(action="ORG_LOGO_UPDATED").count() == 1


def test_logo_must_be_a_small_image(admin):
    pdf = send(admin, PDF_BYTES)
    assert (pdf.status_code, pdf.json()["code"]) == (400, "LOGO_TYPE_NOT_ALLOWED")
    svg = send(admin, b"<svg xmlns='http://www.w3.org/2000/svg'><script/></svg>")
    assert svg.json()["code"] == "LOGO_TYPE_NOT_ALLOWED"
    big = send(admin, PNG + b"0" * user_service.MAX_LOGO_BYTES)
    assert big.json()["code"] == "LOGO_TOO_LARGE"
    assert OrgSettings.load().logo == ""


@pytest.mark.parametrize("role", [r for r in Role if r != Role.SYS_ADMIN])
def test_only_the_admin_changes_the_logo(role):
    client = client_for(UserFactory(role=role))
    assert send(client).status_code == 403
    assert client.delete("/api/admin/org/logo/").status_code == 403
    assert OrgSettings.load().logo == ""


def test_saving_the_name_keeps_the_logo(admin):
    url = send(admin).json()["logo"]
    saved = admin.put(
        "/api/admin/org/",
        {"name": "كلية الاختبار", "base_currency_label": "جنيه"},
        content_type="application/json",
    )
    assert saved.json()["logo"] == url
