"""النسخ الاحتياطي (القسم 3.2) وقبول المرحلة 14: نسخة تُستعاد على قاعدة فارغة ويخرج الميزان نفسه."""

import datetime
import json
import shutil
from io import StringIO
from types import SimpleNamespace

import psycopg
import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import CommandError, call_command
from django.db import connection, connections, transaction
from django.db.utils import DatabaseError
from freezegun import freeze_time

from core import attachments, audit, backup, backup_service, jobs, system_status, time
from core.models import AuditLog, BackupRun, BackupStatus, Job, JobStatus, Notification
from core.roles import Role
from ledger import balances
from tests import scenario
from tests.factories import PDF_BYTES, UserFactory, client_for

needs_tools = pytest.mark.skipif(
    not (shutil.which("restic") and shutil.which("pg_dump")), reason="restic و pg_dump غير مثبّتين"
)


@pytest.fixture
def configured(settings):
    settings.BACKUP_KEY = "test-backup-key"
    settings.BACKUP_TARGET = ""


@pytest.fixture
def fake(configured, monkeypatch):
    """النسخ بلا أدواته: لفحص الموعد والطابور والتنبيه وحدها."""
    calls = []

    class Repo:
        def trim(self):
            calls.append("trim")

    monkeypatch.setattr(backup, "take", lambda tick: calls.append("take") or TAKEN)
    monkeypatch.setattr(backup, "local", Repo)
    return calls


TAKEN = backup.Taken(snapshot="a" * 64, database_bytes=2048, files_count=3)


def _trial(alias: str) -> list[tuple]:
    found = balances.trial_balance(using=alias)
    return [(row.account.code, row.closing.debit, row.closing.credit) for row in found.rows]


def _run_jobs() -> None:
    while (job := jobs.claim()) is not None:
        jobs.execute(job)


def _people() -> SimpleNamespace:
    roles = {
        "admin": Role.SYS_ADMIN,
        "dean": Role.DEAN,
        "vice": Role.VICE_DEAN,
        "fm": Role.FINANCE_MANAGER,
        "auditor": Role.INTERNAL_AUDITOR,
        "treasurer": Role.TREASURER,
        "clerk": Role.EXPENSE_CLERK,
        "revenue": Role.REVENUE_CLERK,
    }
    people = {name: UserFactory(username=name, role=role) for name, role in roles.items()}
    call_command("seed_deduction_rules", verbosity=0)
    return SimpleNamespace(**people)


# ---------- القبول: الأخذ والاستعادة بالأدوات نفسها ----------


