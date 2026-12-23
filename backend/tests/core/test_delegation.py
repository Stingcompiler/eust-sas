"""الإنابة (القسم 17.3، D24): R10، R34."""

import datetime

import pytest
from freezegun import freeze_time

from core import authority, delegation_service, jobs, time
from core.errors import AppError
from core.models import AuditLog, Delegation, DelegationStatus, RequestStatus, RoleAssignment
from core.roles import Permission, Role
from tests.factories import UserFactory, client_for, post, upload

pytestmark = pytest.mark.django_db

DAY = datetime.timedelta(days=1)


def _delegate(staff, principal, deputy, *, start=None, end=None, confirm=True, confirmer=None):
    today = time.today()
    delegation = delegation_service.request(
        principal,
        principal_id=principal.pk,
        deputy_id=deputy.pk,
        start_date=start or today,
        end_date=end or today + 2 * DAY,
        reason="إجازة",
    )
    if confirm:
        delegation_service.confirm(confirmer or staff.dean, delegation.pk)
    return delegation


def _pending_role(staff):
    newcomer = UserFactory()
    response = post(
        client_for(staff.admin),
        "/api/role-assignments/",
        {"user": newcomer.pk, "role": Role.EXPENSE_CLERK},
    )
    return response.json()["id"]


def _confirm(user, assignment_id):
    return post(client_for(user), f"/api/role-assignments/{assignment_id}/confirm/")


def test_R34_deputy_outside_active_delegation_executes_nothing(staff):
    assignment_id = _pending_role(staff)
    # بلا إنابة.
    assert authority.capacity(staff.dean_deputy).role is None
    response = _confirm(staff.dean_deputy, assignment_id)
    assert response.status_code == 403 and response.json()["code"] == "DEPUTY_IDLE"
    # إنابة مطلوبة لم تؤكَّد.
    today = time.today()
    client = client_for(staff.dean)
    requested = post(
        client,
        "/api/delegations/",
        {
            "principal": staff.dean.pk,
            "deputy": staff.dean_deputy.pk,
            "start_date": (today + DAY).isoformat(),
            "end_date": (today + 3 * DAY).isoformat(),
            "reason": "سفر",
            "attachment": upload(client),
        },
    )
    assert requested.status_code == 201, requested.content
    assert _confirm(staff.dean_deputy, assignment_id).status_code == 403
    # إنابة مؤكدة لم يبدأ يومها.
    delegation_id = requested.json()["id"]
    assert (
        post(client_for(staff.vice), f"/api/delegations/{delegation_id}/confirm/").status_code
        == 200
    )
    assert _confirm(staff.dean_deputy, assignment_id).status_code == 403
    assert authority.capacity(staff.dean).role == Role.DEAN
    # النائب الخامل لا يرفع مرفقاً ولا يقرأ تقريراً.
    assert client_for(staff.dean_deputy).get("/api/reports/overview/").status_code == 403
    assert RoleAssignment.objects.get(pk=assignment_id).status == RequestStatus.PENDING_DEAN


def test_R34_during_delegation_deputy_acts_and_principal_is_suspended(staff):
    assignment_id = _pending_role(staff)
    today = time.today()
    delegation = delegation_service.request(
        staff.admin,
        principal_id=staff.dean.pk,
        deputy_id=staff.dean_deputy.pk,
        start_date=today,
        end_date=today + DAY,
        reason="سفر",
        attachment_id=upload(client_for(staff.admin)),
    )
    delegation_service.confirm(staff.vice, delegation.pk)

    # الأصيل لا ينفّذ محطة ولا تأكيداً.
    blocked = _confirm(staff.dean, assignment_id)
    assert blocked.status_code == 403 and blocked.json()["code"] == "DELEGATION_ACTIVE"
    me = client_for(staff.dean).get("/api/auth/me/").json()
    assert me["acting_role"] is None and me["delegation"]["side"] == "PRINCIPAL"

    # النائب ينفّذ، وإجراؤه يُسجَّل بالإنابة.
    deputy_me = client_for(staff.dean_deputy).get("/api/auth/me/").json()
    assert deputy_me["acting_role"] == "DEAN" and deputy_me["delegation"]["side"] == "DEPUTY"
    assert _confirm(staff.dean_deputy, assignment_id).status_code == 200
    log = AuditLog.objects.get(action="ROLE_CONFIRMED")
    assert log.user_id == staff.dean_deputy.pk and log.acting_for_id == delegation.pk


