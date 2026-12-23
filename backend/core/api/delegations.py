"""الإنابة (القسم 17.3)."""

from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.generics import ListAPIView
from rest_framework.response import Response
from rest_framework.views import APIView

from core import audit, authority, delegation_service, time
from core.api.access import ERRORS, _valid
from core.api.common import AttachmentRefSerializer, Cursor, NoteSerializer, PersonSerializer
from core.errors import AppError
from core.models import Delegation, DelegationStatus, User
from core.roles import SINGLE_ROLES, Role


class DelegationSerializer(serializers.ModelSerializer):
    principal = PersonSerializer()
    deputy = PersonSerializer()
    role_label = serializers.CharField(source="get_role_display")
    status_label = serializers.CharField(source="get_status_display")
    attachment = AttachmentRefSerializer(allow_null=True)
    effective_today = serializers.SerializerMethodField()
    can_end = serializers.SerializerMethodField()

    class Meta:
        model = Delegation
        fields = [
            "id",
            "role",
            "role_label",
            "principal",
            "deputy",
            "start_date",
            "end_date",
            "reason",
            "attachment",
            "status",
            "status_label",
            "effective_today",
            "can_end",
            "ended_at",
            "created_at",
        ]
        read_only_fields = fields

    def get_effective_today(self, d) -> bool:
        return d.status == DelegationStatus.ACTIVE and d.start_date <= time.today() <= d.end_date

    def get_can_end(self, d) -> bool:
        user = self.context["request"].user
        return d.principal_id == user.pk and d.status in delegation_service.OPEN


class DelegationRequestSerializer(serializers.Serializer):
    principal = serializers.IntegerField()
    deputy = serializers.IntegerField()
    start_date = serializers.DateField()
    end_date = serializers.DateField()
    reason = serializers.CharField(max_length=500)
    attachment = serializers.IntegerField(required=False, allow_null=True, default=None)


class DelegationsView(ListAPIView):
    serializer_class = DelegationSerializer
    pagination_class = Cursor

    def get_queryset(self):
        return delegation_service.visible_to(self.request.user)

    @extend_schema(operation_id="delegations_list")
    def get(self, request, *args, **kwargs):
        return super().get(request, *args, **kwargs)

    @extend_schema(
        operation_id="delegations_request",
        request=DelegationRequestSerializer,
        responses={201: DelegationSerializer, **ERRORS},
    )
    def post(self, request):
        data = _valid(DelegationRequestSerializer, request)
        delegation = delegation_service.request(
            request.user,
            principal_id=data["principal"],
            deputy_id=data["deputy"],
            start_date=data["start_date"],
            end_date=data["end_date"],
            reason=data["reason"],
            attachment_id=data["attachment"],
            ip=audit.client_ip(request),
        )
        return Response(
            DelegationSerializer(delegation, context={"request": request}).data, status=201
        )


class DelegationActionView(APIView):
    """confirm | reject | end."""

    @extend_schema(
        operation_id="delegations_action",
        request=NoteSerializer,
        responses={200: DelegationSerializer, **ERRORS},
    )
    def post(self, request, pk: int, action: str):
        data = _valid(NoteSerializer, request)
        ip = audit.client_ip(request)
        if action == "confirm":
            delegation = delegation_service.confirm(request.user, pk, ip=ip)
        elif action == "reject":
            delegation = delegation_service.reject(request.user, pk, note=data["note"], ip=ip)
        elif action == "end":
            delegation = delegation_service.end(request.user, pk, ip=ip)
        else:
            raise AppError("NOT_FOUND", "المطلوب غير موجود.", status_code=404)
        return Response(DelegationSerializer(delegation, context={"request": request}).data)


class DelegationPairSerializer(serializers.Serializer):
    role = serializers.ChoiceField(choices=Role.choices)
    role_label = serializers.CharField()
    principal = PersonSerializer()
    deputy = PersonSerializer(allow_null=True)
    needs_attachment = serializers.BooleanField()


class DelegationOptionsSerializer(serializers.Serializer):
    pairs = DelegationPairSerializer(many=True)


class DelegationOptionsView(APIView):
    """من يُناب عنه ومن ينوب: الأصيل يرى منصبه، ومدير النظام يرى المناصب الخمسة."""

    @extend_schema(operation_id="delegations_options", responses={200: DelegationOptionsSerializer})
    def get(self, request):
        user = request.user
        principals = User.objects.filter(is_active=True, is_deputy=False, role__in=SINGLE_ROLES)
        if authority.capacity(user).role != Role.SYS_ADMIN:
            principals = principals.filter(pk=user.pk)
        deputies = {
            d.role: d
            for d in User.objects.filter(is_active=True, is_deputy=True, role__isnull=False)
        }
        pairs = [
            {
                "role": p.role,
                "role_label": p.get_role_display(),
                "principal": p,
                "deputy": deputies.get(p.role),
                "needs_attachment": p.role == Role.DEAN,
            }
            for p in principals.order_by("id")
        ]
        return Response(DelegationOptionsSerializer({"pairs": pairs}).data)
