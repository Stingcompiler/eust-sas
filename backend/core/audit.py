"""سجل التدقيق بسلسلة البصمات (R15).

كل سجل يحمل بصمة السجل السابق، فتعديل أي سجل أو حذفه يكسر ما بعده.
الكتابة داخل معاملة الخدمة نفسها، والسلسلة تُقفل بقفل استشاري حتى لا يأخذ سجلان البصمة السابقة نفسها.
"""

import hashlib
import json
from dataclasses import dataclass

from django.db import connections, transaction

from core import time
from core.models import AuditLog

GENESIS = "0" * 64
_LOCK_KEY = 815_001  # مفتاح القفل الاستشاري لسلسلة التدقيق.


def _canonical(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)


def compute_hash(
    *,
    prev_hash: str,
    user_id,
    acting_for,
    action: str,
    object_type: str,
    object_id: str,
    before,
    after,
    at,
    ip,
) -> str:
    material = _canonical(
        {
            "prev": prev_hash,
            "user": user_id,
            "acting_for": acting_for,
            "action": action,
            "object_type": object_type,
            "object_id": object_id,
            "before": before,
            "after": after,
            "at": at.isoformat(),
            "ip": ip,
        }
    )
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


def lock(using: str = "default") -> None:
    """قفل السلسلة حتى تثبيت المعاملة، وهو أول قفل في أي كتابة مالية.

    خدمة تأخذ بعده أقفالاً أخرى (سلسلة ترقيم، حساب، فترة) تستدعيه أولاً، فيثبت الترتيب ولا
    يقع تعطّل متبادل بينها وبين خدمة سجّلت تدقيقاً ثم رحّلت قيداً (ARCHITECTURE 4).
    """
    if not connections[using].in_atomic_block:
        raise RuntimeError("قفل سجل التدقيق يؤخذ داخل معاملة.")
    with connections[using].cursor() as cursor:
        cursor.execute("SELECT pg_advisory_xact_lock(%s)", [_LOCK_KEY])


def record(
    *,
    action: str,
    object_type: str,
    object_id="",
    before=None,
    after=None,
    user=None,
    acting_for: int | None = None,
    ip: str | None = None,
    using: str = "default",
) -> AuditLog:
    """يضيف سجلاً إلى السلسلة. يُستدعى من داخل معاملة الخدمة التي غيّرت الحالة."""
    if not connections[using].in_atomic_block:
        raise RuntimeError("سجل التدقيق يُكتب داخل معاملة الخدمة نفسها.")
    before = json.loads(_canonical(before)) if before is not None else None
    after = json.loads(_canonical(after)) if after is not None else None
    lock(using)
    last = AuditLog.objects.using(using).order_by("-id").values_list("hash", flat=True).first()
    prev_hash = last or GENESIS
    at = time.now()
    user_id = user.pk if user is not None else None
    object_id = str(object_id)
    digest = compute_hash(
        prev_hash=prev_hash,
        user_id=user_id,
        acting_for=acting_for,
        action=action,
        object_type=object_type,
        object_id=object_id,
        before=before,
        after=after,
        at=at,
        ip=ip,
    )
    return AuditLog.objects.using(using).create(
        user_id=user_id,
        acting_for_id=acting_for,
        action=action,
        object_type=object_type,
        object_id=object_id,
        before=before,
        after=after,
        at=at,
        ip=ip,
        prev_hash=prev_hash,
        hash=digest,
    )


@dataclass(frozen=True)
class ChainBreak:
    log_id: int
    reason: str


def verify_chain(using: str = "default") -> list[ChainBreak]:
    """يعيد كل موضع انكسرت فيه السلسلة. القائمة الفارغة تعني سلسلة سليمة."""
    breaks: list[ChainBreak] = []
    expected_prev = GENESIS
    rows = AuditLog.objects.using(using).order_by("id").iterator(chunk_size=2000)
    for log in rows:
        if log.prev_hash != expected_prev:
            breaks.append(ChainBreak(log.id, "بصمة السجل السابق لا تطابق"))
        digest = compute_hash(
            prev_hash=log.prev_hash,
            user_id=log.user_id,
            acting_for=log.acting_for_id,
            action=log.action,
            object_type=log.object_type,
            object_id=log.object_id,
            before=log.before,
            after=log.after,
            at=log.at,
            ip=log.ip,
        )
        if digest != log.hash:
            breaks.append(ChainBreak(log.id, "محتوى السجل لا يطابق بصمته"))
        expected_prev = log.hash
    return breaks


def client_ip(request) -> str | None:
    if request is None:
        return None
    forwarded = request.META.get("HTTP_X_FORWARDED_FOR", "")
    if forwarded:
        return forwarded.split(",")[0].strip() or None
    return request.META.get("REMOTE_ADDR") or None


def atomic(using: str = "default"):
    return transaction.atomic(using=using)
