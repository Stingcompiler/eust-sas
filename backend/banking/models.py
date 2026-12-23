"""مطابقة البنك (القسمان 4.9 و14.1): مطابقة لكل حساب بنك ولكل شهر، وسطور القيود التي ظهرت في كشفه.

الأرصدة والفرق والبنود المعلّقة تُحسب من سطور القيود لحظة السؤال (R8)، ولا يُخزَّن منها شيء.
"""

from django.conf import settings
from django.db import models
from django.db.models import Q

from core.models import Timestamped


class ReconciliationStatus(models.TextChoices):
    DRAFT = "DRAFT", "مسودة"
    APPROVED = "APPROVED", "معتمدة"


class BankReconciliation(Timestamped):
    account = models.ForeignKey(
        "accounts.Account", on_delete=models.PROTECT, related_name="reconciliations"
    )
    period = models.ForeignKey("accounts.Period", on_delete=models.PROTECT, related_name="+")
    statement_balance = models.DecimalField(max_digits=18, decimal_places=2, null=True, blank=True)
    statement_file = models.ForeignKey(
        "core.Attachment", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    status = models.CharField(
        max_length=8, choices=ReconciliationStatus.choices, default=ReconciliationStatus.DRAFT
    )
    # تزيد مع كل تعديل واعتماد وإعادة فتح: ما رآه المستخدم هو ما يعتمده.
    version = models.PositiveIntegerField(default=1)
    prepared_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    approved_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["account__code", "period__start_date"]
        constraints = [
            models.UniqueConstraint(fields=["account", "period"], name="reconciliation_unique"),
            # R41: المعتمدة برصيد كشفها وكشفها ومن اعتمدها.
            models.CheckConstraint(
                condition=Q(status="DRAFT", approved_by__isnull=True, approved_at__isnull=True)
                | Q(
                    status="APPROVED",
                    approved_by__isnull=False,
                    approved_at__isnull=False,
                    statement_balance__isnull=False,
                    statement_file__isnull=False,
                ),
                name="reconciliation_approved_complete",
            ),
        ]


class ReconciledLine(models.Model):
    """سطر قيد ظهر في كشف هذا الشهر. السطر يظهر في كشف واحد، وما لم يظهر بعد معلَّق بلا صف."""

    reconciliation = models.ForeignKey(
        BankReconciliation, on_delete=models.CASCADE, related_name="lines"
    )
    journal_line = models.OneToOneField(
        "ledger.JournalLine", on_delete=models.PROTECT, related_name="reconciled"
    )
    cleared = models.BooleanField(default=True)

    class Meta:
        ordering = ["id"]
        constraints = [
            # الصف علامة الظهور نفسها: إزالتها حذفه.
            models.CheckConstraint(condition=Q(cleared=True), name="reconciledline_cleared"),
        ]
