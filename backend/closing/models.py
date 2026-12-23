"""الإقفال السنوي (القسم 15، D30): طلباته بمرحلتيها، والقيود التي ولّدها لكل سنة.

حالة السنة نفسها في `FiscalYear.status`. هنا من طلب وراجع وأكد، وما اطّلع عليه المدير المالي،
وأي قيد ولّده الإقفال ولأي سنة: قيد الاعتراف بإيراد العملة يُرحَّل في السنة التالية وهو من إقفال
التي قبلها.
"""

from django.conf import settings
from django.db import models
from django.db.models import Q

from core.models import Timestamped


class ClosingStage(models.TextChoices):
    SOFT = "SOFT", "إقفال مبدئي"
    FINAL = "FINAL", "إقفال نهائي"


class ClosingStatus(models.TextChoices):
    PENDING_AUDITOR = "PENDING_AUDITOR", "بانتظار مراجعة المراجع الداخلي"
    PENDING_DEAN = "PENDING_DEAN", "بانتظار تأكيد العميد"
    CONFIRMED = "CONFIRMED", "مؤكَّد"
    RETURNED = "RETURNED", "أُعيد إلى المدير المالي"
    WITHDRAWN = "WITHDRAWN", "سحبه المدير المالي"


PENDING = (ClosingStatus.PENDING_AUDITOR, ClosingStatus.PENDING_DEAN)


class YearClosing(Timestamped):
    """طلب إقفال سنة: المدير المالي يطلب، المراجع الداخلي يراجع، العميد يؤكد."""

    fiscal_year = models.ForeignKey(
        "accounts.FiscalYear", on_delete=models.PROTECT, related_name="closings"
    )
    stage = models.CharField(max_length=5, choices=ClosingStage.choices)
    status = models.CharField(
        max_length=16, choices=ClosingStatus.choices, default=ClosingStatus.PENDING_AUDITOR
    )
    requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    requested_at = models.DateTimeField()
    # القسم 15.1: ما يُعرض ولا يمنع، كما رآه المدير المالي لحظة طلبه.
    acknowledged = models.JSONField()
    # تقرير المراجع الخارجي، للإقفال النهائي وحده (القسم 15.3).
    external_report = models.ForeignKey(
        "core.Attachment", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    reviewed_at = models.DateTimeField(null=True, blank=True)
    decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    decided_at = models.DateTimeField(null=True, blank=True)
    # سبب الإعادة، ممن أعاد.
    note = models.TextField(blank=True, default="")

    class Meta:
        ordering = ["id"]
        constraints = [
            # طلب واحد قائم أو مؤكَّد لكل سنة ومرحلة.
            models.UniqueConstraint(
                fields=["fiscal_year", "stage"],
                condition=Q(status__in=["PENDING_AUDITOR", "PENDING_DEAN", "CONFIRMED"]),
                name="yearclosing_one_live",
            ),
            models.CheckConstraint(
                condition=Q(stage="SOFT", external_report__isnull=True)
                | Q(stage="FINAL", external_report__isnull=False),
                name="yearclosing_report_for_final",
            ),
            models.CheckConstraint(
                condition=~Q(status="CONFIRMED")
                | Q(
                    reviewed_by__isnull=False,
                    reviewed_at__isnull=False,
                    decided_by__isnull=False,
                    decided_at__isnull=False,
                ),
                name="yearclosing_confirmed_signed",
            ),
        ]


class ClosingEntryKind(models.TextChoices):
    CLOSING = "CLOSING", "إقفال الإيرادات والمصروفات"
    RESERVE = "RESERVE", "باقي الاحتياط"
    FC_RECOGNITION = "FC_RECOGNITION", "الاعتراف بإيراد العملة"


class ClosingEntry(models.Model):
    """قيد ولّده إقفال سنة. `trigger` القيد الذي استدعى قيداً تكميلياً، وغيابه: من الإقفال نفسه."""

    fiscal_year = models.ForeignKey(
        "accounts.FiscalYear", on_delete=models.PROTECT, related_name="closing_entries"
    )
    kind = models.CharField(max_length=14, choices=ClosingEntryKind.choices)
    entry = models.OneToOneField(
        "ledger.JournalEntry", on_delete=models.PROTECT, related_name="closing_of"
    )
    trigger = models.ForeignKey(
        "ledger.JournalEntry", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )

    class Meta:
        ordering = ["id"]
