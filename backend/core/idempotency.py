"""عدم التكرار (ARCHITECTURE 3.4، القسم 22): إجراء `APPROVE` و`PAY` و`CONFIRM` وكل ترحيل بمفتاح.

الواجهة تولّد المفتاح مرة عند فتح مربع التأكيد وترسله في ترويسة `Idempotency-Key`. الطلب
المُعاد بالمفتاح نفسه لا يُنفَّذ ثانية: يعود رده الأول كما حُفظ. المفتاح وصفّه يُقفلان قبل أي
قفل آخر في المعاملة، فطلبان متزامنان بالمفتاح نفسه ينتظر ثانيهما الأول ثم يأخذ رده.
"""

import hashlib
import json
import re
from collections.abc import Callable

from django.db import transaction
from rest_framework.renderers import JSONRenderer
from rest_framework.response import Response

from core.errors import AppError
from core.models import IdempotencyKey

HEADER = "Idempotency-Key"
_KEY = re.compile(r"^[A-Za-z0-9_.:-]{8,64}$")


def key_from(request) -> str:
    key = request.headers.get(HEADER, "").strip()
    if not key:
        raise AppError(
            "IDEMPOTENCY_KEY_REQUIRED",
            "الطلب بلا مفتاح عدم التكرار. أعد المحاولة من مربع التأكيد.",
        )
    if not _KEY.match(key):
        raise AppError("IDEMPOTENCY_KEY_INVALID", "مفتاح عدم التكرار غير صالح.")
    return key


def _fingerprint(request, scope: str) -> str:
    material = b"\n".join(
        [request.method.encode(), request.path.encode(), scope.encode(), request.body or b""]
    )
    return hashlib.sha256(material).hexdigest()


def run(request, action: Callable[[], Response], *, key: str | None = None, scope: str = ""):
    """ينفّذ `action` مرة واحدة لكل (مستخدم، مفتاح). رد الخطأ لا يُحفظ: معاملته تتراجع كلها."""
    key = key or key_from(request)
    fingerprint = _fingerprint(request, scope)
    with transaction.atomic():
        IdempotencyKey.objects.bulk_create(
            [IdempotencyKey(user=request.user, key=key, fingerprint=fingerprint)],
            ignore_conflicts=True,
        )
        row = IdempotencyKey.objects.select_for_update().get(user=request.user, key=key)
        if row.fingerprint != fingerprint:
            raise AppError(
                "IDEMPOTENCY_KEY_REUSED",
                "مفتاح عدم التكرار استُعمل لطلب آخر. أعد فتح مربع التأكيد.",
                status_code=409,
            )
        if row.status_code is not None:
            response = Response(row.body, status=row.status_code)
            response["Idempotent-Replay"] = "true"
            return response
        response = action()
        row.status_code = response.status_code
        # كما يخرج في JSON: نصوصاً للمبالغ والتواريخ.
        row.body = json.loads(JSONRenderer().render(response.data)) if response.data else None
        row.save(update_fields=["status_code", "body", "updated_at"])
        return response
