"""رفع مستند لقراءته، ومهمته في الطابور (القسم 19.3).

الناتج اقتراح يُعرض بجانب النموذج. لا شيء هنا يكتب في سند ولا في حركة تاريخية (R16).
"""

import datetime
import logging
from decimal import Decimal, InvalidOperation

from django.contrib.contenttypes.models import ContentType
from django.db import transaction

from core import attachments, audit, authority, jobs
from core.errors import AppError
from core.models import Attachment, Job, OcrProviderName, User
from ocr import providers
from ocr.models import OcrDocument, OcrStatus

log = logging.getLogger("ocr")

JOB = "ocr.extract"
# ما دونها يُلوَّن ليُراجع (القسم 19.3).
LOW_CONFIDENCE = Decimal("0.80")
MAX_TEXT = 100_000
_LENGTHS = {"party": 200, "description": 500, "doc_no": 100}


@transaction.atomic
def upload(actor: User, file, *, ip: str | None = None) -> OcrDocument:
    """لمن يكتب سنداً أو يراجع بيانات تاريخية. الملف يبقى غير مربوط ليأخذه السند بعد حفظه."""
    authority.require_financial_actor(actor)
    attachment = attachments.store(actor, file, ip=ip)
    provider = providers.active()
    manual = provider == OcrProviderName.MANUAL
    document = OcrDocument.objects.create(
        file=attachment,
        sha256=attachment.sha256,
        provider=provider,
        status=OcrStatus.DONE if manual else OcrStatus.QUEUED,
        uploaded_by=actor,
    )
    if not manual:
        jobs.enqueue(JOB, {"document": document.pk})
    return document


def _confidence(value) -> Decimal:
    try:
        number = Decimal(str(value))
    except InvalidOperation:
        return Decimal("0.00")
    if not number.is_finite():
        return Decimal("0.00")
    return min(max(number, Decimal(0)), Decimal(1)).quantize(Decimal("0.01"))


def _clean(name: str, value: str) -> str | None:
    """قيمة تصلح لحقلها، أو لا شيء. تاريخ لا وجود له أو مبلغ غير رقمي لا يُقترح."""
    if name == "date":
        try:
            return datetime.date.fromisoformat(value.strip()).isoformat()
        except ValueError:
            return None
    if name == "amount":
        return providers.clean_amount(value)
    return " ".join(value.split())[: _LENGTHS[name]] or None


def _finish(document_id: int, status: str, **values) -> None:
    with transaction.atomic():
        document = OcrDocument.objects.select_for_update().get(pk=document_id)
        if document.status != OcrStatus.QUEUED:
            return
        document.status = status
        for name, value in values.items():
            setattr(document, name, value)
        document.save()


@jobs.handler(JOB)
def extract(job: Job) -> None:
    """يُعاد دون ضرر: مستند انتهت قراءته لا يُقرأ ثانية."""
    document = OcrDocument.objects.get(pk=job.payload["document"])
    if document.status != OcrStatus.QUEUED:
        return
    provider = providers.PROVIDERS[document.provider]()
    try:
        result = provider.extract(str(attachments.path_for(document.sha256)))
    except providers.Unreachable as error:
        raise jobs.Later(str(error)) from error
    except providers.Rejected as error:
        log.warning("ocr rejected", extra={"error_code": document.provider})
        _finish(document.pk, OcrStatus.FAILED, error=str(error)[:300])
        return
    except Exception:
        if job.attempts >= job.max_attempts:
            _finish(document.pk, OcrStatus.FAILED, error="تعذرت قراءة المستند. اكتب الحقول بنفسك.")
        raise
    fields = {}
    for name in providers.FIELDS:
        found = result.fields.get(name)
        value = _clean(name, found.value) if found else None
        if value is not None:
            fields[name] = {"value": value, "confidence": str(_confidence(found.confidence))}
    # PostgreSQL لا يقبل الرمز صفر في النص.
    text = result.raw_text.replace("\x00", "")[:MAX_TEXT]
    _finish(document.pk, OcrStatus.DONE, raw_text=text, fields=fields, error="")


# ---------- القراءة ----------


def get_for(user: User, document_id: int) -> OcrDocument:
    """لرافعه وحده. من يفتح السند بعد ذلك يقرأ مرفقه لا اقتراحاته."""
    document = (
        OcrDocument.objects.select_related("file").filter(pk=document_id, uploaded_by=user).first()
    )
    if document is None or authority.reading_role(user) is None:
        raise AppError("NOT_FOUND", "المستند غير موجود.", status_code=404)
    return document


def duplicate(user: User, document: OcrDocument) -> dict | None:
    """الملف نفسه رُفع من قبل؟ السند لا يُسمّى إلا لمن يراه."""
    from vouchers import reading as vouchers
    from vouchers.models import Voucher

    earlier = Attachment.objects.filter(sha256=document.sha256, pk__lt=document.file_id)
    first = earlier.order_by("id").first()
    if first is None:
        return None
    linked = earlier.filter(content_type=ContentType.objects.get_for_model(Voucher))
    rows = vouchers.visible(user).filter(pk__in=list(linked.values_list("object_id", flat=True)))
    return {
        "uploaded_at": first.created_at,
        "vouchers": [
            {"id": row.pk, "description": row.description, "date": row.date}
            for row in rows.order_by("id")[:5]
        ],
    }


def claim_for(actor: User, document_id: int, owner) -> OcrDocument:
    """يربط ملف المستند بصاحبه بعد أن قبل المستخدم اقتراحه."""
    document = get_for(actor, document_id)
    file = attachments.claim(document.file_id, actor, required=True, what="المستند")
    attachments.link(file, owner)
    audit.record(
        action="OCR_DOCUMENT_LINKED",
        object_type=type(owner).__name__,
        object_id=owner.pk,
        after={"document": document.pk, "sha256": document.sha256},
        user=actor,
        acting_for=authority.capacity(actor).acting_for,
    )
    return document
