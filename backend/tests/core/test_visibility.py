"""حدود الاطلاع وخدمة المرفقات ونطاق مدير النظام (القسم 17.4): R10، R31، R52."""

import re

import pytest
from django.contrib.contenttypes.models import ContentType
from django.urls import get_resolver
from django.urls.resolvers import URLPattern, URLResolver

from core import access_service, attachments, audit, authority, policy_service, time
from core.admin_site import ALLOWED_MODELS, admin_site
from core.errors import AppError
from core.models import Attachment, AuditLog, FinancialPolicy, User
from core.permissions import FinancialWrite
from core.roles import Permission, Role
from ledger.models import JournalEntry
from tests.factories import UserFactory, client_for, pdf, post, upload

pytestmark = pytest.mark.django_db


def _grant(staff, user, permission):
    grant = access_service.request_permission(staff.admin, user_id=user.pk, permission=permission)
    access_service.confirm_permission(staff.dean, grant.pk)


def _financial_attachment(staff) -> Attachment:
    """مرفق مربوط بجدول مالي، كما سيكون مرفق السند في المرحلة 4."""
    attachment = attachments.store(staff.clerk, pdf("invoice.pdf"))
    attachment.content_type = ContentType.objects.get_for_model(JournalEntry)
    attachment.object_id = 1
    attachment.save()
    return attachment


# ---------- R52 ----------


def test_R52_viewer_reads_aggregate_report_but_not_attachment_by_direct_link(staff):
    attachment = _financial_attachment(staff)
    viewer = client_for(staff.viewer)
    report = viewer.get("/api/reports/overview/")
    assert report.status_code == 200
    assert report.json() == {"entries": 0, "debit_total": "0.00", "credit_total": "0.00"}
    assert viewer.get(f"/files/{attachment.pk}/").status_code == 404
    assert authority.effective_permissions(staff.viewer) == frozenset()

    # بصلاحية VIEW_DETAILS المؤكدة يفتحه.
    _grant(staff, staff.viewer, Permission.VIEW_DETAILS)
    opened = viewer.get(f"/files/{attachment.pk}/")
    assert opened.status_code == 200
    assert b"".join(opened.streaming_content).startswith(b"%PDF-")
    assert opened["Cache-Control"] == "no-store"
    assert opened["X-Content-Type-Options"] == "nosniff"


def test_R52_attachment_link_checks_permission_on_every_request(staff, client):
    attachment = _financial_attachment(staff)
    url = f"/files/{attachment.pk}/"
    assert client.get(url).status_code == 401
    for allowed in (staff.dean, staff.vice, staff.fm, staff.auditor, staff.clerk):
        assert client_for(allowed).get(url).status_code == 200, allowed.username
    for denied in (staff.admin, staff.viewer, staff.treasurer, staff.dean_deputy):
        assert client_for(denied).get(url).status_code == 404, denied.username
    # غير الموجود والممنوع ردّهما واحد.
    assert client_for(staff.viewer).get("/files/999999/").status_code == 404
    # سحب الصلاحية يسري على الطلب التالي.
    _grant(staff, staff.viewer, Permission.VIEW_DETAILS)
    viewer = client_for(staff.viewer)
    assert viewer.get(url).status_code == 200
    grant = staff.viewer.permission_grants.get()
    access_service.revoke_permission(staff.admin, grant.pk)
    assert viewer.get(url).status_code == 404


def test_R52_view_payroll_is_required_even_with_view_details(staff):
    _grant(staff, staff.viewer, Permission.VIEW_DETAILS)
    assert authority.can_read_documents(staff.viewer)
    assert not authority.can_read_payroll(staff.viewer)
    _grant(staff, staff.viewer, Permission.VIEW_PAYROLL)
    assert authority.can_read_payroll(staff.viewer)
    other = UserFactory(role=Role.VIEWER)
    _grant(staff, other, Permission.VIEW_PAYROLL)
    assert authority.can_read_payroll(other) and not authority.can_read_documents(other)


def test_R52_sysadmin_sees_no_amounts(staff):
    attachment = _financial_attachment(staff)
    admin = client_for(staff.admin)
    assert admin.get("/api/reports/overview/").status_code == 403
    assert admin.get("/api/financial-policy/").status_code == 403
    assert admin.get(f"/files/{attachment.pk}/").status_code == 404
    assert not authority.can_read_aggregates(staff.admin)
    assert not authority.can_read_documents(staff.admin)
    assert not authority.can_read_payroll(staff.admin)


