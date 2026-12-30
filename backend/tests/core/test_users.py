"""الحسابات ومعالج الإعداد لمدير النظام (القسمان 17.1 و19.1)."""

import datetime

import pytest
from django_otp.plugins.otp_totp.models import TOTPDevice

from core import policy_service, time
from core.api.oversight import OBJECT_LABELS
from core.models import AuditLog, Notification, OrgSettings, PermissionGrant, RequestStatus, User
from core.roles import Permission, Role
from tests.factories import PASSWORD, UserFactory, client_for, post, upload

pytestmark = pytest.mark.django_db


def test_setup_wizard_admin_section_in_order(db):
    admin = UserFactory(username="admin", role=Role.SYS_ADMIN)
    client = client_for(admin)
    status = client.get("/api/admin/setup/").json()
    assert status == {
        "org_named": False,
        "dean_created": False,
        "users": 1,
        "roles_requested": 0,
        "roles_pending": 0,
        "roles_done": False,
        "permissions_missing": [
            "تعديل شجرة الحسابات وربطها بالبنود",
            "ضبط قواعد الاستقطاع ونسبها",
            "سقف عملية العهدة وبنودها",
        ],
        "permissions_pending": 0,
        "permissions_done": False,
    }
    # 1. بيانات المؤسسة.
    saved = client.put(
        "/api/admin/org/",
        {"name": "كلية الاختبار", "base_currency_label": "جنيه"},
        content_type="application/json",
    )
    assert saved.status_code == 200 and OrgSettings.load().name == "كلية الاختبار"
    assert client.get("/api/org/public/").json() == {"name": "كلية الاختبار", "logo": ""}
    # 2. العميد لأول مرة.
    dean = post(
        client,
        "/api/admin/setup/dean/",
        {
            "username": "dean",
            "full_name": "العميد",
            "password": PASSWORD,
            "attachment": upload(client),
        },
    )
    assert dean.status_code == 201 and dean.json()["role"] == "DEAN"
    # 3. المستخدمون وطلب أدوارهم.
    created = post(
        client,
        "/api/users/",
        {"username": "finance", "full_name": "المدير المالي", "password": PASSWORD},
    )
    assert created.status_code == 201 and created.json()["role"] is None
    requested = post(
        client,
        "/api/role-assignments/",
        {"user": created.json()["id"], "role": Role.FINANCE_MANAGER},
    )
    assert requested.status_code == 201
    status = client.get("/api/admin/setup/").json()
    assert status["org_named"] and status["dean_created"]
    assert status["users"] == 3 and status["roles_requested"] == 1 and status["roles_pending"] == 1
    listed = client.get("/api/users/").json()["results"]
    assert {u["username"]: u["pending_role"] for u in listed}["finance"] == "المدير المالي"


def test_admin_scope_is_closed_to_other_roles(staff):
    for person in (staff.dean, staff.fm, staff.clerk, staff.viewer):
        client = client_for(person)
        assert client.get("/api/admin/setup/").status_code == 403
        assert client.get("/api/admin/org/").status_code == 403
        assert (
            client.put(
                "/api/admin/org/",
                {"name": "x", "base_currency_label": "y"},
                content_type="application/json",
            ).status_code
            == 403
        )
        created = post(
            client, "/api/users/", {"username": "abc", "full_name": "x", "password": PASSWORD}
        )
        assert created.status_code == 403
    for person in (staff.clerk, staff.viewer, staff.treasurer):
        assert client_for(person).get("/api/users/").status_code == 403
        assert client_for(person).get("/api/role-assignments/").status_code == 403
        assert client_for(person).get("/api/access/catalog/").status_code == 403


def test_user_creation_rules(staff):
    client = client_for(staff.admin)
    weak = post(client, "/api/users/", {"username": "abc", "full_name": "x", "password": "short1"})
    assert weak.status_code == 400 and weak.json()["code"] == "WEAK_PASSWORD"
    assert weak.json()["fields"]["password"]
    taken = post(
        client, "/api/users/", {"username": "DEAN", "full_name": "x", "password": PASSWORD}
    )
    assert taken.json()["code"] == "USERNAME_TAKEN"
    ok = post(
        client, "/api/users/", {"username": "new.user", "full_name": "جديد", "password": PASSWORD}
    )
    assert ok.status_code == 201
    log = AuditLog.objects.get(action="USER_CREATED")
    assert "password" not in log.after and PASSWORD not in str(log.after)


