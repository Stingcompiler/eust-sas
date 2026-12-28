"""مسارات العهد (القسم 11): الأمناء وحدودهم، الكشف، الجرد، ومسار التسوية.

صرف العهدة وتسويتها من مسارات السندات نفسها (`vouchers/...`). رقيقة: صلاحية، تحقق، استدعاء خدمة.
"""

from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers
from rest_framework.generics import ListAPIView
from rest_framework.response import Response
from rest_framework.views import APIView

from budgets.models import BudgetItem
from core import audit, authority, idempotency
from core.api.access import ERRORS, _valid
from core.api.common import Cursor, MoneyField, NoteSerializer
from core.errors import AppError
from core.models import CustodySettlementPath, RequestStatus
from core.permissions import FinancialWrite
from core.roles import Permission, Role
from custody import present, reading, services, standing
from custody.models import CustodyCount, PathDecision
from ledger.api import _params, _RangeSerializer
from ledger.models import EntrySource
from vouchers.api import AccountRefSerializer
from vouchers.models import Voucher

_KEY = OpenApiParameter(
    idempotency.HEADER, str, OpenApiParameter.HEADER, required=True, description="مفتاح عدم التكرار"
)


class _WriteView(APIView):
    financial = True
    permission_classes = [FinancialWrite]


# ---------- الأمناء ----------


class CustodyItemSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    code = serializers.CharField()
    name = serializers.CharField()


class CustodianSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    name = serializers.CharField()
    payee = serializers.IntegerField()
    account = AccountRefSerializer()
    ceiling = MoneyField()
    per_txn_limit = MoneyField()
    allowed_items = CustodyItemSerializer(many=True)
    is_active = serializers.BooleanField()
    # من دفتر الأستاذ لحظة السؤال، ولا يُخزَّن.
    balance = MoneyField()
    pending_settlements = MoneyField()
    # عهدة قائمة عند بدء التشغيل: يُكتب سقفها مرة واحدة (القسم 19.1).
    can_set_ceiling = serializers.BooleanField()
    last_counted_at = serializers.DateTimeField(allow_null=True)


class CustodiansSerializer(serializers.Serializer):
    can_manage = serializers.BooleanField()
    can_count = serializers.BooleanField()
    can_choose_path = serializers.BooleanField()
    custodians = CustodianSerializer(many=True)
    # لنموذج الأمين: حسابات العهد التي لا أمين نشطاً لها، وبنود الموازنة.
    free_accounts = AccountRefSerializer(many=True)
    items = CustodyItemSerializer(many=True)


class CustodianWriteSerializer(serializers.Serializer):
    account = serializers.IntegerField(min_value=1)
    per_txn_limit = MoneyField()
    allowed_items = serializers.ListField(
        child=serializers.IntegerField(min_value=1), min_length=1, max_length=200
    )
    # يُقبل مرة واحدة لعهدة لها رصيد افتتاحي. بعدها يتغير السقف بصرف سند العهدة وحده.
    ceiling = MoneyField(required=False, allow_null=True)


class CustodianCreateSerializer(CustodianWriteSerializer):
    payee = serializers.IntegerField(min_value=1)


class CustodianUpdateSerializer(CustodianWriteSerializer):
    is_active = serializers.BooleanField()


class CustodiansView(_WriteView):
    @extend_schema(
        operation_id="custody_custodians", responses={200: CustodiansSerializer, **ERRORS}
    )
    def get(self, request):
        user = request.user
        reading.require_reader(user)
        rows = list(services.custodians())
        taken = {row.account_id for row in rows if row.is_active}
        role = authority.capacity(user).role
        body = {
            "can_manage": Permission.MANAGE_CUSTODY_LIMITS in authority.effective_permissions(user),
            "can_count": role == Role.INTERNAL_AUDITOR,
            "can_choose_path": role == Role.VICE_DEAN,
            "custodians": [present.custodian(row) for row in rows],
            "free_accounts": [row for row in services.accounts() if row.pk not in taken],
            "items": BudgetItem.objects.filter(is_active=True, is_reserve=False).order_by("code"),
        }
        return Response(CustodiansSerializer(body).data)

    @extend_schema(
        operation_id="custody_custodian_create",
        request=CustodianCreateSerializer,
        responses={201: CustodianSerializer, **ERRORS},
    )
    def post(self, request):
        data = _valid(CustodianCreateSerializer, request)
        row = services.create_custodian(request.user, **data, ip=audit.client_ip(request))
        return Response(CustodianSerializer(present.custodian(row)).data, status=201)


