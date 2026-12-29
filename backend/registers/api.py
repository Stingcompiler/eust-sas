"""مسارات عقود الإيجار وسجل الأصول (القسم 16). رقيقة: صلاحية، تحقق، استدعاء خدمة."""

from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers
from rest_framework.generics import ListAPIView
from rest_framework.response import Response
from rest_framework.views import APIView

from core import audit, idempotency
from core.api.access import ERRORS, _valid
from core.api.common import AttachmentRefSerializer, Cursor, MoneyField
from core.errors import AppError
from core.permissions import FinancialWrite
from registers import assets, lease_services, leases, present, reading
from registers.models import AssetStatus, LeaseStatus, Premises, RecoveryKind
from vouchers.api import AccountRefSerializer, PayeeRefSerializer
from vouchers.models import Voucher, VoucherType

_KEY = OpenApiParameter(
    idempotency.HEADER, str, OpenApiParameter.HEADER, required=True, description="مفتاح عدم التكرار"
)
LEASE_ACTIONS = [(name, name) for name in ("CONFIRM", "REJECT", "WITHDRAW", "SUPERSEDE")]
ASSET_ACTIONS = [(name, name) for name in ("UPDATE", "DISPOSE")]
LARGER = [("LEDGER", "رصيد الحساب أكبر"), ("CARDS", "مجموع البطاقات أكبر")]


class _WriteView(APIView):
    financial = True
    permission_classes = [FinancialWrite]


class RegisterVoucherSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    type = serializers.ChoiceField(choices=VoucherType.choices)
    type_label = serializers.CharField()
    number = serializers.IntegerField(allow_null=True)
    year = serializers.IntegerField(allow_null=True)
    date = serializers.DateField()


# ---------- أشكال العقود ----------


class PremisesSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    name = serializers.CharField()
    location = serializers.CharField(allow_blank=True)


class PremisesWriteSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=200)
    location = serializers.CharField(max_length=200, allow_blank=True, required=False, default="")


class LeaseAgeSerializer(serializers.Serializer):
    key = serializers.ChoiceField(choices=leases.AGE_CHOICES)
    label = serializers.CharField()
    amount = MoneyField()


class LeaseRowSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    tenant = PayeeRefSerializer()
    premises = PremisesSerializer()
    monthly_rent = MoneyField()
    start_date = serializers.DateField()
    end_date = serializers.DateField()
    # آخر يوم سرى فيه عقد أُلغي بعقد بعده.
    ended_on = serializers.DateField(allow_null=True)
    due_day = serializers.IntegerField()
    deposit_amount = MoneyField()
    status = serializers.ChoiceField(choices=LeaseStatus.choices)
    status_label = serializers.CharField()
    due = MoneyField()
    paid = MoneyField()
    prepaid = MoneyField()
    overdue = MoneyField()
    overdue_months = serializers.IntegerField()
    ages = LeaseAgeSerializer(many=True)
    deposit_held = MoneyField()


class LeaseTotalsSerializer(serializers.Serializer):
    due = MoneyField()
    paid = MoneyField()
    overdue = MoneyField()
    deposit_held = MoneyField()


class LeaseReportSerializer(serializers.Serializer):
    today = serializers.DateField()
    can_create = serializers.BooleanField()
    totals = LeaseTotalsSerializer()
    rows = LeaseRowSerializer(many=True)


class LeaseMonthSerializer(serializers.Serializer):
    month = serializers.DateField()
    due_on = serializers.DateField()
    rent = MoneyField()
    paid = MoneyField()
    remaining = MoneyField()
    is_due = serializers.BooleanField()
    overdue = MoneyField()
    days_late = serializers.IntegerField(allow_null=True)


class LeaseMovementSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    voucher = RegisterVoucherSerializer()
    account = AccountRefSerializer()
    rent_month = serializers.DateField(allow_null=True)
    amount = MoneyField()