@needs_tools
def test_backup_restores_to_an_empty_database_with_the_same_balances(
    committed_db, django_db_blocker, settings, tmp_path
):
    settings.BACKUP_KEY = "مفتاح-الاختبار"
    settings.BACKUP_TARGET = str(tmp_path / "outside")
    with django_db_blocker.unblock():
        people = _people()
        scenario.go_live(people)
        scenario.opening_entry(people)
        scenario.budget(people)
        scenario.step_a(people)
        scenario.step_b(people)
        stored = attachments.store(people.clerk, SimpleUploadedFile("فاتورة.pdf", PDF_BYTES))
        before = _trial("default")
        assert before

        run = backup_service.request(people.admin)
        _run_jobs()
        run.refresh_from_db()
        assert run.status == BackupStatus.DONE, run.error
        assert run.external_at is not None and run.files_count >= 1

        # المخزنان مشفَّران: لا اسم ولا بيان مقروء في أي ملف منهما.
        for root in (settings.BACKUP_DIR / "repository", tmp_path / "outside"):
            content = b"".join(p.read_bytes() for p in root.rglob("*") if p.is_file())
            assert content and PDF_BYTES not in content
            assert people.clerk.username.encode() not in content
        assert not (settings.BACKUP_DIR / backup.STAGING).exists()

        # التجربة على قاعدة مؤقتة: القاعدة العاملة لا تُمس، والمؤقتة تُحذف.
        out = StringIO()
        call_command("restore_backup", rehearse=True, stdout=out)
        assert "نجحت تجربة الاستعادة" in out.getvalue()
        assert _trial("default") == before
        assert system_status.last_rehearsal() is not None
        with _maintenance() as admin:
            assert not admin.execute(
                "SELECT 1 FROM pg_database WHERE datname LIKE '%\\_rehearsal'"
            ).fetchall()

        # قاعدة فيها بيانات لا يُكتب فوقها.
        with pytest.raises(CommandError, match="ليست فارغة"):
            call_command("restore_backup")

        # الخادم ضاع: قاعدة فارغة، ومجلد مرفقات جديد، والوجهة الخارجية وحدها.
        shutil.rmtree(settings.BACKUP_DIR)
        settings.FILES_DIR = tmp_path / "new-server-files"
        with _empty_database() as name:
            call_command("restore_backup", external=True, stdout=out)
            for alias in ("default", "owner"):
                connections[alias].close()
                connections[alias].settings_dict["NAME"] = name
            assert _trial("default") == before
            assert audit.verify_chain() == []
            assert attachments.path_for(stored.sha256).read_bytes() == PDF_BYTES
            # الإحصاءات جُمعت مع الاستعادة (-1: لم تُجمع قط)، فلا تبطؤ التقارير بعدها.
            with connections["owner"].cursor() as cursor:
                cursor.execute(
                    "SELECT reltuples FROM pg_class WHERE oid = 'ledger_journalline'::regclass"
                )
                assert cursor.fetchone()[0] > 0
            # الحماية عادت مع البيانات: دور التشغيل محدود، والمحفّز يوقف المالك (R63).
            call_command("check_runtime_role", stdout=StringIO())
            for alias in ("default", "owner"):
                with pytest.raises(DatabaseError), transaction.atomic(using=alias):
                    connections[alias].cursor().execute("UPDATE ledger_journalline SET debit = 1")


def _maintenance():
    target = connections["owner"].settings_dict
    return psycopg.connect(
        dbname="postgres",
        user=target["USER"],
        password=target["PASSWORD"],
        host=target["HOST"],
        port=target["PORT"] or None,
        autocommit=True,
    )


class _empty_database:
    """قاعدة فارغة كما يتركها deploy/db/init-roles.sh، والاتصالان يعودان إلى قاعدتهما بعدها."""

    def __enter__(self) -> str:
        self.original = connections["owner"].settings_dict["NAME"]
        self.name = f"{self.original}_new"
        with _maintenance() as admin:
            admin.execute(f'DROP DATABASE IF EXISTS "{self.name}" WITH (FORCE)')
            admin.execute(f'CREATE DATABASE "{self.name}"')
        connections["owner"].close()
        connections["owner"].settings_dict["NAME"] = self.name
        with connections["owner"].cursor() as cursor:
            cursor.execute("REVOKE CREATE ON SCHEMA public FROM PUBLIC")
        connections["owner"].close()
        return self.name

    def __exit__(self, *_):
        for alias in ("default", "owner"):
            connections[alias].close()
            connections[alias].settings_dict["NAME"] = self.original
        with _maintenance() as admin:
            admin.execute(f'DROP DATABASE IF EXISTS "{self.name}" WITH (FORCE)')


@needs_tools
def test_keeps_the_last_thirty(committed_db, django_db_blocker, settings, monkeypatch):
    settings.BACKUP_KEY = "مفتاح-الاختبار"
    monkeypatch.setattr(backup, "KEEP", 2)
    with django_db_blocker.unblock():
        taken = [backup.take().snapshot for _ in range(3)]
        backup.local().trim()
        assert [row["id"] for row in backup.local().snapshots("")] == taken[1:]


