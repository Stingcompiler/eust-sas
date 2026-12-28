"""متى تؤخذ النسخة الاحتياطية، ومن يطلبها، ومتى يُنبَّه إليها (القسم 3.2).

العامل يأخذ نسخة كل يوم بتاريخ المؤسسة. نسخة لم تصل الوجهة الخارجية ليست ناجحة: يُعاد نقلها كل ربع
ساعة حتى يأتي يوم جديد بنسخته.
"""

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from time import monotonic

from django.conf import settings
from django.db import DatabaseError, transaction

from core import audit, authority, backup, jobs, notify, time
from core.errors import AppError
from core.models import AuditLog, BackupRun, BackupStatus, Job, Notification, User
from core.roles import Role

log = logging.getLogger("core.backup")

JOB = "core.backup"
STALE_AFTER = timedelta(hours=48)
RETRY_EXTERNAL = timedelta(minutes=15)
LINK = "/admin/backups/"


def configured() -> bool:
    return bool(settings.BACKUP_KEY)


def last_success() -> datetime | None:
    return (
        BackupRun.objects.filter(status=BackupStatus.DONE)
        .order_by("-taken_at")
        .values_list("taken_at", flat=True)
        .first()
    )


def overdue() -> bool:
    """48 ساعة بلا نسخة ناجحة. نظام لم تُؤخذ له نسخة قط يُحسب من أول حدث فيه."""
    since = last_success() or AuditLog.objects.order_by("id").values_list("at", flat=True).first()
    return since is not None and time.now() - since > STALE_AFTER


@dataclass(frozen=True)
class Alert:
    title: str
    hint: str
    at: datetime | None = None
    urgent: bool = True


def alerts() -> list[Alert]:
    """ما يعرض في لوحة التحكم وشاشة النسخ. قائمة فارغة: النسخ يعمل، وخارج الخادم نسخة منه."""
    if not configured():
        return [
            Alert(
                "النسخ الاحتياطي لا يعمل",
                "مفتاح التشفير غير مضبوط على الخادم. لا نسخة تُؤخذ حتى يُضبط (دليل النشر).",
                last_success(),
            )
        ]
    found = []
    if overdue():
        found.append(
            Alert(
                "لا نسخة ناجحة منذ أكثر من 48 ساعة",
                "السبب في سجل النسخ الاحتياطي." if last_success() else "لم تنجح نسخة قط.",
                last_success(),
            )
        )
    last = BackupRun.objects.first()
    if last is not None and last.error and last.status != BackupStatus.DONE:
        found.append(Alert("آخر نسخة لم تكتمل", last.error, last.created_at, urgent=False))
    if not settings.BACKUP_TARGET:
        found.append(
            Alert(
                "النسخ على الخادم وحده",
                "الوجهة الخارجية غير مضبوطة. عطل الخادم يُذهب البيانات ونسخها معاً.",
                urgent=False,
            )
        )
    return found


def _start(user: User | None, ip: str | None = None) -> BackupRun:
    run = BackupRun.objects.create(requested_by=user)
    if user is not None:
        audit.record(
            action="BACKUP_REQUESTED", object_type="Backup", object_id=run.pk, user=user, ip=ip
        )
    jobs.enqueue(JOB, {"run": run.pk})
    return run


def request(user: User, *, ip: str | None = None) -> BackupRun:
    """نسخة الآن، بطلب مدير النظام: قبل تحديث مثلاً."""
    if authority.capacity(user).role != Role.SYS_ADMIN:
        raise AppError("PERMISSION_DENIED", "النسخ الاحتياطي لمدير النظام.", status_code=403)
    if not configured():
        raise AppError(
            "BACKUP_NOT_CONFIGURED",
            "مفتاح التشفير غير مضبوط على الخادم، فلا تُؤخذ نسخة.",
            status_code=409,
        )
    with transaction.atomic():
        audit.lock()
        if BackupRun.objects.filter(status=BackupStatus.RUNNING).exists():
            raise AppError(
                "BACKUP_RUNNING", "نسخة أخرى قيد التنفيذ. انتظر انتهاءها.", status_code=409
            )
        return _start(user, ip)


@dataclass(frozen=True)
class BeforeDeploy:
    snapshot: str
    # سبب عدم وصولها الوجهة الخارجية. فارغ: وصلت، أو لا وجهة مضبوطة.
    external_error: str
    # هل سُجّلت في شاشة النسخ.
    logged: bool


