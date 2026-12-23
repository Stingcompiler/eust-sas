from django.core.management.base import BaseCommand, CommandError
from django.db import connection

from core.db_protection import PROTECTED_TABLES


class Command(BaseCommand):
    help = "يرفض تشغيل التطبيق بدور أقوى من دور التشغيل (D45، R63). يسبق gunicorn في الإنتاج."

    def handle(self, *args, **options):
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT current_user, rolsuper OR rolcreaterole OR rolcreatedb OR rolbypassrls,"
                " EXISTS (SELECT FROM pg_tables WHERE schemaname = 'public'"
                "         AND tableowner = current_user)"
                " FROM pg_roles WHERE rolname = current_user"
            )
            role, privileged, owns = cursor.fetchone()
            cursor.execute(
                "SELECT count(*) FROM unnest(%s::text[]) AS t"
                " WHERE has_table_privilege(t, 'UPDATE') OR has_table_privilege(t, 'DELETE')"
                " OR has_table_privilege(t, 'TRUNCATE')",
                [list(PROTECTED_TABLES)],
            )
            writable = cursor.fetchone()[0]
        if privileged or owns or writable:
            raise CommandError(
                f"التطبيق متصل بالدور {role}، وهو أقوى من دور التشغيل. "
                "اضبط DATABASE_URL على الدور app_rw (docs/DEPLOY.md)."
            )
        self.stdout.write(f"دور التشغيل {role} محدود كما يجب.")
