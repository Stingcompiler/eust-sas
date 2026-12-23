"""مستند قُرئ آلياً (القسم 19.3). ما فيه اقتراح: لا يُحفظ في سند ولا حركة إلا بيد إنسان (R16)."""

from django.conf import settings
from django.db import models

from core.models import OcrProviderName, Timestamped


class OcrStatus(models.TextChoices):
    QUEUED = "QUEUED", "في الطابور"
    DONE = "DONE", "قُرئ"
    FAILED = "FAILED", "تعذرت قراءته"


class OcrDocument(Timestamped):
    file = models.OneToOneField("core.Attachment", on_delete=models.PROTECT, related_name="ocr")
    sha256 = models.CharField(max_length=64, db_index=True)
    provider = models.CharField(max_length=32, choices=OcrProviderName.choices)
    status = models.CharField(max_length=8, choices=OcrStatus.choices, default=OcrStatus.QUEUED)
    raw_text = models.TextField(blank=True, default="")
    # {"date": {"value": "...", "confidence": "0.95"}, ...}. الثقة نص، والمبلغ نص بخانتين.
    fields = models.JSONField(default=dict, blank=True)
    error = models.CharField(max_length=300, blank=True, default="")
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )

    class Meta:
        ordering = ["-id"]
