"""الموازنة السنوية والاحتياط وتقرير الأداء (القسم 12).

القراءة لأدوار الإشراف و`VIEWER`: أرقام إجمالية بلا أسماء أفراد. الكتابة لصاحب كل إجراء:
الوكيل يُدخل ويرسل، العميد يؤكد، والمراجع الداخلي ينشئ المناقلة وينفّذها. الخدمة تعيد الفحص.
"""

from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.models import YearStatus
from budgets import budget_service, reporting, reserve_service
from budgets.models import BudgetStatus, SupplementStatus, TransferStatus
from core import audit, authority, idempotency
from core.api.access import ERRORS, _valid
from core.api.common import AttachmentRefSerializer, MoneyField, NoteSerializer
from core.errors import AppError
from core.permissions import FinancialWrite

_KEY = OpenApiParameter(
    idempotency.HEADER, str, OpenApiParameter.HEADER, required=True, description="مفتاح عدم التكرار"
)


def _reader(request) -> None:
    if not authority.can_read_aggregates(request.user):
        raise AppError("PERMISSION_DENIED", "ليست لديك صلاحية لهذه الشاشة.", status_code=403)


class RateField(serializers.DecimalField):
    def __init__(self, **kwargs):
        super().__init__(max_digits=18, decimal_places=6, **kwargs)


class BudgetItemInfoSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    code = serializers.CharField()
    name = serializers.CharField()
    is_reserve = serializers.BooleanField()
    is_active = serializers.BooleanField()


class BudgetAccountRefSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    code = serializers.CharField()
    name = serializers.CharField()


# ---------- السنوات ----------


class BudgetYearSerializer(serializers.Serializer):
    year = serializers.IntegerField()
    year_status = serializers.ChoiceField(choices=YearStatus.choices)
    status = serializers.ChoiceField(choices=BudgetStatus.choices, allow_null=True)
    status_label = serializers.CharField()
    can_create = serializers.BooleanField()


class BudgetCreateSerializer(serializers.Serializer):
    year = serializers.IntegerField(min_value=1)


PENDING_ACTIONS = [("CONFIRM", "تأكيد"), ("EXECUTE", "تنفيذ")]


class BudgetPendingSerializer(serializers.Serializer):
    """ما ينتظر المستخدم من الموازنة. `action` ما يُطلب منه: تأكيد، أو تنفيذ مناقلة اكتمل تأكيدها."""

    kind = serializers.ChoiceField(choices=reporting.PendingKind.choices)
    id = serializers.IntegerField()
    year = serializers.IntegerField()
    action = serializers.ChoiceField(choices=PENDING_ACTIONS)
    title = serializers.CharField()
    subject = serializers.CharField()
    amount = MoneyField()
    requested_by = serializers.CharField()
    created_at = serializers.DateTimeField()
    attachment = AttachmentRefSerializer(allow_null=True)


class BudgetPendingView(APIView):
    @extend_schema(
        operation_id="budgets_pending", responses={200: BudgetPendingSerializer(many=True)}
    )
    def get(self, request):
        if authority.reading_role(request.user) is None:
            raise AppError("PERMISSION_DENIED", "ليست لديك صلاحية لهذه الشاشة.", status_code=403)
        return Response(BudgetPendingSerializer(reporting.pending(request.user), many=True).data)


# ---------- شاشة الإدخال ----------


class HistoricalYearSerializer(serializers.Serializer):
    """عمود "سنة سابقة (تاريخي)": سنته ومداه، وما لا بند له فيه. لا يُجمع مع رقم من الدفاتر."""

    year = serializers.IntegerField()
    date_from = serializers.DateField()
    date_to = serializers.DateField()
    unclassified = MoneyField()
    total = MoneyField()


class BudgetLineSerializer(serializers.Serializer):
    item = BudgetItemInfoSerializer()
    ceiling = MoneyField()
    pre_golive_actual = MoneyField()
    pre_golive_transfer = MoneyField()
    historical = MoneyField()


class BudgetSectionSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    name = serializers.CharField()
    total = MoneyField()
    lines = BudgetLineSerializer(many=True)


class BudgetChapterSerializer(serializers.Serializer):
    no = serializers.IntegerField()
    name = serializers.CharField()
    total = MoneyField()
    sections = BudgetSectionSerializer(many=True)


