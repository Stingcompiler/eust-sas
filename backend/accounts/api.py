"""شجرة الحسابات والسنوات والمستفيدون والقسم المالي من المعالج (الأقسام 4.2 و15.5 و19.1)."""

from django.db.models import Exists, OuterRef
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers
from rest_framework.generics import ListAPIView
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts import chart_service, fiscal_service, payee_service
from accounts.models import (
    Account,
    AccountKind,
    FiscalYear,
    Payee,
    PayeeKind,
    PaymentClass,
    Period,
)
from budgets.models import Budget, BudgetItem, BudgetStatus
from core import audit, authority, time
from core.api.access import ERRORS, _valid
from core.api.common import Cursor
from core.errors import AppError
from core.models import FinancialPolicy
from core.permissions import FinancialWrite
from core.roles import FINANCIAL_ROLES, OVERSIGHT_ROLES, Permission, Role
from custody.models import Custodian
from ledger.models import JournalEntry, JournalLine
from payroll.models import PayRequestStatus, ScaleDecision, ScaleKind, StructureLine
from vouchers import opening
from vouchers.models import VoucherStatus


def _require_reading(user, roles) -> None:
    if authority.reading_role(user) not in roles:
        raise AppError("PERMISSION_DENIED", "ليست لديك صلاحية لهذه الشاشة.", status_code=403)


# ---------- الشجرة ----------


class BudgetItemRefSerializer(serializers.ModelSerializer):
    class Meta:
        model = BudgetItem
        fields = ["id", "code", "name"]
        read_only_fields = fields


class AccountSerializer(serializers.ModelSerializer):
    type_label = serializers.CharField(source="get_type_display")
    normal_balance_label = serializers.CharField(source="get_normal_balance_display")
    kind_label = serializers.CharField(source="get_kind_display")
    payment_class_label = serializers.CharField(source="get_payment_class_display")
    budget_item = BudgetItemRefSerializer(allow_null=True)
    budget_linkable = serializers.BooleanField()
    # خصائص الصرف ثابتة: يتغير الاسم والربط فقط.
    flags_locked = serializers.SerializerMethodField()
    has_entries = serializers.SerializerMethodField()
    deletable = serializers.SerializerMethodField()

    class Meta:
        model = Account
        fields = [
            "id",
            "code",
            "name",
            "parent",
            "level",
            "type",
            "type_label",
            "normal_balance",
            "normal_balance_label",
            "is_postable",
            "is_active",
            "is_system",
            "kind",
            "kind_label",
            "currency",
            "requires_payee",
            "requires_attachment",
            "payment_class",
            "payment_class_label",
            "payroll_only",
            "budget_item",
            "budget_exempt",
            "budget_linkable",
            "flags_locked",
            "has_entries",
            "deletable",
        ]
        read_only_fields = fields

    def get_flags_locked(self, account) -> bool:
        return chart_service.flags_locked(account)

    def get_has_entries(self, account) -> bool:
        return account.used

    def get_deletable(self, account) -> bool:
        seeded = account.code in chart_service.SEEDED_CODES
        return account.is_postable and not account.used and not seeded


class AccountsSerializer(serializers.Serializer):
    can_manage = serializers.BooleanField()
    # حسابات نشطة بلا بند ولا إعفاء: تمنع اعتماد الموازنة (R25).
    unlinked = serializers.ListField(child=serializers.CharField())
    accounts = AccountSerializer(many=True)


class AccountWriteSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=200)
    payment_class = serializers.ChoiceField(
        choices=PaymentClass.choices, required=False, default=PaymentClass.NONE
    )
    requires_payee = serializers.BooleanField(required=False, default=False)
    requires_attachment = serializers.BooleanField(required=False, default=False)
    budget_item = serializers.IntegerField(allow_null=True, required=False, default=None)
    budget_exempt = serializers.BooleanField(required=False, default=False)


class AccountCreateSerializer(AccountWriteSerializer):
    category = serializers.IntegerField()
    kind = serializers.ChoiceField(choices=AccountKind.choices, required=False)
    currency = serializers.RegexField(
        r"^([A-Z]{3})?$", required=False, allow_blank=True, default=""
    )


def _accounts():
    return (
        Account.objects.select_related("budget_item")
        .annotate(used=Exists(JournalLine.objects.filter(account=OuterRef("pk"))))
        .order_by("code")
    )


def _account(pk: int) -> dict:
    return AccountSerializer(_accounts().get(pk=pk)).data


def _write_args(data: dict) -> dict:
    return {
        "name": data["name"],
        "payment_class": data["payment_class"],
        "requires_payee": data["requires_payee"],
        "requires_attachment": data["requires_attachment"],
        "budget_item_id": data["budget_item"],
        "budget_exempt": data["budget_exempt"],
    }


