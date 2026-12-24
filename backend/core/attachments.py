"""خدمة المرفقات (ARCHITECTURE 7، R52).

الملف يُحفظ خارج جذر الويب باسم بصمته، ولا رابط مباشر إليه: كل فتح يمر بفحص الصلاحية.
"""

import hashlib
from collections.abc import Callable
from pathlib import Path

from django.conf import settings
from django.contrib.contenttypes.models import ContentType
from django.db import transaction

from core import audit, authority
from core.errors import AppError
from core.models import Attachment, User
from core.roles import FINANCIAL_ROLES, Role

# الأنواع المقبولة: PDF وصور. النوع من بصمة الملف نفسه، لا من اسمه ولا مما يدّعيه المتصفح.
_SIGNATURES = (
    (b"%PDF-", "application/pdf"),
    (b"\x89PNG\r\n\x1a\n", "image/png"),
    (b"\xff\xd8\xff", "image/jpeg"),
)

# ملف البيانات التاريخية (القسم 19.2): xlsx ملف مضغوط، ومحتواه يفحصه قارئه. لا يُقبل في غير مساره.
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
_SPREADSHEET = ((b"PK\x03\x04", XLSX),)

# مرفقات نطاق مدير النظام (قرارات الإسناد والإنابة): يفتحها من يطلبها ومن يؤكدها ومن يراجعها.
_ADMIN_SCOPE_READERS = frozenset(
    {Role.SYS_ADMIN, Role.DEAN, Role.VICE_DEAN, Role.FINANCE_MANAGER, Role.INTERNAL_AUDITOR}
)

Policy = Callable[[User, Attachment], bool]
_POLICIES: dict[str, Policy] = {}


def policy(model_label: str) -> Callable[[Policy], Policy]:
    """كل مرحلة تسجّل قاعدة فتح مرفقات جداولها (السندات في 4، المرتبات في 7)."""

    def register(func: Policy) -> Policy:
        _POLICIES[model_label.lower()] = func
        return func

    return register


def _admin_scope(user: User, attachment: Attachment) -> bool:
    return authority.reading_role(user) in _ADMIN_SCOPE_READERS


@policy("core.orgsettings")
def _logo(user: User, attachment: Attachment) -> bool:
    """شعار المؤسسة تعرضه شاشة الدخول نفسها."""
    return True


policy("core.roleassignment")(_admin_scope)
policy("core.delegation")(_admin_scope)


def _financial_default(user: User, attachment: Attachment) -> bool:
    """ما لم تُسجَّل له قاعدة يُعامل مستنداً مالياً: لا يفتحه VIEWER بلا VIEW_DETAILS ولا SYS_ADMIN."""
    if authority.can_read_documents(user):
        return True
    return attachment.uploaded_by_id == user.pk and authority.reading_role(user) in FINANCIAL_ROLES


def can_open(user: User, attachment: Attachment) -> bool:
    if authority.reading_role(user) is None:
        return False
    if attachment.content_type_id is None:
        # لم يُربط بعد: يراه رافعه وحده حتى يُحفظ طلبه.
        return attachment.uploaded_by_id == user.pk
    ct = attachment.content_type
    rule = _POLICIES.get(f"{ct.app_label}.{ct.model}", _financial_default)
    return rule(user, attachment)


def path_for(sha256: str) -> Path:
    return Path(settings.FILES_DIR) / sha256[:2] / sha256


def _sniff(head: bytes, spreadsheet: bool) -> str | None:
    for signature, mime in _SPREADSHEET if spreadsheet else _SIGNATURES:
        if head.startswith(signature):
            return mime
    return None


def image_type(head: bytes) -> str | None:
    """نوع الصورة من أول الملف، أو لا شيء إن لم يكن صورة مقبولة."""
    mime = _sniff(head, spreadsheet=False)
    return mime if mime and mime.startswith("image/") else None


def store(user: User, upload, *, spreadsheet: bool = False, ip: str | None = None) -> Attachment:
    cap = authority.capacity(user)
    if cap.role is None or cap.role == Role.VIEWER:
        raise AppError("PERMISSION_DENIED", "ليست لديك صلاحية لرفع مرفق.", status_code=403)
    limit = settings.MAX_UPLOAD_MB * 1024 * 1024
    if upload.size > limit:
        raise AppError(
            "FILE_TOO_LARGE",
            f"حجم الملف أكبر من {settings.MAX_UPLOAD_MB} ميغابايت. صغّره ثم ارفعه.",
            fields={"file": ["الملف أكبر من الحد."]},
        )
    digest = hashlib.sha256()
    chunks = []
    for chunk in upload.chunks():
        digest.update(chunk)
        chunks.append(chunk)
    content = b"".join(chunks)
    mime = _sniff(content[:16], spreadsheet)
    if mime is None:
        raise AppError(
            "FILE_TYPE_NOT_ALLOWED",
            "نوع الملف غير مقبول. ارفع ملف Excel بصيغة xlsx."
            if spreadsheet
            else "نوع الملف غير مقبول. ارفع ملف PDF أو صورة PNG أو JPEG.",
            fields={"file": ["نوع غير مقبول."]},
        )
    sha = digest.hexdigest()
    target = path_for(sha)
    if not target.exists():
        target.parent.mkdir(parents=True, exist_ok=True)
        partial = target.with_suffix(".part")
        partial.write_bytes(content)
        partial.replace(target)
    with transaction.atomic():
        attachment = Attachment.objects.create(
            sha256=sha,
            original_name=Path(upload.name or "file").name[:255],
            mime=mime,
            size=len(content),
            uploaded_by=user,
        )
        audit.record(
            action="ATTACHMENT_UPLOADED",
            object_type="Attachment",
            object_id=attachment.pk,
            after={"sha256": sha, "size": len(content), "mime": mime},
            user=user,
            acting_for=cap.acting_for,
            ip=ip,
        )
    return attachment


def claim(attachment_id: int | None, user: User, *, required: bool, what: str) -> Attachment | None:
    """مرفق رفعه صاحب الطلب ولم يُربط بعد. يُستدعى داخل معاملة الخدمة، ثم يُربط بـ `link`."""
    if attachment_id is None:
        if required:
            raise AppError(
                "ATTACHMENT_REQUIRED",
                f"أرفق {what} ثم أعد الإرسال.",
                fields={"attachment": ["مرفق إلزامي."]},
            )
        return None
    attachment = (
        Attachment.objects.select_for_update()
        .filter(pk=attachment_id, uploaded_by=user, content_type__isnull=True)
        .first()
    )
    if attachment is None:
        raise AppError(
            "ATTACHMENT_INVALID",
            "المرفق غير صالح لهذا الطلب. ارفعه من جديد.",
            fields={"attachment": ["مرفق غير صالح."]},
        )
    return attachment


def link(attachment: Attachment | None, owner) -> None:
    if attachment is None:
        return
    attachment.content_type = ContentType.objects.get_for_model(type(owner))
    attachment.object_id = owner.pk
    attachment.save(update_fields=["content_type", "object_id"])


def open_for(user: User, attachment_id: int) -> tuple[Attachment, Path]:
    """لا يفرّق الرد بين مرفق غير موجود ومرفق ممنوع، فلا يُستدل على وجوده بالتخمين."""
    denied = AppError("NOT_FOUND", "المطلوب غير موجود.", status_code=404)
    attachment = Attachment.objects.select_related("content_type").filter(pk=attachment_id).first()
    if attachment is None or not can_open(user, attachment):
        raise denied
    path = path_for(attachment.sha256)
    if not path.is_file():
        raise denied
    return attachment, path
