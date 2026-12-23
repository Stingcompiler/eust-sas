from django.db import migrations


def backfill(apps, schema_editor):
    """R56: سطور السندات المرحَّلة قبل هذه المرحلة تعرف سطر قيدها: هو الأصل وهو الحامل.

    سطر تتحمله الكلية له سطران في القيد: مصروفه (المدين) هو الذي يحمل المبلغ.
    """
    JournalLine = apps.get_model("ledger", "JournalLine")
    VoucherLine = apps.get_model("vouchers", "VoucherLine")
    carrying = {}
    rows = (
        JournalLine.objects.filter(voucher_line__isnull=False)
        .exclude(entry__source="REVERSAL")
        .order_by("entry_id", "line_no")
        .values_list("pk", "voucher_line_id", "debit")
    )
    for pk, line_id, debit in rows.iterator():
        if line_id not in carrying or debit:
            carrying[line_id] = pk
    for line_id, pk in carrying.items():
        VoucherLine.objects.filter(pk=line_id, origin_line__isnull=True).update(
            origin_line_id=pk, bearing_line_id=pk
        )


class Migration(migrations.Migration):
    dependencies = [
        ("vouchers", "0006_reversal_fc_tracking"),
        ("ledger", "0007_voucher_links"),
    ]

    operations = [migrations.RunPython(backfill, migrations.RunPython.noop)]
