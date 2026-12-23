"""R63: دور التشغيل لا يملك UPDATE ولا DELETE على القيود وسجل التدقيق، ومحفّز يرفضهما من أي دور."""

from decimal import Decimal

import pytest
from django.db import connections, transaction
from django.db.utils import DatabaseError, ProgrammingError

from core import audit
from tests.factories import minimal_books

pytestmark = pytest.mark.django_db(databases=["default", "owner"])

LEDGER_YEAR = 2000  # قيمة اختبار لا تمثل سنة تشغيل.


def _insert_entry_with_line(alias: str) -> tuple[int, int]:
    """إدخال خام لقيد متوازن: الإضافة مسموحة لأي دور. القيود الحقيقية من post_entry()."""
    user, period, account = minimal_books(alias, LEDGER_YEAR)
    with connections[alias].cursor() as cursor:
        cursor.execute(
            "INSERT INTO ledger_journalentry (fiscal_year_id, period_id, number, date,"
            " description, source, posted_by_id, posted_at, created_at, updated_at)"
            " VALUES (%s, %s, 1, %s, 'اختبار الحماية', 'JOURNAL', %s, now(), now(), now())"
            " RETURNING id",
            [period.fiscal_year_id, period.pk, period.start_date, user.pk],
        )
        entry_id = cursor.fetchone()[0]
        line_ids = []
        for line_no, debit, credit in ((1, Decimal("10.00"), 0), (2, 0, Decimal("10.00"))):
            cursor.execute(
                "INSERT INTO ledger_journalline (entry_id, line_no, date, account_id, debit,"
                " credit, description, created_at, updated_at)"
                " VALUES (%s, %s, %s, %s, %s, %s, '', now(), now()) RETURNING id",
                [entry_id, line_no, period.start_date, account.pk, debit, credit],
            )
            line_ids.append(cursor.fetchone()[0])
        return entry_id, line_ids[0]


def _expect_rejected(alias: str, statement: str, params, error) -> str:
    with (
        pytest.raises(error) as excinfo,
        transaction.atomic(using=alias),
        connections[alias].cursor() as cursor,
    ):
        cursor.execute(statement, params)
    return str(excinfo.value)


def test_R63_runtime_role_cannot_update_or_delete_journal_line():
    _, line_id = _insert_entry_with_line("default")
    for statement in (
        "UPDATE ledger_journalline SET debit = 99 WHERE id = %s",
        "DELETE FROM ledger_journalline WHERE id = %s",
    ):
        message = _expect_rejected("default", statement, [line_id], ProgrammingError)
        assert "permission denied" in message


def test_R63_runtime_role_cannot_update_or_delete_journal_entry():
    entry_id, _ = _insert_entry_with_line("default")
    for statement in (
        "UPDATE ledger_journalentry SET description = 'x' WHERE id = %s",
        "DELETE FROM ledger_journalentry WHERE id = %s",
    ):
        assert "permission denied" in _expect_rejected(
            "default", statement, [entry_id], ProgrammingError
        )


def test_R63_runtime_role_cannot_update_or_delete_audit_log():
    with transaction.atomic():
        log = audit.record(action="TEST", object_type="Test", object_id=1)
    for statement in (
        "UPDATE core_auditlog SET action = 'X' WHERE id = %s",
        "DELETE FROM core_auditlog WHERE id = %s",
    ):
        assert "permission denied" in _expect_rejected(
            "default", statement, [log.id], ProgrammingError
        )


def test_R63_owner_role_is_rejected_by_trigger():
    _, line_id = _insert_entry_with_line("owner")
    with transaction.atomic(using="owner"):
        log = audit.record(action="TEST", object_type="Test", object_id=1, using="owner")
    with connections["owner"].cursor() as cursor:
        cursor.execute("SELECT entry_id FROM ledger_journalline WHERE id = %s", [line_id])
        entry_id = cursor.fetchone()[0]
    cases = [
        ("UPDATE ledger_journalline SET debit = 99 WHERE id = %s", line_id),
        ("DELETE FROM ledger_journalline WHERE id = %s", line_id),
        ("UPDATE ledger_journalentry SET description = 'x' WHERE id = %s", entry_id),
        ("UPDATE core_auditlog SET action = 'X' WHERE id = %s", log.id),
        ("DELETE FROM core_auditlog WHERE id = %s", log.id),
    ]
    for statement, row_id in cases:
        message = _expect_rejected("owner", statement, [row_id], DatabaseError)
        assert "للإضافة فقط" in message


def test_R63_runtime_role_can_still_append():
    entry_id, line_id = _insert_entry_with_line("default")
    assert entry_id and line_id