class RevenueEstimateSerializer(serializers.Serializer):
    account = BudgetAccountRefSerializer()
    amount = MoneyField()
    fc_amount = MoneyField(allow_null=True)
    fx_rate = RateField(allow_null=True)
    currency = serializers.CharField(allow_blank=True)


class BudgetTotalsSerializer(serializers.Serializer):
    expenses = MoneyField()
    reserve = MoneyField()
    total = MoneyField()
    revenue = MoneyField()


class BudgetBlockerSerializer(serializers.Serializer):
    code = serializers.CharField()
    message = serializers.CharField()
    accounts = serializers.ListField(child=serializers.CharField())


class BudgetSerializer(serializers.Serializer):
    year = serializers.IntegerField()
    status = serializers.ChoiceField(choices=BudgetStatus.choices)
    status_label = serializers.CharField()
    # ملاحظة العميد حين أعادها للتصحيح.
    note = serializers.CharField(allow_blank=True)
    document = AttachmentRefSerializer(allow_null=True)
    entered_by = serializers.CharField()
    submitted_at = serializers.DateTimeField(allow_null=True)
    confirmed_by = serializers.CharField(allow_null=True)
    confirmed_at = serializers.DateTimeField(allow_null=True)
    # رقم قيد تخصيص الاحتياط، إن تولّد (R53).
    earmark_entry = serializers.IntegerField(allow_null=True)
    pre_golive = serializers.BooleanField()
    chapters = BudgetChapterSerializer(many=True)
    revenue = RevenueEstimateSerializer(many=True)
    historical = HistoricalYearSerializer(allow_null=True)
    totals = BudgetTotalsSerializer()
    unlinked_accounts = serializers.IntegerField()
    blockers = BudgetBlockerSerializer(many=True)
    can_edit = serializers.BooleanField()
    can_submit = serializers.BooleanField()
    can_decide = serializers.BooleanField()


class BudgetLineWriteSerializer(serializers.Serializer):
    item = serializers.IntegerField(min_value=1)
    ceiling = MoneyField(required=False, allow_null=True)
    pre_golive_actual = MoneyField(required=False, allow_null=True)
    pre_golive_transfer = MoneyField(required=False, allow_null=True)


class RevenueWriteSerializer(serializers.Serializer):
    account = serializers.IntegerField(min_value=1)
    amount = MoneyField(required=False, allow_null=True)
    fc_amount = MoneyField(required=False, allow_null=True)
    fx_rate = RateField(required=False, allow_null=True, min_value=0)


class BudgetWriteSerializer(serializers.Serializer):
    """ما يُرسل يُحفظ: سطور السقوف المذكورة، وتقديرات الإيرادات كاملة إن أُرسلت، والوثيقة."""

    lines = BudgetLineWriteSerializer(many=True, required=False)
    revenue = RevenueWriteSerializer(many=True, required=False)
    document = serializers.IntegerField(min_value=1, required=False, allow_null=True)


def _budget(request, year: int, status: int = 200) -> Response:
    body = reporting.entry(request.user, budget_service.get(year))
    return Response(BudgetSerializer(body).data, status=status)


class BudgetsView(APIView):
    financial = True
    permission_classes = [FinancialWrite]

    @extend_schema(operation_id="budgets_list", responses={200: BudgetYearSerializer(many=True)})
    def get(self, request):
        _reader(request)
        return Response(BudgetYearSerializer(reporting.years(request.user), many=True).data)

    @extend_schema(
        operation_id="budgets_create",
        request=BudgetCreateSerializer,
        responses={201: BudgetSerializer, **ERRORS},
    )
    def post(self, request):
        data = _valid(BudgetCreateSerializer, request)
        budget_service.create_budget(request.user, data["year"], ip=audit.client_ip(request))
        return _budget(request, data["year"], status=201)


class BudgetView(APIView):
    financial = True
    permission_classes = [FinancialWrite]

    @extend_schema(operation_id="budgets_retrieve", responses={200: BudgetSerializer, **ERRORS})
    def get(self, request, year: int):
        _reader(request)
        return _budget(request, year)

    @extend_schema(
        operation_id="budgets_update",
        request=BudgetWriteSerializer,
        responses={200: BudgetSerializer, **ERRORS},
    )
    def put(self, request, year: int):
        data = _valid(BudgetWriteSerializer, request)
        budget_service.save_budget(
            request.user,
            year,
            lines=data.get("lines"),
            revenue=data.get("revenue"),
            document_id=data.get("document"),
            ip=audit.client_ip(request),
        )
        return _budget(request, year)


