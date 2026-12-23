"""حالة النظام لمدير النظام: خطوات إعداده، والعامل، والبناء العامل، وتجربة الاستعادة (القسم 18، 19.1).

لا قيمة مالية هنا (R31).
"""

from dataclasses import dataclass
from datetime import datetime, timedelta

from django.conf import settings
from django.db import connection, transaction

from core import access_service, audit, time
from core.models import (
    AuditLog,
    OrgSettings,
    RequestStatus,
    RoleAssignment,
    User,
    WorkerHeartbeat,
)
from core.roles import SINGLE_ROLES, Role

# العامل ينبض كل ثانيتين، وأثناء المهمة الطويلة كذلك.
WORKER_SILENT_AFTER = timedelta(minutes=2)


@dataclass(frozen=True)
class AdminSetup:
    """قسم مدير النظام من المعالج. شاشته ولوحة التحكم تقرآن الحالة نفسها."""

    org_named: bool
    dean_created: bool
    users: int
    roles_requested: int
    roles_pending: int
    # لا دور توقيع بلا صاحب، ولا طلب ينتظر العميد.
    roles_done: bool


def vacant_signing_roles() -> list[Role]:
    """أدوار التوقيع بلا أصيل نشط. حساب النائب لا يشغل المنصب (D24)."""
    held = set(
        User.objects.filter(is_active=True, is_deputy=False, role__in=SINGLE_ROLES).values_list(
            "role", flat=True
        )
    )
    return [role for role in Role if role in SINGLE_ROLES and role not in held]


def admin_setup() -> AdminSetup:
    assignments = RoleAssignment.objects.exclude(role__in=[Role.SYS_ADMIN, Role.DEAN])
    pending = assignments.filter(status=RequestStatus.PENDING_DEAN).count()
    return AdminSetup(
        org_named=bool(OrgSettings.load().name),
        dean_created=access_service.ever_had_dean(),
        users=User.objects.count(),
        roles_requested=assignments.count(),
        roles_pending=pending,
        roles_done=pending == 0 and not vacant_signing_roles(),
    )


def worker_beat() -> datetime | None:
    return WorkerHeartbeat.objects.order_by("-beat_at").values_list("beat_at", flat=True).first()


def is_alive(beat: datetime | None) -> bool:
    return beat is not None and time.now() - beat < WORKER_SILENT_AFTER


def _last(action: str) -> AuditLog | None:
    # النوع مفهرس، وسجلاته قليلة: لا يُمر على السجل كله.
    return (
        AuditLog.objects.filter(object_type="System", object_id="", action=action)
        .order_by("-id")
        .first()
    )


def note_build() -> None:
    """عند بدء العامل: بناء غير الذي سُجّل آخر مرة تحديث، أو رجوع عن تحديث."""
    with transaction.atomic():
        audit.lock()
        last = _last("SYSTEM_UPDATED")
        before = last.after["build"] if last else None
        if before != settings.BUILD_ID:
            audit.record(
                action="SYSTEM_UPDATED",
                object_type="System",
                before={"build": before} if before else None,
                after={"build": settings.BUILD_ID},
            )


def updated_at() -> datetime | None:
    """متى بدأ البناء العامل الآن."""
    last = _last("SYSTEM_UPDATED")
    return last.at if last and last.after["build"] == settings.BUILD_ID else None


def note_rehearsal(snapshot: str, *, external: bool) -> None:
    """تجربة استعادة نجحت. خادم جديد بلا جداول بعد: لا سجل يُكتب فيه، والتجربة ناجحة."""
    if AuditLog._meta.db_table not in connection.introspection.table_names():
        return
    with transaction.atomic():
        audit.record(
            action="RESTORE_REHEARSED",
            object_type="System",
            after={"snapshot": snapshot[:12], "external": external},
        )


def last_rehearsal() -> datetime | None:
    last = _last("RESTORE_REHEARSED")
    return last.at if last else None
