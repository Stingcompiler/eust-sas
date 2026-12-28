"""النسخة الاحتياطية نفسها: أخذها وحفظها واستعادتها (القسم 3.2). لا جدول هنا ولا صلاحية.

- `pg_dump` بدور التشغيل، والمرفقات بعده: المرفق يُكتب على القرص قبل سطره، فلا سطر بلا ملفه.
- `restic` يشفّر المخزن بالمفتاح `BACKUP_KEY`، وينقل منه إلى الوجهة الخارجية، ويحذف ما زاد.
- مع كل نسخة بصمة لما فيها (عدد القيود، مجموعاها، أرصدة الحسابات، رأس سلسلة التدقيق)، تُقرأ من
  اللقطة نفسها التي أخذها `pg_dump`، وتُقارن بعد الاستعادة.
"""

import hashlib
import json
import logging
import os
import shutil
import subprocess
import tempfile
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from time import monotonic, sleep

import psycopg
from django.conf import settings
from django.core.management import call_command
from django.db import connections
from psycopg import sql

log = logging.getLogger("core.backup")

KEEP = 30  # القسم 3.2: الاحتفاظ بآخر 30 نسخة.
# اسم واحد للجهاز في المخزن: اسم الحاوية يتغير مع كل نشر.
HOST = "expense-system"
STAGING = "staging"
DUMP, MANIFEST = "database.dump", "manifest.json"
# لا تُنسخ: الجلسات تسقط بالاستعادة، ومخزن حدود المعدل مؤقت.
TRANSIENT_TABLES = ("django_session", "core_cache")

TICK_SECONDS = 30
PROBE_LIMIT = 90
RUN_LIMIT = 6 * 60 * 60

Tick = Callable[[], None]


class BackupError(Exception):
    """سبب عربي يُعرض لمدير النظام. تفصيل الأداة في سجل الخادم وحده."""


class ExternalError(BackupError):
    """الوجهة الخارجية وحدها. النسخة على الخادم سليمة، ويُعاد النقل لاحقاً."""


@dataclass(frozen=True)
class Taken:
    snapshot: str
    database_bytes: int
    files_count: int
    # بصمة ما في اللقطة.
    facts: dict[str, str] = field(default_factory=dict)


def _idle() -> None:
    return None


# ---------- الأدوات ----------


def _redact(text: str) -> str:
    """عنوان الوجهة قد يحمل اسماً وكلمة مرور، فلا يدخل السجل."""
    for secret in (settings.BACKUP_KEY, settings.BACKUP_TARGET):
        if secret:
            text = text.replace(secret, "***")
    return text