class BudgetSubmitView(APIView):
    financial = True
    permission_classes = [FinancialWrite]

    @extend_schema(
        operation_id="budgets_submit", request=None, responses={200: BudgetSerializer, **ERRORS}
    )
    def post(self, request, year: int):
        budget_service.submit_budget(request.user, year, ip=audit.client_ip(request))
        return _budget(request, year)


class BudgetDecisionView(APIView):
    """confirm | return: للعميد. التأكيد يولّد قيد تخصيص الاحتياط، فيحمل مفتاح عدم التكرار."""

    financial = True
    permission_classes = [FinancialWrite]

    @extend_schema(
        operation_id="budgets_decide",
        parameters=[_KEY],
        request=NoteSerializer,
        responses={200: BudgetSerializer, **ERRORS},
    )
    def post(self, request, year: int, action: str):
        data = _valid(NoteSerializer, request)
        if action not in ("confirm", "return"):
            raise AppError("NOT_FOUND", "المطلوب غير موجود.", status_code=404)

        def run():
            budget_service.decide_budget(
                request.user,
                year,
                confirm=action == "confirm",
                note=data["note"],
                ip=audit.client_ip(request),
            )
            return _budget(request, year)

        return idempotency.run(request, run, scope=action)


# ---------- تقرير الأداء ----------


class HeldVoucherSerializer(serializers.Serializer):
    voucher = serializers.IntegerField()
    title = serializers.CharField()
    description = serializers.CharField(allow_blank=True)
    overrun = MoneyField()


class PerformanceTotalSerializer(serializers.Serializer):
    approved = MoneyField()
    supplements = MoneyField()
    # من الاحتياط: ما ورد إلى البند، ولبند الاحتياط ما خرج منه سالباً.
    covered = serializers.DecimalField(max_digits=18, decimal_places=2)
    effective = MoneyField()
    actual = serializers.DecimalField(max_digits=18, decimal_places=2)
    committed = MoneyField()
    # سالب حين يكون على البند عجز (R57).
    available = serializers.DecimalField(max_digits=18, decimal_places=2)
    # من البيانات التاريخية المنشورة. صفر أيضاً حين لا بيانات: `historical` في التقرير يفرّق.
    historical = MoneyField()
    # نسبة الصرف من السقف الفعّال، مئوية بخانة عشرية. لا شيء حين لا سقف.
    ratio = serializers.CharField(allow_null=True)


class PerformanceItemSerializer(PerformanceTotalSerializer):
    item = BudgetItemInfoSerializer()
    status = serializers.ChoiceField(choices=reporting.ItemStatus.choices)
    status_label = serializers.CharField()
    held = HeldVoucherSerializer(many=True)


class PerformanceSectionSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    name = serializers.CharField()
    total = PerformanceTotalSerializer()
    items = PerformanceItemSerializer(many=True)


class PerformanceChapterSerializer(serializers.Serializer):
    no = serializers.IntegerField()
    name = serializers.CharField()
    total = PerformanceTotalSerializer()
    sections = PerformanceSectionSerializer(many=True)


class PerformanceSerializer(serializers.Serializer):
    year = serializers.IntegerField()
    date_from = serializers.DateField()
    date_to = serializers.DateField()
    year_to_date = serializers.BooleanField()
    warning_threshold = serializers.DecimalField(max_digits=5, decimal_places=4)
    chapters = PerformanceChapterSerializer(many=True)
    items_total = PerformanceTotalSerializer()
    reserve = PerformanceItemSerializer(allow_null=True)
    grand_total = PerformanceTotalSerializer()
    historical = HistoricalYearSerializer(allow_null=True)
    transfers_count = serializers.IntegerField()
    held_count = serializers.IntegerField()


class PerformanceQuerySerializer(serializers.Serializer):
    month = serializers.IntegerField(min_value=1, max_value=12, required=False)
    date_from = serializers.DateField(required=False)
    date_to = serializers.DateField(required=False)


