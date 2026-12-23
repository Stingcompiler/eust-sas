"""السجلات المساندة (القسمان 4.10 و16): عقود الإيجار وسجل الأصول الثابتة.

المستحق من الإيجار والتأمين المودَع ومطابقة الأصول تُحسب من العقد ومن سطور القيود، ولا تُخزَّن (R8).
"""

from django.conf import settings
from django.db import models
from django.db.models import F, Q

from core import time
from core.models import Timestamped

# ---------- عقود الإيجار (القسم 16.1، D31) ----------


class Premises(Timestamped):
    name = models.CharField(max_length=200, unique=True)
    location = models.CharField(max_length=200, blank=True, default="")

    class Meta:
        ordering = ["name"]


class LeaseStatus(models.TextChoices):
    PENDING_FM = "PENDING_FM", "بانتظار المدير المالي"
    ACTIVE = "ACTIVE", "سارٍ"
    ENDED = "ENDED", "منتهٍ"
    REJECTED = "REJECTED", "مرفوض"


class Lease(Timestamped):
    """عقد كما وُقّع. تغيير الإيجار أو المدة بعقد جديد يُلغي هذا (`supersedes`)، لا بتعديله."""

    tenant = models.ForeignKey("accounts.Payee", on_delete=models.PROTECT, related_name="leases")
    premises = models.ForeignKey(Premises, on_delete=models.PROTECT, related_name="leases")
    monthly_rent = models.DecimalField(max_digits=18, decimal_places=2)
    start_date = models.DateField()
    end_date = models.DateField()
    # يوم استحقاق الإيجار من كل شهر. في شهر أقصر منه: آخر يوم فيه.
    due_day = models.PositiveSmallIntegerField()
    deposit_amount = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    attachment = models.OneToOneField("core.Attachment", on_delete=models.PROTECT, related_name="+")
    status = models.CharField(
        max_length=12, choices=LeaseStatus.choices, default=LeaseStatus.PENDING_FM
    )
    supersedes = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="successors"
    )
    # آخر يوم سرى فيه عقد أُلغي بعقد بعده. فارغ: يسري إلى نهايته.
    ended_on = models.DateField(null=True, blank=True)
    entered_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    # المدير المالي الذي أكّد العقد أو رفضه.
    confirmed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    confirmed_at = models.DateTimeField(null=True, blank=True)
    rejection_reason = models.TextField(blank=True, default="")

    class Meta:
        ordering = ["-id"]
        constraints = [
            models.CheckConstraint(
                condition=Q(monthly_rent__gt=0, deposit_amount__gte=0), name="lease_amounts_valid"
            ),
            models.CheckConstraint(
                condition=Q(end_date__gt=F("start_date")), name="lease_dates_ordered"
            ),
            models.CheckConstraint(
                condition=Q(due_day__gte=1, due_day__lte=31), name="lease_due_day_valid"
            ),
            models.CheckConstraint(
                condition=Q(status="PENDING_FM", confirmed_by__isnull=True)
                | ~Q(status="PENDING_FM") & Q(confirmed_by__isnull=False),
                name="lease_confirmed_by_fm",
            ),
            # عقد يُلغيه عقد واحد قائم.
            models.UniqueConstraint(
                fields=["supersedes"],
                condition=Q(supersedes__isnull=False) & ~Q(status="REJECTED"),
                name="lease_single_successor",
            ),
        ]
        indexes = [models.Index(fields=["status", "end_date"], name="lease_status_end_idx")]

    @property
    def last_day(self):
        """آخر يوم يسري فيه العقد: نهايته، أو ما قبل بداية العقد الذي ألغاه."""
        return self.ended_on if self.ended_on is not None else self.end_date

    def __str__(self) -> str:
        return f"{self.tenant.root.name}، {self.premises.name}"


class LeaseNotice(models.Model):
    """إشعار أُرسل عن العقد: لا يُكرَّر كل يوم (القسم 16.1)."""

    class Kind(models.TextChoices):
        ENDING = "ENDING", "قرب نهاية العقد"
        LATE = "LATE", "تأخر شهر"

    lease = models.ForeignKey(Lease, on_delete=models.CASCADE, related_name="notices")
    kind = models.CharField(max_length=8, choices=Kind.choices)
    # في `LATE`: أول يوم في الشهر المتأخر.
    rent_month = models.DateField(null=True, blank=True)
    sent_at = models.DateTimeField(default=time.now)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["lease", "kind", "rent_month"],
                nulls_distinct=False,
                name="leasenotice_once",
            )
        ]


# ---------- الأصول الثابتة (القسم 16.2، D32) ----------


