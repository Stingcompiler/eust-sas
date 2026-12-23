"""خدمات الدخول. كل تغيير حالة يُكتب في سجل التدقيق داخل معاملته (R15)."""

from dataclasses import dataclass

from django.conf import settings
from django.contrib.auth import authenticate, login, logout
from django.db import transaction
from django_otp import login as otp_login

from core import audit, time, totp
from core.errors import AppError
from core.models import UiTheme, UiWeight, User
from core.roles import totp_required


@dataclass(frozen=True)
class LoginResult:
    next_step: str  # "DONE" | "TOTP" | "TOTP_SETUP"


def _locked(user: User) -> bool:
    return user.locked_until is not None and user.locked_until > time.now()


def next_step_for(user: User) -> str:
    if totp.has_confirmed_device(user):
        is_verified = getattr(user, "is_verified", None)
        return "DONE" if is_verified is not None and is_verified() else "TOTP"
    if totp_required(user):
        return "TOTP_SETUP"
    return "DONE"


def password_login(request, username: str, password: str) -> LoginResult:
    ip = audit.client_ip(request)
    invalid = AppError(
        "INVALID_CREDENTIALS", "اسم المستخدم أو كلمة المرور غير صحيحة.", status_code=400
    )
    with transaction.atomic():
        user = User.objects.select_for_update().filter(username=username).first()
        if user is None or not user.is_active:
            raise invalid
        if _locked(user):
            raise AppError(
                "ACCOUNT_LOCKED",
                "الحساب مقفل بعد محاولات دخول فاشلة. أعد المحاولة لاحقاً "
                "أو اطلب فتحه من مدير النظام.",
                status_code=403,
            )
        if authenticate(request, username=username, password=password) is None:
            user.failed_login_count += 1
            changed = ["failed_login_count"]
            audit.record(
                action="LOGIN_FAILED",
                object_type="User",
                object_id=user.pk,
                after={"failed_login_count": user.failed_login_count},
                ip=ip,
            )
            if user.failed_login_count >= settings.LOGIN_MAX_FAILURES:
                user.locked_until = time.now() + settings.LOGIN_LOCK_DURATION
                changed.append("locked_until")
                audit.record(
                    action="ACCOUNT_LOCKED",
                    object_type="User",
                    object_id=user.pk,
                    after={"locked_until": user.locked_until.isoformat()},
                    ip=ip,
                )
            user.save(update_fields=changed)
            failed = True
        else:
            failed = False
            if user.failed_login_count or user.locked_until:
                user.failed_login_count = 0
                user.locked_until = None
                user.save(update_fields=["failed_login_count", "locked_until"])
            login(request, user, backend="django.contrib.auth.backends.ModelBackend")
            request.session["last_activity"] = time.now().timestamp()
            audit.record(action="LOGIN", object_type="User", object_id=user.pk, user=user, ip=ip)
    if failed:
        raise invalid
    return LoginResult(next_step_for(request.user))


def verify_totp(request, token: str) -> None:
    user = request.user
    device = totp.confirmed_device(user)
    if device is None or not device.verify_token(token):
        raise AppError(
            "INVALID_TOTP",
            "رمز التحقق غير صحيح. أدخل الرمز الظاهر الآن في التطبيق.",
            fields={"token": ["رمز غير صحيح."]},
        )
    otp_login(request, device)


def begin_totp_setup(request) -> dict:
    user = request.user
    if totp.has_confirmed_device(user):
        raise AppError("TOTP_ALREADY_SET", "التحقق بخطوتين مفعَّل لهذا الحساب.")
    device = totp.start_enrollment(user)
    return {"secret": totp.secret_base32(device), "otpauth_url": device.config_url}


def confirm_totp_setup(request, token: str) -> None:
    user = request.user
    device = totp.pending_device(user)
    if device is None:
        raise AppError("TOTP_SETUP_NOT_STARTED", "ابدأ إعداد التحقق بخطوتين أولاً.")
    if not device.verify_token(token):
        raise AppError(
            "INVALID_TOTP",
            "رمز التحقق غير صحيح. أدخل الرمز الظاهر الآن في التطبيق.",
            fields={"token": ["رمز غير صحيح."]},
        )
    with transaction.atomic():
        device.confirmed = True
        device.save(update_fields=["confirmed"])
        audit.record(
            action="TOTP_ENABLED",
            object_type="User",
            object_id=user.pk,
            user=user,
            ip=audit.client_ip(request),
        )
    otp_login(request, device)


def end_session(request) -> None:
    user = request.user
    if user.is_authenticated:
        with transaction.atomic():
            audit.record(
                action="LOGOUT",
                object_type="User",
                object_id=user.pk,
                user=user,
                ip=audit.client_ip(request),
            )
    logout(request)


def set_preferences(user: User, *, theme: str | None = None, weight: str | None = None) -> None:
    """تفضيل عرض شخصي (D50، السؤال 265): يُحفظ في حساب صاحبه، ولا يُكتب في سجل التدقيق (R15)."""
    changes = {}
    if theme is not None:
        if theme not in UiTheme.values:
            raise AppError("INVALID_THEME", "اختيار الوضع غير معروف.")
        changes["ui_theme"] = theme
    if weight is not None:
        if weight not in UiWeight.values:
            raise AppError("INVALID_WEIGHT", "اختيار وزن الخط غير معروف.")
        changes["ui_weight"] = weight
    if not changes:
        raise AppError("NO_PREFERENCE", "لا تفضيل في الطلب.")
    User.objects.filter(pk=user.pk).update(**changes, updated_at=time.now())
    for field, value in changes.items():
        setattr(user, field, value)
