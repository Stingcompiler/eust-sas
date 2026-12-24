"""إسناد الأدوار ومنح الصلاحيات (القسم 17.2): R10، R31، R32، R33، D38."""

import pytest
from django.db import IntegrityError, transaction

from core import access_service, authority
from core.errors import AppError
from core.models import (
    AuditLog,
    Notification,
    PermissionGrant,
    RequestStatus,
    RoleAssignment,
    User,
)
from core.roles import PERMISSION_ALLOWED_ROLES, SINGLE_ROLES, Permission, Role
from tests.factories import PASSWORD, UserFactory, client_for, post, upload

pytestmark = pytest.mark.django_db


def _request_role(staff, user, role, **extra):
    return post(
        client_for(staff.admin), "/api/role-assignments/", {"user": user.pk, "role": role, **extra}
    )


def _grant(staff, user, permission):
    return post(
        client_for(staff.admin),
        "/api/permission-grants/",
        {"user": user.pk, "permission": permission},
    )


# ---------- R32 ----------


def test_R32_role_assignment_not_effective_before_dean_confirms(staff):
    newcomer = UserFactory(username="newcomer")
    response = _request_role(staff, newcomer, Role.PAYROLL_CLERK)
    assert response.status_code == 201
    assert response.json()["status"] == "PENDING_DEAN"
    newcomer.refresh_from_db()
    assert newcomer.role is None
    assert authority.capacity(newcomer).role is None
    me = client_for(newcomer).get("/api/auth/me/").json()
    assert me["user"]["role"] is None and me["acting_role"] is None

    assignment_id = response.json()["id"]
    confirmed = post(client_for(staff.dean), f"/api/role-assignments/{assignment_id}/confirm/")
    assert confirmed.status_code == 200
    assert confirmed.json()["status"] == "ACTIVE"
    newcomer.refresh_from_db()
    assert newcomer.role == Role.PAYROLL_CLERK
    assert authority.capacity(newcomer).role == Role.PAYROLL_CLERK


def test_R32_viewer_role_also_waits_for_dean(staff):
    reader = UserFactory(username="reader")
    assert _request_role(staff, reader, Role.VIEWER).json()["status"] == "PENDING_DEAN"
    reader.refresh_from_db()
    assert reader.role is None
    assert client_for(reader).get("/api/reports/overview/").status_code == 403


def test_R32_only_dean_confirms_role_assignment(staff):
    newcomer = UserFactory()
    assignment_id = _request_role(staff, newcomer, Role.REVENUE_CLERK).json()["id"]
    for person in (staff.admin, staff.vice, staff.fm, staff.auditor, staff.viewer, newcomer):
        response = post(client_for(person), f"/api/role-assignments/{assignment_id}/confirm/")
        assert response.status_code == 403, person.username
    assert RoleAssignment.objects.get(pk=assignment_id).status == RequestStatus.PENDING_DEAN


def test_R32_only_sysadmin_requests_role_assignment(staff):
    newcomer = UserFactory()
    for person in (staff.dean, staff.fm, staff.viewer):
        response = post(
            client_for(person),
            "/api/role-assignments/",
            {"user": newcomer.pk, "role": Role.EXPENSE_CLERK},
        )
        assert response.status_code == 403
    assert not RoleAssignment.objects.filter(user=newcomer).exists()


def test_R32_dean_rejection_leaves_user_without_role(staff):
    newcomer = UserFactory()
    assignment_id = _request_role(staff, newcomer, Role.EXPENSE_CLERK).json()["id"]
    response = post(
        client_for(staff.dean), f"/api/role-assignments/{assignment_id}/reject/", {"note": "لا"}
    )
    assert response.json()["status"] == "REJECTED"
    newcomer.refresh_from_db()
    assert newcomer.role is None
    # بعد الرفض يُطلب من جديد.
    assert _request_role(staff, newcomer, Role.EXPENSE_CLERK).status_code == 201


def test_R32_permission_grant_not_effective_before_dean_confirms(staff):
    response = _grant(staff, staff.fm, Permission.MANAGE_CHART)
    assert response.status_code == 201
    assert authority.effective_permissions(staff.fm) == frozenset()
    assert client_for(staff.fm).get("/api/auth/me/").json()["permissions"] == []
    with pytest.raises(AppError):
        authority.require_permission(staff.fm, Permission.MANAGE_CHART)

    grant_id = response.json()["id"]
    assert (
        post(client_for(staff.admin), f"/api/permission-grants/{grant_id}/confirm/").status_code
        == 403
    )
    assert (
        post(client_for(staff.dean), f"/api/permission-grants/{grant_id}/confirm/").status_code
        == 200
    )
    assert authority.effective_permissions(staff.fm) == {Permission.MANAGE_CHART}
    assert client_for(staff.fm).get("/api/auth/me/").json()["permissions"] == ["MANAGE_CHART"]