def test_R52_unlinked_upload_visible_to_uploader_only_then_by_scope(staff):
    admin = client_for(staff.admin)
    attachment_id = upload(admin)
    assert admin.get(f"/files/{attachment_id}/").status_code == 200
    assert client_for(staff.dean).get(f"/files/{attachment_id}/").status_code == 404
    # بعد ربطه بطلب إسناد يراه من يؤكد ومن يراجع، ولا يراه من هو خارج النطاق.
    candidate = UserFactory()
    post(
        admin,
        "/api/role-assignments/",
        {"user": candidate.pk, "role": Role.DEAN, "attachment": attachment_id},
    )
    for allowed in (staff.admin, staff.dean, staff.vice, staff.fm, staff.auditor):
        assert client_for(allowed).get(f"/files/{attachment_id}/").status_code == 200
    for denied in (staff.viewer, staff.clerk, staff.treasurer):
        assert client_for(denied).get(f"/files/{attachment_id}/").status_code == 404
    # المرفق لا يُستعمل لطلبين، ولا يستعمله غير رافعه.
    reused = post(
        admin,
        "/api/role-assignments/",
        {"user": UserFactory().pk, "role": Role.DEAN, "attachment": attachment_id},
    )
    assert reused.status_code == 400


def test_attachment_upload_rules(staff, settings):
    clerk = client_for(staff.clerk)
    bad = clerk.post("/api/attachments/", {"file": pdf("x.pdf", b"MZ\x90\x00 not a pdf")})
    assert bad.status_code == 400 and bad.json()["code"] == "FILE_TYPE_NOT_ALLOWED"
    settings.MAX_UPLOAD_MB = 0
    big = clerk.post("/api/attachments/", {"file": pdf()})
    assert big.status_code == 400 and big.json()["code"] == "FILE_TOO_LARGE"
    settings.MAX_UPLOAD_MB = 10
    for denied in (staff.viewer, staff.dean_deputy):
        assert client_for(denied).post("/api/attachments/", {"file": pdf()}).status_code == 403
    first = upload(clerk, name="../../etc/passwd.pdf")
    second = upload(clerk)
    a, b = Attachment.objects.get(pk=first), Attachment.objects.get(pk=second)
    assert a.sha256 == b.sha256 and a.original_name == "passwd.pdf"
    stored = attachments.path_for(a.sha256)
    assert stored.is_file() and stored.name == a.sha256
    assert str(settings.FILES_DIR) in str(stored)


# ---------- R31 و R10: الكتابة على الجداول المالية ----------


def _financial_views():
    found = []

    def walk(patterns, prefix=""):
        for entry in patterns:
            if isinstance(entry, URLResolver):
                walk(entry.url_patterns, prefix + str(entry.pattern))
            elif isinstance(entry, URLPattern):
                view = getattr(entry.callback, "view_class", None)
                if view is not None and getattr(view, "financial", False):
                    path = "/" + prefix + str(entry.pattern)
                    path = path.replace("<str:action>", "confirm").replace("<str:kind>", "absences")
                    path = re.sub(r"<int:\w+>", "1", path)
                    found.append((path, view))

    walk(get_resolver().url_patterns)
    return found


def test_R31_sysadmin_is_refused_every_write_on_a_financial_table(staff):
    views = _financial_views()
    assert any(view.__name__ == "FinancialPolicyView" for _, view in views)
    admin = client_for(staff.admin)
    for path, view in views:
        assert FinancialWrite in view.permission_classes, view.__name__
        for method in ("post", "put", "patch", "delete"):
            if not hasattr(view, method):
                continue
            response = getattr(admin, method)(path, {}, content_type="application/json")
            assert response.status_code == 403, (path, method)
            assert response.json()["code"] == "FINANCIAL_WRITE_DENIED"