def test_R34_principal_ends_delegation_and_signature_returns(staff):
    delegation = _delegate(staff, staff.fm, staff.fm_deputy)
    assert authority.capacity(staff.fm).role is None
    assert authority.capacity(staff.fm_deputy).role == Role.FINANCE_MANAGER
    # لا ينهيها غير أصيلها.
    for other in (staff.fm_deputy, staff.admin, staff.dean):
        assert post(client_for(other), f"/api/delegations/{delegation.pk}/end/").status_code == 403
    # الإنهاء هو الإجراء الوحيد المتاح للأصيل خلالها.
    response = post(client_for(staff.fm), f"/api/delegations/{delegation.pk}/end/")
    assert response.status_code == 200 and response.json()["status"] == "ENDED"
    assert authority.capacity(staff.fm).role == Role.FINANCE_MANAGER
    assert authority.capacity(staff.fm_deputy).role is None
    ended = Delegation.objects.get(pk=delegation.pk)
    assert ended.ended_by_id == staff.fm.pk and ended.ended_at is not None


def test_R34_delegation_ends_automatically_with_its_period(staff):
    today = time.today()
    delegation = _delegate(staff, staff.vice, staff.vice_deputy, end=today + DAY)
    assert authority.capacity(staff.vice_deputy).role == Role.VICE_DEAN
    with freeze_time(time.now() + 2 * DAY):
        # السريان بالتاريخ: لا ينتظر مهمة الإغلاق.
        assert authority.capacity(staff.vice_deputy).role is None
        assert authority.capacity(staff.vice).role == Role.VICE_DEAN
        jobs.run_daily(force=True)
        delegation.refresh_from_db()
        assert delegation.status == DelegationStatus.ENDED
        assert AuditLog.objects.filter(action="DELEGATION_EXPIRED").count() == 1


def test_R34_deputy_carries_principal_permissions_only_while_delegated(staff):
    from core import access_service

    grant = access_service.request_permission(
        staff.admin, user_id=staff.fm.pk, permission=Permission.MANAGE_CHART
    )
    access_service.confirm_permission(staff.dean, grant.pk)
    assert authority.effective_permissions(staff.fm_deputy) == frozenset()
    delegation = _delegate(staff, staff.fm, staff.fm_deputy)
    assert authority.effective_permissions(staff.fm_deputy) == {Permission.MANAGE_CHART}
    assert authority.effective_permissions(staff.fm) == frozenset()
    delegation_service.end(staff.fm, delegation.pk)
    assert authority.effective_permissions(staff.fm_deputy) == frozenset()
    assert authority.effective_permissions(staff.fm) == {Permission.MANAGE_CHART}


def test_R10_confirmation_station_only_for_role_holder_or_active_deputy(staff):
    assignment_id = _pending_role(staff)
    everyone_else = [
        staff.admin,
        staff.vice,
        staff.fm,
        staff.auditor,
        staff.treasurer,
        staff.clerk,
        staff.viewer,
        staff.dean_deputy,
        staff.vice_deputy,
    ]
    for person in everyone_else:
        assert _confirm(person, assignment_id).status_code == 403, person.username
    assert _confirm(staff.dean, assignment_id).status_code == 200


def test_dean_delegation_needs_board_decision_and_vice_dean_confirms(staff):
    today = time.today()
    with pytest.raises(AppError) as error:
        delegation_service.request(
            staff.dean,
            principal_id=staff.dean.pk,
            deputy_id=staff.dean_deputy.pk,
            start_date=today,
            end_date=today,
            reason="سفر",
        )
    assert error.value.app_code == "ATTACHMENT_REQUIRED"
    delegation = delegation_service.request(
        staff.dean,
        principal_id=staff.dean.pk,
        deputy_id=staff.dean_deputy.pk,
        start_date=today,
        end_date=today,
        reason="سفر",
        attachment_id=upload(client_for(staff.dean)),
    )
    # العميد لا يؤكد إنابة نفسه.
    for person in (staff.dean, staff.fm, staff.admin):
        with pytest.raises(AppError):
            delegation_service.confirm(person, delegation.pk)
    delegation_service.confirm(staff.vice, delegation.pk)
    assert authority.capacity(staff.dean_deputy).role == Role.DEAN