@pytest.mark.parametrize("permission", list(Permission))
def test_R32_grant_to_role_outside_allowed_column_is_rejected_automatically(staff, permission):
    for role in Role:
        holder = User.objects.filter(role=role, is_deputy=False).first() or UserFactory(role=role)
        response = _grant(staff, holder, permission)
        if role in PERMISSION_ALLOWED_ROLES[permission]:
            assert response.status_code == 201, (permission, role)
        else:
            assert response.status_code == 400, (permission, role)
            assert response.json()["code"] == "PERMISSION_ROLE_NOT_ALLOWED"
    assert not PermissionGrant.objects.exclude(
        user__role__in=PERMISSION_ALLOWED_ROLES[permission]
    ).exists()


def test_R32_grant_rechecked_at_confirmation_when_role_changed(staff):
    grant_id = _grant(staff, staff.viewer, Permission.VIEW_DETAILS).json()["id"]
    assignment = RoleAssignment.objects.get(user=staff.viewer, status=RequestStatus.ACTIVE)
    assert (
        post(client_for(staff.admin), f"/api/role-assignments/{assignment.pk}/revoke/").status_code
        == 200
    )
    # سحب الدور يسحب طلب الصلاحية معه.
    assert PermissionGrant.objects.get(pk=grant_id).status == RequestStatus.REVOKED
    assert (
        post(client_for(staff.dean), f"/api/permission-grants/{grant_id}/confirm/").status_code
        == 409
    )


def test_R32_revocation_is_immediate_and_dean_is_notified(staff):
    grant_id = _grant(staff, staff.viewer, Permission.VIEW_DETAILS).json()["id"]
    post(client_for(staff.dean), f"/api/permission-grants/{grant_id}/confirm/")
    assert "VIEW_DETAILS" in authority.effective_permissions(staff.viewer)
    Notification.objects.all().delete()

    assert (
        post(client_for(staff.admin), f"/api/permission-grants/{grant_id}/revoke/").status_code
        == 200
    )
    assert authority.effective_permissions(staff.viewer) == frozenset()
    assert Notification.objects.filter(user=staff.dean, kind="PERMISSION_REVOKED").exists()

    assignment = RoleAssignment.objects.get(user=staff.clerk, status=RequestStatus.ACTIVE)
    assert (
        post(client_for(staff.admin), f"/api/role-assignments/{assignment.pk}/revoke/").status_code
        == 200
    )
    staff.clerk.refresh_from_db()
    assert staff.clerk.role is None
    assert Notification.objects.filter(user=staff.dean, kind="ROLE_REVOKED").exists()


def test_R32_every_decision_is_audited(staff):
    newcomer = UserFactory()
    assignment_id = _request_role(staff, newcomer, Role.EXPENSE_CLERK).json()["id"]
    post(client_for(staff.dean), f"/api/role-assignments/{assignment_id}/confirm/")
    actions = list(
        AuditLog.objects.filter(object_type="RoleAssignment", object_id=str(assignment_id))
        .order_by("id")
        .values_list("action", "user__username")
    )
    assert actions == [("ROLE_REQUESTED", "admin"), ("ROLE_CONFIRMED", "dean")]


# ---------- R33 ----------


def test_R33_second_user_for_single_role_is_rejected(staff):
    for role in SINGLE_ROLES - {Role.DEAN}:
        response = _request_role(staff, UserFactory(), role)
        assert response.status_code == 400, role
        assert response.json()["code"] == "ROLE_SINGLE_TAKEN"


def test_R33_two_pending_requests_for_one_single_role_are_rejected(staff):
    assignment = RoleAssignment.objects.get(user=staff.treasurer, status=RequestStatus.ACTIVE)
    post(client_for(staff.admin), f"/api/role-assignments/{assignment.pk}/revoke/")
    assert _request_role(staff, UserFactory(), Role.TREASURER).status_code == 201
    second = _request_role(staff, UserFactory(), Role.TREASURER)
    assert second.status_code == 400 and second.json()["code"] == "ROLE_SINGLE_TAKEN"