class AccountsView(APIView):
    """الشجرة كاملة في رد واحد: لا مبالغ فيها، وتُعرض وتُصفّى دون طلب لكل فرع."""

    financial = True
    permission_classes = [FinancialWrite]

    @extend_schema(operation_id="accounts_list", responses={200: AccountsSerializer})
    def get(self, request):
        _require_reading(request.user, FINANCIAL_ROLES | {Role.VIEWER})
        body = {
            "can_manage": Permission.MANAGE_CHART in authority.effective_permissions(request.user),
            "unlinked": list(chart_service.unlinked_accounts().values_list("code", flat=True)),
            "accounts": _accounts(),
        }
        return Response(AccountsSerializer(body).data)

    @extend_schema(
        operation_id="accounts_create",
        request=AccountCreateSerializer,
        responses={201: AccountSerializer, **ERRORS},
    )
    def post(self, request):
        data = _valid(AccountCreateSerializer, request)
        account = chart_service.create_account(
            request.user,
            category_id=data["category"],
            kind=data.get("kind"),
            currency=data["currency"],
            ip=audit.client_ip(request),
            **_write_args(data),
        )
        return Response(_account(account.pk), status=201)


class AccountView(APIView):
    financial = True
    permission_classes = [FinancialWrite]

    @extend_schema(
        operation_id="accounts_update",
        request=AccountWriteSerializer,
        responses={200: AccountSerializer, **ERRORS},
    )
    def put(self, request, pk: int):
        data = _valid(AccountWriteSerializer, request)
        chart_service.update_account(
            request.user, pk, ip=audit.client_ip(request), **_write_args(data)
        )
        return Response(_account(pk))

    @extend_schema(operation_id="accounts_delete", responses={204: None, **ERRORS})
    def delete(self, request, pk: int):
        chart_service.delete_account(request.user, pk, ip=audit.client_ip(request))
        return Response(status=204)


class AccountActionView(APIView):
    """activate | deactivate"""

    financial = True
    permission_classes = [FinancialWrite]

    @extend_schema(
        operation_id="accounts_action", request=None, responses={200: AccountSerializer, **ERRORS}
    )
    def post(self, request, pk: int, action: str):
        if action not in ("activate", "deactivate"):
            raise AppError("NOT_FOUND", "المطلوب غير موجود.", status_code=404)
        chart_service.set_active(
            request.user, pk, active=action == "activate", ip=audit.client_ip(request)
        )
        return Response(_account(pk))


class KindOptionSerializer(serializers.Serializer):
    value = serializers.ChoiceField(choices=AccountKind.choices)
    label = serializers.CharField()


class AccountSuggestionSerializer(serializers.Serializer):
    code = serializers.CharField()
    kinds = KindOptionSerializer(many=True)


class AccountSuggestView(APIView):
    """الرمز التالي في الفئة. الحفظ يعيد حسابه، فإضافتان معاً لا تأخذان الرمز نفسه."""

    @extend_schema(
        operation_id="accounts_suggest",
        parameters=[OpenApiParameter("category", int, required=True)],
        responses={200: AccountSuggestionSerializer, **ERRORS},
    )
    def get(self, request):
        authority.require_permission(request.user, Permission.MANAGE_CHART)
        raw = request.query_params.get("category", "")
        category = Account.objects.filter(pk=raw, level=3).first() if raw.isdigit() else None
        if category is None:
            raise AppError("CATEGORY_INVALID", "اختر فئة من المستوى الثالث.")
        kinds = [
            {"value": kind, "label": AccountKind(kind).label}
            for kind in chart_service.allowed_kinds(category)
        ]
        body = {"code": chart_service.suggest_code(category), "kinds": kinds}
        return Response(AccountSuggestionSerializer(body).data)


# ---------- السنوات والفترات ----------


class PeriodSerializer(serializers.ModelSerializer):
    status_label = serializers.CharField(source="get_status_display")

    class Meta:
        model = Period
        fields = ["id", "month", "start_date", "end_date", "status", "status_label"]
        read_only_fields = fields


class FiscalYearSerializer(serializers.ModelSerializer):
    status_label = serializers.CharField(source="get_status_display")
    periods = PeriodSerializer(many=True)

    class Meta:
        model = FiscalYear
        fields = ["id", "year", "start_date", "end_date", "status", "status_label", "periods"]
        read_only_fields = fields