class LeaseSerializer(LeaseRowSerializer):
    attachment = AttachmentRefSerializer()
    entered_by = serializers.CharField()
    confirmed_by = serializers.CharField(allow_null=True)
    confirmed_at = serializers.DateTimeField(allow_null=True)
    rejection_reason = serializers.CharField(allow_blank=True)
    supersedes = serializers.IntegerField(allow_null=True)
    superseded_by = serializers.IntegerField(allow_null=True)
    months = LeaseMonthSerializer(many=True)
    movements = LeaseMovementSerializer(many=True)
    actions = serializers.ListField(child=serializers.ChoiceField(choices=LEASE_ACTIONS))


class LeaseWriteSerializer(serializers.Serializer):
    tenant = serializers.IntegerField(min_value=1)
    premises = serializers.IntegerField(min_value=1)
    monthly_rent = MoneyField()
    start_date = serializers.DateField()
    end_date = serializers.DateField()
    due_day = serializers.IntegerField(min_value=1, max_value=31)
    deposit_amount = MoneyField(required=False, default=leases.ZERO)
    attachment = serializers.IntegerField(min_value=1, required=False, allow_null=True)
    supersedes = serializers.IntegerField(min_value=1, required=False, allow_null=True)


class LeaseRejectSerializer(serializers.Serializer):
    reason = serializers.CharField(max_length=500)


class LeaseOptionMonthSerializer(serializers.Serializer):
    month = serializers.DateField()
    due_on = serializers.DateField()
    # الباقي من إيجار الشهر بعد المقبوض وما في سندات تنتظر التأكيد.
    remaining = MoneyField()


class LeaseOptionSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    tenant = PayeeRefSerializer()
    premises = serializers.CharField()
    status = serializers.ChoiceField(choices=LeaseStatus.choices)
    status_label = serializers.CharField()
    deposit_held = MoneyField()
    # فارغة لمن يردّ التأمين ولا يقبض الإيجار.
    months = LeaseOptionMonthSerializer(many=True)


# ---------- مسارات العقود ----------


def _lease(request, pk: int, status: int = 200) -> Response:
    reading.require_leases(request.user)
    lease = leases.rows().filter(pk=pk).first()
    if lease is None:
        raise AppError("NOT_FOUND", "العقد غير موجود.", status_code=404)
    return Response(LeaseSerializer(present.lease_detail(request.user, lease)).data, status=status)


class PremisesListView(_WriteView):
    @extend_schema(
        operation_id="premises_list", responses={200: PremisesSerializer(many=True), **ERRORS}
    )
    def get(self, request):
        reading.require_leases(request.user)
        return Response(PremisesSerializer(Premises.objects.all(), many=True).data)

    @extend_schema(
        operation_id="premises_create",
        request=PremisesWriteSerializer,
        responses={201: PremisesSerializer, **ERRORS},
    )
    def post(self, request):
        data = _valid(PremisesWriteSerializer, request)
        row = lease_services.save_premises(request.user, ip=audit.client_ip(request), **data)
        return Response(PremisesSerializer(row).data, status=201)


class PremisesView(_WriteView):
    @extend_schema(
        operation_id="premises_update",
        request=PremisesWriteSerializer,
        responses={200: PremisesSerializer, **ERRORS},
    )
    def put(self, request, pk: int):
        data = _valid(PremisesWriteSerializer, request)
        row = lease_services.save_premises(request.user, pk=pk, ip=audit.client_ip(request), **data)
        return Response(PremisesSerializer(row).data)


class LeasesView(_WriteView):
    """تقرير العقود: لكل مستأجر المستحق والمدفوع والمتأخر بأعماره والتأمين ونهاية العقد."""

    @extend_schema(operation_id="leases_list", responses={200: LeaseReportSerializer, **ERRORS})
    def get(self, request):
        reading.require_leases(request.user)
        return Response(LeaseReportSerializer(present.lease_list(request.user)).data)

    @extend_schema(
        operation_id="leases_create",
        request=LeaseWriteSerializer,
        responses={201: LeaseSerializer, **ERRORS},
    )
    def post(self, request):
        data = _valid(LeaseWriteSerializer, request)
        lease = lease_services.create_lease(request.user, ip=audit.client_ip(request), **data)
        return _lease(request, lease.pk, 201)