def test_R33_partial_unique_index_enforces_one_active_principal():
    UserFactory(role=Role.TREASURER)
    with pytest.raises(IntegrityError), transaction.atomic():
        User.objects.create(username="second", full_name="ثانٍ", role=Role.TREASURER)
    # النائب والمعطَّل لا يدخلان في الفهرس، والأدوار المتعددة لا تُقيَّد.
    User.objects.create(username="deputy", full_name="نائب", role=Role.TREASURER, is_deputy=True)
    User.objects.create(username="old", full_name="سابق", role=Role.TREASURER, is_active=False)
    User.objects.create(username="c1", full_name="موظف", role=Role.EXPENSE_CLERK)
    User.objects.create(username="c2", full_name="موظف", role=Role.EXPENSE_CLERK)
    with pytest.raises(IntegrityError), transaction.atomic():
        User.objects.create(
            username="deputy2", full_name="نائب", role=Role.TREASURER, is_deputy=True
        )


def test_R33_second_role_for_same_user_is_rejected(staff):
    response = _request_role(staff, staff.clerk, Role.REVENUE_CLERK)
    assert response.status_code == 400
    assert response.json()["code"] == "ROLE_SECOND_FOR_USER"
    pending = UserFactory()
    assert _request_role(staff, pending, Role.EXPENSE_CLERK).status_code == 201
    assert (
        _request_role(staff, pending, Role.REVENUE_CLERK).json()["code"] == "ROLE_SECOND_FOR_USER"
    )


def test_R33_deputy_account_only_for_single_roles_and_one_per_role(staff):
    deputy = UserFactory(is_deputy=True)
    assert _request_role(staff, deputy, Role.EXPENSE_CLERK).json()["code"] == "DEPUTY_ROLE_INVALID"
    assert _request_role(staff, deputy, Role.VICE_DEAN).json()["code"] == "DEPUTY_TAKEN"
    response = _request_role(staff, deputy, Role.TREASURER)
    assert response.status_code == 201
    post(client_for(staff.dean), f"/api/role-assignments/{response.json()['id']}/confirm/")
    deputy.refresh_from_db()
    assert deputy.role == Role.TREASURER and deputy.is_deputy


# ---------- R31 ----------


def test_R31_sysadmin_account_accepts_no_financial_role_or_permission(staff):
    second_admin = UserFactory(role=Role.SYS_ADMIN)
    for role in Role:
        response = _request_role(staff, second_admin, role)
        assert response.status_code == 400 and response.json()["code"] == "ROLE_SECOND_FOR_USER"
    for permission in Permission:
        response = _grant(staff, second_admin, permission)
        assert response.json()["code"] == "PERMISSION_ROLE_NOT_ALLOWED"
        assert Role.SYS_ADMIN not in PERMISSION_ALLOWED_ROLES[permission]


# ---------- D38: حساب العميد ----------


@pytest.fixture
def lone_admin(db):
    return UserFactory(username="admin", role=Role.SYS_ADMIN)


def _first_dean(admin, **overrides):
    client = client_for(admin)
    body = {
        "username": "dean1",
        "full_name": "العميد الأول",
        "password": PASSWORD,
        "attachment": upload(client),
        **overrides,
    }
    return post(client, "/api/admin/setup/dean/", body)


def test_D38_first_dean_creation_is_effective_without_confirmation(lone_admin):
    response = _first_dean(lone_admin)
    assert response.status_code == 201
    dean = User.objects.get(username="dean1")
    assert dean.role == Role.DEAN and dean.must_change_password
    assert authority.capacity(dean).role == Role.DEAN
    assignment = RoleAssignment.objects.get(user=dean)
    assert assignment.status == RequestStatus.ACTIVE and assignment.attachment_id
    assert AuditLog.objects.filter(action="DEAN_FIRST_CREATED").count() == 1
    # مرة واحدة: بعدها استبدال.
    again = _first_dean(lone_admin, username="dean2")
    assert again.status_code == 409 and again.json()["code"] == "DEAN_EXISTS"


def test_D38_first_dean_needs_board_decision_attachment(lone_admin):
    response = post(
        client_for(lone_admin),
        "/api/role-assignments/",
        {"user": UserFactory().pk, "role": Role.DEAN},
    )
    assert response.status_code == 400 and response.json()["code"] == "ATTACHMENT_REQUIRED"
    assert not User.objects.filter(role=Role.DEAN).exists()