class FiscalYearsSerializer(serializers.Serializer):
    go_live_date = serializers.DateField(allow_null=True)
    # السنة التي يستطيع هذا المستخدم إنشاءها الآن. فارغة: لا إنشاء.
    next_year = serializers.IntegerField(allow_null=True)
    # R11: يقفل الفترات ويعيد فتحها المدير المالي وحده.
    may_manage_periods = serializers.BooleanField()
    years = FiscalYearSerializer(many=True)


class FiscalYearsView(APIView):
    financial = True
    permission_classes = [FinancialWrite]

    def _body(self, user) -> dict:
        years = list(FiscalYear.objects.prefetch_related("periods").order_by("-year"))
        for year in years:
            year._prefetched_objects_cache["periods"] = sorted(
                year.periods.all(), key=lambda period: period.month
            )
        manager = authority.capacity(user).role == Role.FINANCE_MANAGER
        may_create = manager and years and years[0].year <= time.today().year
        body = {
            "go_live_date": fiscal_service.go_live_date(),
            "may_manage_periods": manager,
            "next_year": years[0].year + 1 if may_create else None,
            "years": years,
        }
        return FiscalYearsSerializer(body).data

    @extend_schema(operation_id="fiscal_years_list", responses={200: FiscalYearsSerializer})
    def get(self, request):
        _require_reading(request.user, OVERSIGHT_ROLES)
        return Response(self._body(request.user))

    @extend_schema(
        operation_id="fiscal_years_create_next",
        request=None,
        responses={201: FiscalYearsSerializer, **ERRORS},
    )
    def post(self, request):
        fiscal_service.create_next_year(request.user, ip=audit.client_ip(request))
        return Response(self._body(request.user), status=201)


class PeriodActionView(APIView):
    """R11: إقفال الفترة الشهرية وإعادة فتحها، للمدير المالي."""

    financial = True
    permission_classes = [FinancialWrite]

    @extend_schema(
        operation_id="fiscal_periods_action",
        parameters=[
            OpenApiParameter("action", str, OpenApiParameter.PATH, enum=["close", "reopen"])
        ],
        request=None,
        responses={200: FiscalYearsSerializer, **ERRORS},
    )
    def post(self, request, pk: int, action: str):
        if action not in ("close", "reopen"):
            raise AppError("NOT_FOUND", "الإجراء غير موجود.", status_code=404)
        fiscal_service.set_period_status(
            request.user, pk, close=action == "close", ip=audit.client_ip(request)
        )
        return Response(FiscalYearsView()._body(request.user))


# ---------- القسم المالي من المعالج (القسم 19.1) ----------


class FinancialSetupSerializer(serializers.Serializer):
    go_live_date = serializers.DateField(allow_null=True)
    # أول قيد مرحَّل يقفل التاريخ.
    go_live_locked = serializers.BooleanField()
    first_year = serializers.IntegerField(allow_null=True)
    can_set_go_live = serializers.BooleanField()
    can_manage_chart = serializers.BooleanField()
    chart_accounts = serializers.IntegerField()
    unlinked = serializers.ListField(child=serializers.CharField())
    chart_reviewed_at = serializers.DateTimeField(allow_null=True)
    can_set_deductions = serializers.BooleanField()
    deductions_reviewed_at = serializers.DateTimeField(allow_null=True)
    # الخطوة 3: حالة القيد الافتتاحي. فارغة ما لم تُحفظ أرصدة.
    opening_status = serializers.ChoiceField(choices=VoucherStatus.choices, allow_null=True)
    # الخطوة 5: هيكل راتبي بقرار، وموازنة معتمدة للسنة الأولى أو لما بعدها.
    salary_structure_set = serializers.BooleanField()
    # أرسلها الوكيل، ولو لم يؤكدها العميد بعد.
    budget_submitted = serializers.BooleanField()
    budget_approved = serializers.BooleanField()
    # الخطوة 6: أمناء العهد النشطون، ومن يدخلهم حامل صلاحية حدود العهد.
    custodians = serializers.IntegerField()
    can_manage_custody = serializers.BooleanField()