def _run(
    args: list[str],
    *,
    env: dict[str, str],
    failure: BackupError,
    tick: Tick = _idle,
    limit: float = RUN_LIMIT,
) -> str:
    try:
        process = subprocess.Popen(
            args,
            env={**os.environ, **env},
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
    except FileNotFoundError as missing:
        raise BackupError(f"الأداة {args[0]} غير مثبّتة على الخادم.") from missing
    deadline = monotonic() + limit
    try:
        while True:
            try:
                out, err = process.communicate(timeout=min(TICK_SECONDS, limit))
                break
            except subprocess.TimeoutExpired:
                if monotonic() >= deadline:
                    log.error("backup tool timed out: %s", args[0])
                    raise failure from None
                tick()
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
    if process.returncode != 0:
        # فحص وجود المخزن (بلا رسالة) يفشل أول مرة، وليس ذلك خطأ.
        level = logging.ERROR if str(failure) else logging.INFO
        log.log(level, "backup tool failed: %s: %s", args[0], _redact(err[-2000:]))
        raise failure
    return out


def _pg_env(alias: str) -> dict[str, str]:
    target = connections[alias].settings_dict
    values = {
        "PGHOST": target["HOST"],
        "PGPORT": target["PORT"],
        "PGUSER": target["USER"],
        "PGPASSWORD": target["PASSWORD"],
        "PGDATABASE": target["NAME"],
    }
    return {name: str(value) for name, value in values.items() if value}


def _connect(alias: str, database: str | None = None, **options) -> psycopg.Connection:
    target = connections[alias].settings_dict
    return psycopg.connect(
        dbname=database or target["NAME"],
        user=target["USER"],
        password=target["PASSWORD"] or None,
        host=target["HOST"] or None,
        port=target["PORT"] or None,
        **options,
    )


class Repository:
    """مخزن restic: الذي على الخادم، أو الوجهة الخارجية."""

    def __init__(self, location: str, *, external: bool):
        self.location = location
        self.external = external

    def _failure(self, message: str) -> BackupError:
        return (ExternalError if self.external else BackupError)(message)

    def restic(self, *args: str, message: str, tick: Tick = _idle, limit: float = RUN_LIMIT) -> str:
        env = {
            "RESTIC_REPOSITORY": self.location,
            "RESTIC_PASSWORD": settings.BACKUP_KEY,
            "RESTIC_CACHE_DIR": str(settings.BACKUP_DIR / "cache"),
        }
        if self.external:  # النقل من مخزن الخادم، بالمفتاح نفسه.
            env["RESTIC_FROM_PASSWORD"] = settings.BACKUP_KEY
        failure = self._failure(message)
        return _run(["restic", *args], env=env, failure=failure, tick=tick, limit=limit)

    def exists(self) -> bool:
        try:
            self.restic("cat", "config", message="", limit=PROBE_LIMIT)
        except BackupError:
            return False
        return True

    def prepare(self) -> None:
        """ينشئ المخزن أول مرة، ويزيل قفلاً تركه تشغيل انقطع."""
        if not self.exists():
            like = ["--from-repo", str(settings.BACKUP_DIR / "repository"), "--copy-chunker-params"]
            self.restic(
                "init",
                *(like if self.external else []),
                message="تعذر فتح الوجهة الخارجية. تحقق من عنوانها ومفاتيحها ومن الشبكة."
                if self.external
                else "تعذر فتح مخزن النسخ على الخادم. تحقق من BACKUP_KEY ومن المساحة.",
                limit=PROBE_LIMIT,
            )
        self.restic("unlock", message="تعذر فتح مخزن النسخ.", limit=PROBE_LIMIT)

    def snapshots(self, snapshot: str = "latest") -> list[dict]:
        out = self.restic(
            "snapshots",
            "--json",
            *([snapshot] if snapshot else []),
            message="لا نسخة بهذا الرقم، أو تعذر فتح المخزن.",
            limit=PROBE_LIMIT,
        )
        return json.loads(out) or []

    def trim(self) -> None:
        self.restic(
            "forget",
            "--group-by",
            "",
            "--keep-last",
            str(KEEP),
            "--prune",
            message=f"تعذر حذف ما زاد عن {KEEP} نسخة.",
        )


def local() -> Repository:
    return Repository(str(settings.BACKUP_DIR / "repository"), external=False)


def external() -> Repository | None:
    if not settings.BACKUP_TARGET:
        return None
    return Repository(settings.BACKUP_TARGET, external=True)


# ---------- البصمة ----------

_FACTS = {
    "entries": "SELECT count(*)::text FROM ledger_journalentry",
    "debit": "SELECT coalesce(sum(debit), 0)::text FROM ledger_journalline",
    "credit": "SELECT coalesce(sum(credit), 0)::text FROM ledger_journalline",
    "balances": (
        "SELECT md5(coalesce(string_agg(account_id || ':' || d || ':' || c, ',' "
        "ORDER BY account_id), '')) FROM (SELECT account_id, sum(debit) AS d, sum(credit) AS c "
        "FROM ledger_journalline GROUP BY account_id) AS totals"
    ),
    "audit_rows": "SELECT count(*)::text FROM core_auditlog",
    "audit_head": "SELECT coalesce((SELECT hash FROM core_auditlog ORDER BY id DESC LIMIT 1), '')",
    "vouchers": "SELECT count(*)::text FROM vouchers_voucher",
    "attachments": "SELECT count(*)::text FROM core_attachment",
}


def facts(connection: psycopg.Connection) -> dict[str, str]:
    return {name: connection.execute(query).fetchone()[0] for name, query in _FACTS.items()}


# ---------- الأخذ ----------


def take(tick: Tick = _idle) -> Taken:
    """نسخة من لحظة واحدة في مخزن الخادم. إعادتها بعد انقطاع تأخذ نسخة جديدة ولا تفسد ما قبلها."""
    root = Path(settings.BACKUP_DIR)
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    files = Path(settings.FILES_DIR)
    files.mkdir(parents=True, exist_ok=True)
    staging = root.resolve() / STAGING
    shutil.rmtree(staging, ignore_errors=True)
    staging.mkdir(mode=0o700)
    repository = local()
    try:
        with _connect("default") as connection:
            connection.isolation_level = psycopg.IsolationLevel.REPEATABLE_READ
            connection.read_only = True
            snapshot = connection.execute("SELECT pg_export_snapshot()").fetchone()[0]
            manifest = {"build": settings.BUILD_ID, "facts": facts(connection)}
            _run(
                [
                    "pg_dump",
                    "--format=custom",
                    # بلا ضغط: restic يضغط، وما لم يتغير لا يُخزَّن مرتين.
                    "--compress=0",
                    f"--snapshot={snapshot}",
                    *(f"--exclude-table-data=public.{table}" for table in TRANSIENT_TABLES),
                    f"--file={staging / DUMP}",
                ],
                env=_pg_env("default"),
                failure=BackupError("تعذر نسخ قاعدة البيانات. تحقق من مساحة القرص."),
                tick=tick,
            )
        (staging / MANIFEST).write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
        repository.prepare()
        out = repository.restic(
            "backup",
            "--json",
            "--host",
            HOST,
            "--exclude",
            "*.part",
            str(staging),
            str(files.resolve()),
            message="تعذر حفظ النسخة على الخادم. تحقق من مساحة القرص.",
            tick=tick,
        )
        return Taken(
            snapshot=_snapshot_id(out),
            database_bytes=(staging / DUMP).stat().st_size,
            files_count=int(manifest["facts"]["attachments"]),
            facts=manifest["facts"],
        )
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def _snapshot_id(output: str) -> str:
    for line in reversed(output.splitlines()):
        if line.startswith("{") and (found := json.loads(line)).get("message_type") == "summary":
            return found["snapshot_id"]
    raise BackupError("لم يؤكد المخزن حفظ النسخة.")


def send(tick: Tick = _idle) -> None:
    """ينقل إلى الوجهة الخارجية كل نسخة ليست فيها: يوم انقطعت فيه يلحق بما بعده."""
    target = external()
    if target is None:
        return
    target.prepare()
    target.restic(
        "copy",
        "--from-repo",
        local().location,
        message="انقطع نقل النسخة إلى الوجهة الخارجية.",
        tick=tick,
    )


# ---------- قبل التحديث (scripts/deploy.sh) ----------


def first_install() -> bool:
    """قاعدة لم يُدخل فيها شيء بعد: بلا جداول، أو توقف ترحيلها الأول قبل أول مستخدم.

    ما عدا ذلك نظام قائم. وقاعدة لا يُعرف حالها خطأ: لا يُفترض أنها فارغة.
    """
    try:
        with _connect("default") as connection:
            names = {
                row[0]
                for row in connection.execute(
                    "SELECT tablename FROM pg_tables WHERE schemaname = 'public'"
                )
            }
            if not names:
                return True
            if {"core_auditlog", "ledger_journalline", "vouchers_voucher"} <= names:
                return False
            if "core_user" not in names:
                return True
            if connection.execute("SELECT count(*) FROM core_user").fetchone()[0] == 0:
                return True
    except psycopg.OperationalError as error:
        raise BackupError("تعذر الاتصال بقاعدة البيانات، فلا يُعرف ما فيها.") from error
    except psycopg.Error as error:
        raise BackupError("تعذر تحديد حال قاعدة البيانات.") from error
    raise BackupError("تعذر تحديد حال قاعدة البيانات: فيها مستخدمون وتنقصها جداول.")


def wait_for_writers(seconds: float) -> None:
    """ينتظر انتهاء كل اتصال آخر بدوري النظام: ما بقي متصلاً قد يكتب بعد اللقطة."""
    connections.close_all()
    users = [connections[alias].settings_dict["USER"] for alias in settings.DATABASES]
    deadline = monotonic() + seconds
    with _connect("default", autocommit=True) as connection:
        while True:
            others = connection.execute(
                "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() "
                "AND usename = ANY(%s) AND pid <> pg_backend_pid()",
                [users],
            ).fetchone()[0]
            if not others:
                return
            if monotonic() >= deadline:
                raise BackupError(
                    "ما زال متصلاً بقاعدة البيانات من قد يكتب فيها. أوقف backend و worker أولاً."
                )
            sleep(0.5)


def confirm_latest(taken: Taken, started: datetime) -> None:
    """اللقطة في مخزن الخادم، أُخذت بعد `started`، ولم يُكتب في النظام شيء بعدها."""
    found = local().snapshots(taken.snapshot)
    if not found or datetime.fromisoformat(found[-1]["time"]) < started:
        raise BackupError("لم يُعثر على النسخة الجديدة في مخزن الخادم.")
    with _connect("default") as connection:
        if facts(connection) != taken.facts:
            raise BackupError("كُتب في النظام أثناء أخذ النسخة، فليست آخر ما فيه.")


# ---------- الاستعادة ----------


@dataclass(frozen=True)
class Restored:
    snapshot: str
    taken: str
    facts: dict[str, str]
    files: int


def _tables(connection: psycopg.Connection) -> int:
    return connection.execute(
        "SELECT count(*) FROM pg_tables WHERE schemaname = 'public'"
    ).fetchone()[0]


def restore(repository: Repository, snapshot: str, files_dir: Path) -> Restored:
    """يستعيد إلى قاعدة المالك المضبوطة، وهي فارغة، وإلى مجلد المرفقات. ثم يتحقق مما استعاده.

    الكائنات تعود بملكية المالك وبصلاحيات دور التشغيل كما كانت، والمحفّزات بعد البيانات (السؤال 61).
    """
    with _connect("owner") as connection:
        if _tables(connection):
            raise BackupError(
                "القاعدة ليست فارغة. الاستعادة إلى قاعدة فارغة وحدها، فلا يُكتب فوق بيانات."
            )
    found = repository.snapshots(snapshot)
    if not found:
        raise BackupError("لا نسخة في هذا المخزن.")
    chosen = found[-1]
    staged = next(path for path in chosen["paths"] if Path(path).name == STAGING)
    stored_files = next(path for path in chosen["paths"] if path != staged)

    root = Path(settings.BACKUP_DIR)
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.TemporaryDirectory(dir=root, prefix="restore-") as folder:
        _extract(repository, chosen["id"], staged, Path(folder))
        manifest = json.loads((Path(folder) / MANIFEST).read_text(encoding="utf-8"))
        _run(
            [
                "pg_restore",
                "--no-owner",
                "--exit-on-error",
                "--single-transaction",
                f"--dbname={connections['owner'].settings_dict['NAME']}",
                str(Path(folder) / DUMP),
            ],
            env=_pg_env("owner"),
            failure=BackupError("تعذر تحميل قاعدة البيانات. لم يُكتب فيها شيء. التفصيل في السجل."),
        )
    _extract(repository, chosen["id"], stored_files, files_dir)

    with _connect("owner") as connection:
        # pg_restore لا يستعيد إحصاءات الجداول، وبدونها تبطؤ التقارير حتى يجمعها PostgreSQL وحده.
        connection.execute("ANALYZE")
        now = facts(connection)
        if now != manifest["facts"]:
            differing = "، ".join(
                key for key, value in manifest["facts"].items() if now[key] != value
            )
            raise BackupError(f"ما استُعيد لا يطابق بصمة النسخة: {differing}.")
        stored = [
            row[0] for row in connection.execute("SELECT DISTINCT sha256 FROM core_attachment")
        ]
    for sha in stored:
        path = files_dir / sha[:2] / sha
        if not path.is_file() or _digest(path) != sha:
            raise BackupError(f"مرفق ناقص أو تالف في النسخة: {sha[:12]}.")
    return Restored(chosen["id"], chosen["time"], now, len(stored))


def _extract(repository: Repository, snapshot: str, path: str, target: Path) -> None:
    target.mkdir(parents=True, exist_ok=True)
    repository.restic(
        "restore",
        f"{snapshot}:{path}",
        "--target",
        str(target),
        message="تعذر استخراج النسخة من المخزن.",
    )


def _digest(path: Path) -> str:
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def finish() -> None:
    """بعد الاستعادة: ترحيلات النسخة الأحدث إن وُجدت، ثم الثوابت وسلسلة التدقيق."""
    call_command("migrate", verbosity=0, interactive=False)
    call_command("check_invariants", database="owner", verbosity=0)
    call_command("verify_audit_chain", database="owner", verbosity=0)


@contextmanager
def rehearsal() -> Iterator[Path]:
    """قاعدة ومجلد مؤقتان لتجربة الاستعادة. القاعدة العاملة لا تُمس، وما أُنشئ هنا يُحذف."""
    original = connections["owner"].settings_dict["NAME"]
    name = f"{original}_rehearsal"
    drop = sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(name))
    create = sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name))

    def point_at(database: str) -> None:
        connections["owner"].close()
        connections["owner"].settings_dict["NAME"] = database

    with _connect("owner", "postgres", autocommit=True) as admin:
        admin.execute(drop)
        admin.execute(create)
        point_at(name)
        try:
            with tempfile.TemporaryDirectory(prefix="rehearsal-files-") as folder:
                yield Path(folder)
        finally:
            point_at(original)
            admin.execute(drop)
