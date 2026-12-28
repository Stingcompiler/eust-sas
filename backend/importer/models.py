"""البيانات التاريخية (القسم 19.2، D34): ما صُرف في سنوات سابقة، للمقارنة وحدها.

لا شيء هنا يدخل الدفاتر (R50): لا قيد ولا رصيد ولا فعلي موازنة. لا خدمة في هذا التطبيق تستدعي
`ledger.services`، ولا شيء في الدفاتر يقرأ من هذه الجداول.
"""

from django.conf import settings
from django.db import models
from django.db.models import Q

from core.models import Timestamped


class BatchStatus(models.TextChoices):
    UPLOADED = "UPLOADED", "رُفع ولم يُحلَّل"
    PARSED = "PARSED", "حُلِّل"
    IN_REVIEW = "IN_REVIEW", "قيد المراجعة"
    PUBLISHED = "PUBLISHED", "منشور"
    WITHDRAWN = "WITHDRAWN", "مسحوب"


# ما يُراجَع ويُعدَّل. المنشور يُسحب أولاً.
EDITABLE = (BatchStatus.PARSED, BatchStatus.IN_REVIEW, BatchStatus.WITHDRAWN)
# ما يُحلَّل من جديد: دفعة لم تُنشر قط.
PARSABLE = (BatchStatus.UPLOADED, BatchStatus.PARSED, BatchStatus.IN_REVIEW)


class ImportBatch(Timestamped):
    file = models.OneToOneField("core.Attachment", on_delete=models.PROTECT, related_name="+")
    # سنة البيانات، من خلايا التاريخ نفسها. فارغة حتى التحليل.
    year = models.PositiveSmallIntegerField(null=True, blank=True)
    status = models.CharField(
        max_length=10, choices=BatchStatus.choices, default=BatchStatus.UPLOADED
    )
    # ما حدده المستخدم في المعاينة: الأوراق وصف العناوين والأعمدة.
    layout = models.JSONField(default=list, blank=True)
    parse_report = models.JSONField(default=dict, blank=True)
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    published_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    published_at = models.DateTimeField(null=True, blank=True)
    withdrawn_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    withdrawn_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-id"]
        constraints = [
            models.CheckConstraint(
                condition=Q(status="UPLOADED") | Q(year__isnull=False),
                name="importbatch_parsed_has_year",
            ),
            models.CheckConstraint(
                condition=~Q(status="PUBLISHED")
                | Q(published_by__isnull=False, published_at__isnull=False),
                name="importbatch_published_signed",
            ),
        ]


class Flag(models.TextChoices):
    MISSING_DESCRIPTION = "MISSING_DESCRIPTION", "بلا بيان"
    DATE_SWAPPED = "DATE_SWAPPED", "تاريخ مقلوب صُحِّح"
    DATE_INFERRED = "DATE_INFERRED", "تاريخ من صف سابق"
    DATE_SUSPECT = "DATE_SUSPECT", "تاريخ مشكوك فيه"
    UNMAPPED_COLUMN = "UNMAPPED_COLUMN", "عمود بلا حساب"


class WrittenState(models.TextChoices):
    """خلية الإجمالي المكتوب في الورقة. ما لم يُقرأ لا يُقارن، فلا يُقال إنه مطابق."""

    READ = "READ", "مقروء"
    MISSING = "MISSING", "غير مكتوب"
    UNREADABLE = "UNREADABLE", "لا يُقرأ"
    # تقرير حُفظ قبل فصل المكتوب عن مجموع الأعمدة: فرقه لا يُعتمد عليه.
    NOT_COMPARED = "NOT_COMPARED", "لم يُقارن"


DATE_FLAGS = frozenset({Flag.DATE_SWAPPED, Flag.DATE_INFERRED, Flag.DATE_SUSPECT})


class EntryStatus(models.TextChoices):
    NEEDS_REVIEW = "NEEDS_REVIEW", "تحتاج مراجعة"
    READY = "READY", "جاهزة"
    SKIPPED = "SKIPPED", "مستبعدة"


class HistoricalEntry(Timestamped):
    """خلية مبلغ واحدة من الملف. `raw_*` كما كُتبت، والباقي ما صححته المراجعة."""

    batch = models.ForeignKey(ImportBatch, on_delete=models.CASCADE, related_name="entries")
    sheet_name = models.CharField(max_length=64)
    row_no = models.PositiveIntegerField()
    column_header = models.CharField(max_length=200)
    # العنوان مطبَّعاً: به يُربط العمود بحسابه.
    column_key = models.CharField(max_length=200)
    raw_date = models.CharField(max_length=64, blank=True, default="")
    date = models.DateField(null=True, blank=True)
    # السالب مردود كُتب في الملف سالباً.
    amount = models.DecimalField(max_digits=18, decimal_places=2)
    raw_description = models.TextField(blank=True, default="")
    description = models.TextField(blank=True, default="")
    account = models.ForeignKey(
        "accounts.Account", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    budget_item = models.ForeignKey(
        "budgets.BudgetItem", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    flags = models.JSONField(default=list, blank=True)
    status = models.CharField(
        max_length=12, choices=EntryStatus.choices, default=EntryStatus.NEEDS_REVIEW
    )
    document = models.ForeignKey(
        "ocr.OcrDocument", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )

    class Meta:
        ordering = ["id"]
        indexes = [
            models.Index(fields=["batch", "status"]),
            models.Index(fields=["batch", "column_key"]),
        ]
        constraints = [
            models.CheckConstraint(
                condition=~Q(status="READY") | Q(date__isnull=False),
                name="historicalentry_ready_has_date",
            ),
        ]


class ColumnMapping(Timestamped):
    """عنوان عمود وحسابه. يبدأ فارغاً، ويُحفظ الربط من أول استيراد لما بعده."""

    normalized_header = models.CharField(max_length=200, unique=True)
    account = models.ForeignKey("accounts.Account", on_delete=models.PROTECT, related_name="+")
