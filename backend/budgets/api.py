"""قالب الموازنة: عرضه، وطلب تعديله، وتأكيد العميد (القسم 6)."""

from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.models import Account
from budgets import template_service
from budgets.models import BudgetChapter, BudgetItem, BudgetItemChange, ItemChangeAction
from core import audit, authority
from core.api.access import ERRORS, _valid
from core.api.common import NoteSerializer
from core.errors import AppError
from core.models import RequestStatus
from core.permissions import FinancialWrite
from core.roles import FINANCIAL_ROLES, Permission, Role


class ItemAccountSerializer(serializers.ModelSerializer):
    class Meta:
        model = Account
        fields = ["id", "code", "name", "is_active"]
        read_only_fields = fields


class TemplateItemSerializer(serializers.ModelSerializer):
    accounts = ItemAccountSerializer(many=True)
    pending = serializers.SerializerMethodField()

    class Meta:
        model = BudgetItem
        fields = ["id", "code", "name", "is_reserve", "is_active", "accounts", "pending"]
        read_only_fields = fields

    def get_pending(self, item) -> bool:
        return item.pk in self.context["pending"]


class TemplateSectionSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    name = serializers.CharField()
    items = TemplateItemSerializer(many=True)


class TemplateChapterSerializer(serializers.Serializer):
    no = serializers.IntegerField()
    name = serializers.CharField()
    sections = TemplateSectionSerializer(many=True)


class BudgetTemplateSerializer(serializers.Serializer):
    can_manage = serializers.BooleanField()
    chapters = TemplateChapterSerializer(many=True)


class BudgetItemsView(APIView):
    """القالب كاملاً بلا مبالغ."""

    @extend_schema(operation_id="budget_items_list", responses={200: BudgetTemplateSerializer})
    def get(self, request):
        if authority.reading_role(request.user) not in FINANCIAL_ROLES | {Role.VIEWER}:
            raise AppError("PERMISSION_DENIED", "ليست لديك صلاحية لهذه الشاشة.", status_code=403)
        chapters = []
        rows = BudgetChapter.objects.prefetch_related("sections__items__accounts").order_by("no")
        for chapter in rows:
            sections = []
            for section in sorted(chapter.sections.all(), key=lambda s: s.order):
                items = sorted(section.items.all(), key=lambda i: i.code)
                sections.append({"id": section.pk, "name": section.name, "items": items})
            chapters.append({"no": chapter.no, "name": chapter.name, "sections": sections})
        pending = set(
            BudgetItemChange.objects.filter(
                status=RequestStatus.PENDING_DEAN, item__isnull=False
            ).values_list("item_id", flat=True)
        )
        body = {
            "can_manage": Permission.MANAGE_CHART in authority.effective_permissions(request.user),
            "chapters": chapters,
        }
        return Response(BudgetTemplateSerializer(body, context={"pending": pending}).data)


class BudgetItemChangeSerializer(serializers.ModelSerializer):
    action_label = serializers.CharField(source="get_action_display")
    status_label = serializers.CharField(source="get_status_display")
    code = serializers.CharField(source="item.code", allow_null=True, default=None)

    class Meta:
        model = BudgetItemChange
        fields = ["id", "action", "action_label", "code", "name", "status", "status_label", "note"]
        read_only_fields = fields


class BudgetItemChangeRequestSerializer(serializers.Serializer):
    action = serializers.ChoiceField(choices=ItemChangeAction.choices)
    item = serializers.IntegerField(allow_null=True, required=False, default=None)
    section = serializers.IntegerField(allow_null=True, required=False, default=None)
    name = serializers.CharField(max_length=200, allow_blank=True, required=False, default="")
    note = serializers.CharField(max_length=500, allow_blank=True, required=False, default="")


class BudgetItemChangesView(APIView):
    financial = True
    permission_classes = [FinancialWrite]

    @extend_schema(
        operation_id="budget_item_changes_request",
        request=BudgetItemChangeRequestSerializer,
        responses={201: BudgetItemChangeSerializer, **ERRORS},
    )
    def post(self, request):
        data = _valid(BudgetItemChangeRequestSerializer, request)
        change = template_service.request_change(
            request.user,
            action=data["action"],
            item_id=data["item"],
            section_id=data["section"],
            name=data["name"],
            note=data["note"],
            ip=audit.client_ip(request),
        )
        return Response(BudgetItemChangeSerializer(change).data, status=201)


class BudgetItemChangeActionView(APIView):
    """confirm | reject: للعميد."""

    financial = True
    permission_classes = [FinancialWrite]

    @extend_schema(
        operation_id="budget_item_changes_action",
        request=NoteSerializer,
        responses={200: BudgetItemChangeSerializer, **ERRORS},
    )
    def post(self, request, pk: int, action: str):
        data = _valid(NoteSerializer, request)
        if action not in ("confirm", "reject"):
            raise AppError("NOT_FOUND", "المطلوب غير موجود.", status_code=404)
        change = template_service.decide(
            request.user,
            pk,
            confirm=action == "confirm",
            note=data["note"],
            ip=audit.client_ip(request),
        )
        return Response(BudgetItemChangeSerializer(change).data)
