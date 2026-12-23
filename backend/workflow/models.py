"""خطوات الاعتماد (القسم 4.4). للإضافة فقط: الخطوة لا تُعدَّل ولا تُحذف (الترحيل 0002)."""

from django.conf import settings
from django.db import models

from workflow.paths import Action, Station


class ApprovalStep(models.Model):
    voucher = models.ForeignKey("vouchers.Voucher", on_delete=models.PROTECT, related_name="steps")
    # النسخة التي نُفّذت عليها الخطوة، وكل نسخة سابقة تُعرض بخطواتها (R48).
    version = models.PositiveIntegerField()
    station = models.CharField(max_length=20, choices=Station.choices)
    # الموقّع الفعلي. نائب ضمن إنابة يُسجَّل هو، والإنابة في `acting_for` (القسم 17.3).
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    acting_for = models.ForeignKey(
        "core.Delegation", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    action = models.CharField(max_length=8, choices=Action.choices)
    # فحص الموازنة عند المراجع (المرحلة 6): السنة التي فُحص عليها، والتوزيع الذي اعتمده.
    fiscal_year = models.ForeignKey(
        "accounts.FiscalYear", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    budget_distribution = models.JSONField(null=True, blank=True)
    reason = models.TextField(blank=True, default="")
    # القسم 8.5: سند صُرف ورقياً ثم أُدخل. تاريخ توقيع هذه المحطة على الورق، تؤكده هي.
    paper_signed_on = models.DateField(null=True, blank=True)
    at = models.DateTimeField()

    class Meta:
        indexes = [models.Index(fields=["voucher", "version", "id"], name="step_voucher_ver_idx")]
        ordering = ["id"]
