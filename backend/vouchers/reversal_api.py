"""مسارات طلبات العكس (القسم 14.3). رقيقة: صلاحية، تحقق، استدعاء خدمة."""

from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers
from rest_framework.generics import ListAPIView
from rest_framework.response import Response
from rest_framework.views import APIView

from core import audit, idempotency
from core.api.access import ERRORS, _valid
from core.api.common import Cursor, MoneyField
from core.errors import AppError
from core.permissions import FinancialWrite
from registers.models import AssetStatus, RecoveryKind
from vouchers import reversal
from vouchers.api import (
    AccountRefSerializer,
    ChoiceSerializer,
    PayeeRefSerializer,
    PostedEntrySerializer,
)
from vouchers.models import (
    Recovery,
    ReversalCase,
    ReversalRequest,
    ReversalScope,
    ReversalStatus,
    VoucherStatus,
    VoucherType,
)

_KEY = OpenApiParameter(
    idempotency.HEADER, str, OpenApiParameter.HEADER, required=True, description="مفتاح عدم التكرار"
)
REVERSAL_ACTIONS = [(name, name) for name in ("APPROVE", "REJECT", "RECEIVE", "WITHDRAW")]


class _WriteView(APIView):
    financial = True
    permission_classes = [FinancialWrite]


# ---------- الأشكال ----------


class ReversalOptionAssetSerializer(serializers.Serializer):
    """بطاقة من بطاقات سطر أصل ثابت، وحقها الآن (R35: لكل بطاقة مرة)."""

    id = serializers.IntegerField()
    description = serializers.CharField()
    serial_no = serializers.CharField(allow_blank=True)
    cost = MoneyField()
    status = serializers.ChoiceField(choices=AssetStatus.choices)
    status_label = serializers.CharField()
    pending_request = serializers.IntegerField(allow_null=True)
    recovered = serializers.BooleanField()
    can_return = serializers.BooleanField()
    can_reduce = serializers.BooleanField()


class ReversalOptionLineSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    line_no = serializers.IntegerField()
    # الحساب الذي يحمل المبلغ الآن (R56).
    account = AccountRefSerializer()
    payee = PayeeRefSerializer(allow_null=True)
    description = serializers.CharField(allow_blank=True)
    amount = MoneyField()
    recovery = serializers.ChoiceField(choices=Recovery.choices)
    recovered_amount = MoneyField()
    reclassified = serializers.BooleanField()
    # طلب على السطر لم ينتهِ أمره.
    pending_request = serializers.IntegerField(allow_null=True)
    can_reclassify = serializers.BooleanField()
    can_recover = serializers.BooleanField()
    # سطر أصل ثابت: يُسترد باختيار بطاقاته، لا بمبلغ يُكتب.
    is_asset = serializers.BooleanField()
    assets = ReversalOptionAssetSerializer(many=True)


class ReversalOptionEmployeeSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    payee = PayeeRefSerializer()
    gross = MoneyField()
    net = MoneyField()
    recovery = serializers.ChoiceField(choices=Recovery.choices)
    pending_request = serializers.IntegerField(allow_null=True)
    can_recover = serializers.BooleanField()


class ReversalOptionsSerializer(serializers.Serializer):
    can_request = serializers.BooleanField()
    # لماذا لا يُعكس هذا السند، إن كان لا يُعكس.
    blocked_reason = serializers.CharField(allow_blank=True)
    cases = ChoiceSerializer(many=True)
    lines = ReversalOptionLineSerializer(many=True)
    # كشف المرتبات يُعكس لموظف بعينه.
    employees = ReversalOptionEmployeeSerializer(many=True)
    target_accounts = AccountRefSerializer(many=True)
    # لإعادة تصنيف سطر أصل ثابت.
    asset_accounts = AccountRefSerializer(many=True)
    cash_accounts = AccountRefSerializer(many=True)


class ReversalAssetWriteSerializer(serializers.Serializer):
    asset = serializers.IntegerField(min_value=1)
    kind = serializers.ChoiceField(choices=RecoveryKind.choices)
    # ما استُرد من ثمن أصل بقي. المُعاد للمورّد بتكلفته كاملة، ولا مبلغ له هنا.
    amount = MoneyField(required=False, allow_null=True)


class ReversalLineWriteSerializer(serializers.Serializer):
    line = serializers.IntegerField(min_value=1)
    # الاسترداد الجزئي: أقل من مبلغ السطر. فارغ: السطر كله.
    amount = MoneyField(required=False, allow_null=True)
    # سطر أصل ثابت: بطاقاته المستردة بدل المبلغ.
    assets = ReversalAssetWriteSerializer(many=True, required=False, max_length=500)