@needs_tools
def test_a_wrong_key_opens_nothing(committed_db, django_db_blocker, settings):
    with django_db_blocker.unblock():
        settings.BACKUP_KEY = "المفتاح"
        backup.take()
        settings.BACKUP_KEY = "غيره"
        with pytest.raises(backup.BackupError, match="BACKUP_KEY"):
            backup.take()
        with pytest.raises(backup.BackupError):
            backup.local().snapshots()


# ---------- الموعد والطابور ----------

db = pytest.mark.django_db


@db
def test_one_backup_a_day_by_the_organisation_date(fake, staff):
    start = time.start_of_day(time.today()) + datetime.timedelta(hours=1)
    with freeze_time(start):
        backup_service.daily_backup()
        _run_jobs()
        backup_service.daily_backup()
        _run_jobs()
        assert BackupRun.objects.filter(status=BackupStatus.DONE).count() == 1
    with freeze_time(start + datetime.timedelta(days=1)):
        backup_service.daily_backup()
        _run_jobs()
        assert BackupRun.objects.filter(status=BackupStatus.DONE).count() == 2
    assert fake == ["take", "trim", "take", "trim"]
    assert AuditLog.objects.filter(action="BACKUP_DONE").count() == 2


@db
def test_unreachable_target_is_retried_without_a_second_dump(fake, staff, settings, monkeypatch):
    settings.BACKUP_TARGET = "s3:elsewhere"
    monkeypatch.setattr(backup, "external", lambda: backup.local())
    down = [True]

    def send(tick):
        if down[0]:
            raise backup.ExternalError("الوجهة لا ترد.")

    monkeypatch.setattr(backup, "send", send)
    backup_service.daily_backup()
    _run_jobs()
    run = BackupRun.objects.get()
    assert run.status == BackupStatus.RUNNING and run.error == "الوجهة لا ترد."
    assert Job.objects.get().status == JobStatus.QUEUED
    assert backup_service.last_success() is None  # على الخادم وحده ليست ناجحة.

    down[0] = False
    with freeze_time(time.now() + backup_service.RETRY_EXTERNAL + datetime.timedelta(seconds=1)):
        _run_jobs()
    run.refresh_from_db()
    assert run.status == BackupStatus.DONE and run.external_at and run.error == ""
    assert fake.count("take") == 1


@db
def test_a_stuck_day_does_not_block_the_next(fake, staff, monkeypatch):
    monkeypatch.setattr(backup, "external", lambda: backup.local())
    monkeypatch.setattr(
        backup, "send", lambda tick: (_ for _ in ()).throw(backup.ExternalError("لا ترد."))
    )
    backup_service.daily_backup()
    _run_jobs()
    with freeze_time(time.now() + datetime.timedelta(days=1)):
        backup_service.daily_backup()
        assert list(BackupRun.objects.values_list("status", flat=True)) == ["RUNNING", "FAILED"]
        _run_jobs()  # المهمة القديمة تنتهي ولا تعيد فتح نسختها.
        assert BackupRun.objects.last().status == BackupStatus.FAILED
    assert Notification.objects.filter(user=staff.admin, kind="BACKUP_FAILED").count() == 1


@db
def test_a_failing_dump_ends_failed_with_its_reason(fake, staff, monkeypatch):
    def broken(tick):
        raise backup.BackupError("القرص ممتلئ.")

    monkeypatch.setattr(backup, "take", broken)
    backup_service.daily_backup()
    at = time.now()
    for _ in range(5):
        at += datetime.timedelta(minutes=10)
        with freeze_time(at):
            _run_jobs()
    run = BackupRun.objects.get()
    assert (run.status, run.error) == (BackupStatus.FAILED, "القرص ممتلئ.")
    assert Notification.objects.filter(user=staff.admin, kind="BACKUP_FAILED").count() == 1


@db
def test_retention_refused_by_the_target_keeps_the_backup_successful(
    configured, staff, monkeypatch
):
    class Repo:
        def trim(self):
            raise backup.BackupError("تعذر الحذف.")

    monkeypatch.setattr(backup, "take", lambda tick: TAKEN)
    monkeypatch.setattr(backup, "local", Repo)
    backup_service.daily_backup()
    _run_jobs()
    run = BackupRun.objects.get()
    assert (run.status, run.error) == (BackupStatus.DONE, "تعذر الحذف.")