class CustodianView(_WriteView):
    @extend_schema(
        operation_id="custody_custodian_update",
        request=CustodianUpdateSerializer,
        responses={200: CustodianSerializer, **ERRORS},
    )
    def put(self, request, pk: int):
        data = _valid(CustodianUpdateSerializer, request)
        row = services.update_custodian(request.user, pk, **data, ip=audit.client_ip(request))
        return Response(CustodianSerializer(present.custodian(row)).data)


# ---------- خيارات سند العهدة ----------


class OpenSettlementSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    number = serializers.IntegerField()
    year = serializers.IntegerField()
    date = serializers.DateField()
    description = serializers.CharField()
    amount = MoneyField()


class CustodyOptionSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    name = serializers.CharField()
    payee = serializers.IntegerField()
    account = AccountRefSerializer()
    ceiling = MoneyField()
    per_txn_limit = MoneyField()
    balance = MoneyField()
    # ما تتسع له تسوية جديدة: الرصيد ناقصاً ما قُدّمت به تسويات أخرى (R12).
    unsettled = MoneyField()
    # ما تتسع له استعاضة جديدة حتى السقف.
    room = MoneyField()
    # حسابات السطور المسموحة في تسويته (R43).
    accounts = serializers.ListField(child=serializers.IntegerField())
    open_settlements = OpenSettlementSerializer(many=True)


class CustodyOptionsView(APIView):
    @extend_schema(
        operation_id="custody_options",
        parameters=[
            OpenApiParameter("voucher", int, description="السند الذي يُعدَّل: لا يُحسب على نفسه.")
        ],
        responses={200: CustodyOptionSerializer(many=True), **ERRORS},
    )
    def get(self, request):
        reading.require_preparer_view(request.user)
        number = request.query_params.get("voucher", "")
        voucher = None
        if number.isdigit():
            voucher = Voucher.objects.filter(pk=int(number), created_by=request.user).first()
        return Response(CustodyOptionSerializer(present.options(voucher), many=True).data)


# ---------- الكشف ----------


class CustodyAgeSerializer(serializers.Serializer):
    key = serializers.ChoiceField(choices=standing.AGE_CHOICES)
    label = serializers.CharField()
    amount = MoneyField()


class CustodyStatementLineSerializer(serializers.Serializer):
    line_id = serializers.IntegerField()
    date = serializers.DateField()
    source = serializers.ChoiceField(choices=EntrySource.choices)
    source_label = serializers.CharField()
    entry_number = serializers.IntegerField()
    entry_year = serializers.IntegerField()
    voucher = serializers.IntegerField(allow_null=True)
    description = serializers.CharField(allow_blank=True)
    issued = MoneyField()
    settled = MoneyField()
    balance = MoneyField()


class CustodyStatementSerializer(serializers.Serializer):
    custodian = CustodianSerializer()
    date_from = serializers.DateField()
    date_to = serializers.DateField()
    # من أول حركة إلى نهاية المدى.
    issued = MoneyField()
    settled = MoneyField()
    unsettled = MoneyField()
    buckets = CustodyAgeSerializer(many=True)
    pending_settlements = MoneyField()
    # داخل المدى.
    opening = MoneyField()
    closing = MoneyField()
    movement_debit = MoneyField()
    movement_credit = MoneyField()
    lines = CustodyStatementLineSerializer(many=True)


class CustodyStatementView(APIView):
    @extend_schema(
        operation_id="custody_statement",
        parameters=[
            OpenApiParameter("date_from", OpenApiTypes.DATE),
            OpenApiParameter("date_to", OpenApiTypes.DATE),
        ],
        responses={200: CustodyStatementSerializer, **ERRORS},
    )
    def get(self, request, pk: int):
        row = reading.custodian_for(request.user, pk)
        params = _params(_RangeSerializer, request)
        body = present.statement(row, params["date_from"], params["date_to"])
        return Response(CustodyStatementSerializer(body).data)


# ---------- الجرد ----------


class CountPreviewRequestSerializer(serializers.Serializer):
    custodian = serializers.IntegerField(min_value=1)
    cash_counted = MoneyField()
    receipts_total = MoneyField()


class CountWriteSerializer(CountPreviewRequestSerializer):
    note = serializers.CharField(max_length=500, allow_blank=True, required=False, default="")


class CountPreviewSerializer(serializers.Serializer):
    expected = MoneyField()
    difference = MoneyField()
    pending_settlements = MoneyField()
    note_required = serializers.BooleanField()


class CustodyCountSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    custodian = serializers.IntegerField()
    custodian_name = serializers.CharField()
    counted_at = serializers.DateTimeField()
    cash_counted = MoneyField()
    receipts_total = MoneyField()
    expected = MoneyField()
    difference = MoneyField()
    note = serializers.CharField(allow_blank=True)
    counted_by = serializers.CharField()