class ReversalWriteSerializer(serializers.Serializer):
    case = serializers.ChoiceField(choices=ReversalCase.choices)
    scope = serializers.ChoiceField(choices=ReversalScope.choices)
    reason = serializers.CharField(max_length=500, trim_whitespace=True)
    lines = ReversalLineWriteSerializer(many=True, required=False, max_length=500)
    employees = serializers.ListField(
        child=serializers.IntegerField(min_value=1), required=False, max_length=2000
    )
    target_account = serializers.IntegerField(min_value=1, required=False, allow_null=True)
    recovered_to_account = serializers.IntegerField(min_value=1, required=False, allow_null=True)
    debtor = serializers.IntegerField(min_value=1, required=False, allow_null=True)


class ReversalVoucherSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    type = serializers.ChoiceField(choices=VoucherType.choices)
    type_label = serializers.CharField()
    number = serializers.IntegerField(allow_null=True)
    year = serializers.IntegerField(allow_null=True)
    description = serializers.CharField()
    status = serializers.ChoiceField(choices=VoucherStatus.choices)
    status_label = serializers.CharField()


class ReversalAssetShareSerializer(serializers.Serializer):
    asset = serializers.IntegerField()
    description = serializers.CharField()
    serial_no = serializers.CharField(allow_blank=True)
    kind = serializers.ChoiceField(choices=RecoveryKind.choices)
    kind_label = serializers.CharField()
    amount = MoneyField()


class ReversalRowSerializer(serializers.Serializer):
    voucher_line = serializers.IntegerField(allow_null=True)
    line_no = serializers.IntegerField(allow_null=True)
    employee = serializers.IntegerField(allow_null=True)
    account = AccountRefSerializer(allow_null=True)
    payee = PayeeRefSerializer(allow_null=True)
    description = serializers.CharField(allow_blank=True)
    line_amount = MoneyField()
    amount = MoneyField()
    assets = ReversalAssetShareSerializer(many=True)


class ReversalSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    version = serializers.IntegerField()
    voucher = ReversalVoucherSerializer()
    scope = serializers.ChoiceField(choices=ReversalScope.choices)
    scope_label = serializers.CharField()
    case = serializers.ChoiceField(choices=ReversalCase.choices)
    case_label = serializers.CharField()
    status = serializers.ChoiceField(choices=ReversalStatus.choices)
    status_label = serializers.CharField()
    reason = serializers.CharField()
    target_account = AccountRefSerializer(allow_null=True)
    recovered_to_account = AccountRefSerializer(allow_null=True)
    debtor = PayeeRefSerializer(allow_null=True)
    amount = MoneyField()
    net_amount = MoneyField(allow_null=True)
    entry_date = serializers.DateField(allow_null=True)
    requested_by = serializers.CharField()
    requested_by_id = serializers.IntegerField()
    requested_at = serializers.DateTimeField()
    fm_approved_by = serializers.CharField(allow_null=True)
    fm_approved_at = serializers.DateTimeField(allow_null=True)
    auditor_approved_by = serializers.CharField(allow_null=True)
    auditor_approved_at = serializers.DateTimeField(allow_null=True)
    received_by = serializers.CharField(allow_null=True)
    rejected_by = serializers.CharField(allow_null=True)
    rejection_reason = serializers.CharField(allow_blank=True)
    posted_at = serializers.DateTimeField(allow_null=True)
    lines = ReversalRowSerializer(many=True)
    # القيد العكسي بعد ترحيله. إيصال الاستلام يُطبع منه.
    entry = PostedEntrySerializer(allow_null=True)
    actions = serializers.ListField(child=serializers.ChoiceField(choices=REVERSAL_ACTIONS))


class ReversalFilterSerializer(serializers.Serializer):
    status = serializers.ChoiceField(choices=ReversalStatus.choices, required=False)
    voucher = serializers.IntegerField(min_value=1, required=False)
    # ما يقف عند المستخدم بدوره.
    waiting = serializers.BooleanField(required=False, default=False)


class ReversalVersionSerializer(serializers.Serializer):
    version = serializers.IntegerField(min_value=1)


class ReversalRejectSerializer(ReversalVersionSerializer):
    reason = serializers.CharField(max_length=500, trim_whitespace=True)


class ReversalReceiveSerializer(ReversalVersionSerializer):
    # تاريخ استلام النقد، وهو تاريخ القيد العكسي. فارغ: اليوم.
    received_on = serializers.DateField(required=False, allow_null=True)


