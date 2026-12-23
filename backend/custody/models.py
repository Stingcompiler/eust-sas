"""العهد (القسم 4.8): الأمين وحدوده، الجرد المفاجئ، وقرار مسار التسوية.

رصيد العهدة هو رصيد الأمين في دفتر الأستاذ، ولا يُخزَّن هنا (R8).
"""

from django.conf import settings
from django.db import models
from django.db.models import F, Q

from core import time
from core.models import CustodySettlementPath, RequestStatus, Timestamped


class Custodian(Timestamped):
    """أمين عهدة. سقفه أثر لصرف سند عهدة وحده، وحدّ العملية وبنودها لحامل `MANAGE_CUSTODY_LIMITS`."""

    payee = models.OneToOneField(
        "accounts.Payee", on_delete=models.PROTECT, related_name="custodian"
    )
    account = models.ForeignKey("accounts.Account", on_delete=models.PROTECT, related_name="+")
    ceiling = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    per_txn_limit = models.DecimalField(max_digits=18, decimal_places=2)
    allowed_items = models.ManyToManyField("budgets.BudgetItem", related_name="+")
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["id"]
        constraints = [
            models.CheckConstraint(
                condition=Q(ceiling__gte=0, per_txn_limit__gt=0), name="custodian_limits_valid"
            ),
            # لكل أمين حسابه. من انتهت عهدته يترك الحساب لمن بعده، ورصيد كل منهما باسمه.
            models.UniqueConstraint(
                fields=["account"], condition=Q(is_active=True), name="custodian_one_per_account"
            ),
        ]

    @property
    def name(self) -> str:
        return self.payee.name


class CustodyCount(models.Model):
    """جرد مفاجئ كما سجّله المراجع الداخلي: لا يُعدَّل ولا يُحذف، والتصحيح بجرد جديد."""

    custodian = models.ForeignKey(Custodian, on_delete=models.PROTECT, related_name="counts")
    counted_at = models.DateTimeField(default=time.now)
    cash_counted = models.DecimalField(max_digits=18, decimal_places=2)
    # فواتير بيد الأمين لم تُسوَّ بعد.
    receipts_total = models.DecimalField(max_digits=18, decimal_places=2)
    # رصيد العهدة في الدفاتر لحظة الجرد.
    expected = models.DecimalField(max_digits=18, decimal_places=2)
    # موجب: زيادة عند الأمين. سالب: نقص.
    difference = models.DecimalField(max_digits=18, decimal_places=2)
    note = models.TextField(blank=True, default="")
    counted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )

    class Meta:
        ordering = ["-counted_at", "-id"]
        constraints = [
            models.CheckConstraint(
                condition=Q(cash_counted__gte=0, receipts_total__gte=0)
                & Q(difference=F("cash_counted") + F("receipts_total") - F("expected")),
                name="custodycount_difference_consistent",
            )
        ]


class PathDecision(Timestamped):
    """مسار التسوية والاستعاضة (القسم 11): يختاره الوكيل، ولا يسري إلا بتأكيد العميد."""

    chosen_path = models.CharField(max_length=8, choices=CustodySettlementPath.choices)
    status = models.CharField(
        max_length=16,
        choices=[choice for choice in RequestStatus.choices if choice[0] != RequestStatus.REVOKED],
        default=RequestStatus.PENDING_DEAN,
    )
    note = models.TextField(blank=True, default="")
    decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    # من بتّ في القرار: العميد أو نائبه، بالتأكيد أو بالرفض.
    confirmed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    confirmed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["status"],
                condition=Q(status="PENDING_DEAN"),
                name="pathdecision_one_pending",
            )
        ]