class LeaseView(_WriteView):
    @extend_schema(operation_id="leases_get", responses={200: LeaseSerializer, **ERRORS})
    def get(self, request, pk: int):
        return _lease(request, pk)

    @extend_schema(operation_id="leases_withdraw", responses={204: None, **ERRORS})
    def delete(self, request, pk: int):
        lease_services.withdraw_lease(request.user, pk, ip=audit.client_ip(request))
        return Response(status=204)


class LeaseConfirmView(_WriteView):
    @extend_schema(
        operation_id="leases_confirm",
        parameters=[_KEY],
        request=None,
        responses={200: LeaseSerializer, **ERRORS},
    )
    def post(self, request, pk: int):
        def action():
            lease_services.confirm_lease(request.user, pk, ip=audit.client_ip(request))
            return _lease(request, pk)

        return idempotency.run(request, action)


class LeaseRejectView(_WriteView):
    @extend_schema(
        operation_id="leases_reject",
        parameters=[_KEY],
        request=LeaseRejectSerializer,
        responses={200: LeaseSerializer, **ERRORS},
    )
    def post(self, request, pk: int):
        data = _valid(LeaseRejectSerializer, request)

        def action():
            lease_services.reject_lease(
                request.user, pk, reason=data["reason"], ip=audit.client_ip(request)
            )
            return _lease(request, pk)

        return idempotency.run(request, action)


class LeaseOptionsView(APIView):
    @extend_schema(
        operation_id="leases_options",
        parameters=[OpenApiParameter("voucher", int, description="السند الذي يُعدَّل")],
        responses={200: LeaseOptionSerializer(many=True), **ERRORS},
    )
    def get(self, request):
        deposits = reading.deposits_only(request.user)
        raw = request.query_params.get("voucher", "")
        voucher = Voucher.objects.filter(pk=int(raw)).first() if raw.isdigit() else None
        rows = present.lease_options(voucher, deposits_only=deposits)
        return Response(LeaseOptionSerializer(rows, many=True).data)


# ---------- أشكال الأصول ----------


class AssetRowSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    description = serializers.CharField()
    serial_no = serializers.CharField(allow_blank=True)
    account = AccountRefSerializer()
    location = serializers.CharField(allow_blank=True)
    keeper = serializers.CharField(allow_blank=True)
    acquired_on = serializers.DateField(allow_null=True)
    cost = MoneyField()
    status = serializers.ChoiceField(choices=AssetStatus.choices)
    status_label = serializers.CharField()


class AssetChangeSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    changed_on = serializers.DateField()
    from_location = serializers.CharField(allow_blank=True)
    to_location = serializers.CharField(allow_blank=True)
    from_keeper = serializers.CharField(allow_blank=True)
    to_keeper = serializers.CharField(allow_blank=True)
    from_status = serializers.ChoiceField(choices=AssetStatus.choices)
    from_status_label = serializers.CharField()
    to_status = serializers.ChoiceField(choices=AssetStatus.choices)
    to_status_label = serializers.CharField()
    note = serializers.CharField(allow_blank=True)
    recorded_by = serializers.CharField()


class AssetRecoveryRefSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    request = serializers.IntegerField()
    kind = serializers.ChoiceField(choices=RecoveryKind.choices)
    kind_label = serializers.CharField()
    amount = MoneyField()


class AssetSerializer(AssetRowSerializer):
    voucher = RegisterVoucherSerializer()
    voucher_line_no = serializers.IntegerField()
    disposal_decision = AttachmentRefSerializer(allow_null=True)
    changes = AssetChangeSerializer(many=True)
    recoveries = AssetRecoveryRefSerializer(many=True)
    actions = serializers.ListField(child=serializers.ChoiceField(choices=ASSET_ACTIONS))


class AssetFilterSerializer(serializers.Serializer):
    account = serializers.IntegerField(min_value=1, required=False)
    status = serializers.ChoiceField(choices=AssetStatus.choices, required=False)
    q = serializers.CharField(required=False, allow_blank=True, max_length=100)