def _detail(request, row: ReversalRequest, status: int = 200) -> Response:
    row = reversal.get_for(request.user, row.pk)
    return Response(ReversalSerializer(reversal.detail(request.user, row)).data, status=status)


# ---------- المسارات ----------


class VoucherReversalOptionsView(APIView):
    @extend_schema(
        operation_id="vouchers_reversal_options",
        responses={200: ReversalOptionsSerializer, **ERRORS},
    )
    def get(self, request, pk: int):
        voucher = reversal.voucher_for(request.user, pk)
        return Response(ReversalOptionsSerializer(reversal.options(request.user, voucher)).data)


class VoucherReversalsView(_WriteView):
    @extend_schema(
        operation_id="vouchers_reversal_request",
        parameters=[_KEY],
        request=ReversalWriteSerializer,
        responses={201: ReversalSerializer, **ERRORS},
    )
    def post(self, request, pk: int):
        data = _valid(ReversalWriteSerializer, request)

        def action():
            row = reversal.request_reversal(request.user, pk, data, ip=audit.client_ip(request))
            return _detail(request, row, 201)

        return idempotency.run(request, action)


class ReversalsView(ListAPIView):
    serializer_class = ReversalSerializer
    pagination_class = Cursor

    def get_queryset(self):
        user = self.request.user
        data = ReversalFilterSerializer(data=self.request.query_params)
        data.is_valid(raise_exception=True)
        filters = data.validated_data
        rows = reversal.inbox(user) if filters.get("waiting") else reversal.visible(user)
        if filters.get("status"):
            rows = rows.filter(status=filters["status"])
        if filters.get("voucher"):
            rows = rows.filter(voucher_id=filters["voucher"])
        return rows.select_related(
            "voucher__fiscal_year",
            "target_account",
            "recovered_to_account",
            "debtor",
            "requested_by",
            "fm_approved_by",
            "auditor_approved_by",
            "received_by",
            "rejected_by",
            "journal_entry__fiscal_year",
        )

    def paginate_queryset(self, queryset):
        page = super().paginate_queryset(queryset)
        if page is None:
            return None
        return [reversal.detail(self.request.user, row) for row in page]

    @extend_schema(
        operation_id="reversals_list",
        parameters=[
            OpenApiParameter("status", str, enum=ReversalStatus.values),
            OpenApiParameter("voucher", int),
            OpenApiParameter("waiting", bool),
        ],
    )
    def get(self, request, *args, **kwargs):
        return super().get(request, *args, **kwargs)


class ReversalView(APIView):
    @extend_schema(operation_id="reversals_get", responses={200: ReversalSerializer, **ERRORS})
    def get(self, request, pk: int):
        return _detail(request, reversal.get_for(request.user, pk))


class ReversalApproveView(_WriteView):
    @extend_schema(
        operation_id="reversals_approve",
        parameters=[_KEY],
        request=ReversalVersionSerializer,
        responses={200: ReversalSerializer, **ERRORS},
    )
    def post(self, request, pk: int):
        data = _valid(ReversalVersionSerializer, request)

        def action():
            row = reversal.approve(
                request.user, pk, version=data["version"], ip=audit.client_ip(request)
            )
            return _detail(request, row)

        return idempotency.run(request, action)


class ReversalReceiveView(_WriteView):
    @extend_schema(
        operation_id="reversals_receive",
        parameters=[_KEY],
        request=ReversalReceiveSerializer,
        responses={200: ReversalSerializer, **ERRORS},
    )
    def post(self, request, pk: int):
        data = _valid(ReversalReceiveSerializer, request)

        def action():
            row = reversal.receive(
                request.user,
                pk,
                version=data["version"],
                received_on=data.get("received_on"),
                ip=audit.client_ip(request),
            )
            return _detail(request, row)

        return idempotency.run(request, action)


class ReversalRejectView(_WriteView):
    @extend_schema(
        operation_id="reversals_reject",
        request=ReversalRejectSerializer,
        responses={200: ReversalSerializer, **ERRORS},
    )
    def post(self, request, pk: int):
        data = _valid(ReversalRejectSerializer, request)
        if not reversal.visible(request.user).filter(pk=pk).exists():
            raise AppError("NOT_FOUND", "طلب العكس غير موجود.", status_code=404)
        row = reversal.reject(
            request.user,
            pk,
            reason=data["reason"],
            version=data["version"],
            ip=audit.client_ip(request),
        )
        return _detail(request, row)
