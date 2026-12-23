"""حماية الدفاتر وسجل التدقيق في قاعدة البيانات نفسها (D45، R63).

تُستدعى من الترحيلات، باتصال المالك. اسم دور التشغيل من إعداد الاتصال الافتراضي.
"""

from django.conf import settings
from psycopg import sql

PROTECTED_TABLES = (
    "ledger_journalentry",
    "ledger_journalline",
    "core_auditlog",
    "vouchers_voucherversion",
    "workflow_approvalstep",
)


def runtime_role() -> str:
    return settings.DATABASES["default"]["USER"]


def _execute(schema_editor, statement) -> None:
    with schema_editor.connection.cursor() as cursor:
        cursor.execute(statement)


def grant_runtime_defaults(apps, schema_editor) -> None:
    """دور التشغيل يقرأ ويكتب ما ينشئه المالك، إلا ما يُسحب منه صراحةً بعدها."""
    role = sql.Identifier(runtime_role())
    for template in (
        "GRANT USAGE ON SCHEMA public TO {role}",
        "GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {role}",
        "GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO {role}",
        "ALTER DEFAULT PRIVILEGES IN SCHEMA public "
        "GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO {role}",
        "ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT USAGE, SELECT ON SEQUENCES TO {role}",
    ):
        _execute(schema_editor, sql.SQL(template).format(role=role))


REJECT_FUNCTION = """
CREATE OR REPLACE FUNCTION app_reject_modification() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'الجدول % للإضافة فقط: لا يُعدَّل ولا يُحذف منه سطر.', TG_TABLE_NAME
        USING ERRCODE = 'insufficient_privilege';
END;
$$;
"""


def protect_table(table: str):
    """يعيد دالة ترحيل تسحب التعديل والحذف من دور التشغيل وتضع محفّز الرفض."""

    def forward(apps, schema_editor) -> None:
        _execute(schema_editor, REJECT_FUNCTION)
        ident = sql.Identifier(table)
        _execute(
            schema_editor,
            sql.SQL("REVOKE UPDATE, DELETE, TRUNCATE ON {t} FROM {r}").format(
                t=ident, r=sql.Identifier(runtime_role())
            ),
        )
        trigger = sql.Identifier(f"{table}_append_only")
        _execute(
            schema_editor, sql.SQL("DROP TRIGGER IF EXISTS {g} ON {t}").format(g=trigger, t=ident)
        )
        _execute(
            schema_editor,
            sql.SQL(
                "CREATE TRIGGER {g} BEFORE UPDATE OR DELETE ON {t} "
                "FOR EACH ROW EXECUTE FUNCTION app_reject_modification()"
            ).format(g=trigger, t=ident),
        )

    def backward(apps, schema_editor) -> None:
        ident = sql.Identifier(table)
        _execute(
            schema_editor,
            sql.SQL("DROP TRIGGER IF EXISTS {g} ON {t}").format(
                g=sql.Identifier(f"{table}_append_only"), t=ident
            ),
        )

    return forward, backward