def test_delegation_request_rules(staff):
    today = time.today()

    def attempt(actor, principal, deputy, start=today, end=today):
        return delegation_service.request(
            actor,
            principal_id=principal.pk,
            deputy_id=deputy.pk,
            start_date=start,
            end_date=end,
            reason="سبب",
        )

    def code(*args, **kwargs):
        with pytest.raises(AppError) as error:
            attempt(*args, **kwargs)
        return error.value.app_code

    # يطلبها الأصيل أو مدير النظام وحدهما.
    assert code(staff.dean, staff.fm, staff.fm_deputy) == "PERMISSION_DENIED"
    assert code(staff.fm_deputy, staff.fm, staff.fm_deputy) == "DEPUTY_IDLE"
    assert code(staff.admin, staff.clerk, staff.fm_deputy) == "DELEGATION_PRINCIPAL_INVALID"
    assert code(staff.fm, staff.fm, staff.vice_deputy) == "DELEGATION_DEPUTY_INVALID"
    assert code(staff.fm, staff.fm, staff.vice) == "DELEGATION_DEPUTY_INVALID"
    assert (
        code(staff.fm, staff.fm, staff.fm_deputy, start=today - DAY) == "DELEGATION_DATES_INVALID"
    )
    assert code(staff.fm, staff.fm, staff.fm_deputy, end=today - DAY) == "DELEGATION_DATES_INVALID"
    attempt(staff.admin, staff.fm, staff.fm_deputy, end=today + 5 * DAY)
    assert code(staff.fm, staff.fm, staff.fm_deputy, start=today + DAY, end=today + 9 * DAY) == (
        "DELEGATION_OVERLAP"
    )


def test_delegations_list_shows_only_own_to_parties(staff):
    _delegate(staff, staff.fm, staff.fm_deputy)
    _delegate(staff, staff.vice, staff.vice_deputy)

    def count(user):
        return len(client_for(user).get("/api/delegations/").json()["results"])

    assert count(staff.admin) == 2 and count(staff.dean) == 2
    assert count(staff.fm) == 1 and count(staff.fm_deputy) == 1
    assert count(staff.clerk) == 0 and count(staff.viewer) == 0
    options = client_for(staff.fm).get("/api/delegations/options/").json()["pairs"]
    assert [p["principal"]["username"] for p in options] == ["fm"]
    assert options[0]["deputy"]["username"] == "fm_deputy"
    assert len(client_for(staff.admin).get("/api/delegations/options/").json()["pairs"]) == 5


def test_confirmations_inbox_follows_the_post(staff):
    assignment_id = _pending_role(staff)

    def inbox(user):
        return client_for(user).get("/api/confirmations/").json()

    assert [i["id"] for i in inbox(staff.dean)["items"]] == [assignment_id]
    assert inbox(staff.dean_deputy)["items"] == []
    assert inbox(staff.dean_deputy)["blocked_reason"]
    assert inbox(staff.vice)["items"] == []
    today = time.today()
    delegation = delegation_service.request(
        staff.admin,
        principal_id=staff.dean.pk,
        deputy_id=staff.dean_deputy.pk,
        start_date=today,
        end_date=today,
        reason="سفر",
        attachment_id=upload(client_for(staff.admin)),
    )
    assert [i["kind"] for i in inbox(staff.vice)["items"]] == ["DELEGATION"]
    delegation_service.confirm(staff.vice, delegation.pk)
    assert len(inbox(staff.dean_deputy)["items"]) == 1
    assert inbox(staff.dean_deputy)["blocked_reason"] is None
    # الأصيل يرى ما ينتظر منصبه ويعرف لماذا لا ينفّذه.
    assert len(inbox(staff.dean)["items"]) == 1 and inbox(staff.dean)["blocked_reason"]
