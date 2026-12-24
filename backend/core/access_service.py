"""إسناد الأدوار ومنح الصلاحيات (القسم 17.2، R31 إلى R33، D38).

مدير النظام يطلب، والعميد يؤكد. الرفض التلقائي يقع عند الطلب، ويُعاد فحصه عند التأكيد.
كل تغيير يُكتب في سجل التدقيق داخل معاملته.
"""

from django.db import connection, transaction
from django.db.models import Q

from core import attachments, audit, authority, notify, time
from core.errors import AppError
from core.models import (
    Delegation,
    DelegationStatus,
    PermissionGrant,
    RequestStatus,
    RoleAssignment,
    RoleAssignmentConfirmation,
    User,
)
from core.roles import PERMISSION_ALLOWED_ROLES, SINGLE_ROLES, Permission, Role

_LOCK_KEY = 815_002  # كل تغيير في الأدوار والصلاحيات والإنابة يمر واحداً واحداً.
LIVE = (RequestStatus.PENDING_DEAN, RequestStatus.ACTIVE)
DEAN_REPLACEMENT_CONFIRMERS = (Role.VICE_DEAN, Role.FINANCE_MANAGER)


def lock() -> None:
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_xact_lock(%s)", [_LOCK_KEY])


def _reject(code: str, message: str, **details) -> AppError:
    return AppError(code, message, details=details)


def ever_had_dean() -> bool:
    """الإنشاء الأول يسري بلا تأكيد مرة واحدة: حين لم يكن للنظام عميد قط (D38)."""
    return RoleAssignment.objects.filter(
        role=Role.DEAN,
        user__is_deputy=False,
        status__in=[RequestStatus.ACTIVE, RequestStatus.REVOKED],
    ).exists()


def is_dean_replacement(assignment: RoleAssignment) -> bool:
    return assignment.replaces_dean


def _snapshot(assignment: RoleAssignment) -> dict:
    return {
        "user": assignment.user_id,
        "role": assignment.role,
        "status": assignment.status,
    }


def _check_role_rules(user: User, role: str, *, ignore: RoleAssignment | None = None) -> None:
    """قواعد الرفض التلقائي (القسم 17.2). تُفحص عند الطلب وعند التأكيد."""
    if not user.is_active:
        raise _reject("USER_INACTIVE", "الحساب معطَّل. فعّله أولاً ثم اطلب إسناد الدور.")
    live = RoleAssignment.objects.filter(user=user, status__in=LIVE)
    if ignore is not None:
        live = live.exclude(pk=ignore.pk)
    if user.role or live.exists():
        raise _reject(
            "ROLE_SECOND_FOR_USER",
            "لهذا المستخدم دور أو طلب دور قائم. المستخدم الواحد يحمل دوراً واحداً.",
        )
    if user.is_deputy:
        if role not in SINGLE_ROLES:
            raise _reject(
                "DEPUTY_ROLE_INVALID", "حساب النائب يُسند له دور من أدوار التوقيع الخمسة وحدها."
            )
        taken = User.objects.filter(role=role, is_active=True, is_deputy=True).exists()
        pending = RoleAssignment.objects.filter(
            role=role, user__is_deputy=True, status=RequestStatus.PENDING_DEAN
        )
        if ignore is not None:
            pending = pending.exclude(pk=ignore.pk)
        if taken or pending.exists():
            raise _reject("DEPUTY_TAKEN", "لهذا المنصب حساب نائب أو طلب نائب قائم.")
        return
    if role not in SINGLE_ROLES:
        return
    pending = RoleAssignment.objects.filter(
        role=role, user__is_deputy=False, status=RequestStatus.PENDING_DEAN
    )
    if ignore is not None:
        pending = pending.exclude(pk=ignore.pk)
    if pending.exists():
        raise _reject("ROLE_SINGLE_TAKEN", "لهذا الدور طلب إسناد قائم ينتظر التأكيد.")
    if role == Role.DEAN:
        # العميد يُستبدل ولا يُضاف إلى جانبه أحد: الفحص في مسار الاستبدال.
        return
    if User.objects.filter(role=role, is_active=True, is_deputy=False).exists():
        raise _reject(
            "ROLE_SINGLE_TAKEN",
            "هذا الدور يشغله مستخدم نشط. اسحب دوره أولاً ثم اطلب الإسناد الجديد.",
        )


