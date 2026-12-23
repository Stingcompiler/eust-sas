"""إشعارات الجهاز (السؤال 263): تنبيه يصل والنظام مغلق، يفتح النظام ولا يقول ما فيه.

- نصها عام: لا اسم ولا مبلغ ولا عنوان الإشعار، لأنها تظهر على شاشة مقفلة وتمر بخدمة المتصفح.
- لكل إشعار داخل النظام نبضة إلى أجهزة صاحبه، يرسلها العامل. تعذُّرها لا يمس الإشعار ولا ما أنشأه.
- العنوان الذي يرسله الجهاز يطلبه الخادم لاحقاً، فلا يُقبل إلا من خدمات الدفع المعروفة.
"""

import hashlib
import json
from collections.abc import Iterable
from datetime import timedelta
from functools import lru_cache
from urllib.parse import urlsplit

from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from django.conf import settings
from django.db import transaction
from py_vapid import Vapid02, b64urldecode, b64urlencode

from core import jobs, time
from core.errors import AppError
from core.models import Job, JobStatus, PushSubscription, User

JOB = "core.push"
GENERIC = "لديك إشعار جديد. افتح النظام لقراءته."
# نص بحسب الشاشة التي يفتحها. لا يُبنى من عنوان الإشعار: فيه أسماء أحياناً.
BY_PATH = {
    "/confirmations/": "طلب ينتظر تأكيدك.",
    "/vouchers/view/": "جديد في سند ينتظرك أو أرسلته.",
}
TEST = "تجربة: الإشعارات تصل إلى هذا الجهاز."
HOSTS = frozenset({"fcm.googleapis.com", "jmt17.google.com"})
HOST_SUFFIXES = (".push.services.mozilla.com", ".push.apple.com", ".notify.windows.com")
MAX_DEVICES = 10
# تنبيه بات قديماً لا يُرسل: ما فيه ظاهر في النظام.
STALE_AFTER = timedelta(hours=24)
TIMEOUT_SECONDS = 10


def enabled() -> bool:
    return bool(settings.PUSH_KEY)


@lru_cache(maxsize=2)
def _vapid(key: str) -> Vapid02:
    return Vapid02.from_string(key)


def public_key() -> str:
    """مفتاح الخادم العام كما يطلبه المتصفح عند الاشتراك."""
    point = _vapid(settings.PUSH_KEY).public_key.public_bytes(
        Encoding.X962, PublicFormat.UncompressedPoint
    )
    return b64urlencode(point)


def fingerprint(endpoint: str) -> str:
    """يعرف به المتصفح اشتراكه في رد الخادم، دون أن يعيد الخادم العنوان نفسه."""
    return hashlib.sha256(endpoint.encode()).hexdigest()


def _known_service(endpoint: str) -> bool:
    try:
        url = urlsplit(endpoint)
        port = url.port
    except ValueError:
        return False
    host = url.hostname or ""
    return (
        url.scheme == "https"
        and port is None
        and url.username is None
        and (host in HOSTS or host.endswith(HOST_SUFFIXES))
    )


def _is_device_key(p256dh: str) -> bool:
    try:
        ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), b64urldecode(p256dh.encode()))
    except ValueError:
        return False
    return True


@transaction.atomic
def subscribe(user: User, *, endpoint: str, p256dh: str, auth: str) -> None:
    if not enabled():
        raise AppError("PUSH_DISABLED", "إشعارات الجهاز غير مضبوطة على الخادم.", status_code=409)
    if not _known_service(endpoint):
        raise AppError("PUSH_SERVICE_UNKNOWN", "خدمة إشعارات هذا المتصفح غير معروفة للنظام.")
    if not _is_device_key(p256dh):
        raise AppError("PUSH_KEY_INVALID", "مفتاح إشعارات المتصفح غير صالح.")
    # جهاز دخل منه مستخدم آخر ينتقل إليه: لا يصل إشعار أحدهما إلى الآخر.
    PushSubscription.objects.update_or_create(
        endpoint=endpoint, defaults={"user": user, "p256dh": p256dh, "auth": auth}
    )
    extra = PushSubscription.objects.filter(user=user).order_by("-updated_at", "-id")
    PushSubscription.objects.filter(pk__in=[row.pk for row in extra[MAX_DEVICES:]]).delete()


def unsubscribe(user: User, endpoint: str) -> None:
    PushSubscription.objects.filter(user=user, endpoint=endpoint).delete()


def forget(user: User) -> None:
    """حساب عُطّل أو أُعيد ضبط دخوله: أجهزته لا تُنبَّه حتى يفعّلها من جديد."""
    PushSubscription.objects.filter(user=user).delete()


def _enqueue(subscription: PushSubscription, text: str, link: str) -> None:
    jobs.enqueue(
        JOB,
        {"subscription": subscription.pk, "user": subscription.user_id, "text": text, "link": link},
        max_attempts=3,
    )


def announce(users: Iterable[User], link: str) -> None:
    """داخل معاملة الإشعار نفسها: ما تراجع لا يُرسل."""
    if not enabled():
        return
    path = link if link.startswith("/") else "/"
    text = BY_PATH.get(path.partition("?")[0], GENERIC)
    for subscription in PushSubscription.objects.filter(user__in=list(users)):
        _enqueue(subscription, text, path)


def send_test(user: User) -> int:
    """تجربة يطلبها صاحب الجهاز. تجربة ما زالت في الطابور لا تُضاف فوقها أخرى."""
    mine = list(PushSubscription.objects.filter(user=user))
    if Job.objects.filter(kind=JOB, status=JobStatus.QUEUED, payload__user=user.pk).exists():
        return len(mine)
    for subscription in mine:
        _enqueue(subscription, TEST, "/")
    return len(mine)


@jobs.handler(JOB)
def deliver(job: Job) -> None:
    subscription = (
        PushSubscription.objects.select_related("user")
        # الجهاز الذي انتقل إلى مستخدم آخر لا يأخذ ما كان لصاحبه الأول.
        .filter(pk=job.payload["subscription"], user_id=job.payload["user"], user__is_active=True)
        .first()
    )
    if subscription is None or not enabled() or time.now() - job.created_at > STALE_AFTER:
        return
    # يُستورد هنا وحده: يحتاجه العامل، لا كل عملية للخلفية.
    from pywebpush import WebPushException, webpush
    from requests import RequestException, Session

    session = Session()
    # الخدمة المعروفة لا تحوّل الخادم إلى عنوان آخر.
    session.max_redirects = 0
    try:
        webpush(
            subscription_info={
                "endpoint": subscription.endpoint,
                "keys": {"p256dh": subscription.p256dh, "auth": subscription.auth},
            },
            data=json.dumps(
                {"text": job.payload["text"], "link": job.payload["link"]}, ensure_ascii=False
            ),
            vapid_private_key=_vapid(settings.PUSH_KEY),
            vapid_claims={"sub": settings.PUSH_CONTACT},
            ttl=int(STALE_AFTER.total_seconds()),
            headers={"Urgency": "high"},
            timeout=TIMEOUT_SECONDS,
            requests_session=session,
        )
    except WebPushException as error:
        if error.status_code in (404, 410):
            # المستخدم ألغى الإذن أو أزال التطبيق.
            subscription.delete()
            return
        # العنوان سرّ الجهاز، فلا يُكتب في سجل المهمة.
        raise RuntimeError(f"رفضت خدمة الإشعارات الطلب: {error.status_code}") from None
    except RequestException as error:
        raise RuntimeError(f"تعذر الوصول إلى خدمة الإشعارات: {type(error).__name__}") from None
    finally:
        session.close()