class AssetStatus(models.TextChoices):
    PENDING = "PENDING", "بانتظار ترحيل الشراء"
    IN_USE = "IN_USE", "في الاستخدام"
    DAMAGED = "DAMAGED", "تالف"
    DISPOSED = "DISPOSED", "مستبعد"
    RETURNED = "RETURNED", "أُعيد للمورّد"


# ما يدخل فحص المطابقة (I7). المستبعد يبقى فيه: استبعاده بلا أثر محاسبي في هذا الإصدار.
OUT_OF_BOOKS = (AssetStatus.PENDING, AssetStatus.RETURNED)


class FixedAsset(Timestamped):
    """بطاقة أصل. تُنشأ `PENDING` مع مسودة سندها، وتسري بترحيله، وتتبع سطره (R40)."""

    description = models.CharField(max_length=300)
    account = models.ForeignKey("accounts.Account", on_delete=models.PROTECT, related_name="+")
    location = models.CharField(max_length=200, blank=True, default="")
    # المسؤول عنه، نصاً.
    keeper = models.CharField(max_length=200, blank=True, default="")
    # يوم الصرف. لبطاقات الافتتاح: كما كُتب معها، وقد لا يُعرف.
    acquired_on = models.DateField(null=True, blank=True)
    cost = models.DecimalField(max_digits=18, decimal_places=2)
    serial_no = models.CharField(max_length=100, blank=True, default="")
    # حذف سطر المسودة يحذف بطاقاته. سطر رُحّل لا يُحذف: عليه سطور قيد.
    voucher_line = models.ForeignKey(
        "vouchers.VoucherLine", on_delete=models.CASCADE, related_name="assets"
    )
    status = models.CharField(
        max_length=8, choices=AssetStatus.choices, default=AssetStatus.PENDING
    )
    disposal_decision = models.OneToOneField(
        "core.Attachment", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )

    class Meta:
        ordering = ["id"]
        constraints = [
            models.CheckConstraint(condition=Q(cost__gt=0), name="fixedasset_cost_positive"),
            models.CheckConstraint(
                condition=~Q(status="DISPOSED") | Q(disposal_decision__isnull=False),
                name="fixedasset_disposal_has_decision",
            ),
        ]
        indexes = [models.Index(fields=["account", "status"], name="fixedasset_match_idx")]


class AssetChange(models.Model):
    """تغيير الموقع أو المسؤول أو الحالة بتاريخه (القسم 16.2). لا يُعدَّل ولا يُحذف."""

    asset = models.ForeignKey(FixedAsset, on_delete=models.PROTECT, related_name="changes")
    changed_on = models.DateField()
    from_location = models.CharField(max_length=200, blank=True, default="")
    to_location = models.CharField(max_length=200, blank=True, default="")
    from_keeper = models.CharField(max_length=200, blank=True, default="")
    to_keeper = models.CharField(max_length=200, blank=True, default="")
    from_status = models.CharField(max_length=8, choices=AssetStatus.choices)
    to_status = models.CharField(max_length=8, choices=AssetStatus.choices)
    note = models.CharField(max_length=500, blank=True, default="")
    recorded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    recorded_at = models.DateTimeField(default=time.now)

    class Meta:
        ordering = ["-changed_on", "-id"]


class RecoveryKind(models.TextChoices):
    RETURN = "RETURN", "أُعيد للمورّد"
    PRICE_REDUCTION = "PRICE_REDUCTION", "بقي واستُرد جزء من ثمنه"


class AssetRecovery(models.Model):
    """حصة بطاقة أصل في طلب استرداد (القسم 14.3، D43). للبطاقة سجل مرحَّل واحد على الأكثر."""

    request = models.ForeignKey(
        "vouchers.ReversalRequest", on_delete=models.CASCADE, related_name="asset_recoveries"
    )
    voucher_line = models.ForeignKey(
        "vouchers.VoucherLine", on_delete=models.PROTECT, related_name="asset_recoveries"
    )
    asset = models.ForeignKey(FixedAsset, on_delete=models.PROTECT, related_name="recoveries")
    kind = models.CharField(max_length=16, choices=RecoveryKind.choices)
    # في `RETURN`: تكلفة البطاقة كاملة.
    amount = models.DecimalField(max_digits=18, decimal_places=2)
    # يُملأ عند الترحيل.
    journal_entry = models.ForeignKey(
        "ledger.JournalEntry", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )

    class Meta:
        ordering = ["id"]
        constraints = [
            models.CheckConstraint(condition=Q(amount__gt=0), name="assetrecovery_amount_positive"),
            models.UniqueConstraint(
                fields=["request", "asset"], name="assetrecovery_once_in_request"
            ),
            models.UniqueConstraint(
                fields=["asset"],
                condition=Q(journal_entry__isnull=False),
                name="assetrecovery_single_posted",
            ),
        ]
