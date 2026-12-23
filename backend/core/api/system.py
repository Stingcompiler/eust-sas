from django.db import connection
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from core import backup_service, time
from core.api.schemas import OrgPublicSerializer
from core.authentication import SessionAuth
from core.models import Notification, OrgSettings, WorkerHeartbeat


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
        beat = (
            (WorkerHeartbeat.objects.order_by("-beat_at").values_list("beat_at", flat=True).first())
            if db_ok
            else None
        )
        worker_ok = beat is not None and (time.now() - beat).total_seconds() < 120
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
    """اسم المؤسسة لشاشة الدخول (D8). لا شيء غيره قبل الدخول."""

    authentication_classes: list = []
    permission_classes = [AllowAny]

    @extend_schema(operation_id="org_public", responses={200: OrgPublicSerializer})
    def get(self, request):
        return Response({"name": OrgSettings.load().name})


class NotificationSerializer(serializers.ModelSerializer):
    class Meta:
        model = Notification
        fields = ["id", "kind", "title", "body", "link", "read_at", "created_at"]


class NotificationListSerializer(serializers.Serializer):
    unread = serializers.IntegerField()
    items = NotificationSerializer(many=True)


class MarkReadSerializer(serializers.Serializer):
    ids = serializers.ListField(child=serializers.IntegerField(), max_length=200)


class NotificationsView(APIView):
    """الإشعارات داخل النظام وحده، تُستعلم كل 60 ثانية (ARCHITECTURE 1)."""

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
        Notification.objects.filter(
            user=request.user, id__in=data.validated_data["ids"], read_at__isnull=True
        ).update(read_at=time.now())
        return Response(status=204)
