import django.db.models.deletion
from django.db import migrations, models
from django.db.models import Q


def record_standing_exemptions(apps, schema_editor):
    """موازنة اعتُمدت قبل هذه القاعدة: يُسجَّل إعفاء ما هو معفى اليوم وليس في خريطتها.

    من علامة الإعفاء على الحساب، لا من غياب صفّه عن الخريطة وحده. حساب أُعيد ربطه قبل القاعدة
    ودخل الخريطة يبقى بربطه.

    باتصال الترحيل نفسه: الجدول أُنشئ في معاملته ولم يُثبَّت، فلا يراه اتصال آخر.
    """
    db = schema_editor.connection.alias
    Account = apps.get_model("accounts", "Account")
    Budget = apps.get_model("budgets", "Budget")
    Exempt = apps.get_model("budgets", "BudgetExemptAccount")
    exempt = Account.objects.using(db).filter(
        Q(type="EXPENSE") | Q(kind="FIXED_ASSET"), is_postable=True, budget_exempt=True
    )
    for budget in Budget.objects.using(db).filter(status="APPROVED"):
        mapped = budget.account_map.values("account_id")
        Exempt.objects.using(db).bulk_create(
            Exempt(budget=budget, account_id=pk)
            for pk in exempt.exclude(pk__in=mapped).values_list("pk", flat=True)
        )


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0003_payee_merge"),
        ("budgets", "0002_budget_commitments_reserve"),
    ]

    operations = [
        migrations.CreateModel(
            name="BudgetExemptAccount",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                (
                    "account",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to="accounts.account",
                    ),
                ),
                (
                    "budget",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="exempt_accounts",
                        to="budgets.budget",
                    ),
                ),
            ],
            options={
                "constraints": [
                    models.UniqueConstraint(
                        fields=("budget", "account"), name="budgetexempt_account_unique"
                    )
                ],
            },
        ),
        migrations.RunPython(record_standing_exemptions, migrations.RunPython.noop),
    ]
