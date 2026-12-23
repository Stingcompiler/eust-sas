import core.time
import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    initial = True

    dependencies = [
        ("core", "0001_initial"),
    ]

    operations = [
        migrations.CreateModel(
            name='JournalEntry',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('created_at', models.DateTimeField(default=core.time.now, editable=False)),
                ('updated_at', models.DateTimeField(default=core.time.now)),
                ('number', models.PositiveIntegerField(blank=True, null=True)),
                ('date', models.DateField()),
                ('description', models.TextField()),
                ('source', models.CharField(choices=[('PAYMENT', 'Payment'), ('PAYROLL', 'Payroll'), ('RECEIPT', 'Receipt'), ('TRANSFER', 'Transfer'), ('ADVANCE', 'Advance'), ('CUSTODY_ISSUE', 'Custody Issue'), ('CUSTODY_SETTLEMENT', 'Custody Settlement'), ('BANK_CHARGE', 'Bank Charge'), ('FC_CONVERSION', 'Fc Conversion'), ('FC_RECOGNITION', 'Fc Recognition'), ('JOURNAL', 'Journal'), ('OPENING', 'Opening'), ('CLOSING', 'Closing'), ('REVERSAL', 'Reversal'), ('RESERVE_EARMARK', 'Reserve Earmark'), ('RESERVE_RELEASE', 'Reserve Release')], max_length=24)),
                ('posted_at', models.DateTimeField(blank=True, null=True)),
                ('reverses', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='reversed_by', to='ledger.journalentry')),
            ],
            options={
                'abstract': False,
            },
        ),
        migrations.CreateModel(
            name='JournalLine',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('created_at', models.DateTimeField(default=core.time.now, editable=False)),
                ('updated_at', models.DateTimeField(default=core.time.now)),
                ('line_no', models.PositiveIntegerField()),
                ('debit', models.DecimalField(decimal_places=2, default=0, max_digits=18)),
                ('credit', models.DecimalField(decimal_places=2, default=0, max_digits=18)),
                ('description', models.TextField(blank=True, default='')),
                ('entry', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='lines', to='ledger.journalentry')),
            ],
            options={
                'abstract': False,
            },
        ),
    ]
