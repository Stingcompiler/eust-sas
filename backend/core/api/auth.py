from django.utils.decorators import method_decorator
from django.views.decorators.csrf import csrf_protect, ensure_csrf_cookie
from drf_spectacular.utils import extend_schema, inline_serializer
from rest_framework import serializers, status
from rest_framework.permissions import AllowAny, BasePermission
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from core import auth_service, time, user_service
from core.api.me import build_me
from core.api.schemas import ErrorSerializer, MeSerializer
from core.authentication import SessionAuth


class IsPasswordAuthenticated(BasePermission):
    """الخطوة الأولى من الدخول تمت (كلمة المرور)، ولو لم يكتمل التحقق بخطوتين."""

    def has_permission(self, request, view) -> bool:
        return bool(request.user and request.user.is_authenticated)


class LoginThrottle(ScopedRateThrottle):
    """تحديد معدل الطلبات على مسارات الدخول (القسم 3.2)، بساعة core.time."""

    scope_attr = "throttle_scope"

    def timer(self) -> float:
        return time.now().timestamp()


class LoginSerializer(serializers.Serializer):
    username = serializers.CharField(max_length=150)
    password = serializers.CharField(max_length=256, trim_whitespace=False)


class TokenSerializer(serializers.Serializer):
    token = serializers.RegexField(r"^\d{6}$", error_messages={"invalid": "الرمز ستة أرقام."})


class LoginResponse(serializers.Serializer):
    next = serializers.ChoiceField(choices=["DONE", "TOTP", "TOTP_SETUP"])


class TotpSetupResponse(serializers.Serializer):
    secret = serializers.CharField()
    otpauth_url = serializers.CharField()


@method_decorator(ensure_csrf_cookie, name="dispatch")
class CsrfView(APIView):
    authentication_classes: list = []
    permission_classes = [AllowAny]

    @extend_schema(operation_id="auth_csrf", responses={204: None})
    def get(self, request):
        return Response(status=status.HTTP_204_NO_CONTENT)


@method_decorator(csrf_protect, name="dispatch")
class LoginView(APIView):
    authentication_classes = [SessionAuth]
    permission_classes = [AllowAny]
    throttle_classes = [LoginThrottle]
    throttle_scope = "login"

    @extend_schema(
        operation_id="auth_login",
        request=LoginSerializer,
        responses={200: LoginResponse, 400: ErrorSerializer, 403: ErrorSerializer},
    )
    def post(self, request):
        data = LoginSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        result = auth_service.password_login(
            request, data.validated_data["username"], data.validated_data["password"]
        )
        return Response({"next": result.next_step})


class TotpVerifyView(APIView):
    authentication_classes = [SessionAuth]
    permission_classes = [IsPasswordAuthenticated]
    throttle_classes = [LoginThrottle]
    throttle_scope = "login"

    @extend_schema(
        operation_id="auth_totp_verify",
        request=TokenSerializer,
        responses={200: MeSerializer, 400: ErrorSerializer},
    )
    def post(self, request):
        data = TokenSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        auth_service.verify_totp(request, data.validated_data["token"])
        return Response(build_me(request))


class TotpSetupView(APIView):
    authentication_classes = [SessionAuth]
    permission_classes = [IsPasswordAuthenticated]
    throttle_classes = [LoginThrottle]
    throttle_scope = "login"

    @extend_schema(
        operation_id="auth_totp_setup_begin",
        request=None,
        responses={200: TotpSetupResponse, 400: ErrorSerializer},
    )
    def post(self, request):
        return Response(auth_service.begin_totp_setup(request))


class TotpChangeSerializer(serializers.Serializer):
    current_password = serializers.CharField(max_length=256, trim_whitespace=False)
    token = serializers.RegexField(
        r"^\d{6}$",
        required=False,
        allow_blank=True,
        default="",
        error_messages={"invalid": "الرمز ستة أرقام."},
    )


class TotpChangeView(APIView):
    """ربط تطبيق مصادقة أو تغييره من "حسابي". يُؤكَّد بمسار التأكيد نفسه."""

    authentication_classes = [SessionAuth]
    throttle_classes = [LoginThrottle]
    throttle_scope = "login"

    @extend_schema(
        operation_id="auth_totp_change_begin",
        request=TotpChangeSerializer,
        responses={200: TotpSetupResponse, 400: ErrorSerializer},
    )
    def post(self, request):
        data = TotpChangeSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        return Response(
            auth_service.begin_totp_change(
                request, data.validated_data["current_password"], data.validated_data["token"]
            )
        )


class TotpConfirmView(APIView):
    authentication_classes = [SessionAuth]
    permission_classes = [IsPasswordAuthenticated]
    throttle_classes = [LoginThrottle]
    throttle_scope = "login"

    @extend_schema(
        operation_id="auth_totp_setup_confirm",
        request=TokenSerializer,
        responses={200: MeSerializer, 400: ErrorSerializer},
    )
    def post(self, request):
        data = TokenSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        auth_service.confirm_totp_setup(request, data.validated_data["token"])
        return Response(build_me(request))


class LogoutView(APIView):
    authentication_classes = [SessionAuth]
    permission_classes = [AllowAny]

    @extend_schema(operation_id="auth_logout", request=None, responses={204: None})
    def post(self, request):
        auth_service.end_session(request)
        return Response(status=status.HTTP_204_NO_CONTENT)


class MeView(APIView):
    authentication_classes = [SessionAuth]
    allow_temporary_password = True

    @extend_schema(operation_id="auth_me", responses={200: MeSerializer, 401: ErrorSerializer})
    def get(self, request):
        return Response(build_me(request))


class PreferencesSerializer(serializers.Serializer):
    ui_theme = serializers.ChoiceField(choices=["SYSTEM", "LIGHT", "DARK"], required=False)
    ui_weight = serializers.ChoiceField(choices=["NORMAL", "MEDIUM", "HEAVY"], required=False)


class PreferencesView(APIView):
    authentication_classes = [SessionAuth]
    allow_temporary_password = True

    @extend_schema(
        operation_id="auth_preferences_update",
        request=PreferencesSerializer,
        responses={
            200: inline_serializer(
                "Preferences",
                {
                    "ui_theme": serializers.ChoiceField(choices=["SYSTEM", "LIGHT", "DARK"]),
                    "ui_weight": serializers.ChoiceField(choices=["NORMAL", "MEDIUM", "HEAVY"]),
                },
            )
        },
    )
    def patch(self, request):
        data = PreferencesSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        user = request.user
        auth_service.set_preferences(
            user,
            theme=data.validated_data.get("ui_theme"),
            weight=data.validated_data.get("ui_weight"),
        )
        return Response({"ui_theme": user.ui_theme, "ui_weight": user.ui_weight})


class PasswordChangeSerializer(serializers.Serializer):
    current_password = serializers.CharField(max_length=256, trim_whitespace=False)
    new_password = serializers.CharField(max_length=256, trim_whitespace=False)


class PasswordChangeView(APIView):
    """المستخدم يغيّر كلمة مروره. إلزامي بعد كلمة مرور مؤقتة من مدير النظام."""

    authentication_classes = [SessionAuth]
    allow_temporary_password = True
    throttle_classes = [LoginThrottle]
    throttle_scope = "login"

    @extend_schema(
        operation_id="auth_password_change",
        request=PasswordChangeSerializer,
        responses={200: MeSerializer, 400: ErrorSerializer},
    )
    def post(self, request):
        data = PasswordChangeSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        user_service.change_own_password(
            request, data.validated_data["current_password"], data.validated_data["new_password"]
        )
        return Response(build_me(request))
