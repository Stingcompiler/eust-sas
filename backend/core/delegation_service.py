"""الإنابة (القسم 17.3، D24، R34).

يطلبها الأصيل أو مدير النظام، ويؤكدها العميد. إنابة العميد نفسه بقرار مرفق ويؤكدها الوكيل.
خلالها ينفّذ النائب، ولا يبقى للأصيل إلا إنهاؤها.
"""

from django.db import transaction
from django.db.models import Q

from core import access_service, attachments, audit, authority, jobs, notify, time
from core.errors import AppError
from core.models import Delegation, DelegationStatus, User
from core.roles import SINGLE_ROLES, Role

OPEN = (DelegationStatus.REQUESTED, DelegationStatus.ACTIVE)


def confirmer_role(delegation: Delegation) -> str:
    return Role.VICE_DEAN if delegation.role == Role.DEAN else Role.DEAN


def _snapshot(d: Delegation) -> dict:
    return {
        "role": d.role,
        "principal": d.principal_id,
        "deputy": d.deputy_id,
        "start_date": d.start_date.isoformat(),
        "end_date": d.end_date.isoformat(),
        "status": d.status,
    }


@transaction.atomic
def request(
    actor: User,
    *,
    principal_id: int,
    deputy_id: int,
    start_date,
    end_date,
    reason: str,
    attachment_id: int | None = None,
    ip: str | None = None,
) -> Delegation:
    access_service.lock()
    principal = User.objects.select_for_update().filter(pk=principal_id).first()
    deputy = User.objects.select_for_update().filter(pk=deputy_id).first()
    if principal is None or deputy is None:
        raise AppError("NOT_FOUND", "المستخدم غير موجود.", status_code=404)
    if actor.pk != principal.pk:
        authority.require_role(actor, Role.SYS_ADMIN)
    elif not actor.is_active:
        raise AppError("PERMISSION_DENIED", "ليست لديك صلاحية لهذا الإجراء.", status_code=403)
    if not principal.is_active or principal.is_deputy or principal.role not in SINGLE_ROLES:
        raise AppError(
            "DELEGATION_PRINCIPAL_INVALID",
            "الإنابة لصاحب دور توقيع نشط وحده.",
            fields={"principal": ["ليس صاحب دور توقيع."]},
        )
    if not deputy.is_active or not deputy.is_deputy or deputy.role != principal.role:
        raise AppError(
            "DELEGATION_DEPUTY_INVALID",
            "النائب يجب أن يكون حساب النائب المؤكَّد للمنصب نفسه.",
            fields={"deputy": ["ليس نائب هذا المنصب."]},
        )
    today = time.today()
    if start_date < today:
        raise AppError(
            "DELEGATION_DATES_INVALID",
            "بداية الإنابة لا تسبق تاريخ اليوم.",
            fields={"start_date": ["تاريخ سابق لليوم."]},
        )
    if end_date < start_date:
        raise AppError(
            "DELEGATION_DATES_INVALID",
            "نهاية الإنابة لا تسبق بدايتها.",
            fields={"end_date": ["قبل تاريخ البداية."]},
        )
    overlap = Delegation.objects.filter(
        principal=principal,
        status__in=OPEN,
        start_date__lte=end_date,
        end_date__gte=start_date,
    )
    if overlap.exists():
        raise AppError(
            "DELEGATION_OVERLAP",
            "للأصيل إنابة قائمة أو مطلوبة تتقاطع مع هذه الفترة.",
            fields={"start_date": ["فترة متقاطعة."]},
        )
    attachment = attachments.claim(
        attachment_id,
        actor,
        required=principal.role == Role.DEAN,
        what="قرار مجلس الأمناء بإنابة العميد",
    )
    delegation = Delegation.objects.create(
        role=principal.role,
        principal=principal,
        deputy=deputy,
        start_date=start_date,
        end_date=end_date,
        reason=reason,
        attachment=attachment,
        requested_by=actor,
    )
    attachments.link(attachment, delegation)
    audit.record(
        action="DELEGATION_REQUESTED",
        object_type="Delegation",
        object_id=delegation.pk,
        after=_snapshot(delegation),
        user=actor,
        ip=ip,
    )
    notify.send_to_roles(
        [confirmer_role(delegation)],
        kind="DELEGATION_REQUESTED",
        title="طلب إنابة ينتظر تأكيدك",
        body=f"{principal.full_name} ينيب {deputy.full_name}.",
        link="/confirmations/",
    )
    return delegation


def _locked(delegation_id: int) -> Delegation:
    delegation = (
        Delegation.objects.select_for_update(of=("self",))
        .select_related("principal", "deputy", "requested_by")
        .filter(pk=delegation_id)
        .first()
    )
    if delegation is None:
        raise AppError("NOT_FOUND", "الإنابة غير موجودة.", status_code=404)
    return delegation


def _requested(delegation_id: int) -> Delegation:
    delegation = _locked(delegation_id)
    if delegation.status != DelegationStatus.REQUESTED:
        raise AppError("REQUEST_NOT_PENDING", "الطلب لم يعد ينتظر تأكيداً.", status_code=409)
    return delegation