class AssetWriteSerializer(serializers.Serializer):
    location = serializers.CharField(max_length=200, allow_blank=True)
    keeper = serializers.CharField(max_length=200, allow_blank=True)
    status = serializers.ChoiceField(choices=AssetStatus.choices)
    # فارغ: اليوم.
    changed_on = serializers.DateField(required=False, allow_null=True)
    note = serializers.CharField(max_length=500, allow_blank=True, required=False, default="")


class AssetDisposeSerializer(serializers.Serializer):
    attachment = serializers.IntegerField(min_value=1, required=False, allow_null=True)
    disposed_on = serializers.DateField(required=False, allow_null=True)
    note = serializers.CharField(max_length=500, allow_blank=True, required=False, default="")


class AssetMatchRowSerializer(serializers.Serializer):
    account = AccountRefSerializer()
    count = serializers.IntegerField()
    cards = MoneyField()
    ledger = MoneyField()
    difference = MoneyField()
    larger = serializers.ChoiceField(choices=LARGER, allow_blank=True)


class AssetMatchSerializer(serializers.Serializer):
    matched = serializers.BooleanField()
    cards_total = MoneyField()
    ledger_total = MoneyField()
    accounts = AssetMatchRowSerializer(many=True)


# ---------- مسارات الأصول ----------


def _asset(request, pk: int) -> Response:
    reading.require_assets(request.user)
    asset = assets.rows().filter(pk=pk).first()
    if asset is None:
        raise AppError("NOT_FOUND", "بطاقة الأصل غير موجودة.", status_code=404)
    return Response(AssetSerializer(present.asset_detail(request.user, asset)).data)


class AssetsView(ListAPIView):
    serializer_class = AssetRowSerializer
    pagination_class = Cursor

    def get_queryset(self):
        reading.require_assets(self.request.user)
        data = AssetFilterSerializer(data=self.request.query_params)
        data.is_valid(raise_exception=True)
        filters = data.validated_data
        return assets.search(
            account=filters.get("account"),
            status=filters.get("status"),
            text=filters.get("q") or "",
        )

    @extend_schema(
        operation_id="assets_list",
        parameters=[AssetFilterSerializer],
        responses={200: AssetRowSerializer(many=True), **ERRORS},
    )
    def get(self, request, *args, **kwargs):
        return super().get(request, *args, **kwargs)

    def get_serializer(self, *args, **kwargs):
        if args and kwargs.get("many"):
            args = ([present.asset_row(asset) for asset in args[0]], *args[1:])
        return super().get_serializer(*args, **kwargs)


class AssetMatchView(APIView):
    @extend_schema(operation_id="assets_match", responses={200: AssetMatchSerializer, **ERRORS})
    def get(self, request):
        reading.require_assets(request.user)
        return Response(AssetMatchSerializer(present.asset_match()).data)


class AssetView(_WriteView):
    @extend_schema(operation_id="assets_get", responses={200: AssetSerializer, **ERRORS})
    def get(self, request, pk: int):
        return _asset(request, pk)

    @extend_schema(
        operation_id="assets_update",
        request=AssetWriteSerializer,
        responses={200: AssetSerializer, **ERRORS},
    )
    def put(self, request, pk: int):
        data = _valid(AssetWriteSerializer, request)
        assets.update_asset(request.user, pk, ip=audit.client_ip(request), **data)
        return _asset(request, pk)


class AssetDisposeView(_WriteView):
    @extend_schema(
        operation_id="assets_dispose",
        parameters=[_KEY],
        request=AssetDisposeSerializer,
        responses={200: AssetSerializer, **ERRORS},
    )
    def post(self, request, pk: int):
        data = _valid(AssetDisposeSerializer, request)

        def action():
            assets.dispose_asset(
                request.user,
                pk,
                attachment=data.get("attachment"),
                disposed_on=data.get("disposed_on"),
                note=data["note"],
                ip=audit.client_ip(request),
            )
            return _asset(request, pk)

        return idempotency.run(request, action)
