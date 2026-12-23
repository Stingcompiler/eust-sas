"""عقود الإيجار (القسم 16.1، D31): يُدخلها حامل `MANAGE_LEASES` بصورتها ويؤكدها المدير المالي.

العقد لا يُعدَّل. تغيير الإيجار أو المدة بعقد جديد يُلغي السابق، ويسري الإلغاء بتأكيد الجديد.
"""

import datetime
from decimal import Decimal

from django.db import transaction

from accounts.models import Payee, PayeeKind
from core import attachments, audit, authority, notify, time
from core.errors import AppError
from core.models import User
from core.roles import Permission, Role
from registers import leases
from registers.models import Lease, LeaseStatus, Premises

LINK = "/leases/?id={}"


def _field(code: str, field: str, message: str, status: int = 400) -> AppError:
    return AppError(code, message, fields={field: [message]}, status_code=status)


def _authorize(actor: User):
    authority.require_financial_actor(actor)
    return authority.require_permission(actor, Permission.MANAGE_LEASES)


def can_manage(user: User) -> bool:
    return Permission.MANAGE_LEASES in authority.effective_permissions(user)


# ---------- الأماكن ----------


@transaction.atomic
def save_premises(
    actor: User, *, name: str, location: str = "", pk: int | None = None, ip: str | None = None
) -> Premises:
    cap = _authorize(actor)
    audit.lock()
    row, before = Premises(), None
    if pk is not None:
        row = Premises.objects.select_for_update().filter(pk=pk).first()
        if row is None:
            raise AppError("NOT_FOUND", "المكان غير موجود.", status_code=404)
        before = {"name": row.name, "location": row.location}
    name = " ".join(name.split())
    if not name:
        raise _field("NAME_REQUIRED", "name", "اكتب اسم المكان المؤجَّر.")
    if Premises.objects.filter(name=name).exclude(pk=row.pk).exists():
        raise _field("PREMISES_EXISTS", "name", "المكان مسجَّل بهذا الاسم.", 409)
    row.name, row.location = name, " ".join(location.split())
    row.save()
    audit.record(
        action="PREMISES_CREATED" if before is None else "PREMISES_UPDATED",
        object_type="Premises",
        object_id=row.pk,
        before=before,
        after={"name": row.name, "location": row.location},
        user=actor,
        acting_for=cap.acting_for,
        ip=ip,
    )
    return row


# ---------- العقد ----------


def _audit_view(lease: Lease) -> dict:
    return {
        "tenant": lease.tenant_id,
        "premises": lease.premises_id,
        "monthly_rent": f"{lease.monthly_rent:.2f}",
        "start_date": lease.start_date.isoformat(),
        "end_date": lease.end_date.isoformat(),
        "due_day": lease.due_day,
        "deposit_amount": f"{lease.deposit_amount:.2f}",
        "attachment": lease.attachment_id,
        "status": lease.status,
        "supersedes": lease.supersedes_id,
        "ended_on": lease.ended_on.isoformat() if lease.ended_on else None,
        "rejection_reason": lease.rejection_reason,
    }


def _record(action: str, lease: Lease, actor, cap, ip, *, before=None, after=True) -> None:
    audit.record(
        action=action,
        object_type="Lease",
        object_id=lease.pk,
        before=before,
        after=_audit_view(lease) if after else None,
        user=actor,
        acting_for=cap.acting_for if cap is not None else None,
        ip=ip,
    )


def _tenant(payee_id: int) -> Payee:
    payee = Payee.objects.filter(pk=payee_id).first()
    if payee is None or payee.kind != PayeeKind.TENANT:
        raise _field("LEASE_TENANT_INVALID", "tenant", "اختر مستفيداً نوعه مستأجر.")
    if payee.merged_into_id or not payee.is_active:
        raise _field("PAYEE_INACTIVE", "tenant", f"المستأجر {payee.name} معطَّل أو مدموج في غيره.")
    return payee


def _month_label(month: datetime.date) -> str:
    return f"{month.month:02d}/{month.year}"


