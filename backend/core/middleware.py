import logging
import time as clock

from django.conf import settings
from django.contrib.auth import logout

from core import time

log = logging.getLogger("core.request")

_PRIVATE_PREFIXES = ("/api/", "/files/")
PASSIVE_HEADER = "HTTP_X_ACTIVITY"


class ApiHeadersMiddleware:
    """لا يُحفظ رد من /api/ ولا /files/ في أي مخزن (R68)، وكل رد يحمل رقم البناء (R70)."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        if request.path.startswith(_PRIVATE_PREFIXES):
            response["Cache-Control"] = "no-store"
            response["Pragma"] = "no-cache"
        response["X-Build-Id"] = settings.BUILD_ID
        return response


class OrgTimeZoneMiddleware:
    """كل طلب يعمل بمنطقة المؤسسة الزمنية (D46): الواجهة لا تحوّل وقتاً بساعة الجهاز."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        time.activate_org_zone()
        return self.get_response(request)


class IdleTimeoutMiddleware:
    """انتهاء الجلسة بعد 30 دقيقة خمول (القسم 3.2).

    الخمول من آخر فعل للمستخدم، لا من آخر طلب: طلب يحمل `X-Activity: passive`
    (سؤال الاتصال، الاستعلام الدوري عن الإشعارات) لا يمدّ الجلسة (ARCHITECTURE 12.4).
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = getattr(request, "user", None)
        if user is not None and user.is_authenticated:
            now = time.now()
            last = request.session.get("last_activity")
            if last is None or now.timestamp() - last > settings.IDLE_TIMEOUT.total_seconds():
                logout(request)
            elif request.META.get(PASSIVE_HEADER, "").lower() != "passive":
                request.session["last_activity"] = now.timestamp()
        return self.get_response(request)


class RequestLogMiddleware:
    """سطر JSON لكل طلب: المسار، المستخدم، الحالة، المدة. بلا مبالغ ولا أسماء."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        started = clock.perf_counter()
        response = self.get_response(request)
        user = getattr(request, "user", None)
        log.info(
            "request",
            extra={
                "path": request.path,
                "method": request.method,
                "status": response.status_code,
                "user": user.pk if user is not None and user.is_authenticated else None,
                "error_code": getattr(response, "data", {}).get("code")
                if isinstance(getattr(response, "data", None), dict)
                else None,
                "duration_ms": round((clock.perf_counter() - started) * 1000, 1),
            },
        )
        return response
