"""سجل التدقيق للإضافة فقط (R15، R63)، وجدول الذاكرة المؤقتة لتحديد معدل الدخول."""

from django.core.management import call_command
from django.db import migrations

from core.db_protection import protect_table

forward, backward = protect_table("core_auditlog")


def create_cache_table(apps, schema_editor):
    call_command("createcachetable", database=schema_editor.connection.alias, verbosity=0)


class Migration(migrations.Migration):
    dependencies = [("core", "0001_initial")]

    operations = [
        migrations.RunPython(forward, backward),
        migrations.RunPython(create_cache_table, migrations.RunPython.noop),
    ]
