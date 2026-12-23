"""شكل واحد لكل خطأ (ARCHITECTURE 3.3): code و message و fields و details."""

from rest_framework import exceptions, status
from rest_framework.response import Response


class AppError(exceptions.APIException):
    """خطأ بقاعدة عمل: رمز ثابت تُبنى عليه الاختبارات، ورسالة عربية تُعرض كما هي."""

    status_code = status.HTTP_400_BAD_REQUEST

    def __init__(
        self,
        code: str,
        message: str,
        *,
        status_code: int | None = None,
        fields: dict | None = None,
        details: dict | None = None,
    ):
        super().__init__(detail=message, code=code)
        self.app_code = code
        self.message = message
        self.fields = fields or {}
        self.details = details or {}
        if status_code is not None:
            self.status_code = status_code


_DEFAULTS = {
    exceptions.NotAuthenticated: ("NOT_AUTHENTICATED", "سجّل الدخول للمتابعة."),
    exceptions.AuthenticationFailed: ("NOT_AUTHENTICATED", "سجّل الدخول للمتابعة."),
    exceptions.PermissionDenied: ("PERMISSION_DENIED", "ليست لديك صلاحية لهذا الإجراء."),
    exceptions.NotFound: ("NOT_FOUND", "المطلوب غير موجود."),
    exceptions.MethodNotAllowed: ("METHOD_NOT_ALLOWED", "الطلب غير مسموح على هذا المسار."),
    exceptions.Throttled: ("RATE_LIMITED", "محاولات كثيرة. انتظر قليلاً ثم أعد المحاولة."),
    exceptions.ParseError: ("BAD_REQUEST", "الطلب غير مفهوم."),
    exceptions.ValidationError: ("VALIDATION_ERROR", "راجع الحقول المعلَّمة."),
}


def _flatten(detail) -> dict:
    if isinstance(detail, dict):
        out = {}
        for key, value in detail.items():
            if isinstance(value, list):
                out[key] = [str(item) for item in value]
            elif isinstance(value, dict):
                out[key] = _flatten(value)
            else:
                out[key] = [str(value)]
        return out
    return {}


def exception_handler(exc, context):
    # استيراد متأخر: rest_framework.views يقرأ إعدادات DRF التي تشير إلى هذا الملف.
    from rest_framework.views import exception_handler as drf_exception_handler

    response = drf_exception_handler(exc, context)
    if response is None:
        return None
    if isinstance(exc, AppError):
        body = {
            "code": exc.app_code,
            "message": exc.message,
            "fields": exc.fields,
            "details": exc.details,
        }
        return Response(body, status=exc.status_code, headers=response.headers)
    code, message = "ERROR", "تعذّر تنفيذ الطلب."
    for klass, pair in _DEFAULTS.items():
        if isinstance(exc, klass):
            code, message = pair
            break
    fields = _flatten(exc.detail) if isinstance(exc, exceptions.ValidationError) else {}
    if isinstance(exc, exceptions.ValidationError) and isinstance(exc.detail, list):
        message = " ".join(str(item) for item in exc.detail)
    body = {"code": code, "message": message, "fields": fields, "details": {}}
    response.data = body
    return response