def take_before_deploy(*, wait: float, timeout: float) -> BeforeDeploy | None:
    """نسخة قبل التحديث، تُؤخذ هنا لا في طابور العامل. None: تركيب أول لا شيء فيه يُنسخ.

    العامل قد يكون متوقفاً أو على الإصدار السابق، وقد تكون عنده نسخة أقدم من آخر سند ينتظر نقلها.
    فالمطلوب لقطة هذا التحديث نفسه: بعد أن يتوقف كل من يكتب، ويُتحقق من المخزن أنها آخر ما في النظام.

    يعمل بكود الإصدار الجديد على جداول السابق قبل ترحيلها: الأخذ والتحقق بلا نماذج Django.
    """
    if backup.first_install():
        return None
    deadline = monotonic() + timeout

    def tick() -> None:
        if monotonic() >= deadline:
            raise backup.BackupError("انتهت المهلة قبل أن تكتمل النسخة.")

    backup.wait_for_writers(wait)
    started = time.now()
    taken = backup.take(tick)
    backup.confirm_latest(taken, started)

    external_at, problem = None, ""
    if backup.external():
        try:
            backup.send(tick)
            external_at = time.now()
        except backup.BackupError as error:
            # نقطة الرجوع على الخادم. لا يطول التوقف بوجهة منقطعة: يكمل العامل نقلها بعد التشغيل.
            problem = str(error)
    try:
        with transaction.atomic():
            audit.lock()
            run = BackupRun.objects.create(
                status=BackupStatus.RUNNING if problem else BackupStatus.DONE,
                snapshot=taken.snapshot,
                taken_at=started,
                finished_at=None if problem else time.now(),
                external_at=external_at,
                database_bytes=taken.database_bytes,
                files_count=taken.files_count,
                error=problem,
            )
            audit.record(
                action="BACKUP_BEFORE_DEPLOY",
                object_type="Backup",
                object_id=run.pk,
                after={"snapshot": run.snapshot[:12], "external": external_at is not None},
            )
            if problem:
                jobs.enqueue(JOB, {"run": run.pk})
    except DatabaseError:
        # جدول السجل نفسه ينتظر ترحيل هذا التحديث. النسخة محفوظة ومؤكدة، ولا يوقفها سطر سجلها.
        log.exception("backup taken before deploy but not logged")
        return BeforeDeploy(taken.snapshot, problem, logged=False)
    return BeforeDeploy(taken.snapshot, problem, logged=True)


@jobs.daily
def daily_backup() -> None:
    """نسخة واحدة ناجحة لكل يوم. إعادة تشغيل العامل لا تأخذ ثانية."""
    if overdue():
        _notify_overdue()
    if not configured():
        return
    midnight = time.start_of_day(time.today())
    with transaction.atomic():
        audit.lock()
        # نسخة يوم سابق لم تصل وجهتها: نسخة اليوم تنقلها معها، فلا تحبس ما بعدها.
        for run in BackupRun.objects.filter(status=BackupStatus.RUNNING, created_at__lt=midnight):
            _fail(run, run.error or "لم تكتمل قبل نهاية يومها.")
        today = BackupRun.objects.filter(created_at__gte=midnight)
        if not today.exclude(status=BackupStatus.FAILED).exists():
            _start(None)


def _notify_overdue() -> None:
    kind = "BACKUP_OVERDUE"
    if Notification.objects.filter(kind=kind, read_at__isnull=True).exists():
        return
    notify.send_to_roles(
        [Role.SYS_ADMIN],
        kind=kind,
        title="لا نسخة احتياطية ناجحة منذ أكثر من 48 ساعة",
        body="افتح شاشة النسخ الاحتياطي لمعرفة السبب.",
        link=LINK,
    )


def _fail(run: BackupRun, reason: str) -> None:
    run.status = BackupStatus.FAILED
    run.error = reason
    run.finished_at = time.now()
    run.save(update_fields=["status", "error", "finished_at"])
    audit.record(
        action="BACKUP_FAILED", object_type="Backup", object_id=run.pk, after={"error": reason}
    )
    notify.send_to_roles(
        [Role.SYS_ADMIN],
        kind="BACKUP_FAILED",
        title="فشلت النسخة الاحتياطية",
        body=reason,
        link=LINK,
    )


@jobs.handler(JOB)
def run_backup(job: Job) -> None:
    run = BackupRun.objects.filter(pk=job.payload["run"], status=BackupStatus.RUNNING).first()
    if run is None:
        return

    def tick() -> None:
        jobs.keep_alive(job)

    note = ""
    try:
        if not run.snapshot:
            taken_at = time.now()
            taken = backup.take(tick)
            run.snapshot = taken.snapshot
            run.taken_at = taken_at
            run.database_bytes = taken.database_bytes
            run.files_count = taken.files_count
            run.save(update_fields=["snapshot", "taken_at", "database_bytes", "files_count"])
        if target := backup.external():
            backup.send(tick)
            run.external_at = time.now()
        for repository in filter(None, (backup.local(), target)):
            try:
                repository.trim()
            except backup.BackupError as error:
                # النسخة محفوظة. وجهة لا تسمح بالحذف تحمي النسخ ممن سرق مفتاح الخادم.
                note = str(error)
    except backup.ExternalError as error:
        BackupRun.objects.filter(pk=run.pk).update(error=str(error))
        raise jobs.Later(str(error), RETRY_EXTERNAL) from error
    except Exception as error:
        known = isinstance(error, backup.BackupError)
        reason = str(error) if known else "خطأ غير متوقع. التفصيل في سجل الخادم."
        if job.attempts >= job.max_attempts:
            with transaction.atomic():
                _fail(run, reason)
        else:
            BackupRun.objects.filter(pk=run.pk).update(error=reason)
        raise
    with transaction.atomic():
        run.status = BackupStatus.DONE
        run.error = note
        run.finished_at = time.now()
        run.save(update_fields=["status", "error", "finished_at", "external_at"])
        audit.record(
            action="BACKUP_DONE",
            object_type="Backup",
            object_id=run.pk,
            after={"snapshot": run.snapshot[:12], "external": run.external_at is not None},
        )