def test_temporary_password_must_be_changed_before_anything_else(staff):
    client = client_for(staff.admin)
    post(client, "/api/users/", {"username": "fresh", "full_name": "جديد", "password": PASSWORD})
    fresh = User.objects.get(username="fresh")
    session = client_for(fresh)
    me = session.get("/api/auth/me/").json()
    assert me["user"]["must_change_password"] is True and me["nav"] == []
    blocked = session.get("/api/delegations/")
    assert blocked.status_code == 403 and blocked.json()["code"] == "PASSWORD_CHANGE_REQUIRED"
    wrong = post(
        session,
        "/api/auth/password/",
        {"current_password": "nope", "new_password": "Another-pass-97531"},
    )
    assert wrong.status_code == 400
    same = post(
        session, "/api/auth/password/", {"current_password": PASSWORD, "new_password": PASSWORD}
    )
    assert same.json()["code"] == "WEAK_PASSWORD"
    done = post(
        session,
        "/api/auth/password/",
        {"current_password": PASSWORD, "new_password": "Another-pass-97531"},
    )
    assert done.status_code == 200 and done.json()["user"]["must_change_password"] is False
    # الجلسة نفسها تبقى، وما كان مغلقاً يُفتح.
    assert session.get("/api/delegations/").status_code == 200
    fresh.refresh_from_db()
    assert fresh.check_password("Another-pass-97531")


def test_deactivation_strips_role_grants_and_sessions(staff):
    from core import access_service

    grant = access_service.request_permission(
        staff.admin, user_id=staff.viewer.pk, permission=Permission.VIEW_DETAILS
    )
    access_service.confirm_permission(staff.dean, grant.pk)
    viewer_session = client_for(staff.viewer)
    assert viewer_session.get("/api/auth/me/").status_code == 200
    Notification.objects.all().delete()

    client = client_for(staff.admin)
    response = post(client, f"/api/users/{staff.viewer.pk}/deactivate/")
    assert response.status_code == 200 and response.json()["is_active"] is False
    staff.viewer.refresh_from_db()
    assert staff.viewer.role is None
    assert PermissionGrant.objects.get(pk=grant.pk).status == RequestStatus.REVOKED
    assert viewer_session.get("/api/auth/me/").status_code == 401
    assert Notification.objects.filter(user=staff.dean, kind="USER_DEACTIVATED").exists()
    # يعود بلا دور.
    back = post(client, f"/api/users/{staff.viewer.pk}/activate/")
    assert back.json()["is_active"] is True and back.json()["role"] is None
    assert post(client, f"/api/users/{staff.admin.pk}/deactivate/").json()["code"] == (
        "SELF_DEACTIVATE_FORBIDDEN"
    )


def test_unlock_and_resets_are_audited_and_reported(staff):
    client = client_for(staff.admin)
    staff.fm.failed_login_count = 5
    staff.fm.locked_until = time.now() + datetime.timedelta(minutes=30)
    staff.fm.save()
    assert post(client, f"/api/users/{staff.fm.pk}/unlock/").json()["locked"] is False

    TOTPDevice.objects.create(user=staff.fm, name="default", confirmed=True)
    fm_session = client_for(staff.fm)
    Notification.objects.all().delete()
    assert post(client, f"/api/users/{staff.fm.pk}/reset-totp/").json()["totp_enabled"] is False
    assert fm_session.get("/api/auth/me/").status_code == 401
    reset = post(
        client, f"/api/users/{staff.fm.pk}/reset-password/", {"password": "Fresh-pass-13579"}
    )
    assert reset.status_code == 200 and reset.json()["must_change_password"] is True
    # إعادة ضبط دخول حساب توقيع تُبلَّغ لصاحبه وللعميد وللمراجع الداخلي.
    for person in (staff.fm, staff.dean, staff.auditor):
        assert Notification.objects.filter(user=person, kind="ACCOUNT_RESET").count() == 2
    actions = set(AuditLog.objects.values_list("action", flat=True))
    assert {"USER_UNLOCKED", "TOTP_RESET", "PASSWORD_RESET"} <= actions
    for person in (staff.dean, staff.vice):
        denied = post(client_for(person), f"/api/users/{staff.clerk.pk}/reset-totp/")
        assert denied.status_code == 403
    assert (
        post(client, f"/api/users/{staff.admin.pk}/reset-totp/").json()["code"]
        == "SELF_RESET_FORBIDDEN"
    )


