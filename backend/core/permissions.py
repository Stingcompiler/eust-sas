from rest_framework.permissions import SAFE_METHODS, BasePermission

from core import authority
from core.errors import AppError
from core.roles import totp_required
from core.totp import has_confirmed_device


def otp_satisfied(user) -> bool:
    """دخول مكتمل: كلمة المرور، ورمز التحقق إن كان إلزامياً لدوره أو فعّله المستخدم."""
    if not user.is_authenticated:
        return False
    needs_otp = totp_required(user) or has_confirmed_device(user)
    return user.is_verified() if needs_otp else True


class IsFullyAuthenticated(BasePermission):
    """كل مسار في الـ API يتطلب دخولاً مكتملاً، إلا ما يُستثنى صراحةً (القسم 3).

    من عليه تغيير كلمة مروره المؤقتة لا يفتح غير مسارات حسابه حتى يغيّرها.
    """

    def has_permission(self, request, view) -> bool:
        user = request.user
        if not user or not user.is_authenticated:
            return False
        if not otp_satisfied(user):
            raise AppError("OTP_REQUIRED", "أكمل التحقق بخطوتين للمتابعة.", status_code=401)
        if user.must_change_password and not getattr(view, "allow_temporary_password", False):
            raise AppError(
                "PASSWORD_CHANGE_REQUIRED",
                "غيّر كلمة المرور المؤقتة للمتابعة.",
                status_code=403,
            )
        return True


class FinancialWrite(IsFullyAuthenticated):
    """كل مسار يكتب في جدول مالي يحمل هذا الفحص و `financial = True` (R10، R31).

    الخدمة تعيد الفحص نفسه، فلا يكفي تجاوز المسار. والاختبار يمر على كل المسارات المعلَّمة.
    """

    def has_permission(self, request, view) -> bool:
        if not super().has_permission(request, view):
            return False
        if request.method not in SAFE_METHODS:
            authority.require_financial_actor(request.user)
        return True
