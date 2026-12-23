"""خطوات الاعتماد للإضافة فقط: التوقيع لا يُعدَّل ولا يُحذف، لأي كاتب ومن أي دور."""

from django.db import migrations

from core.db_protection import protect_table

forward, backward = protect_table("workflow_approvalstep")


class Migration(migrations.Migration):
    dependencies = [("workflow", "0001_initial"), ("core", "0002_protect_auditlog")]

    operations = [migrations.RunPython(forward, backward)]