def taken_roles(*, deputy: bool) -> set[str]:
    """أدوار التوقيع المشغولة أو المطلوبة: لا تُعرض للإسناد ثانية. غيرها يحمله أكثر من مستخدم."""
    held = User.objects.filter(role__in=SINGLE_ROLES, is_active=True, is_deputy=deputy)
    asked = RoleAssignment.objects.filter(
        role__in=SINGLE_ROLES, user__is_deputy=deputy, status=RequestStatus.PENDING_DEAN
    )
    return set(held.values_list("role", flat=True)) | set(asked.values_list("role", flat=True))


def permission_holders() -> dict[str, list[int]]:
    """من لديه كل صلاحية أو طلبها قائم له: لا يُعرض لمنحها ثانية."""
    holders: dict[str, list[int]] = {}
    live = PermissionGrant.objects.filter(status__in=LIVE).order_by("user_id")
    for permission, user_id in live.values_list("permission", "user_id"):
        holders.setdefault(permission, []).append(user_id)
    return holders


@transaction.atomic
def request_role(
    actor: User,
    *,
    user_id: int,
    role: str,
    attachment_id: int | None = None,
    note: str = "",
    ip: str | None = None,
) -> RoleAssignment:
    cap = authority.require_role(actor, Role.SYS_ADMIN)
    lock()
    user = User.objects.select_for_update().filter(pk=user_id).first()
    if user is None:
        raise AppError("NOT_FOUND", "المستخدم غير موجود.", status_code=404)
    _check_role_rules(user, role)

    first_dean = role == Role.DEAN and not user.is_deputy and not ever_had_dean()
    replacement = role == Role.DEAN and not user.is_deputy and not first_dean
    if not first_dean and not ever_had_dean():
        raise _reject("NO_DEAN_YET", "أنشئ حساب العميد أولاً: هو من يؤكد إسناد الأدوار.")
    if replacement:
        # طلب لا يستطيع أحد تأكيده يبقى معلّقاً ولا يصل أحداً تنبيهه.
        absent = [r for r in DEAN_REPLACEMENT_CONFIRMERS if not authority.holders(r)]
        if absent:
            raise _reject(
                "DEAN_REPLACEMENT_NO_CONFIRMER",
                "للنظام عميد، واستبداله يؤكده الوكيل والمدير المالي معاً. لا أحد الآن في منصب: "
                + "، ".join(r.label for r in absent)
                + ". إن أردت تعيين موظف فاختر دوره هو.",
            )
    attachment = attachments.claim(
        attachment_id,
        actor,
        required=first_dean or replacement,
        what="قرار مجلس الأمناء",
    )
    assignment = RoleAssignment.objects.create(
        user=user,
        role=role,
        requested_by=actor,
        attachment=attachment,
        note=note,
        status=RequestStatus.PENDING_DEAN,
        replaces_dean=replacement,
    )
    attachments.link(attachment, assignment)
    audit.record(
        action="ROLE_REQUESTED",
        object_type="RoleAssignment",
        object_id=assignment.pk,
        after=_snapshot(assignment),
        user=actor,
        acting_for=cap.acting_for,
        ip=ip,
    )
    if first_dean:
        # الإنشاء الأول يسري دون تأكيد، ويُسجَّل (D38).
        _activate(assignment, decided_by=None, action="DEAN_FIRST_CREATED", actor=actor, ip=ip)
    elif replacement:
        notify.send_to_roles(
            DEAN_REPLACEMENT_CONFIRMERS,
            kind="DEAN_REPLACEMENT_REQUESTED",
            title="طلب استبدال العميد ينتظر تأكيدك",
            body=f"المرشح: {user.full_name}. يسري بتأكيد الوكيل والمدير المالي معاً.",
            link="/confirmations/",
        )
    else:
        notify.send_to_roles(
            [Role.DEAN],
            kind="ROLE_REQUESTED",
            title="طلب إسناد دور ينتظر تأكيدك",
            body=f"{user.full_name}: {Role(role).label}",
            link="/confirmations/",
        )
    return assignment