@transaction.atomic
def confirm(actor: User, delegation_id: int, *, ip: str | None = None) -> Delegation:
    access_service.lock()
    delegation = _requested(delegation_id)
    cap = authority.require_role(actor, confirmer_role(delegation))
    if delegation.end_date < time.today():
        raise AppError("DELEGATION_EXPIRED", "انتهت فترة هذه الإنابة قبل تأكيدها.", status_code=409)
    deputy, principal = delegation.deputy, delegation.principal
    still_valid = (
        principal.is_active
        and principal.role == delegation.role
        and deputy.is_active
        and deputy.role == delegation.role
    )
    if not still_valid:
        raise AppError(
            "DELEGATION_PARTIES_CHANGED",
            "تغيّر دور الأصيل أو النائب بعد الطلب. ارفض الطلب واطلب إنابة جديدة.",
            status_code=409,
        )
    before = _snapshot(delegation)
    delegation.status = DelegationStatus.ACTIVE
    delegation.confirmed_by = actor
    delegation.confirmed_at = time.now()
    delegation.save(update_fields=["status", "confirmed_by", "confirmed_at"])
    audit.record(
        action="DELEGATION_CONFIRMED",
        object_type="Delegation",
        object_id=delegation.pk,
        before=before,
        after=_snapshot(delegation),
        user=actor,
        acting_for=cap.acting_for,
        ip=ip,
    )
    notify.send(
        [principal, deputy, delegation.requested_by],
        kind="DELEGATION_ACTIVE",
        title="تأكدت الإنابة",
        body=f"{deputy.full_name} ينوب عن {principal.full_name} في فترتها.",
        link="/delegations/",
    )
    return delegation


@transaction.atomic
def reject(actor: User, delegation_id: int, *, note: str = "", ip: str | None = None) -> Delegation:
    access_service.lock()
    delegation = _requested(delegation_id)
    cap = authority.require_role(actor, confirmer_role(delegation))
    before = _snapshot(delegation)
    delegation.status = DelegationStatus.REJECTED
    delegation.save(update_fields=["status"])
    audit.record(
        action="DELEGATION_REJECTED",
        object_type="Delegation",
        object_id=delegation.pk,
        before=before,
        after={**_snapshot(delegation), "note": note},
        user=actor,
        acting_for=cap.acting_for,
        ip=ip,
    )
    notify.send(
        [delegation.principal, delegation.requested_by],
        kind="DELEGATION_REJECTED",
        title="رُفض طلب الإنابة",
        link="/delegations/",
    )
    return delegation


@transaction.atomic
def end(actor: User, delegation_id: int, *, ip: str | None = None) -> Delegation:
    """الإجراء الوحيد المتاح للأصيل خلال إنابته. بعده يعود توقيعه ويعود النائب خاملاً (R34)."""
    access_service.lock()
    delegation = _locked(delegation_id)
    if actor.pk != delegation.principal_id or not actor.is_active:
        raise AppError("PERMISSION_DENIED", "ينهي الإنابة أصيلها وحده.", status_code=403)
    if delegation.status not in OPEN:
        raise AppError("DELEGATION_NOT_OPEN", "هذه الإنابة ليست قائمة.", status_code=409)
    before = _snapshot(delegation)
    delegation.status = DelegationStatus.ENDED
    delegation.ended_by = actor
    delegation.ended_at = time.now()
    delegation.save(update_fields=["status", "ended_by", "ended_at"])
    audit.record(
        action="DELEGATION_ENDED",
        object_type="Delegation",
        object_id=delegation.pk,
        before=before,
        after=_snapshot(delegation),
        user=actor,
        ip=ip,
    )
    recipients = [delegation.deputy, *authority.holders(confirmer_role(delegation))]
    notify.send(
        recipients,
        kind="DELEGATION_ENDED",
        title="أنهى الأصيل الإنابة",
        body=f"عاد التوقيع إلى {delegation.principal.full_name}.",
        link="/delegations/",
    )
    return delegation


@jobs.daily
@transaction.atomic
def close_expired() -> int:
    """يغلق ما انتهت فترته. السريان نفسه يُحسب بالتاريخ، فلا ينفّذ نائب بعد يومه الأخير ولو تأخر هذا."""
    today = time.today()
    closed = 0
    rows = Delegation.objects.select_for_update().filter(status__in=OPEN, end_date__lt=today)
    for delegation in rows:
        before = delegation.status
        delegation.status = (
            DelegationStatus.ENDED
            if before == DelegationStatus.ACTIVE
            else DelegationStatus.REJECTED
        )
        delegation.ended_at = time.now() if before == DelegationStatus.ACTIVE else None
        delegation.save(update_fields=["status", "ended_at"])
        audit.record(
            action="DELEGATION_EXPIRED",
            object_type="Delegation",
            object_id=delegation.pk,
            before={"status": before},
            after={"status": delegation.status},
        )
        closed += 1
    return closed


def visible_to(user: User):
    """مدير النظام ومن يؤكد يرون الكل. غيرهم يرى ما هو طرف فيه."""
    role = authority.reading_role(user)
    rows = Delegation.objects.select_related("principal", "deputy", "attachment")
    if role in (Role.SYS_ADMIN, Role.DEAN, Role.VICE_DEAN, Role.INTERNAL_AUDITOR) or (
        user.role == Role.DEAN and user.is_active
    ):
        return rows
    return rows.filter(Q(principal=user) | Q(deputy=user))