def test_nav_follows_capacity(staff):
    def keys(user):
        nav = client_for(user).get("/api/auth/me/").json()["nav"]
        return [item["key"] for group in nav for item in group["items"]]

    assert keys(staff.admin) == [
        "dashboard",
        "delegations",
        "setup",
        "users",
        "access",
        "settings",
        "backups",
        "audit",
    ]
    # التقارير لكل دور مالي وللمشاهد، ودفتر الأستاذ لمن يفتح كشف حساب (القسم 17.4).
    books = ["reports", "ledger"]
    money = ["budget", "reserve", "budget-report", "overruns"]
    settle = ["banking", "currency", "reversals", "receivables", "deductions-due"]
    chart = [
        "accounts",
        "budget-items",
        "deductions",
        "years",
        "closing",
        "history",
        "financial-policy",
    ]
    # المرتبات لمن يقرؤها (R52)، وأمين الخزينة يفتح الكشف والهيكل لأنه محطة صرفه.
    payroll = ["payroll", "payroll-records", "advances"]
    people = [
        "payees",
        "leases",
        "assets",
        "staff-grades",
        "salary-structure",
        "allowances",
        "employees",
    ]
    # مدير النظام والنائب الخامل لا يصلان إلى السندات ولا إلى صندوق الوارد.
    assert keys(staff.dean) == [
        "dashboard",
        "inbox",
        "vouchers",
        *payroll,
        "custody",
        "confirmations",
        "delegations",
        *books,
        *money,
        *settle,
        *people,
        *chart,
        "audit",
    ]
    assert keys(staff.fm) == [
        "dashboard",
        "inbox",
        "vouchers",
        *payroll,
        "custody",
        "confirmations",
        "delegations",
        *books,
        *money,
        *settle,
        *people,
        "financial-setup",
        *chart,
    ]
    assert keys(staff.treasurer) == [
        "dashboard",
        "inbox",
        "vouchers",
        "payroll",
        "custody",
        "delegations",
        *books,
        "banking",
        "currency",
        "reversals",
        "payees",
        "salary-structure",
    ]
    assert keys(staff.auditor) == [
        "dashboard",
        "inbox",
        "vouchers",
        *payroll,
        "custody",
        "delegations",
        *books,
        *money,
        *settle,
        *people,
        *chart,
        "audit",
    ]
    # النائب الخامل لا يرى من أعمال المنصب شيئاً.
    assert keys(staff.dean_deputy) == ["dashboard", "delegations"]
    assert keys(staff.clerk) == [
        "dashboard",
        "inbox",
        "vouchers",
        "reports",
        *settle,
        "payees",
        "assets",
    ]
    # السلف ذمم، فيفتحها من يقرأ المرتبات.
    assert keys(staff.payroll) == [
        "dashboard",
        "inbox",
        "vouchers",
        *payroll,
        "reports",
        "reversals",
        "receivables",
        "payees",
        "staff-grades",
        "salary-structure",
        "allowances",
        "employees",
    ]
    # المشاهد: الأرقام الإجمالية وحدها. المطابقة والذمم بأسماء أصحابها ليست منها (R52).
    assert keys(staff.viewer) == [
        "dashboard",
        "reports",
        *money,
        "currency",
        "deductions-due",
    ]


def test_R52_nav_shows_only_the_settlement_screens_the_server_opens(staff):
    """بند في القائمة لا يفتحه الخادم خطأ، وشاشة يفتحها ولا بند لها خطأ كذلك."""
    paths = {
        "banking": "/api/banking/",
        "currency": "/api/reports/fc-treasury/",
        "receivables": "/api/reports/receivables/",
        "deductions-due": "/api/reports/deductions-due/",
        "overruns": "/api/reports/overruns/",
        "closing": "/api/closing/",
    }
    for user in (staff.fm, staff.clerk, staff.treasurer, staff.payroll, staff.viewer, staff.admin):
        client = client_for(user)
        nav = client.get("/api/auth/me/").json()["nav"]
        shown = {item["key"] for group in nav for item in group["items"]}
        for key, path in paths.items():
            opened = client.get(path).status_code == 200
            assert (key in shown) == opened, (user.username, key)


def test_bootstrap_admin_once(db):
    from core import user_service
    from core.errors import AppError

    admin = user_service.bootstrap_admin(username="root", full_name="مدير", password=PASSWORD)
    assert admin.role == Role.SYS_ADMIN and admin.must_change_password
    with pytest.raises(AppError):
        user_service.bootstrap_admin(username="root2", full_name="مدير", password=PASSWORD)


def test_R62_api_times_are_rendered_in_the_org_time_zone(staff, settings):
    """الوقت في الرد بمنطقة المؤسسة لا بالتوقيت العالمي: الواجهة تعرضه كما هو دون ساعة الجهاز."""
    settings.ORG_TIME_ZONE = "Africa/Khartoum"
    policy_service.set_go_live_date(staff.fm, time.today())
    row = client_for(staff.dean).get("/api/audit/").json()["results"][0]
    assert row["object_label"] == OBJECT_LABELS[row["object_type"]]
    assert row["at"].endswith("+02:00")
    stored = AuditLog.objects.get(pk=row["id"]).at
    assert stored.astimezone(time.org_tz()).isoformat() == row["at"]