def _activate(
    assignment: RoleAssignment,
    *,
    decided_by: User | None,
    action: str,
    actor: User,
    acting_for: int | None = None,
    ip: str | None = None,
) -> None:
    user = User.objects.select_for_update().get(pk=assignment.user_id)
    before = _snapshot(assignment)
    user.role = assignment.role
    user.save(update_fields=["role"])
    assignment.status = RequestStatus.ACTIVE
    assignment.decided_by = decided_by
    assignment.decided_at = time.now()
    assignment.save(update_fields=["status", "decided_by", "decided_at"])
    audit.record(
        action=action,
        object_type="RoleAssignment",
        object_id=assignment.pk,
        before=before,
        after=_snapshot(assignment),
        user=actor,
        acting_for=acting_for,
        ip=ip,
    )
    notify.send(
        [user, assignment.requested_by],
        kind="ROLE_ACTIVE",
        title="إسناد الدور صار سارياً",
        body=f"{user.full_name}: {Role(assignment.role).label}",
    )


def _pending(assignment_id: int) -> RoleAssignment:
    assignment = (
        RoleAssignment.objects.select_for_update(of=("self",))
        .select_related("user", "requested_by")
        .filter(pk=assignment_id)
        .first()
    )
    if assignment is None:
        raise AppError("NOT_FOUND", "الطلب غير موجود.", status_code=404)
    if assignment.status != RequestStatus.PENDING_DEAN:
        raise AppError("REQUEST_NOT_PENDING", "الطلب لم يعد ينتظر تأكيداً.", status_code=409)
    return assignment


def _replace_dean(assignment: RoleAssignment, actor: User, ip: str | None) -> None:
    """في معاملة واحدة: يُعطَّل الحساب القديم ويُفعَّل الجديد (D38).

    الطلبات المنتظِرة تأكيد العميد تنتقل إليه بحكم المنصب: التأكيد للمنصب لا للشخص.
    """
    old_deans = list(
        User.objects.select_for_update().filter(role=Role.DEAN, is_active=True, is_deputy=False)
    )
    for old in old_deans:
        _end_delegations_of(old, actor, ip)
        RoleAssignment.objects.filter(user=old, status=RequestStatus.ACTIVE).update(
            status=RequestStatus.REVOKED, updated_at=time.now()
        )
        old.is_active = False
        old.save(update_fields=["is_active"])
        audit.record(
            action="DEAN_DEACTIVATED",
            object_type="User",
            object_id=old.pk,
            before={"is_active": True, "role": Role.DEAN},
            after={"is_active": False, "role": Role.DEAN},
            user=actor,
            ip=ip,
        )
    _activate(assignment, decided_by=None, action="DEAN_REPLACED", actor=actor, ip=ip)
    notify.send_to_roles(
        SINGLE_ROLES,
        kind="DEAN_REPLACED",
        title="استُبدل العميد",
        body=f"العميد الآن: {assignment.user.full_name}.",
    )


