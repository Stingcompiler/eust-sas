"""مسارات مطابقة البنك (القسم 14.1). رقيقة: صلاحية، تحقق، استدعاء خدمة.

العمولة البنكية سند `BANK_CHARGE` من مسارات السندات، يُربط بالمطابقة بحقله `reconciliation`.
"""

from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers
from rest_framework.response import Response
from rest_framework.views import APIView

from banking import present, reading, services
from banking.models import ReconciliationStatus
from core import audit, idempotency
from core.api.access import ERRORS, _valid
from core.api.common import MoneyField
from core.permissions import FinancialWrite
from vouchers.api import AccountRefSerializer
from vouchers.models import VoucherStatus, VoucherType

_KEY = OpenApiParameter(
    idempotency.HEADER, str, OpenApiParameter.HEADER, required=True, description="مفتاح عدم التكرار"
)
RECONCILIATION_ACTIONS = [(name, name) for name in ("EDIT", "APPROVE")]


class _WriteView(APIView):
    financial = True
    permission_classes = [FinancialWrite]


# ---------- الأشكال ----------


class BankMonthSerializer(serializers.Serializer):
    period = serializers.IntegerField()
    year = serializers.IntegerField()
    month = serializers.IntegerField()
    end_date = serializers.DateField()
    status = serializers.ChoiceField(choices=services.MonthStatus.choices)
    status_label = serializers.CharField()
    opening = MoneyField()
    closing = MoneyField()
    reconciliation = serializers.IntegerField(allow_null=True)
    overdue = serializers.BooleanField()


class BankAccountSerializer(serializers.Serializer):
    account = AccountRefSerializer()
    is_active = serializers.BooleanField()
    book_balance = MoneyField()
    # عدد الشهور المطلوبة التي انتهت ولم تُعتمد مطابقتها.
    overdue = serializers.IntegerField()
    months = BankMonthSerializer(many=True)


class BankingOverviewSerializer(serializers.Serializer):
    today = serializers.DateField()
    can_prepare = serializers.BooleanField()
    can_approve = serializers.BooleanField()
    accounts = BankAccountSerializer(many=True)


class ReconciliationVoucherSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    type = serializers.ChoiceField(choices=VoucherType.choices)
    type_label = serializers.CharField()
    number = serializers.IntegerField(allow_null=True)
    reference_no = serializers.CharField(allow_blank=True)


class ReconciliationLineSerializer(serializers.Serializer):
    # سطر القيد على حساب البنك.
    id = serializers.IntegerField()
    date = serializers.DateField()
    entry_number = serializers.IntegerField()
    entry_year = serializers.IntegerField()
    description = serializers.CharField(allow_blank=True)
    debit = MoneyField()
    credit = MoneyField()
    cleared = serializers.BooleanField()
    carried = serializers.BooleanField()
    voucher = ReconciliationVoucherSerializer(allow_null=True)


class ReconciliationChargeSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    number = serializers.IntegerField(allow_null=True)
    status = serializers.ChoiceField(choices=VoucherStatus.choices)
    status_label = serializers.CharField()
    effective_date = serializers.DateField(allow_null=True)
    amount = MoneyField()
    description = serializers.CharField(allow_blank=True)


class ReconciliationFileSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    original_name = serializers.CharField()
    mime = serializers.CharField()
    size = serializers.IntegerField()


class ReconciliationBlockerSerializer(serializers.Serializer):
    code = serializers.CharField()
    message = serializers.CharField()


class ReconciliationSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    version = serializers.IntegerField()
    account = AccountRefSerializer()
    period = serializers.IntegerField()
    year = serializers.IntegerField()
    month = serializers.IntegerField()
    start_date = serializers.DateField()
    end_date = serializers.DateField()
    period_status = serializers.CharField()
    status = serializers.ChoiceField(choices=ReconciliationStatus.choices)
    status_label = serializers.CharField()
    statement_balance = MoneyField(allow_null=True)
    statement_file = ReconciliationFileSerializer(allow_null=True)
    # مذكرة التسوية: رصيد الدفاتر، البنود المعلّقة، رصيد الكشف، والفرق.
    book_balance = MoneyField()
    deposits_outstanding = MoneyField()
    payments_outstanding = MoneyField()
    # الفرق غير المفسَّر. فارغ حتى يُدخل رصيد الكشف.
    unexplained = MoneyField(allow_null=True)
    lines = ReconciliationLineSerializer(many=True)
    # بصمة السطور المعروضة وعلاماتها. يعيدها الاعتماد كما هي.
    lines_key = serializers.CharField()
    charges = ReconciliationChargeSerializer(many=True)
    # ما يمنع الاعتماد الآن (R41).
    blockers = ReconciliationBlockerSerializer(many=True)
    prepared_by = serializers.CharField()
    approved_by = serializers.CharField(allow_null=True)
    approved_at = serializers.DateTimeField(allow_null=True)
    actions = serializers.ListField(child=serializers.ChoiceField(choices=RECONCILIATION_ACTIONS))


