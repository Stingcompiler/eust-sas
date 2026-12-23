"""نسخ السندات للإضافة فقط (R48): ما اعتُمد يبقى كما اعتُمد، لأي كاتب ومن أي دور."""

from django.db import migrations

from core.db_protection import protect_table

forward, backward = protect_table("vouchers_voucherversion")


class Migration(migrations.Migration):
    dependencies = [("vouchers", "0001_initial"), ("core", "0002_protect_auditlog")]

    operations = [migrations.RunPython(forward, backward)]