@transaction.atomic
def confirm_role(actor: User, assignment_id: int, *, ip: str | None = None) -> RoleAssignment:
    lock()
    assignment = _pending(assignment_id)
    if is_dean_replacement(assignment):
        cap = authority.require_role(actor, *DEAN_REPLACEMENT_CONFIRMERS)
        if assignment.confirmations.filter(role=cap.role).exists():
            raise AppError("ALREADY_CONFIRMED", "سُجّل تأكيد هذا المنصب على الطلب.", status_code=409)
        RoleAssignmentConfirmation.objects.create(
            assignment=assignment,
            user=actor,
            role=cap.role,
            acting_for=cap.delegation,
            confirmed_at=time.now(),
        )
        audit.record(
            action="DEAN_REPLACEMENT_CONFIRMED",
            object_type="RoleAssignment",
            object_id=assignment.pk,
            after={"confirmed_as": cap.role},
            user=actor,
            acting_for=cap.acting_for,
            ip=ip,
        )
        confirmed = set(assignment.confirmations.values_list("role", flat=True))
        if confirmed >= set(DEAN_REPLACEMENT_CONFIRMERS):
            _check_role_rules(assignment.user, assignment.role, ignore=assignment)
            _replace_dean(assignment, actor, ip)
        return assignment
    cap = authority.require_role(actor, Role.DEAN)
    _check_role_rules(assignment.user, assignment.role, ignore=assignment)
    _activate(
        assignment,
        decided_by=actor,
        action="ROLE_CONFIRMED",
        actor=actor,
        acting_for=cap.acting_for,
        ip=ip,
    )
    return assignment


@transaction.atomic
def reject_role(
    actor: User, assignment_id: int, *, note: str = "", ip: str | None = None
) -> RoleAssignment:
    lock()
    assignment = _pending(assignment_id)
    if is_dean_replacement(assignment):
        cap = authority.require_role(actor, *DEAN_REPLACEMENT_CONFIRMERS)
    else:
        cap = authority.require_role(actor, Role.DEAN)
    before = _snapshot(assignment)
    assignment.status = RequestStatus.REJECTED
    assignment.decided_by = actor
    assignment.decided_at = time.now()
    if note:
        assignment.note = f"{assignment.note}\n{note}".strip()
    assignment.save(update_fields=["status", "decided_by", "decided_at", "note"])
    audit.record(
        action="ROLE_REJECTED",
        object_type="RoleAssignment",
        object_id=assignment.pk,
        before=before,
        after=_snapshot(assignment),
        user=actor,
        acting_for=cap.acting_for,
        ip=ip,
    )
    notify.send(
        [assignment.requested_by],
        kind="ROLE_REJECTED",
        title="رُفض طلب إسناد الدور",
        body=f"{assignment.user.full_name}: {Role(assignment.role).label}",
    )
    return assignment


def _end_delegations_of(user: User, actor: User, ip: str | None) -> None:
    """من فقد منصبه تنتهي إناباته، أصيلاً كان أو نائباً."""
    rows = Delegation.objects.select_for_update().filter(
        status__in=[DelegationStatus.REQUESTED, DelegationStatus.ACTIVE]
    )
    for delegation in rows.filter(Q(principal=user) | Q(deputy=user)):
        before = delegation.status
        if before == DelegationStatus.ACTIVE:
            delegation.status = DelegationStatus.ENDED
            delegation.ended_by = actor
            delegation.ended_at = time.now()
        else:
            delegation.status = DelegationStatus.REJECTED
        delegation.save(update_fields=["status", "ended_by", "ended_at"])
        audit.record(
            action="DELEGATION_CLOSED",
            object_type="Delegation",
            object_id=delegation.pk,
            before={"status": before},
            after={"status": delegation.status},
            user=actor,
            ip=ip,
        )


def strip_access(user: User, actor: User, ip: str | None) -> None:
    """يسحب دور المستخدم وصلاحياته وينهي إناباته. يُستدعى داخل معاملة وبعد `lock()`."""
    for assignment in RoleAssignment.objects.select_for_update().filter(user=user, status__in=LIVE):
        before = _snapshot(assignment)
        assignment.status = RequestStatus.REVOKED
        assignment.decided_at = time.now()
        assignment.save(update_fields=["status", "decided_at"])
        audit.record(
            action="ROLE_REVOKED",
            object_type="RoleAssignment",
            object_id=assignment.pk,
            before=before,
            after=_snapshot(assignment),
            user=actor,
            ip=ip,
        )
    for grant in PermissionGrant.objects.select_for_update().filter(user=user, status__in=LIVE):
        _revoke_grant(grant, actor, ip)
    _end_delegations_of(user, actor, ip)
    if user.role:
        user.role = None
        user.save(update_fields=["role"])