def test_D38_no_role_request_before_a_dean_exists(lone_admin):
    response = post(
        client_for(lone_admin),
        "/api/role-assignments/",
        {"user": UserFactory().pk, "role": Role.EXPENSE_CLERK},
    )
    assert response.status_code == 400 and response.json()["code"] == "NO_DEAN_YET"


def _request_replacement(staff):
    client = client_for(staff.admin)
    candidate = UserFactory(username="next_dean")
    response = post(
        client,
        "/api/role-assignments/",
        {"user": candidate.pk, "role": Role.DEAN, "attachment": upload(client)},
    )
    assert response.status_code == 201, response.content
    assert response.json()["dean_replacement"] is True
    return candidate, response.json()["id"]


def test_D38_dean_replacement_needs_attachment(staff):
    response = _request_role(staff, UserFactory(), Role.DEAN)
    assert response.status_code == 400 and response.json()["code"] == "ATTACHMENT_REQUIRED"


@pytest.mark.parametrize("vacant", ["vice", "fm"])
def test_D38_dean_replacement_refused_while_a_confirmer_is_missing(staff, vacant):
    """طلب لا يستطيع أحد إتمامه يبقى معلّقاً بلا تنبيه، فلا يُقبل من أصله."""
    holder = getattr(staff, vacant)
    label = holder.get_role_display()
    User.objects.filter(role=holder.role).update(is_active=False)
    client = client_for(staff.admin)
    body = {"user": UserFactory().pk, "role": Role.DEAN, "attachment": upload(client)}
    before = Notification.objects.count()
    response = post(client, "/api/role-assignments/", body)
    assert response.status_code == 400
    assert response.json()["code"] == "DEAN_REPLACEMENT_NO_CONFIRMER"
    assert label in response.json()["message"]
    assert not RoleAssignment.objects.filter(status=RequestStatus.PENDING_DEAN).exists()
    assert Notification.objects.count() == before


def test_D38_dean_replacement_not_effective_with_one_confirmation(staff):
    candidate, assignment_id = _request_replacement(staff)
    url = f"/api/role-assignments/{assignment_id}/confirm/"
    # العميد القائم لا يؤكد استبداله، ولا يكفي تأكيد أحد الاثنين ولو تكرر.
    assert post(client_for(staff.dean), url).status_code == 403
    assert post(client_for(staff.vice), url).status_code == 200
    assert post(client_for(staff.vice), url).status_code == 409
    candidate.refresh_from_db()
    staff.dean.refresh_from_db()
    assert candidate.role is None
    assert staff.dean.is_active and authority.capacity(staff.dean).role == Role.DEAN
    assert RoleAssignment.objects.get(pk=assignment_id).status == RequestStatus.PENDING_DEAN

    # الثاني يُكمل: يُعطَّل القديم ويُفعَّل الجديد في العملية نفسها.
    waiting = UserFactory(username="waiting")
    waiting_id = _request_role(staff, waiting, Role.EXPENSE_CLERK).json()["id"]
    assert post(client_for(staff.fm), url).status_code == 200
    candidate.refresh_from_db()
    staff.dean.refresh_from_db()
    assert candidate.role == Role.DEAN and candidate.is_active
    assert not staff.dean.is_active
    assert User.objects.filter(role=Role.DEAN, is_active=True, is_deputy=False).count() == 1
    old = RoleAssignment.objects.get(user=staff.dean)
    assert old.status == RequestStatus.REVOKED
    # الطلبات المنتظِرة تأكيد العميد تنتقل إلى الجديد، وأصحاب الأدوار الفردية يُشعَرون.
    assert (
        post(client_for(candidate), f"/api/role-assignments/{waiting_id}/confirm/").status_code
        == 200
    )
    for holder in (staff.vice, staff.fm, staff.auditor, staff.treasurer, candidate):
        assert Notification.objects.filter(user=holder, kind="DEAN_REPLACED").exists()
    # الحساب القديم خرج.
    assert client_for(staff.dean).get("/api/auth/me/").status_code == 401