def _check_superseded(previous: Lease, tenant: Payee, premises_id: int, start: datetime.date):
    """العقد الذي يُلغى: للمستأجر والمكان نفسيهما، ولم يُدفع عن شهر يحل بعد بداية الجديد."""
    if previous.status not in leases.COLLECTABLE:
        raise _field("LEASE_NOT_ACTIVE", "supersedes", "العقد السابق لم يُؤكَّد، فلا يُلغى بعقد.")
    if previous.tenant.root != tenant or previous.premises_id != premises_id:
        message = "العقد الجديد يُلغي عقداً للمستأجر نفسه والمكان نفسه."
        raise _field("LEASE_SUPERSEDES_MISMATCH", "supersedes", message)
    if start < previous.start_date:
        message = "بداية العقد الجديد لا تسبق بداية العقد الذي يُلغيه."
        raise _field("LEASE_START_INVALID", "start_date", message)
    paid = leases.paid_by_month(previous)
    later = [m for m, due in leases.due_dates(previous) if due >= start and paid.get(m)]
    if later:
        message = (
            f"دُفع في العقد السابق عن شهر {_month_label(later[-1])}. "
            "اجعل بداية العقد الجديد بعد موعد آخر شهر مدفوع."
        )
        raise _field("LEASE_MONTH_PAID", "start_date", message)


@transaction.atomic
def create_lease(
    actor: User,
    *,
    tenant: int,
    premises: int,
    monthly_rent: Decimal,
    start_date: datetime.date,
    end_date: datetime.date,
    due_day: int,
    deposit_amount: Decimal = leases.ZERO,
    attachment: int | None = None,
    supersedes: int | None = None,
    ip: str | None = None,
) -> Lease:
    cap = _authorize(actor)
    audit.lock()
    payee = _tenant(tenant)
    place = Premises.objects.filter(pk=premises).first()
    if place is None:
        raise _field("NOT_FOUND", "premises", "اختر المكان المؤجَّر.")
    if monthly_rent <= 0:
        raise _field("AMOUNT_INVALID", "monthly_rent", "اكتب إيجاراً شهرياً أكبر من صفر.")
    if end_date <= start_date:
        raise _field("LEASE_DATES_INVALID", "end_date", "نهاية العقد بعد بدايته.")
    if not 1 <= due_day <= 31:
        raise _field("LEASE_DUE_DAY", "due_day", "يوم الاستحقاق من 1 إلى 31.")
    previous = None
    if supersedes is not None:
        previous = Lease.objects.select_related("tenant__merged_into").filter(pk=supersedes).first()
        if previous is None:
            raise _field("NOT_FOUND", "supersedes", "العقد السابق غير موجود.")
        if previous.successors.exclude(status=LeaseStatus.REJECTED).exists():
            message = "على العقد السابق عقد آخر يُلغيه."
            raise _field("LEASE_ALREADY_SUPERSEDED", "supersedes", message, 409)
        _check_superseded(previous, payee, place.pk, start_date)
    stored = attachments.claim(attachment, actor, required=True, what="صورة العقد")
    lease = Lease(
        tenant=payee,
        premises=place,
        monthly_rent=monthly_rent,
        start_date=start_date,
        end_date=end_date,
        due_day=due_day,
        deposit_amount=deposit_amount,
        attachment=stored,
        supersedes=previous,
        entered_by=actor,
    )
    if not leases.due_dates(lease):
        message = "لا يقع يوم الاستحقاق بين بداية العقد ونهايته، فلا شهر مستحقاً فيه."
        raise _field("LEASE_NO_MONTHS", "due_day", message)
    lease.save()
    attachments.link(stored, lease)
    _record("LEASE_CREATED", lease, actor, cap, ip)
    notify.send_to_roles(
        [Role.FINANCE_MANAGER],
        kind="LEASE_PENDING",
        title=f"عقد إيجار ينتظر تأكيدك: {lease}",
        link=LINK.format(lease.pk),
    )
    return lease


def _locked(lease_id: int) -> Lease:
    lease = (
        Lease.objects.select_for_update(of=("self",))
        .select_related("tenant__merged_into", "premises", "entered_by", "attachment")
        .filter(pk=lease_id)
        .first()
    )
    if lease is None:
        raise AppError("NOT_FOUND", "العقد غير موجود.", status_code=404)
    return lease