class CountCursor(Cursor):
    ordering = ("-counted_at", "-id")


class CustodyCountsView(ListAPIView):
    financial = True
    permission_classes = [FinancialWrite]
    serializer_class = CustodyCountSerializer
    pagination_class = CountCursor

    def get_queryset(self):
        reading.require_reader(self.request.user)
        rows = CustodyCount.objects.select_related("custodian__payee", "counted_by")
        custodian = self.request.query_params.get("custodian", "")
        return rows.filter(custodian=int(custodian)) if custodian.isdigit() else rows

    def paginate_queryset(self, queryset):
        page = super().paginate_queryset(queryset)
        return [present.count(row) for row in page] if page is not None else None

    @extend_schema(operation_id="custody_counts", parameters=[OpenApiParameter("custodian", int)])
    def get(self, request, *args, **kwargs):
        return super().get(request, *args, **kwargs)

    @extend_schema(
        operation_id="custody_count_record",
        parameters=[_KEY],
        request=CountWriteSerializer,
        responses={201: CustodyCountSerializer, **ERRORS},
    )
    def post(self, request):
        data = _valid(CountWriteSerializer, request)

        def action():
            row = services.record_count(request.user, **data, ip=audit.client_ip(request))
            return Response(CustodyCountSerializer(present.count(row)).data, status=201)

        return idempotency.run(request, action)


class CustodyCountPreviewView(APIView):
    """الفرق كما سيُحفظ، والمراجع يكتب أرقامه. تحسب ولا تكتب."""

    @extend_schema(
        operation_id="custody_count_preview",
        request=CountPreviewRequestSerializer,
        responses={200: CountPreviewSerializer, **ERRORS},
    )
    def post(self, request):
        data = _valid(CountPreviewRequestSerializer, request)
        return Response(CountPreviewSerializer(services.preview_count(request.user, **data)).data)


# ---------- مسار التسوية ----------


class PathDecisionSerializer(serializers.ModelSerializer):
    chosen_path_label = serializers.CharField(source="get_chosen_path_display")
    status = serializers.ChoiceField(choices=RequestStatus.choices)
    status_label = serializers.CharField(source="get_status_display")
    decided_by = serializers.CharField(source="decided_by.full_name")
    confirmed_by = serializers.CharField(source="confirmed_by.full_name", allow_null=True)

    class Meta:
        model = PathDecision
        fields = [
            "id",
            "chosen_path",
            "chosen_path_label",
            "status",
            "status_label",
            "note",
            "decided_by",
            "confirmed_by",
            "confirmed_at",
            "created_at",
        ]
        read_only_fields = fields


class CustodyPathSerializer(serializers.Serializer):
    current = serializers.ChoiceField(choices=CustodySettlementPath.choices)
    current_label = serializers.CharField()
    pending = PathDecisionSerializer(allow_null=True)
    history = PathDecisionSerializer(many=True)


class PathRequestSerializer(NoteSerializer):
    chosen_path = serializers.ChoiceField(choices=CustodySettlementPath.choices)


def _path_response(status: int = 200) -> Response:
    current = services.current_path()
    rows = PathDecision.objects.select_related("decided_by", "confirmed_by")
    body = {
        "current": current,
        "current_label": CustodySettlementPath(current).label,
        "pending": rows.filter(status=RequestStatus.PENDING_DEAN).first(),
        "history": rows.exclude(status=RequestStatus.PENDING_DEAN)[:20],
    }
    return Response(CustodyPathSerializer(body).data, status=status)


class CustodyPathView(_WriteView):
    @extend_schema(operation_id="custody_path", responses={200: CustodyPathSerializer, **ERRORS})
    def get(self, request):
        reading.require_reader(request.user)
        return _path_response()

    @extend_schema(
        operation_id="custody_path_request",
        request=PathRequestSerializer,
        responses={201: CustodyPathSerializer, **ERRORS},
    )
    def post(self, request):
        data = _valid(PathRequestSerializer, request)
        services.request_path(request.user, **data, ip=audit.client_ip(request))
        return _path_response(201)


class CustodyPathActionView(_WriteView):
    """confirm | reject: للعميد."""

    @extend_schema(
        operation_id="custody_path_action",
        request=NoteSerializer,
        responses={200: CustodyPathSerializer, **ERRORS},
    )
    def post(self, request, pk: int, action: str):
        data = _valid(NoteSerializer, request)
        if action not in ("confirm", "reject"):
            raise AppError("NOT_FOUND", "المطلوب غير موجود.", status_code=404)
        services.decide_path(
            request.user,
            pk,
            confirm=action == "confirm",
            note=data["note"],
            ip=audit.client_ip(request),
        )
        return _path_response()
