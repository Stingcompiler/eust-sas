"""المهام الخلفية: مهمة تجريبية تُستأنف بعد إعادة تشغيل العامل (قبول المرحلة 0)."""

import datetime

import pytest
from freezegun import freeze_time

from core import jobs, time
from core.models import Job, JobStatus, WorkerHeartbeat

pytestmark = pytest.mark.django_db


def test_demo_job_resumes_after_worker_restart():
    job = jobs.enqueue("core.demo_steps", {"steps": 4, "interrupt_at_step": 2})

    # العامل الأول يموت أثناء الخطوة 2: المهمة تبقى RUNNING وما أُنجز محفوظ.
    claimed = jobs.claim()
    assert claimed.pk == job.pk
    with pytest.raises(jobs.WorkerInterrupted):
        jobs.execute(claimed)
    job.refresh_from_db()
    assert job.status == JobStatus.RUNNING
    assert job.payload["done"] == [0, 1]

    # عامل جديد قبل انتهاء مهلة القفل لا يأخذها، فلا يعمل عاملان عليها معاً.
    assert jobs.claim() is None

    # بعد انتهاء المهلة يستعيدها العامل الجديد ويكمل دون إعادة ما أُنجز.
    later = time.now() + jobs.LOCK_LEASE + datetime.timedelta(seconds=1)
    with freeze_time(later):
        assert jobs.run_once("worker-2") is True
    job.refresh_from_db()
    assert job.status == JobStatus.DONE
    assert job.payload["done"] == [0, 1, 2, 3]
    assert job.attempts == 2
    assert WorkerHeartbeat.objects.filter(name="worker-2").exists()


def test_failed_job_is_retried_then_marked_failed():
    # نوع بلا معالج: يفشل، ويُعاد حتى حدّ المحاولات، ولا يسقط العامل.
    job = Job.objects.create(kind="core.unknown_for_test", max_attempts=2)
    assert jobs.run_once() is True
    job.refresh_from_db()
    assert job.status == JobStatus.QUEUED and job.attempts == 1 and job.error
    with freeze_time(job.run_after + datetime.timedelta(seconds=1)):
        assert jobs.run_once() is True
    job.refresh_from_db()
    assert job.status == JobStatus.FAILED and job.attempts == 2


def test_enqueue_rejects_unknown_kind():
    with pytest.raises(ValueError):
        jobs.enqueue("nope")


def test_claim_uses_skip_locked():
    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    jobs.enqueue("core.demo_steps", {"steps": 1})
    with CaptureQueriesContext(connection) as queries:
        jobs.claim()
    assert any("SKIP LOCKED" in q["sql"] for q in queries.captured_queries)