class ReconciliationOpenSerializer(serializers.Serializer):
    account = serializers.IntegerField(min_value=1)
    year = serializers.IntegerField(min_value=1900, max_value=9999)
    month = serializers.IntegerField(min_value=1, max_value=12)


class ReconciliationWriteSerializer(serializers.Serializer):
    version = serializers.IntegerField(min_value=1)
    statement_balance = MoneyField(required=False, allow_null=True, default=None)
    statement_file = serializers.IntegerField(min_value=1, required=False, allow_null=True)
    # كل السطور التي ظهرت في الكشف، لا ما تغيّر منها.
    cleared = serializers.ListField(
        child=serializers.IntegerField(min_value=1), required=False, max_length=20000
    )


class ReconciliationVersionSerializer(serializers.Serializer):
    version = serializers.IntegerField(min_value=1)
    # `lines_key` كما وصل مع المطابقة المعروضة. قيد رُحّل على الحساب بعدها يغيّر سطورها ولا
    # يغيّر نسختها، فيُرفض الاعتماد حتى تُقرأ من جديد.
    lines_key = serializers.CharField(max_length=64)


def _detail(request, pk: int, status: int = 200) -> Response:
    rec = reading.get_for(request.user, pk)
    return Response(ReconciliationSerializer(present.detail(request.user, rec)).data, status=status)


# ---------- المسارات ----------


class BankingOverviewView(APIView):
    @extend_schema(
        operation_id="banking_overview", responses={200: BankingOverviewSerializer, **ERRORS}
    )
    def get(self, request):
        reading.require_reader(request.user)
        return Response(BankingOverviewSerializer(present.overview(request.user)).data)


class ReconciliationsView(_WriteView):
    @extend_schema(
        operation_id="banking_reconciliations_open",
        request=ReconciliationOpenSerializer,
        responses={201: ReconciliationSerializer, **ERRORS},
    )
    def post(self, request):
        data = _valid(ReconciliationOpenSerializer, request)
        rec = services.open_reconciliation(
            request.user,
            account_id=data["account"],
            year=data["year"],
            month=data["month"],
            ip=audit.client_ip(request),
        )
        return _detail(request, rec.pk, 201)


class ReconciliationView(_WriteView):
    @extend_schema(
        operation_id="banking_reconciliations_get",
        responses={200: ReconciliationSerializer, **ERRORS},
    )
    def get(self, request, pk: int):
        return _detail(request, pk)

    @extend_schema(
        operation_id="banking_reconciliations_update",
        request=ReconciliationWriteSerializer,
        responses={200: ReconciliationSerializer, **ERRORS},
    )
    def put(self, request, pk: int):
        data = _valid(ReconciliationWriteSerializer, request)
        services.update_reconciliation(
            request.user,
            pk,
            version=data["version"],
            statement_balance=data.get("statement_balance"),
            statement_file=data.get("statement_file"),
            cleared=data.get("cleared"),
            ip=audit.client_ip(request),
        )
        return _detail(request, pk)


class ReconciliationApproveView(_WriteView):
    @extend_schema(
        operation_id="banking_reconciliations_approve",
        parameters=[_KEY],
        request=ReconciliationVersionSerializer,
        responses={200: ReconciliationSerializer, **ERRORS},
    )
    def post(self, request, pk: int):
        data = _valid(ReconciliationVersionSerializer, request)

        def action():
            services.approve(
                request.user,
                pk,
                version=data["version"],
                shown=data["lines_key"],
                ip=audit.client_ip(request),
            )
            return _detail(request, pk)

        return idempotency.run(request, action)
