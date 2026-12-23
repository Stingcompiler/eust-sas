"""شاشة النسخ الاحتياطي (الشاشة 21، القسم 3.2): لمدير النظام وحده.

الحالة والسجل وطلب نسخة. لا تنزيل ولا استعادة ولا حذف من الشاشة: الاستعادة أمر على الخادم.
"""

from django.conf import settings
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.response import Response
from rest_framework.views import APIView

from core import audit, backup, backup_service
from core.api.access import ERRORS, require_admin
from core.models import BackupRun


class BackupRunSerializer(serializers.ModelSerializer):
    status_label = serializers.CharField(source="get_status_display", read_only=True)
    requested_by = serializers.SerializerMethodField()

    class Meta:
        model = BackupRun
        fields = [
            "id",
            "status",
            "status_label",
            "requested_by",
            "created_at",
            "taken_at",
            "finished_at",
            "external_at",
            "database_bytes",
            "files_count",
            "error",
        ]
        read_only_fields = fields

    def get_requested_by(self, run: BackupRun) -> str | None:
        return run.requested_by.full_name if run.requested_by else None


class BackupAlertSerializer(serializers.Serializer):
    title = serializers.CharField()
    hint = serializers.CharField()
    urgent = serializers.BooleanField()


class BackupsSerializer(serializers.Serializer):
    configured = serializers.BooleanField()
    external_configured = serializers.BooleanField()
    last_success = serializers.DateTimeField(allow_null=True)
    running = serializers.BooleanField()
    keep = serializers.IntegerField()
    alerts = BackupAlertSerializer(many=True)
    runs = BackupRunSerializer(many=True)


def _state() -> dict:
    runs = list(BackupRun.objects.select_related("requested_by")[: backup.KEEP])
    return BackupsSerializer(
        {
            "configured": backup_service.configured(),
            "external_configured": bool(settings.BACKUP_TARGET),
            "last_success": backup_service.last_success(),
            "running": any(run.status == "RUNNING" for run in runs),
            "keep": backup.KEEP,
            "alerts": backup_service.alerts(),
            "runs": runs,
        }
    ).data


class BackupsView(APIView):
    @extend_schema(operation_id="backups_get", responses={200: BackupsSerializer, **ERRORS})
    def get(self, request):
        require_admin(request.user)
        return Response(_state())

    @extend_schema(
        operation_id="backups_request", request=None, responses={201: BackupsSerializer, **ERRORS}
    )
    def post(self, request):
        backup_service.request(request.user, ip=audit.client_ip(request))
        return Response(_state(), status=201)