@db
def test_without_a_key_nothing_is_taken(staff):
    backup_service.daily_backup()
    assert not BackupRun.objects.exists() and not Job.objects.exists()


# ---------- التنبيه بعد 48 ساعة ----------


def _cards(user) -> dict:
    board = client_for(user).get("/api/dashboard/").json()
    return {card["key"]: card for card in board["cards"]}


@db
def test_dashboard_warns_after_48_hours_without_a_successful_backup(fake, staff, settings):
    settings.BACKUP_TARGET = "s3:elsewhere"
    now = time.now()
    BackupRun.objects.create(status=BackupStatus.DONE, taken_at=now, finished_at=now)
    with freeze_time(now + datetime.timedelta(hours=47, minutes=59)):
        assert "backup" not in _cards(staff.admin)
        assert client_for(staff.admin).get("/api/healthz/").json()["last_backup"]
    with freeze_time(now + datetime.timedelta(hours=48, minutes=1)):
        # محاولة فشلت بعدها لا تُسكت التنبيه.
        BackupRun.objects.create(status=BackupStatus.FAILED, error="القرص ممتلئ.")
        card = _cards(staff.admin)["backup"]
        assert card["href"] == "/admin/backups/"
        assert "48 ساعة" in card["rows"][0]["label"] and card["rows"][0]["tone"] == "danger"
        jobs.beat("worker")
        assert client_for(staff.admin).get("/api/healthz/").json()["status"] == "degraded"
        # غيره لا يرى عمل مدير النظام.
        assert "backup" not in _cards(staff.fm)
        backup_service.daily_backup()
        backup_service.daily_backup()
        overdue = Notification.objects.filter(kind="BACKUP_OVERDUE")
        assert [note.user_id for note in overdue] == [staff.admin.pk]


@db
def test_a_system_that_never_had_a_backup_counts_from_its_first_event(configured, staff):
    with transaction.atomic():
        audit.record(action="ORG_UPDATED", object_type="OrgSettings", user=staff.admin)
    assert not backup_service.overdue()
    with freeze_time(time.now() + datetime.timedelta(hours=49)):
        assert backup_service.overdue()


@db
def test_dashboard_says_when_backup_is_not_set_up(staff, settings):
    assert "لا يعمل" in _cards(staff.admin)["backup"]["rows"][0]["label"]
    settings.BACKUP_KEY = "مفتاح"
    row = _cards(staff.admin)["backup"]["rows"][0]
    assert "على الخادم وحده" in row["label"] and row["tone"] == "warning"


# ---------- الشاشة ----------


@db
def test_only_the_system_admin_opens_and_requests(fake, staff):
    for user in (staff.fm, staff.dean, staff.auditor, staff.viewer):
        client = client_for(user)
        assert client.get("/api/admin/backups/").status_code == 403
        assert client.post("/api/admin/backups/").status_code == 403
    client = client_for(staff.admin)
    first = client.post("/api/admin/backups/")
    assert first.status_code == 201 and first.json()["running"] is True
    assert client.post("/api/admin/backups/").json()["code"] == "BACKUP_RUNNING"
    _run_jobs()
    state = client.get("/api/admin/backups/").json()
    assert state["running"] is False and state["runs"][0]["status"] == "DONE"
    assert state["runs"][0]["requested_by"] == staff.admin.full_name
    log = AuditLog.objects.get(action="BACKUP_REQUESTED")
    assert log.user_id == staff.admin.pk


@db
def test_request_without_a_key_is_refused(staff):
    response = client_for(staff.admin).post("/api/admin/backups/")
    assert response.status_code == 409 and response.json()["code"] == "BACKUP_NOT_CONFIGURED"