def _pending(lease: Lease) -> None:
    if lease.status != LeaseStatus.PENDING_FM:
        raise AppError(
            "LEASE_STATE",
            f"العقد في حالة «{lease.get_status_display()}». تغييره بعقد جديد يُلغيه.",
            status_code=409,
        )


def _settle_status(lease: Lease) -> None:
    lease.status = LeaseStatus.ENDED if lease.last_day < time.today() else LeaseStatus.ACTIVE


@transaction.atomic
def confirm_lease(actor: User, lease_id: int, *, ip: str | None = None) -> Lease:
    """المدير المالي يؤكد العقد فيسري، ويُنهي العقد الذي يُلغيه باليوم الذي يسبق بدايته."""
    cap = authority.require_role(actor, Role.FINANCE_MANAGER)
    audit.lock()
    lease = _locked(lease_id)
    _pending(lease)
    before = _audit_view(lease)
    if lease.supersedes_id is not None:
        previous = _locked(lease.supersedes_id)
        _check_superseded(previous, lease.tenant.root, lease.premises_id, lease.start_date)
        was = _audit_view(previous)
        previous.ended_on = min(lease.start_date - datetime.timedelta(days=1), previous.end_date)
        _settle_status(previous)
        previous.save()
        _record("LEASE_SUPERSEDED", previous, actor, cap, ip, before=was)
    lease.confirmed_by, lease.confirmed_at = actor, time.now()
    _settle_status(lease)
    lease.save()
    _record("LEASE_CONFIRMED", lease, actor, cap, ip, before=before)
    notify.send(
        [lease.entered_by],
        kind="LEASE_CONFIRMED",
        title=f"أُكّد عقد الإيجار: {lease}",
        link=LINK.format(lease.pk),
    )
    return lease


@transaction.atomic
def reject_lease(actor: User, lease_id: int, *, reason: str, ip: str | None = None) -> Lease:
    cap = authority.require_role(actor, Role.FINANCE_MANAGER)
    audit.lock()
    lease = _locked(lease_id)
    _pending(lease)
    reason = " ".join(reason.split())
    if len(reason) < 5:
        raise _field("REJECTION_REASON_REQUIRED", "reason", "اكتب سبب الرفض.")
    before = _audit_view(lease)
    lease.status, lease.rejection_reason = LeaseStatus.REJECTED, reason
    lease.confirmed_by, lease.confirmed_at = actor, time.now()
    lease.save()
    _record("LEASE_REJECTED", lease, actor, cap, ip, before=before)
    notify.send(
        [lease.entered_by],
        kind="LEASE_REJECTED",
        title=f"رُفض عقد الإيجار: {lease}",
        body=reason,
        link=LINK.format(lease.pk),
    )
    return lease


@transaction.atomic
def withdraw_lease(actor: User, lease_id: int, *, ip: str | None = None) -> None:
    """من أدخل عقداً يسحبه قبل تأكيده ليصحّحه ويُدخله من جديد. أثره باقٍ في سجل التدقيق."""
    cap = _authorize(actor)
    audit.lock()
    lease = _locked(lease_id)
    _pending(lease)
    if lease.entered_by_id != actor.pk:
        raise AppError("NOT_PREPARER", "العقد يسحبه من أدخله وحده.", status_code=403)
    before, attachment = _audit_view(lease), lease.attachment
    _record("LEASE_WITHDRAWN", lease, actor, cap, ip, before=before, after=False)
    lease.delete()
    attachment.content_type, attachment.object_id = None, None
    attachment.save(update_fields=["content_type", "object_id"])


def actions_for(user: User, lease: Lease) -> list[str]:
    found = []
    if lease.status == LeaseStatus.PENDING_FM:
        if authority.capacity(user).role == Role.FINANCE_MANAGER:
            found += ["CONFIRM", "REJECT"]
        if lease.entered_by_id == user.pk and can_manage(user):
            found.append("WITHDRAW")
    elif lease.status in leases.COLLECTABLE and can_manage(user):
        if not lease.successors.exclude(status=LeaseStatus.REJECTED).exists():
            found.append("SUPERSEDE")
    return found
