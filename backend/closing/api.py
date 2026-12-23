"""مسارات الإقفال السنوي (القسم 15). رقيقة: صلاحية، تحقق، استدعاء خدمة."""

from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.models import YearStatus
from closing import present, services
from closing.models import ClosingEntryKind, ClosingStage, ClosingStatus
from core import audit, idempotency
from core.api.access import ERRORS, _valid
from core.api.common import AttachmentRefSerializer, MoneyField
from core.permissions import FinancialWrite
from custody import standing
from vouchers.api import AccountRefSerializer
from vouchers.models import VoucherStatus, VoucherType
from workflow.paths import Station

_KEY = OpenApiParameter(
    idempotency.HEADER, str, OpenApiParameter.HEADER, required=True, description="مفتاح عدم التكرار"
)
CLOSING_ACTIONS = [(name, name) for name in present.ACTIONS]


class _WriteView(APIView):
    financial = True
    permission_classes = [FinancialWrite]


# ---------- الأشكال ----------


class ClosingAgeSerializer(serializers.Serializer):
    key = serializers.ChoiceField(choices=standing.AGE_CHOICES)
    label = serializers.CharField()
    amount = MoneyField()


class ClosingCustodianSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    name = serializers.CharField()


class ClosingCustodySerializer(serializers.Serializer):
    custodian = ClosingCustodianSerializer()
    account = AccountRefSerializer()
    balance = MoneyField()
    ages = ClosingAgeSerializer(many=True)


class ClosingBalanceSerializer(serializers.Serializer):
    account = AccountRefSerializer()
    balance = MoneyField()


class ClosingReceivableSerializer(serializers.Serializer):
    account = AccountRefSerializer()
    debtors = serializers.IntegerField()
    balance = MoneyField()


class ClosingVoucherSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    type = serializers.ChoiceField(choices=VoucherType.choices)
    type_label = serializers.CharField()
    description = serializers.CharField(allow_blank=True)
    status = serializers.ChoiceField(choices=VoucherStatus.choices)
    status_label = serializers.CharField()
    station = serializers.ChoiceField(choices=Station.choices, allow_blank=True)
    net = MoneyField()


class ClosingNotesSerializer(serializers.Serializer):
    """ما يُعرض ولا يمنع (القسم 15.1)، على حالة الدفاتر في `as_of`: آخر يوم من السنة."""

    as_of = serializers.DateField()
    custody = ClosingCustodySerializer(many=True)
    deductions = ClosingBalanceSerializer(many=True)
    receivables = ClosingReceivableSerializer(many=True)
    vouchers = ClosingVoucherSerializer(many=True)


class ClosingBlockerSerializer(serializers.Serializer):
    code = serializers.CharField()
    message = serializers.CharField()
    details = serializers.JSONField()


class ClosingRequestSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    stage = serializers.ChoiceField(choices=ClosingStage.choices)
    stage_label = serializers.CharField()
    status = serializers.ChoiceField(choices=ClosingStatus.choices)
    status_label = serializers.CharField()
    requested_by = serializers.CharField()
    requested_at = serializers.DateTimeField()
    reviewed_by = serializers.CharField(allow_null=True)
    reviewed_at = serializers.DateTimeField(allow_null=True)
    decided_by = serializers.CharField(allow_null=True)
    decided_at = serializers.DateTimeField(allow_null=True)
    note = serializers.CharField(allow_blank=True)
    # ما اطّلع عليه المدير المالي لحظة طلبه.
    acknowledged = ClosingNotesSerializer()
    external_report = AttachmentRefSerializer(allow_null=True)


class ClosingTriggerSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    number = serializers.IntegerField()
    year = serializers.IntegerField()


class ClosingEntrySerializer(serializers.Serializer):
    # معرّف القيد في دفتر اليومية.
    id = serializers.IntegerField()
    kind = serializers.ChoiceField(choices=ClosingEntryKind.choices)
    kind_label = serializers.CharField()
    number = serializers.IntegerField()
    year = serializers.IntegerField()
    date = serializers.DateField()
    description = serializers.CharField()
    total = MoneyField()
    supplementary = serializers.BooleanField()
    # القيد الذي استدعى هذا القيد التكميلي.
    trigger = ClosingTriggerSerializer(allow_null=True)


