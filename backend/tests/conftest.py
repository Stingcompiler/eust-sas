"""قاعدة الاختبار: ينشئها المالك ويرحّلها، والاختبارات تتصل بدور التشغيل app_rw (TOOLING 2.2، R63)."""

from time import sleep

import psycopg
import pytest
from django.conf import settings
from django.core.management import call_command
from django.db import connections
from psycopg import sql

from core import audit

ALIASES = ("default", "owner")


def _admin_connection():
    owner = settings.DATABASES["owner"]
    return psycopg.connect(
        dbname="postgres",
        user=owner["USER"],
        password=owner["PASSWORD"],
        host=owner["HOST"],
        port=owner["PORT"] or None,
        autocommit=True,
    )


def _drop(admin, name: str) -> None:
    """يحذف قاعدة اختبار. اتصال أُغلق للتو قد يبقى لحظة في الخادم، والمالك لا ينهي جلسة دور
    التشغيل، فيُعاد الحذف بعد انتظار قصير بدل أن يفشل الاختبار الأخير تحت الحمل."""
    statement = sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(name))
    for attempt in range(20):
        try:
            admin.execute(statement)
            return
        except psycopg.errors.InsufficientPrivilege, psycopg.errors.ObjectInUse:
            if attempt == 19:
                raise
            sleep(0.25)


@pytest.fixture(scope="session")
def django_db_setup(django_db_blocker):
    base = settings.DATABASES["default"]["NAME"]
    test_name = f"test_{base}"
    with _admin_connection() as admin:
        _drop(admin, test_name)
        admin.execute(
            sql.SQL("CREATE DATABASE {} OWNER {}").format(
                sql.Identifier(test_name), sql.Identifier(settings.DATABASES["owner"]["USER"])
            )
        )
    originals = {}
    for alias in ALIASES:
        originals[alias] = settings.DATABASES[alias]["NAME"]
        settings.DATABASES[alias]["NAME"] = test_name
        connections[alias].settings_dict["NAME"] = test_name
        connections[alias].close()
    with django_db_blocker.unblock():
        call_command("migrate", verbosity=0)
    yield
    with django_db_blocker.unblock():
        for alias in ALIASES:
            connections[alias].close()
    for alias in ALIASES:
        settings.DATABASES[alias]["NAME"] = originals[alias]
        connections[alias].settings_dict["NAME"] = originals[alias]
    with _admin_connection() as admin:
        _drop(admin, test_name)


@pytest.fixture(autouse=True)
def _fast_hashing(settings):
    settings.PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]


@pytest.fixture(autouse=True)
def _files_dir(settings, tmp_path):
    """المرفقات في مجلد مؤقت لكل اختبار، لا في مجلد التشغيل."""
    settings.FILES_DIR = tmp_path / "files"


@pytest.fixture(autouse=True)
def _no_backup(settings, tmp_path):
    """لا نسخ احتياطياً في الاختبارات إلا ما يضبطه اختباره، مهما كان في .env."""
    settings.BACKUP_KEY = settings.BACKUP_TARGET = ""
    settings.BACKUP_DIR = tmp_path / "backups"


@pytest.fixture
def staff(db):
    """أصحاب المناصب ونوابهم كما يكونون بعد الإعداد: لكل دور توقيع أصيل ونائب."""
    from types import SimpleNamespace

    from core.roles import Role
    from tests.factories import UserFactory

    people = {
        "admin": UserFactory(username="admin", role=Role.SYS_ADMIN),
        "dean": UserFactory(username="dean", role=Role.DEAN),
        "dean_deputy": UserFactory(username="dean_deputy", role=Role.DEAN, is_deputy=True),
        "vice": UserFactory(username="vice", role=Role.VICE_DEAN),
        "vice_deputy": UserFactory(username="vice_deputy", role=Role.VICE_DEAN, is_deputy=True),
        "fm": UserFactory(username="fm", role=Role.FINANCE_MANAGER),
        "fm_deputy": UserFactory(username="fm_deputy", role=Role.FINANCE_MANAGER, is_deputy=True),
        "auditor": UserFactory(username="auditor", role=Role.INTERNAL_AUDITOR),
        "treasurer": UserFactory(username="treasurer", role=Role.TREASURER),
        "clerk": UserFactory(username="clerk", role=Role.EXPENSE_CLERK),
        "viewer": UserFactory(username="viewer", role=Role.VIEWER),
        "payroll": UserFactory(username="payroll", role=Role.PAYROLL_CLERK),
    }
    return SimpleNamespace(**people)


@pytest.fixture
def chart(db):
    """الشجرة والقالب وقواعد الاستقطاع كما يزرعها `manage.py seed_deduction_rules`."""
    call_command("seed_deduction_rules", verbosity=0)
    call_command("seed_payroll_components", verbosity=0)


@pytest.fixture
def books(staff, chart):
    """دفاتر مفتوحة للترحيل: الشجرة، وسنة اليوم المالية بفتراتها كلها مفتوحة."""
    from accounts import fiscal_service
    from core import time

    fiscal_service.set_go_live(staff.fm, time.today().replace(month=1, day=1))
    return staff


@pytest.fixture
def invariants_hold(db):
    """R61: فحص الثوابت في نهاية اختبار السيناريو. انكسار ثابت يُفشل الاختبار."""
    yield
    from core.invariants import check_all

    assert check_all() == []


def _point_at(name: str) -> None:
    for alias in ALIASES:
        connections[alias].close()
        settings.DATABASES[alias]["NAME"] = name
        connections[alias].settings_dict["NAME"] = name


@pytest.fixture
def committed_db(django_db_setup, django_db_blocker):
    """قاعدة مستقلة لاختبار يثبّت معاملاته فعلاً: التزامن بخيوط، والرفض عند التثبيت.

    تُنسخ من قاعدة الاختبار المرحَّلة وتُحذف بعده، فلا يبقى أثر يحتاج تنظيفاً يتجاوز الحماية
    (الجداول المحمية لا تُفرَّغ، TOOLING 2.2).
    """
    template = settings.DATABASES["default"]["NAME"]
    name = f"{template}_tx"
    with django_db_blocker.unblock():
        _point_at(template)
        with _admin_connection() as admin:
            _drop(admin, name)
            admin.execute(
                sql.SQL("CREATE DATABASE {} TEMPLATE {} OWNER {}").format(
                    sql.Identifier(name),
                    sql.Identifier(template),
                    sql.Identifier(settings.DATABASES["owner"]["USER"]),
                )
            )
        _point_at(name)
        try:
            yield
        finally:
            _point_at(template)
            with _admin_connection() as admin:
                _drop(admin, name)


@pytest.fixture(autouse=True)
def audit_needs_a_real_transaction(monkeypatch):
    """معاملة الاختبار نفسه لا تُحسب: ما يكتب في السجل بلا معاملة خدمته يفشل هنا كما يفشل في التشغيل."""
    write = audit.record

    def record(*, using: str = "default", **kwargs):
        if all(block._from_testcase for block in connections[using].atomic_blocks):
            raise RuntimeError("سجل التدقيق يُكتب داخل معاملة الخدمة نفسها.")
        return write(using=using, **kwargs)

    monkeypatch.setattr(audit, "record", record)