class FinancialSetupView(APIView):
    """حالة خطوات المعالج في النظام المالي (القسم 19.1)."""

    @extend_schema(operation_id="financial_setup_status", responses={200: FinancialSetupSerializer})
    def get(self, request):
        _require_reading(request.user, OVERSIGHT_ROLES)
        policy = FinancialPolicy.load()
        cap = authority.capacity(request.user)
        permissions = authority.effective_permissions(request.user)
        first = FiscalYear.objects.order_by("year").values_list("year", flat=True).first()
        saved = opening.current()
        body = {
            "go_live_date": policy.go_live_date,
            "go_live_locked": JournalEntry.objects.exists(),
            "first_year": first,
            "can_set_go_live": cap.role == Role.FINANCE_MANAGER,
            "can_manage_chart": Permission.MANAGE_CHART in permissions,
            "chart_accounts": Account.objects.filter(is_postable=True).count(),
            "unlinked": list(chart_service.unlinked_accounts().values_list("code", flat=True)),
            "chart_reviewed_at": policy.chart_reviewed_at,
            "can_set_deductions": Permission.SET_DEDUCTION_RULES in permissions,
            "deductions_reviewed_at": policy.deductions_reviewed_at,
            "opening_status": saved.status if saved is not None else None,
            "salary_structure_set": ScaleDecision.objects.filter(
                kind=ScaleKind.PAY, status=PayRequestStatus.APPROVED
            ).exists()
            or StructureLine.objects.exists(),
            "budget_submitted": Budget.objects.exclude(status=BudgetStatus.DRAFT).exists(),
            "budget_approved": Budget.objects.filter(status=BudgetStatus.APPROVED).exists(),
            "custodians": Custodian.objects.filter(is_active=True).count(),
            "can_manage_custody": Permission.MANAGE_CUSTODY_LIMITS in permissions,
        }
        return Response(FinancialSetupSerializer(body).data)


class ChartReviewView(APIView):
    financial = True
    permission_classes = [FinancialWrite]

    @extend_schema(
        operation_id="financial_setup_chart_reviewed", request=None, responses={204: None, **ERRORS}
    )
    def post(self, request):
        chart_service.mark_reviewed(request.user, ip=audit.client_ip(request))
        return Response(status=204)


# ---------- المستفيدون ----------


class PayeeSerializer(serializers.ModelSerializer):
    kind_label = serializers.CharField(source="get_kind_display")

    class Meta:
        model = Payee
        fields = [
            "id",
            "name",
            "kind",
            "kind_label",
            "staff_no",
            "phone",
            "is_active",
            "is_system",
            "merged_into",
        ]
        read_only_fields = fields


class PayeeMergeSerializer(serializers.Serializer):
    # السجل الذي يبقى. المسار يحمل المكرر.
    into = serializers.IntegerField(min_value=1)


class PayeeWriteSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=200)
    kind = serializers.ChoiceField(choices=PayeeKind.choices)
    staff_no = serializers.CharField(max_length=32, allow_blank=True, required=False, default="")
    phone = serializers.CharField(max_length=32, allow_blank=True, required=False, default="")


class PayeeCreateSerializer(PayeeWriteSerializer):
    # المستخدم رأى الأسماء المتشابهة وأكد أنه شخص آخر.
    confirm_similar = serializers.BooleanField(required=False, default=False)


class PayeeUpdateSerializer(PayeeWriteSerializer):
    is_active = serializers.BooleanField()


class PayeesView(ListAPIView):
    financial = True
    permission_classes = [FinancialWrite]
    serializer_class = PayeeSerializer
    pagination_class = Cursor

    def get_queryset(self):
        payee_service.require_reader(self.request.user)
        return payee_service.search(self.request.query_params.get("q", ""))

    @extend_schema(operation_id="payees_list", parameters=[OpenApiParameter("q", str)])
    def get(self, request, *args, **kwargs):
        return super().get(request, *args, **kwargs)

    @extend_schema(
        operation_id="payees_create",
        request=PayeeCreateSerializer,
        responses={201: PayeeSerializer, **ERRORS},
    )
    def post(self, request):
        data = _valid(PayeeCreateSerializer, request)
        payee = payee_service.create_payee(request.user, ip=audit.client_ip(request), **data)
        return Response(PayeeSerializer(payee).data, status=201)


class PayeeView(APIView):
    financial = True
    permission_classes = [FinancialWrite]

    @extend_schema(
        operation_id="payees_update",
        request=PayeeUpdateSerializer,
        responses={200: PayeeSerializer, **ERRORS},
    )
    def put(self, request, pk: int):
        data = _valid(PayeeUpdateSerializer, request)
        payee = payee_service.update_payee(request.user, pk, ip=audit.client_ip(request), **data)
        return Response(PayeeSerializer(payee).data)


class PayeeMergeView(APIView):
    financial = True
    permission_classes = [FinancialWrite]

    @extend_schema(
        operation_id="payees_merge",
        request=PayeeMergeSerializer,
        responses={200: PayeeSerializer, **ERRORS},
    )
    def post(self, request, pk: int):
        data = _valid(PayeeMergeSerializer, request)
        target = payee_service.merge_payees(
            request.user, pk, data["into"], ip=audit.client_ip(request)
        )
        return Response(PayeeSerializer(target).data)