class BudgetReportView(APIView):
    """تقرير أداء الموازنة: لشهر، أو لمدى، أو للسنة حتى تاريخه."""

    @extend_schema(
        operation_id="budgets_report",
        parameters=[PerformanceQuerySerializer],
        responses={200: PerformanceSerializer, **ERRORS},
    )
    def get(self, request, year: int):
        _reader(request)
        query = PerformanceQuerySerializer(data=request.query_params)
        query.is_valid(raise_exception=True)
        budget = budget_service.get(year)
        if budget.status != BudgetStatus.APPROVED:
            raise AppError("BUDGET_NOT_APPROVED", f"لا موازنة معتمدة لسنة {year}.", status_code=409)
        body = reporting.performance(budget, **query.validated_data)
        return Response(PerformanceSerializer(body).data)


# ---------- الاحتياط ----------


class TransferConfirmationSerializer(serializers.Serializer):
    seat = serializers.CharField()
    label = serializers.CharField()
    user = serializers.CharField()
    acting = serializers.BooleanField()
    confirmed_at = serializers.DateTimeField()


class ReserveTransferSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    year = serializers.IntegerField()
    to_item = BudgetItemInfoSerializer()
    amount = MoneyField()
    status = serializers.ChoiceField(choices=TransferStatus.choices)
    status_label = serializers.CharField()
    meeting_date = serializers.DateField()
    attendees = serializers.CharField()
    minutes = AttachmentRefSerializer()
    held_voucher = serializers.IntegerField(allow_null=True)
    to_cash_account = BudgetAccountRefSerializer(allow_null=True)
    created_by = serializers.CharField()
    created_at = serializers.DateTimeField()
    executed_at = serializers.DateTimeField(allow_null=True)
    entry = serializers.IntegerField(allow_null=True)
    confirmations = TransferConfirmationSerializer(many=True)
    # من لم يؤكد بعد من أعضاء اللجنة.
    waiting = serializers.ListField(child=serializers.CharField())
    can_confirm = serializers.BooleanField()
    can_execute = serializers.BooleanField()
    can_withdraw = serializers.BooleanField()


class ReserveSupplementSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    year = serializers.IntegerField()
    amount = MoneyField()
    status = serializers.ChoiceField(choices=SupplementStatus.choices)
    status_label = serializers.CharField()
    decision = AttachmentRefSerializer()
    note = serializers.CharField(allow_blank=True)
    entered_by = serializers.CharField()
    created_at = serializers.DateTimeField()
    confirmed_by = serializers.CharField(allow_null=True)
    decided_at = serializers.DateTimeField(allow_null=True)
    entry = serializers.IntegerField(allow_null=True)
    can_decide = serializers.BooleanField()


class DeficitSerializer(serializers.Serializer):
    item = BudgetItemInfoSerializer()
    amount = MoneyField()


class ReserveHeldSerializer(HeldVoucherSerializer):
    item = BudgetItemInfoSerializer()


class ReserveSerializer(serializers.Serializer):
    year = serializers.IntegerField()
    approved = serializers.BooleanField()
    ceiling = MoneyField()
    supplements = MoneyField()
    transferred = MoneyField()
    available = MoneyField()
    member_confirmation = serializers.BooleanField()
    needs_cash_account = serializers.BooleanField()
    # بنود متاحها سالب: مبلغ العجز الذي يُغطّى من الاحتياط (R57).
    deficits = DeficitSerializer(many=True)
    held = ReserveHeldSerializer(many=True)
    transfers = ReserveTransferSerializer(many=True)
    supplement_requests = ReserveSupplementSerializer(many=True)
    can_transfer = serializers.BooleanField()
    can_supplement = serializers.BooleanField()


class TransferWriteSerializer(serializers.Serializer):
    to_item = serializers.IntegerField(min_value=1)
    amount = MoneyField()
    meeting_date = serializers.DateField()
    attendees = serializers.CharField(max_length=1000)
    minutes = serializers.IntegerField(min_value=1)
    held_voucher = serializers.IntegerField(min_value=1, required=False, allow_null=True)
    to_cash_account = serializers.IntegerField(min_value=1, required=False, allow_null=True)


