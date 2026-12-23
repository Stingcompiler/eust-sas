"""القيود للإضافة فقط (R6، R63): لا UPDATE ولا DELETE لدور التشغيل، ومحفّز يرفضهما من أي دور.

محفّز التوازن المؤجَّل (R1) يُكتب مع محرك القيود في المرحلة 3.
"""

from django.db import migrations

from core.db_protection import protect_table

entry_forward, entry_backward = protect_table("ledger_journalentry")
line_forward, line_backward = protect_table("ledger_journalline")


class Migration(migrations.Migration):
    dependencies = [("ledger", "0001_initial"), ("core", "0002_protect_auditlog")]

    operations = [
        migrations.RunPython(entry_forward, entry_backward),
        migrations.RunPython(line_forward, line_backward),
    ]
