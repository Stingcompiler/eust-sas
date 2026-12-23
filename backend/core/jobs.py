"""المهام الخلفية (ARCHITECTURE 8): جدول Job وعامل واحد، بلا Redis ولا Celery.

- العامل يسحب مهمة بـ select_for_update(skip_locked=True)، فلا يأخذ عاملان المهمة نفسها.
- مهمة بقيت RUNNING بعد انقطاع عاملها تُستعاد بعد انتهاء مهلة القفل.
- كل مهمة تُعاد دون ضرر: تتحقق مما أُنجز قبل أن تكمل.
"""

import logging
from collections.abc import Callable
from datetime import timedelta

from django.db import transaction
from django.db.models import Q

from core import time
from core.models import Job, JobStatus, WorkerHeartbeat

log = logging.getLogger("core.jobs")

LOCK_LEASE = timedelta(minutes=5)


class Later(Exception):
    """ما تحتاجه المهمة غير متاح الآن (انقطاع خدمة خارجية): تبقى في الطابور بلا حد للمحاولات."""

    def __init__(self, reason: str, delay: timedelta = timedelta(minutes=2)):
        super().__init__(reason)
        self.delay = delay


Handler = Callable[[Job], None]
_HANDLERS: dict[str, Handler] = {}


def handler(kind: str) -> Callable[[Handler], Handler]:
    def register(func: Handler) -> Handler:
        _HANDLERS[kind] = func
        return func

    return register


def enqueue(kind: str, payload: dict | None = None, *, max_attempts: int = 5) -> Job:
    if kind not in _HANDLERS:
        raise ValueError(f"نوع مهمة غير معروف: {kind}")
    return Job.objects.create(kind=kind, payload=payload or {}, max_attempts=max_attempts)


def save_progress(job: Job, **progress) -> None:
    """يحفظ تقدّم المهمة في معاملة مستقلة، فيبقى بعد انقطاع العامل."""
    with transaction.atomic():
        fresh = Job.objects.select_for_update().get(pk=job.pk)
        fresh.payload = {**fresh.payload, **progress}
        fresh.save(update_fields=["payload"])
    job.payload = fresh.payload


def claim() -> Job | None:
    """يأخذ مهمة واحدة جاهزة، أو مهمة انقطع عاملها وانتهت مهلة قفلها."""
    now = time.now()
    stale = now - LOCK_LEASE
    with transaction.atomic():
        job = (
            Job.objects.select_for_update(skip_locked=True)
            .filter(
                Q(status=JobStatus.QUEUED, run_after__isnull=True)
                | Q(status=JobStatus.QUEUED, run_after__lte=now)
                | Q(status=JobStatus.RUNNING, locked_at__lt=stale)
            )
            .order_by("id")
            .first()
        )
        if job is None:
            return None
        job.status = JobStatus.RUNNING
        job.attempts += 1
        job.locked_at = now
        job.save(update_fields=["status", "attempts", "locked_at"])
        return job


def execute(job: Job) -> None:
    func = _HANDLERS.get(job.kind)
    try:
        if func is None:
            raise LookupError(f"لا معالج للمهمة {job.kind}")
        func(job)
    except Later as wait:
        with transaction.atomic():
            fresh = Job.objects.select_for_update().get(pk=job.pk)
            fresh.status = JobStatus.QUEUED
            # محاولة لم تصل إلى الخدمة لا تُحسب من محاولات المهمة.
            fresh.attempts -= 1
            fresh.error = str(wait)
            fresh.locked_at = None
            fresh.run_after = time.now() + wait.delay
            fresh.save(update_fields=["status", "attempts", "error", "locked_at", "run_after"])
        return
    except Exception as exc:  # noqa: BLE001 — المهمة تفشل ولا يسقط العامل.
        log.exception("job failed", extra={"error_code": job.kind})
        with transaction.atomic():
            fresh = Job.objects.select_for_update().get(pk=job.pk)
            fresh.error = f"{type(exc).__name__}: {exc}"
            fresh.locked_at = None
            if fresh.attempts >= fresh.max_attempts:
                fresh.status = JobStatus.FAILED
                fresh.finished_at = time.now()
            else:
                fresh.status = JobStatus.QUEUED
                fresh.run_after = time.now() + timedelta(seconds=30 * fresh.attempts)
            fresh.save(update_fields=["error", "locked_at", "status", "finished_at", "run_after"])
        return
    with transaction.atomic():
        fresh = Job.objects.select_for_update().get(pk=job.pk)
        fresh.status = JobStatus.DONE
        fresh.locked_at = None
        fresh.error = ""
        fresh.finished_at = time.now()
        fresh.save(update_fields=["status", "locked_at", "error", "finished_at"])


# اسم العامل الذي ينفّذ الآن: مهمة طويلة تنبض باسمه وهي تعمل.
_worker = "worker"


def beat(name: str) -> None:
    global _worker
    _worker = name
    WorkerHeartbeat.objects.update_or_create(name=name, defaults={"beat_at": time.now()})


def keep_alive(job: Job) -> None:
    """من داخل مهمة طويلة: العامل لا يظهر متوقفاً، ومهلة قفل المهمة تتجدد فلا يأخذها عامل آخر."""
    Job.objects.filter(pk=job.pk).update(locked_at=time.now())
    beat(_worker)


# أعمال اليوم: تُنفَّذ مرة عند بدء العامل ومرة كلما تغيّر تاريخ اليوم بمنطقة المؤسسة.
DAILY: list[Callable[[], object]] = []
_daily_done_for = None


def daily(func: Callable[[], object]) -> Callable[[], object]:
    DAILY.append(func)
    return func


def run_daily(force: bool = False) -> None:
    global _daily_done_for
    today = time.today()
    if not force and _daily_done_for == today:
        return
    for task in DAILY:
        task()
    _daily_done_for = today


def run_once(worker_name: str = "worker") -> bool:
    """دورة واحدة: نبضة ثم مهمة واحدة إن وُجدت. يعيد True إن نفّذ مهمة."""
    beat(worker_name)
    run_daily()
    job = claim()
    if job is None:
        return False
    execute(job)
    return True


# ---------- مهمة تجريبية تثبت الاستئناف (قبول المرحلة 0) ----------


@handler("core.demo_steps")
def demo_steps(job: Job) -> None:
    """تنجز `steps` خطوات، وتحفظ كل خطوة. بعد الانقطاع تكمل من حيث توقفت ولا تعيد ما أُنجز."""
    total = int(job.payload.get("steps", 3))
    done: list[int] = list(job.payload.get("done", []))
    for step in range(total):
        if step in done:
            continue
        stop_at = job.payload.get("interrupt_at_step")
        if stop_at is not None and step == stop_at and job.attempts == 1:
            raise WorkerInterrupted(f"انقطاع تجريبي عند الخطوة {step}")
        done.append(step)
        save_progress(job, done=done)


class WorkerInterrupted(BaseException):
    """يحاكي موت العامل: ليس Exception، فلا يلتقطه execute ولا تُغلق المهمة."""