@db
def test_secrets_never_reach_the_reply_or_the_log(configured, staff, settings, caplog):
    settings.BACKUP_TARGET = "rest:https://name:secret-pass@backup.test/"
    with pytest.raises(backup.ExternalError):
        backup._run(
            ["sh", "-c", f"echo '{settings.BACKUP_TARGET} {settings.BACKUP_KEY}' >&2; exit 1"],
            env={},
            failure=backup.ExternalError("انقطع."),
        )
    assert "secret-pass" not in caplog.text and settings.BACKUP_KEY not in caplog.text
    body = json.dumps(client_for(staff.admin).get("/api/admin/backups/").json())
    assert "secret-pass" not in body and settings.BACKUP_KEY not in body


# ---------- دور التشغيل ----------


@pytest.mark.django_db(databases=["default", "owner"])
def test_R63_the_application_refuses_to_start_with_the_owner_role(monkeypatch):
    from core.management.commands import check_runtime_role

    call_command("check_runtime_role", stdout=StringIO())
    assert connection.alias == "default"
    monkeypatch.setattr(check_runtime_role, "connection", connections["owner"])
    with pytest.raises(CommandError, match="أقوى"):
        call_command("check_runtime_role")


# ---------- أمر الخادم قبل التحديث (المراجعة 06) ----------


@needs_tools
def test_backup_before_a_deploy_holds_what_was_written_after_an_older_snapshot(
    committed_db, django_db_blocker, settings, tmp_path, monkeypatch
):
    """لقطة قديمة تعذر نقلها ما زالت "جارية"، ثم رُحّل سند وأُرفق ملف: نقطة الرجوع تحملهما."""
    settings.BACKUP_KEY = "مفتاح-الاختبار"
    settings.BACKUP_TARGET = str(tmp_path / "outside")
    with django_db_blocker.unblock():
        people = _people()
        scenario.go_live(people)
        scenario.opening_entry(people)
        scenario.budget(people)
        scenario.step_a(people)
        sending = backup.send

        def unreachable(tick):
            raise backup.ExternalError("انقطع نقل النسخة إلى الوجهة الخارجية.")

        monkeypatch.setattr(backup, "send", unreachable)
        old = backup_service.request(people.admin)
        _run_jobs()
        old.refresh_from_db()
        assert old.status == BackupStatus.RUNNING and old.snapshot and old.error
        monkeypatch.setattr(backup, "send", sending)

        scenario.step_b(people)
        stored = attachments.store(people.clerk, SimpleUploadedFile("فاتورة.pdf", PDF_BYTES))
        before = _trial("default")

        out = StringIO()
        call_command("backup_now", stdout=out)
        assert old.snapshot[:8] not in out.getvalue()
        taken = BackupRun.objects.first()
        assert taken.pk != old.pk and taken.snapshot[:8] in out.getvalue()
        assert (taken.status, taken.external_at is not None) == (BackupStatus.DONE, True)
        assert taken.taken_at > old.taken_at

        settings.FILES_DIR = tmp_path / "new-server-files"
        with _empty_database() as name:
            call_command("restore_backup", taken.snapshot, stdout=out)
            for alias in ("default", "owner"):
                connections[alias].close()
                connections[alias].settings_dict["NAME"] = name
            assert _trial("default") == before
            assert audit.verify_chain() == []
            assert attachments.path_for(stored.sha256).read_bytes() == PDF_BYTES


