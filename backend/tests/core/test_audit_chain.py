"""R15: كل تغيير حالة أو قيمة يُكتب في سجل التدقيق، والسجل سلسلة بصمات لا تنكسر."""

import pytest
from django.core.management import CommandError, call_command
from django.db import connections, transaction

from core import audit
from core.models import AuditLog
from tests.factories import PASSWORD, UserFactory

pytestmark = pytest.mark.django_db(databases=["default", "owner"])


class _Rollback(Exception):
    pass


def test_R15_chain_links_each_record_to_previous():
    with transaction.atomic():
        first = audit.record(action="A", object_type="T", object_id=1, after={"v": 1})
        second = audit.record(
            action="B", object_type="T", object_id=1, before={"v": 1}, after={"v": 2}
        )
    assert first.prev_hash == audit.GENESIS
    assert second.prev_hash == first.hash
    assert audit.verify_chain() == []
    call_command("verify_audit_chain")


def test_R15_direct_tamper_detected_by_verify_audit_chain():
    """الاختبار الوحيد الذي يتجاوز الحماية (TOOLING 2.2): اتصال المالك، المحفّز معطَّل داخل
    معاملته، ثم تراجع عنها."""
    with pytest.raises(_Rollback), transaction.atomic(using="owner"):
        audit.record(
            action="A", object_type="T", object_id=1, after={"amount": "10.00"}, using="owner"
        )
        victim = audit.record(
            action="B", object_type="T", object_id=1, after={"amount": "20.00"}, using="owner"
        )
        audit.record(action="C", object_type="T", object_id=1, using="owner")
        call_command("verify_audit_chain", database="owner")
        with connections["owner"].cursor() as cursor:
            # مفاتيح Django مؤجَّلة: تُفحص الآن حتى يقبل الجدول تعطيل المحفّز.
            cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")
            cursor.execute("ALTER TABLE core_auditlog DISABLE TRIGGER core_auditlog_append_only")
            cursor.execute(
                'UPDATE core_auditlog SET after = \'{"amount": "25.00"}\'::jsonb WHERE id = %s',
                [victim.id],
            )
        with pytest.raises(CommandError, match="مكسورة"):
            call_command("verify_audit_chain", database="owner")
        broken = [b.log_id for b in audit.verify_chain("owner")]
        assert victim.id in broken
        raise _Rollback
    # التراجع أعاد البيانات والمحفّز كما كانا.
    assert audit.verify_chain("owner") == []
    with connections["owner"].cursor() as cursor:
        cursor.execute(
            "SELECT tgenabled FROM pg_trigger WHERE tgname = 'core_auditlog_append_only'"
        )
        assert cursor.fetchone()[0] == "O"


def test_R15_state_changes_are_audited_but_ui_theme_is_not(client):
    user = UserFactory(username="theme-user")
    client.post(
        "/api/auth/login/",
        {"username": "theme-user", "password": "wrong-1234"},
        content_type="application/json",
    )
    assert AuditLog.objects.filter(action="LOGIN_FAILED", object_id=str(user.pk)).count() == 1

    response = client.post(
        "/api/auth/login/",
        {"username": "theme-user", "password": PASSWORD},
        content_type="application/json",
    )
    assert response.status_code == 200
    before = AuditLog.objects.count()
    response = client.patch(
        "/api/auth/me/preferences/", {"ui_theme": "DARK"}, content_type="application/json"
    )
    assert response.status_code == 200
    assert AuditLog.objects.count() == before
    user.refresh_from_db()
    assert user.ui_theme == "DARK"
    assert audit.verify_chain() == []