class ClosingYearSerializer(serializers.Serializer):
    year = serializers.IntegerField()
    start_date = serializers.DateField()
    end_date = serializers.DateField()
    status = serializers.ChoiceField(choices=YearStatus.choices)
    status_label = serializers.CharField()
    ended = serializers.BooleanField()
    # المرحلة التي تُطلب الآن. فارغ: سنة جارية أو مقفلة نهائياً.
    next_stage = serializers.ChoiceField(choices=ClosingStage.choices, allow_null=True)
    pending = ClosingRequestSerializer(allow_null=True)
    actions = serializers.ListField(child=serializers.ChoiceField(choices=CLOSING_ACTIONS))


class ClosingOverviewSerializer(serializers.Serializer):
    today = serializers.DateField()
    years = ClosingYearSerializer(many=True)


class ClosingDetailSerializer(ClosingYearSerializer):
    # ما يمنع المرحلة القادمة الآن (R37، R57).
    blockers = ClosingBlockerSerializer(many=True)
    notes = ClosingNotesSerializer()
    requests = ClosingRequestSerializer(many=True)
    entries = ClosingEntrySerializer(many=True)


class ClosingRequestWriteSerializer(serializers.Serializer):
    stage = serializers.ChoiceField(choices=ClosingStage.choices)
    acknowledged = serializers.BooleanField()
    # تقرير المراجع الخارجي، للإقفال النهائي.
    external_report = serializers.IntegerField(min_value=1, required=False, allow_null=True)


class ClosingReviewSerializer(serializers.Serializer):
    approve = serializers.BooleanField()
    note = serializers.CharField(max_length=500, allow_blank=True, required=False, default="")


class ClosingDecisionSerializer(serializers.Serializer):
    confirm = serializers.BooleanField()
    note = serializers.CharField(max_length=500, allow_blank=True, required=False, default="")


def _detail(request, year: int, status: int = 200) -> Response:
    data = present.detail(request.user, year)
    return Response(ClosingDetailSerializer(data).data, status=status)


# ---------- المسارات ----------


class ClosingOverviewView(APIView):
    @extend_schema(
        operation_id="closing_overview", responses={200: ClosingOverviewSerializer, **ERRORS}
    )
    def get(self, request):
        return Response(ClosingOverviewSerializer(present.overview(request.user)).data)


class ClosingYearView(APIView):
    @extend_schema(
        operation_id="closing_year_get", responses={200: ClosingDetailSerializer, **ERRORS}
    )
    def get(self, request, year: int):
        return _detail(request, year)


class ClosingRequestsView(_WriteView):
    @extend_schema(
        operation_id="closing_request",
        parameters=[_KEY],
        request=ClosingRequestWriteSerializer,
        responses={201: ClosingDetailSerializer, **ERRORS},
    )
    def post(self, request, year: int):
        data = _valid(ClosingRequestWriteSerializer, request)

        def action():
            services.request_closing(
                request.user,
                year,
                stage=data["stage"],
                acknowledged=data["acknowledged"],
                report_id=data.get("external_report"),
                ip=audit.client_ip(request),
            )
            return _detail(request, year, 201)

        return idempotency.run(request, action)


class ClosingWithdrawView(_WriteView):
    @extend_schema(
        operation_id="closing_withdraw",
        request=None,
        responses={200: ClosingDetailSerializer, **ERRORS},
    )
    def post(self, request, pk: int):
        closing = services.withdraw(request.user, pk, ip=audit.client_ip(request))
        return _detail(request, closing.fiscal_year.year)


class ClosingReviewView(_WriteView):
    @extend_schema(
        operation_id="closing_review",
        parameters=[_KEY],
        request=ClosingReviewSerializer,
        responses={200: ClosingDetailSerializer, **ERRORS},
    )
    def post(self, request, pk: int):
        data = _valid(ClosingReviewSerializer, request)

        def action():
            closing = services.review(
                request.user,
                pk,
                approve=data["approve"],
                note=data["note"],
                ip=audit.client_ip(request),
            )
            return _detail(request, closing.fiscal_year.year)

        return idempotency.run(request, action)


class ClosingDecideView(_WriteView):
    @extend_schema(
        operation_id="closing_decide",
        parameters=[_KEY],
        request=ClosingDecisionSerializer,
        responses={200: ClosingDetailSerializer, **ERRORS},
    )
    def post(self, request, pk: int):
        data = _valid(ClosingDecisionSerializer, request)

        def action():
            closing = services.decide(
                request.user,
                pk,
                confirm=data["confirm"],
                note=data["note"],
                ip=audit.client_ip(request),
            )
            return _detail(request, closing.fiscal_year.year)

        return idempotency.run(request, action)