@needs_tools
def test_backup_before_a_deploy_needs_no_worker_and_leaves_the_transfer_to_it(
    committed_db, django_db_blocker, settings, tmp_path, monkeypatch
):
    """العامل متوقف: النسخة تؤخذ. والوجهة منقطعة: النسخة على الخادم تكفي، ويكمل العامل نقلها."""
    settings.BACKUP_KEY = "مفتاح-الاختبار"
    settings.BACKUP_TARGET = str(tmp_path / "outside")
    with django_db_blocker.unblock():
        _people()
        sending = backup.send

        def unreachable(tick):
            raise backup.ExternalError("انقطع نقل النسخة إلى الوجهة الخارجية.")

        monkeypatch.setattr(backup, "send", unreachable)
        out, err = StringIO(), StringIO()
        call_command("backup_now", stdout=out, stderr=err)
        run = BackupRun.objects.get()
        assert run.snapshot[:8] in out.getvalue() and "الخارجية" in err.getvalue()
        assert (run.status, run.external_at) == (BackupStatus.RUNNING, None)
        monkeypatch.setattr(backup, "send", sending)
        _run_jobs()
        run.refresh_from_db()
        assert run.status == BackupStatus.DONE and run.external_at is not None
        assert BackupRun.objects.count() == 1


@needs_tools
def test_backup_before_a_deploy_is_refused_while_someone_can_still_write(
    committed_db, django_db_blocker, settings, monkeypatch
):
    settings.BACKUP_KEY = "مفتاح-الاختبار"
    with django_db_blocker.unblock():
        people = _people()
        # خدمة ما زالت متصلة بدور التشغيل: قد تكتب بعد اللقطة.
        with (
            backup._connect("default"),
            pytest.raises(CommandError, match="ما زال متصلاً"),
        ):
            call_command("backup_now", wait=1)
        assert not BackupRun.objects.exists()

        # كتابة وقعت أثناء الأخذ على اتصال قصير: اللقطة ليست آخر ما في النظام.
        taking = backup.take

        def interrupted(tick):
            taken = taking(tick)
            UserFactory(username="late", role=Role.VIEWER)
            with transaction.atomic():
                audit.record(action="TEST", object_type="User", object_id=1, user=people.admin)
            return taken

        monkeypatch.setattr(backup, "take", interrupted)
        with pytest.raises(CommandError, match="أثناء أخذ النسخة"):
            call_command("backup_now")


@needs_tools
def test_backup_before_a_deploy_ends_at_its_time_limit(
    committed_db, django_db_blocker, settings, monkeypatch
):
    settings.BACKUP_KEY = "مفتاح-الاختبار"
    monkeypatch.setattr(backup, "TICK_SECONDS", 0.001)
    with django_db_blocker.unblock():
        _people()
        with pytest.raises(CommandError, match="المهلة"):
            call_command("backup_now", timeout=0)


def test_backup_before_the_first_install_has_nothing_to_take(
    committed_db, django_db_blocker, settings
):
    """قاعدة بلا جدول: تركيب أول، يمر بلا نسخة. وقاعدة لا يُعرف حالها توقف التحديث."""
    settings.BACKUP_KEY = "مفتاح-الاختبار"
    with django_db_blocker.unblock(), _empty_database() as name:
        connections["default"].close()
        connections["default"].settings_dict["NAME"] = name
        out = StringIO()
        call_command("backup_now", stdout=out)
        assert "تركيب أول" in out.getvalue()

        # جداول فيها مستخدم وينقصها ما سواه: ليست تركيباً أول ولا نظاماً مكتملاً.
        with connections["owner"].cursor() as cursor:
            cursor.execute("CREATE TABLE core_user (id int); INSERT INTO core_user VALUES (1)")
            cursor.execute("GRANT SELECT ON core_user TO PUBLIC")
        with pytest.raises(CommandError, match="تعذر تحديد"):
            call_command("backup_now")

        connections["default"].settings_dict["NAME"] = f"{name}_missing"
        with pytest.raises(CommandError, match="تعذر الاتصال"):
            call_command("backup_now")


@db
def test_backup_before_a_deploy_needs_its_key(staff, settings):
    settings.BACKUP_KEY = ""
    with pytest.raises(CommandError, match="BACKUP_KEY"):
        call_command("backup_now")


def _hurrying(now):
    """ساعة تتقدم عشر دقائق مع كل قراءة، فلا ينتظر الاختبار مهلة إعادة المحاولة."""
    calls = iter(range(1, 10_000))
    return lambda: now() + next(calls) * datetime.timedelta(minutes=10)