@transaction.atomic
def revoke_role(actor: User, assignment_id: int, *, ip: str | None = None) -> RoleAssignment:
    """السحب يسري فوراً بطلب مدير النظام، ويُشعَر العميد (القسم 17.2)."""
    authority.require_role(actor, Role.SYS_ADMIN)
    lock()
    assignment = (
        RoleAssignment.objects.select_for_update(of=("self",))
        .select_related("user")
        .filter(pk=assignment_id)
        .first()
    )
    if assignment is None:
        raise AppError("NOT_FOUND", "الطلب غير موجود.", status_code=404)
    if assignment.status not in LIVE:
        raise AppError("REQUEST_NOT_LIVE", "هذا الإسناد غير قائم.", status_code=409)
    user = User.objects.select_for_update().get(pk=assignment.user_id)
    if (
        assignment.status == RequestStatus.ACTIVE
        and assignment.role == Role.DEAN
        and not user.is_deputy
    ):
        raise _reject(
            "DEAN_REVOKE_FORBIDDEN",
            "دور العميد لا يُسحب: يُستبدل بقرار مجلس الأمناء وتأكيد الوكيل والمدير المالي.",
        )
    if user.pk == actor.pk:
        raise _reject("SELF_REVOKE_FORBIDDEN", "لا تسحب دورك بنفسك. اطلبه من مدير نظام آخر.")
    was_active = assignment.status == RequestStatus.ACTIVE
    strip_access(user, actor, ip)
    assignment.refresh_from_db()
    if was_active:
        notify.send_to_roles(
            [Role.DEAN],
            kind="ROLE_REVOKED",
            title="سُحب دور",
            body=f"{user.full_name}: {Role(assignment.role).label}",
        )
    return assignment


# ---------- الصلاحيات ----------


def _grant_snapshot(grant: PermissionGrant) -> dict:
    return {"user": grant.user_id, "permission": grant.permission, "status": grant.status}


def _check_grant_rules(user: User, permission: str) -> None:
    if not user.is_active:
        raise _reject("USER_INACTIVE", "الحساب معطَّل.")
    if user.is_deputy:
        raise _reject(
            "PERMISSION_DEPUTY",
            "حساب النائب لا يُمنح صلاحية: يحمل صلاحيات أصيله ما دامت إنابته سارية.",
        )
    allowed = PERMISSION_ALLOWED_ROLES[permission]
    if user.role not in allowed:
        raise _reject(
            "PERMISSION_ROLE_NOT_ALLOWED",
            "هذه الصلاحية لا تُمنح لدور هذا المستخدم.",
            allowed_roles=sorted(allowed),
        )


@transaction.atomic
def request_permission(
    actor: User, *, user_id: int, permission: str, note: str = "", ip: str | None = None
) -> PermissionGrant:
    cap = authority.require_role(actor, Role.SYS_ADMIN)
    lock()
    user = User.objects.select_for_update().filter(pk=user_id).first()
    if user is None:
        raise AppError("NOT_FOUND", "المستخدم غير موجود.", status_code=404)
    _check_grant_rules(user, permission)
    if PermissionGrant.objects.filter(user=user, permission=permission, status__in=LIVE).exists():
        raise _reject("PERMISSION_DUPLICATE", "لهذا المستخدم الصلاحية نفسها أو طلبها قائم.")
    grant = PermissionGrant.objects.create(
        user=user, permission=permission, requested_by=actor, note=note
    )
    audit.record(
        action="PERMISSION_REQUESTED",
        object_type="PermissionGrant",
        object_id=grant.pk,
        after=_grant_snapshot(grant),
        user=actor,
        acting_for=cap.acting_for,
        ip=ip,
    )
    notify.send_to_roles(
        [Role.DEAN],
        kind="PERMISSION_REQUESTED",
        title="طلب منح صلاحية ينتظر تأكيدك",
        body=f"{user.full_name}: {Permission(permission).label}",
        link="/confirmations/",
    )
    return grant