def test_D38_deputy_confirms_replacement_only_within_active_delegation(staff):
    from core import delegation_service, time

    _, assignment_id = _request_replacement(staff)
    url = f"/api/role-assignments/{assignment_id}/confirm/"
    assert post(client_for(staff.fm_deputy), url).status_code == 403
    today = time.today()
    delegation = delegation_service.request(
        staff.fm,
        principal_id=staff.fm.pk,
        deputy_id=staff.fm_deputy.pk,
        start_date=today,
        end_date=today,
        reason="سفر",
    )
    delegation_service.confirm(staff.dean, delegation.pk)
    assert post(client_for(staff.fm), url).status_code == 403
    assert post(client_for(staff.fm_deputy), url).status_code == 200
    confirmation = RoleAssignment.objects.get(pk=assignment_id).confirmations.get()
    assert confirmation.role == Role.FINANCE_MANAGER and confirmation.acting_for_id == delegation.pk


def test_D38_active_dean_role_is_not_revoked_or_deactivated(staff):
    assignment = RoleAssignment.objects.get(user=staff.dean)
    client = client_for(staff.admin)
    response = post(client, f"/api/role-assignments/{assignment.pk}/revoke/")
    assert response.status_code == 400 and response.json()["code"] == "DEAN_REVOKE_FORBIDDEN"
    response = post(client, f"/api/users/{staff.dean.pk}/deactivate/")
    assert response.status_code == 400 and response.json()["code"] == "DEAN_REVOKE_FORBIDDEN"


def test_access_service_rejects_idle_actor_directly(staff):
    """الخدمة تفحص من ينفّذ، لا المسار وحده."""
    newcomer = UserFactory()
    with pytest.raises(AppError):
        access_service.request_role(staff.dean, user_id=newcomer.pk, role=Role.EXPENSE_CLERK)
    assignment = access_service.request_role(
        staff.admin, user_id=newcomer.pk, role=Role.EXPENSE_CLERK
    )
    with pytest.raises(AppError):
        access_service.confirm_role(staff.dean_deputy, assignment.pk)


# ---------- ما يُعرض في نماذج الطلب (السؤال 271) ----------


def _catalog(staff) -> tuple[dict, dict]:
    data = client_for(staff.admin).get("/api/access/catalog/").json()
    return ({r["value"]: r for r in data["roles"]}, {p["value"]: p for p in data["permissions"]})


def test_R33_catalog_marks_single_roles_already_held_or_requested(staff):
    roles, _ = _catalog(staff)
    # لكل منصب توقيع أصيله، والأدوار التي يحملها أكثر من مستخدم تبقى معروضة.
    assert {v for v, r in roles.items() if r["taken"]} == SINGLE_ROLES
    assert not roles[Role.EXPENSE_CLERK]["taken"]

    User.objects.filter(pk=staff.treasurer.pk).update(role=None)
    assert not _catalog(staff)[0][Role.TREASURER]["taken"]
    # الطلب المعلّق يحجزه، ورفضه يعيده.
    request = _request_role(staff, UserFactory(), Role.TREASURER).json()["id"]
    assert _catalog(staff)[0][Role.TREASURER]["taken"]
    post(client_for(staff.dean), f"/api/role-assignments/{request}/reject/", {"note": "لا"})
    assert not _catalog(staff)[0][Role.TREASURER]["taken"]


def test_R33_catalog_marks_deputy_seats_apart_from_principals(staff):
    roles = _catalog(staff)[0]
    assert roles[Role.DEAN]["deputy_taken"]
    # المنصب مشغول بأصيله، ومكان نائبه خالٍ.
    assert roles[Role.TREASURER]["taken"] and not roles[Role.TREASURER]["deputy_taken"]
    _request_role(staff, UserFactory(is_deputy=True), Role.TREASURER)
    assert _catalog(staff)[0][Role.TREASURER]["deputy_taken"]


def test_R32_catalog_lists_who_already_holds_a_permission(staff):
    assert _catalog(staff)[1][Permission.MANAGE_LEASES]["held_by"] == []
    clerk = UserFactory(role=Role.REVENUE_CLERK)
    grant_id = _grant(staff, clerk, Permission.MANAGE_LEASES).json()["id"]
    assert _catalog(staff)[1][Permission.MANAGE_LEASES]["held_by"] == [clerk.pk]
    post(client_for(staff.dean), f"/api/permission-grants/{grant_id}/confirm/")
    assert _catalog(staff)[1][Permission.MANAGE_LEASES]["held_by"] == [clerk.pk]
    post(client_for(staff.admin), f"/api/permission-grants/{grant_id}/revoke/")
    assert _catalog(staff)[1][Permission.MANAGE_LEASES]["held_by"] == []
