"""حقول محرك القيود (القسم 4.3): السنة والفترة والرقم والمرحِّل، والمستفيد والبند والعملة ومرجع العكس.

كُتب بيدٍ: الحقول الإلزامية تُضاف بلا قيمة افتراضية، فينجح الترحيل على جدولين فارغين وحدهما.
الجدولان للإضافة فقط (0002)، فلا سبيل لتعبئة صفوف قديمة، والفحص الأول يقول ذلك بوضوح.
"""

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models
from django.db.models import F, Func, Q


def require_empty(apps, schema_editor):
    for name in ("JournalEntry", "JournalLine"):
        if apps.get_model("ledger", name).objects.using(schema_editor.connection.alias).exists():
            raise RuntimeError(
                f"جدول {name} فيه صفوف من قبل محرك القيود. الجدول للإضافة فقط فلا تُعبأ حقوله الجديدة."
            )


class Migration(migrations.Migration):
    dependencies = [
        ("ledger", "0004_freeze_account_with_entries"),
        ("accounts", "0002_tree_structure_trigger"),
        ("budgets", "0001_initial"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.RunPython(require_empty, migrations.RunPython.noop),
        migrations.CreateModel(
            name="Sequence",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                ("key", models.CharField(max_length=32, unique=True)),
                ("last_value", models.PositiveIntegerField(default=0)),
            ],
        ),
        # ---------- القيد ----------
        migrations.AlterField(
            model_name="journalentry", name="number", field=models.PositiveIntegerField()
        ),
        migrations.AlterField(
            model_name="journalentry", name="posted_at", field=models.DateTimeField()
        ),
        migrations.AddField(
            model_name="journalentry",
            name="fiscal_year",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.PROTECT,
                related_name="entries",
                to="accounts.fiscalyear",
            ),
        ),
        migrations.AddField(
            model_name="journalentry",
            name="period",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.PROTECT,
                related_name="entries",
                to="accounts.period",
            ),
        ),
        migrations.AddField(
            model_name="journalentry",
            name="posted_by",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.PROTECT,
                related_name="+",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.AddField(
            model_name="journalentry",
            name="txid",
            field=models.BigIntegerField(db_default=Func(function="txid_current"), editable=False),
        ),
        migrations.AddConstraint(
            model_name="journalentry",
            constraint=models.UniqueConstraint(
                fields=("fiscal_year", "number"), name="journalentry_number_unique_in_year"
            ),
        ),
        migrations.AddConstraint(
            model_name="journalentry",
            constraint=models.CheckConstraint(
                condition=Q(number__gte=1), name="journalentry_number_positive"
            ),
        ),
        migrations.AddIndex(
            model_name="journalentry",
            index=models.Index(fields=["date", "number"], name="jentry_date_number_idx"),
        ),
        # ---------- السطر ----------
        migrations.AlterField(
            model_name="journalline",
            name="account",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.PROTECT,
                related_name="journal_lines",
                to="accounts.account",
            ),
        ),
        migrations.AddField(model_name="journalline", name="date", field=models.DateField()),
        migrations.AddField(
            model_name="journalline",
            name="payee",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="journal_lines",
                to="accounts.payee",
            ),
        ),
        migrations.AddField(
            model_name="journalline",
            name="fc_amount",
            field=models.DecimalField(blank=True, decimal_places=2, max_digits=18, null=True),
        ),
        migrations.AddField(
            model_name="journalline",
            name="fx_rate",
            field=models.DecimalField(blank=True, decimal_places=6, max_digits=18, null=True),
        ),
        migrations.AddField(
            model_name="journalline",
            name="budget_item",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="journal_lines",
                to="budgets.budgetitem",
            ),
        ),
        migrations.AddField(
            model_name="journalline",
            name="reverses_line",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="reversed_by",
                to="ledger.journalline",
            ),
        ),
        migrations.AddConstraint(
            model_name="journalline",
            constraint=models.UniqueConstraint(
                fields=("entry", "line_no"), name="journalline_no_unique"
            ),
        ),
        migrations.AddConstraint(
            model_name="journalline",
            constraint=models.CheckConstraint(
                condition=Q(debit__gt=0, credit=0) | Q(debit=0, credit__gt=0),
                name="journalline_one_side_positive",
            ),
        ),
        migrations.AddConstraint(
            model_name="journalline",
            constraint=models.CheckConstraint(
                condition=Q(fc_amount__isnull=True, fx_rate__isnull=True)
                | Q(fc_amount__gte=0, fx_rate__gt=0),
                name="journalline_fc_fields_together",
            ),
        ),
        migrations.AddConstraint(
            model_name="journalline",
            constraint=models.CheckConstraint(
                condition=Q(reverses_line__isnull=True) | ~Q(reverses_line=F("id")),
                name="journalline_not_reversing_itself",
            ),
        ),
        migrations.AddIndex(
            model_name="journalline",
            index=models.Index(fields=["account", "date"], name="jline_account_date_idx"),
        ),
        migrations.AddIndex(
            model_name="journalline",
            index=models.Index(fields=["payee", "account"], name="jline_payee_account_idx"),
        ),
    ]
