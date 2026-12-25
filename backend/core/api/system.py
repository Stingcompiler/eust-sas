from django.db import connection
from django.db.models import Q
from django.http import HttpResponse, JsonResponse
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from core import app_icon, attachments, backup_service, system_status, time
from core.api.schemas import OrgPublicSerializer
from core.authentication import SessionAuth
from core.errors import AppError
from core.models import Notification, OrgSettings


class HealthSerializer(serializers.Serializer):
    status = serializers.ChoiceField(choices=["ok", "degraded"])
    database = serializers.BooleanField()
    worker_last_beat = serializers.DateTimeField(allow_null=True)
    last_backup = serializers.DateTimeField(allow_null=True)


class HealthView(APIView):
    """يفحص قاعدة البيانات وآخر نبضة للعامل وآخر نسخة احتياطية (ARCHITECTURE 9)."""

    authentication_classes: list = []
    permission_classes = [AllowAny]

    @extend_schema(operation_id="healthz", responses={200: HealthSerializer})
    def get(self, request):
        try:
            with connection.cursor() as cursor:
                cursor.execute("SELECT 1")
            db_ok = True
        except Exception:  # noqa: BLE001
            db_ok = False
        beat = system_status.worker_beat() if db_ok else None
        worker_ok = system_status.is_alive(beat)
        last_backup = backup_service.last_success() if db_ok else None
        overdue = db_ok and backup_service.overdue()
        return Response(
            {
                "status": "ok" if db_ok and worker_ok and not overdue else "degraded",
                "database": db_ok,
                "worker_last_beat": beat,
                "last_backup": last_backup,
            },
            status=200 if db_ok else 503,
        )


class OrgPublicView(APIView):
    """اسم المؤسسة وشعارها لشاشة الدخول (D8). لا شيء غيرهما قبل الدخول."""

    authentication_classes: list = []
    permission_classes = [AllowAny]

    @extend_schema(operation_id="org_public", responses={200: OrgPublicSerializer})
    def get(self, request):
        org = OrgSettings.load()
        return Response({"name": org.name, "logo": org.logo_url})


class OrgLogoView(APIView):
    """ملف الشعار: تعرضه شاشة الدخول والقائمة والمطبوعات. لا يُحفظ في الجهاز."""

    authentication_classes: list = []
    permission_classes = [AllowAny]

    @extend_schema(exclude=True)
    def get(self, request):
        sha = OrgSettings.load().logo
        path = attachments.path_for(sha) if sha else None
        if path is None or not path.is_file():
            raise AppError("NOT_FOUND", "لا شعار للمؤسسة.", status_code=404)
        content = path.read_bytes()
        response = HttpResponse(content, content_type=attachments.image_type(content[:16]))
        response["X-Content-Type-Options"] = "nosniff"
        response["Content-Security-Policy"] = "default-src 'none'; sandbox"
        return response


def _icon_logo() -> str:
    """بصمة شعار تُرسم منه الأيقونة. بلا شعار يُقرأ: 404، فيعطي nginx الملف الافتراضي."""
    sha = OrgSettings.load().logo
    if not sha or app_icon.render(sha, "icon-512") is None:
        raise AppError("NOT_FOUND", "لا شعار للمؤسسة.", status_code=404)
    return sha


class AppManifestView(APIView):
    """ملف تعريف التطبيق بأيقونة المؤسسة. يصله nginx من /manifest.webmanifest (السؤال 273)."""

    authentication_classes: list = []
    permission_classes = [AllowAny]

    @extend_schema(exclude=True)
    def get(self, request):
        return JsonResponse(
            app_icon.manifest(_icon_logo()), content_type="application/manifest+json"
        )


class AppIconView(APIView):
    """أيقونة التطبيق المرسومة من الشعار. يصلها nginx من /icons/<kind>.png."""

    authentication_classes: list = []
    permission_classes = [AllowAny]

    @extend_schema(exclude=True)
    def get(self, request, kind: str):
        if kind not in app_icon.KINDS:
            raise AppError("NOT_FOUND", "لا أيقونة بهذا الاسم.", status_code=404)
        response = HttpResponse(app_icon.render(_icon_logo(), kind), content_type="image/png")
        response["X-Content-Type-Options"] = "nosniff"
        return response


class NotificationSerializer(serializers.ModelSerializer):
    class Meta:
        model = Notification
        fields = ["id", "kind", "title", "body", "link", "read_at", "created_at"]


class NotificationListSerializer(serializers.Serializer):
    unread = serializers.IntegerField()
    items = NotificationSerializer(many=True)


class MarkReadSerializer(serializers.Serializer):
    ids = serializers.ListField(child=serializers.IntegerField(), max_length=200, required=False)
    # تعليم الكل: كل ما وصل حتى أحدث إشعار رآه المستخدم، لا ما وصل بعده.
    up_to = serializers.IntegerField(required=False)


class NotificationsView(APIView):
    """الإشعارات داخل النظام، تُستعلم كل 60 ثانية (ARCHITECTURE 1)."""

    authentication_classes = [SessionAuth]
    allow_temporary_password = True

    @extend_schema(operation_id="notifications_list", responses={200: NotificationListSerializer})
    def get(self, request):
        mine = Notification.objects.filter(user=request.user)
        return Response(
            {
                "unread": mine.filter(read_at__isnull=True).count(),
                "items": NotificationSerializer(mine.order_by("-id")[:50], many=True).data,
            }
        )


class NotificationsReadView(APIView):
    authentication_classes = [SessionAuth]

    @extend_schema(
        operation_id="notifications_mark_read", request=MarkReadSerializer, responses={204: None}
    )
    def post(self, request):
        data = MarkReadSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        read = Q(id__in=data.validated_data.get("ids", []))
        if "up_to" in data.validated_data:
            read |= Q(id__lte=data.validated_data["up_to"])
        Notification.objects.filter(read, user=request.user, read_at__isnull=True).update(
            read_at=time.now()
        )
        return Response(status=204)