class SupplementWriteSerializer(serializers.Serializer):
    amount = MoneyField()
    decision = serializers.IntegerField(min_value=1)
    note = serializers.CharField(max_length=500, allow_blank=True, required=False, default="")


class ReserveView(APIView):
    @extend_schema(operation_id="budgets_reserve", responses={200: ReserveSerializer, **ERRORS})
    def get(self, request, year: int):
        _reader(request)
        body = reporting.reserve(request.user, budget_service.get(year))
        return Response(ReserveSerializer(body).data)


class ReserveTransfersView(APIView):
    """R24: ينشئها المراجع الداخلي بمحضرها. بلا تأكيد الأعضاء تُنفَّذ في الطلب نفسه."""

    financial = True
    permission_classes = [FinancialWrite]

    @extend_schema(
        operation_id="reserve_transfers_create",
        parameters=[_KEY],
        request=TransferWriteSerializer,
        responses={201: ReserveTransferSerializer, **ERRORS},
    )
    def post(self, request, year: int):
        data = _valid(TransferWriteSerializer, request)

        def run():
            transfer = reserve_service.create_transfer(
                request.user,
                year,
                to_item_id=data["to_item"],
                amount=data["amount"],
                meeting_date=data["meeting_date"],
                attendees=data["attendees"],
                minutes_id=data["minutes"],
                held_voucher_id=data.get("held_voucher"),
                to_cash_account_id=data.get("to_cash_account"),
                ip=audit.client_ip(request),
            )
            body = reporting.transfer_row(transfer, request.user)
            return Response(ReserveTransferSerializer(body).data, status=201)

        return idempotency.run(request, run)


class ReserveTransferActionView(APIView):
    """confirm: عضو اللجنة. execute | withdraw: المراجع الداخلي."""

    financial = True
    permission_classes = [FinancialWrite]

    @extend_schema(
        operation_id="reserve_transfers_action",
        parameters=[_KEY],
        request=None,
        responses={200: ReserveTransferSerializer, **ERRORS},
    )
    def post(self, request, pk: int, action: str):
        actions = {
            "confirm": reserve_service.confirm_transfer,
            "execute": reserve_service.execute_transfer,
            "withdraw": reserve_service.withdraw_transfer,
        }
        if action not in actions:
            raise AppError("NOT_FOUND", "المطلوب غير موجود.", status_code=404)

        def run():
            transfer = actions[action](request.user, pk, ip=audit.client_ip(request))
            body = reporting.transfer_row(transfer, request.user)
            return Response(ReserveTransferSerializer(body).data)

        return idempotency.run(request, run, scope=action)


class ReserveSupplementsView(APIView):
    """R58: يُدخله الوكيل بقرار اللجنة مرفقاً، لبند الاحتياط وحده."""

    financial = True
    permission_classes = [FinancialWrite]

    @extend_schema(
        operation_id="reserve_supplements_create",
        request=SupplementWriteSerializer,
        responses={201: ReserveSupplementSerializer, **ERRORS},
    )
    def post(self, request, year: int):
        data = _valid(SupplementWriteSerializer, request)
        row = reserve_service.request_supplement(
            request.user,
            year,
            amount=data["amount"],
            decision_id=data["decision"],
            note=data["note"],
            ip=audit.client_ip(request),
        )
        body = reporting.supplement_row(row, request.user)
        return Response(ReserveSupplementSerializer(body).data, status=201)


class ReserveSupplementActionView(APIView):
    """confirm | reject: للعميد. التأكيد يولّد قيد `RESERVE_EARMARK`."""

    financial = True
    permission_classes = [FinancialWrite]

    @extend_schema(
        operation_id="reserve_supplements_action",
        parameters=[_KEY],
        request=NoteSerializer,
        responses={200: ReserveSupplementSerializer, **ERRORS},
    )
    def post(self, request, pk: int, action: str):
        data = _valid(NoteSerializer, request)
        if action not in ("confirm", "reject"):
            raise AppError("NOT_FOUND", "المطلوب غير موجود.", status_code=404)

        def run():
            row = reserve_service.decide_supplement(
                request.user,
                pk,
                confirm=action == "confirm",
                note=data["note"],
                ip=audit.client_ip(request),
            )
            body = reporting.supplement_row(row, request.user)
            return Response(ReserveSupplementSerializer(body).data)

        return idempotency.run(request, run, scope=action)