def _pending_grant(grant_id: int) -> PermissionGrant:
    grant = (
        PermissionGrant.objects.select_for_update(of=("self",))
        .select_related("user", "requested_by")
        .filter(pk=grant_id)
        .first()
    )
    if grant is None:
        raise AppError("NOT_FOUND", "الطلب غير موجود.", status_code=404)
    if grant.status != RequestStatus.PENDING_DEAN:
        raise AppError("REQUEST_NOT_PENDING", "الطلب لم يعد ينتظر تأكيداً.", status_code=409)
    return grant


def _decide_grant(
    actor: User, grant_id: int, status: str, action: str, note: str, ip: str | None
) -> PermissionGrant:
    cap = authority.require_role(actor, Role.DEAN)
    lock()
    grant = _pending_grant(grant_id)
    if status == RequestStatus.ACTIVE:
        _check_grant_rules(grant.user, grant.permission)
    before = _grant_snapshot(grant)
    grant.status = status
    grant.decided_by = actor
    grant.decided_at = time.now()
    if note:
        grant.note = f"{grant.note}\n{note}".strip()
    grant.save(update_fields=["status", "decided_by", "decided_at", "note"])
    audit.record(
        action=action,
        object_type="PermissionGrant",
        object_id=grant.pk,
        before=before,
        after=_grant_snapshot(grant),
        user=actor,
        acting_for=cap.acting_for,
        ip=ip,
    )
    confirmed = status == RequestStatus.ACTIVE
    notify.send(
        [grant.user, grant.requested_by] if confirmed else [grant.requested_by],
        kind="PERMISSION_ACTIVE" if confirmed else "PERMISSION_REJECTED",
        title="الصلاحية صارت سارية" if confirmed else "رُفض طلب منح الصلاحية",
        body=f"{grant.user.full_name}: {Permission(grant.permission).label}",
    )
    return grant


@transaction.atomic
def confirm_permission(actor: User, grant_id: int, *, ip: str | None = None) -> PermissionGrant:
    return _decide_grant(actor, grant_id, RequestStatus.ACTIVE, "PERMISSION_CONFIRMED", "", ip)


@transaction.atomic
def reject_permission(
    actor: User, grant_id: int, *, note: str = "", ip: str | None = None
) -> PermissionGrant:
    return _decide_grant(actor, grant_id, RequestStatus.REJECTED, "PERMISSION_REJECTED", note, ip)


def _revoke_grant(grant: PermissionGrant, actor: User, ip: str | None) -> None:
    before = _grant_snapshot(grant)
    grant.status = RequestStatus.REVOKED
    grant.decided_at = time.now()
    grant.save(update_fields=["status", "decided_at"])
    audit.record(
        action="PERMISSION_REVOKED",
        object_type="PermissionGrant",
        object_id=grant.pk,
        before=before,
        after=_grant_snapshot(grant),
        user=actor,
        ip=ip,
    )


@transaction.atomic
def revoke_permission(actor: User, grant_id: int, *, ip: str | None = None) -> PermissionGrant:
    authority.require_role(actor, Role.SYS_ADMIN)
    lock()
    grant = (
        PermissionGrant.objects.select_for_update(of=("self",))
        .select_related("user")
        .filter(pk=grant_id)
        .first()
    )
    if grant is None:
        raise AppError("NOT_FOUND", "الطلب غير موجود.", status_code=404)
    if grant.status not in LIVE:
        raise AppError("REQUEST_NOT_LIVE", "هذه الصلاحية غير قائمة.", status_code=409)
    was_active = grant.status == RequestStatus.ACTIVE
    _revoke_grant(grant, actor, ip)
    if was_active:
        notify.send_to_roles(
            [Role.DEAN],
            kind="PERMISSION_REVOKED",
            title="سُحبت صلاحية",
            body=f"{grant.user.full_name}: {Permission(grant.permission).label}",
        )
    return grant