def test_R31_sysadmin_cannot_change_go_live_date(staff):
    body = {"go_live_date": time.today().isoformat()}
    response = client_for(staff.admin).put(
        "/api/financial-policy/", body, content_type="application/json"
    )
    assert response.status_code == 403
    with pytest.raises(AppError):
        policy_service.set_go_live_date(staff.admin, time.today())
    assert FinancialPolicy.load().go_live_date is None
    # المدير المالي يحدده.
    ok = client_for(staff.fm).put("/api/financial-policy/", body, content_type="application/json")
    assert ok.status_code == 200 and ok.json()["go_live_date"] == body["go_live_date"]


def test_R10_viewer_and_sysadmin_write_no_financial_data(staff):
    body = {"go_live_date": time.today().isoformat()}
    for person in (staff.viewer, staff.admin):
        with pytest.raises(AppError) as error:
            authority.require_financial_actor(person)
        assert error.value.app_code == "FINANCIAL_WRITE_DENIED"
        for path, _ in _financial_views():
            response = client_for(person).put(path, body, content_type="application/json")
            assert response.status_code == 403
    # ولا من ليس صاحب المحطة، ولا النائب الخامل.
    for person in (staff.dean, staff.clerk, staff.fm_deputy):
        response = client_for(person).put(
            "/api/financial-policy/", body, content_type="application/json"
        )
        assert response.status_code == 403, person.username
    assert FinancialPolicy.load().go_live_date is None


def test_R31_django_admin_registers_no_financial_table(staff):
    registered = set(admin_site._registry)
    assert registered <= ALLOWED_MODELS
    labels = {model._meta.app_label for model in registered}
    assert labels == {"core"}
    assert User not in registered and FinancialPolicy not in registered
    assert AuditLog not in registered and JournalEntry not in registered
    for model_admin in admin_site._registry.values():
        assert not model_admin.has_add_permission(None)
        assert not model_admin.has_change_permission(None)
        assert not model_admin.has_delete_permission(None)


def test_R31_django_admin_for_sysadmin_only_on_non_default_path(staff, client, settings):
    index = f"/api/{settings.ADMIN_PATH}"
    assert settings.ADMIN_PATH != "admin/"
    assert client.get("/admin/").status_code == 404
    assert client.get(index).status_code == 302
    for person in (staff.dean, staff.fm, staff.viewer, staff.auditor):
        response = client_for(person).get(index)
        assert response.status_code == 302, person.username
    page = client_for(staff.admin).get(index)
    assert page.status_code == 200
    html = page.content.decode()
    assert "Journal" not in html and "قيد" not in html
    # لا دخول من اللوحة نفسها.
    assert client.get(f"{index}login/").status_code == 302
    assert client.post(f"{index}login/", {"username": "admin", "password": "x"}).status_code == 302


def test_R31_audit_log_shows_sysadmin_financial_events_without_before_after(staff):
    policy_service.set_go_live_date(staff.fm, time.today())
    with audit.atomic():
        audit.record(
            action="ENTRY_POSTED",
            object_type="JournalEntry",
            object_id=7,
            before={"amount": "100.00"},
            after={"amount": "250.00", "payee": "فلان"},
            user=staff.fm,
        )

    def events(user):
        rows = client_for(user).get("/api/audit/").json()["results"]
        return {row["action"]: row for row in rows}

    seen = events(staff.admin)
    for action in ("GO_LIVE_DATE_SET", "ENTRY_POSTED"):
        row = seen[action]
        assert row["before"] is None and row["after"] is None and row["redacted"] is True
        assert row["user"] == staff.fm.full_name and row["at"]
    assert "250.00" not in client_for(staff.admin).get("/api/audit/").content.decode()
    # أحداث نطاقه تظهر له بقيمها.
    newcomer = UserFactory()
    access_service.request_role(staff.admin, user_id=newcomer.pk, role=Role.EXPENSE_CLERK)
    own = events(staff.admin)["ROLE_REQUESTED"]
    assert own["redacted"] is False and own["after"]["role"] == "EXPENSE_CLERK"
    # العميد والمراجع الداخلي: السجل كاملاً.
    for full in (staff.dean, staff.auditor):
        row = events(full)["ENTRY_POSTED"]
        assert row["after"] == {"amount": "250.00", "payee": "فلان"} and row["redacted"] is False
    for denied in (staff.vice, staff.fm, staff.clerk, staff.viewer, staff.dean_deputy):
        assert client_for(denied).get("/api/audit/").status_code == 403
