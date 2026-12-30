"""مسارات المرتبات (القسم 10): الموظفون والهيكل، الكشف، السلف، وسجلات الشهر.

إرسال الكشف واعتماده وصرفه وإلغاؤه من مسارات السندات نفسها (`vouchers/<id>/...`). القراءة لمن له
المرتبات ولأمين الخزينة وهو محطة صرفها، والكتابة لصاحب كل إجراء، والخدمة تعيد الفحص (R52).
"""

from django.http import HttpResponse
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import (
    OpenApiParameter,
    OpenApiResponse,
    extend_schema,
)
from rest_framework import serializers
from rest_framework.generics import ListAPIView
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.models import Payee
from budgets.models import BudgetItem
from core import audit, authority
from core.api.access import ERRORS, _valid
from core.api.common import AttachmentRefSerializer, Cursor, MoneyField
from core.errors import AppError
from core.models import FinancialPolicy, OvertimeMode
from core.permissions import FinancialWrite
from core.roles import OVERSIGHT_ROLES, Role
from payroll import (
    advances,
    allowances,
    export,
    grades,
    months,
    pay_requests,
    present,
    reading,
    records,
    runs,
    scale,
    staff,
)
from payroll.extension import used_by_other_voucher
from payroll.models import (
    AbsenceRecord,
    AdjustmentKind,
    AdminPosition,
    AdvanceStatus,
    AmountSource,
    ComponentKind,
    Entitled,
    FamilyStatus,
    Grade,
    InstallmentStatus,
    ItemKind,
    OvertimeOrder,
    OvertimeStatus,
    PayRequestStatus,
    PayrollAdjustment,
    SalaryComponent,
    ScaleKind,
    SourceType,
    StaffAdvance,
    StaffCategory,
    StructureSource,
    VarianceKind,
    VarianceLevel,
)
from vouchers import rules
from vouchers.api import (
    AccountRefSerializer,
    CashAccountSerializer,
    ChoiceSerializer,
    OrgHeaderSerializer,
    VoucherSerializer,
    VoucherSummarySerializer,
)
from vouchers.models import PaymentMethod, Voucher, VoucherType


class _WriteView(APIView):
    financial = True
    permission_classes = [FinancialWrite]


def _is(user, role: str) -> bool:
    return authority.capacity(user).role == role


# ---------- أشكال مشتركة ----------


class EmployeeRefSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    payee = serializers.IntegerField()
    staff_no = serializers.CharField()
    name = serializers.CharField()


class ComponentSerializer(serializers.ModelSerializer):
    kind = serializers.ChoiceField(choices=ComponentKind.choices)
    amount_source = serializers.ChoiceField(choices=AmountSource.choices)
    entitled = serializers.ChoiceField(choices=Entitled.choices)

    class Meta:
        model = SalaryComponent
        fields = [
            "id",
            "code",
            "name",
            "kind",
            "amount_source",
            "entitled",
            "in_cash_base",
            "in_insurance_base",
            "in_tax_base",
            "is_active",
        ]
        read_only_fields = fields


class KindTotalSerializer(serializers.Serializer):
    """مجموع بنود الراتب الأساسي، أو العلاوات، أو البدلات."""

    kind = serializers.ChoiceField(choices=ComponentKind.choices)
    label = serializers.CharField()
    amount = MoneyField()


# ---------- الموظفون ----------


class EmployeeClassSerializer(serializers.Serializer):
    """التصنيف والدرجة. فارغان لمن سُجّل قبل التصنيف، و`grade_name` عندها ما كُتب له نصاً."""

    category = serializers.ChoiceField(choices=StaffCategory.choices, allow_blank=True)
    category_label = serializers.CharField()
    grade = serializers.IntegerField(allow_null=True)
    grade_name = serializers.CharField(allow_blank=True)
    family_status = serializers.ChoiceField(choices=FamilyStatus.choices)
    family_status_label = serializers.CharField()
    admin_position = serializers.IntegerField(allow_null=True)
    admin_position_name = serializers.CharField(allow_blank=True)


class EmployeeSerializer(EmployeeClassSerializer, EmployeeRefSerializer):
    hire_date = serializers.DateField()
    is_active = serializers.BooleanField()
    salary_account = AccountRefSerializer()


class EmployeeUpdateSerializer(serializers.Serializer):
    staff_no = serializers.CharField(max_length=32)
    # فارغان لمن لم يُصنَّف بعد وحده.
    category = serializers.ChoiceField(
        choices=StaffCategory.choices, allow_blank=True, required=False, default=""
    )
    grade = serializers.IntegerField(min_value=1, required=False, allow_null=True, default=None)
    family_status = serializers.ChoiceField(choices=FamilyStatus.choices)
    admin_position = serializers.IntegerField(min_value=1, allow_null=True)
    hire_date = serializers.DateField()
    salary_account = serializers.IntegerField(min_value=1, required=False, allow_null=True)
    is_active = serializers.BooleanField()


class EmployeeCreateSerializer(serializers.Serializer):
    # مستفيد مسجَّل، أو اسم يُسجَّل مستفيداً جديداً.
    payee = serializers.IntegerField(min_value=1, required=False, allow_null=True)
    name = serializers.CharField(max_length=200, allow_blank=True, required=False, default="")
    confirm_similar = serializers.BooleanField(required=False, default=False)
    staff_no = serializers.CharField(max_length=32)
    category = serializers.ChoiceField(choices=StaffCategory.choices)
    grade = serializers.IntegerField(min_value=1)
    family_status = serializers.ChoiceField(choices=FamilyStatus.choices)
    admin_position = serializers.IntegerField(min_value=1, allow_null=True)
    hire_date = serializers.DateField()
    salary_account = serializers.IntegerField(min_value=1, required=False, allow_null=True)


class GradeOptionSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    category = serializers.ChoiceField(choices=StaffCategory.choices)
    name = serializers.CharField()
    is_active = serializers.BooleanField()


class PositionOptionSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    name = serializers.CharField()
    is_active = serializers.BooleanField()


class EmployeesSerializer(serializers.Serializer):
    can_edit = serializers.BooleanField()
    salary_accounts = AccountRefSerializer(many=True)
    # درجات النموذج: المعطَّلة تظهر لمن عليها وحده.
    grades = GradeOptionSerializer(many=True)
    positions = PositionOptionSerializer(many=True)
    rows = EmployeeSerializer(many=True)


class EmployeesView(_WriteView):
    """بيانات الموظفين بلا مرتباتهم."""

    @extend_schema(
        operation_id="payroll_employees",
        parameters=[OpenApiParameter("q", str)],
        responses={200: EmployeesSerializer, **ERRORS},
    )
    def get(self, request):
        reading.require_records(request.user)
        body = {
            "can_edit": _is(request.user, Role.PAYROLL_CLERK),
            "salary_accounts": staff.salary_accounts(),
            "grades": Grade.objects.all(),
            "positions": AdminPosition.objects.all(),
            "rows": [
                present.employee_row(row) for row in staff.search(request.query_params.get("q", ""))
            ],
        }
        return Response(EmployeesSerializer(body).data)

    @extend_schema(
        operation_id="payroll_employee_create",
        request=EmployeeCreateSerializer,
        responses={201: EmployeeSerializer, **ERRORS},
    )
    def post(self, request):
        data = _valid(EmployeeCreateSerializer, request)
        employee = staff.create_employee(request.user, ip=audit.client_ip(request), **data)
        return Response(EmployeeSerializer(present.employee_row(employee)).data, status=201)


class EmployeeView(_WriteView):
    @extend_schema(
        operation_id="payroll_employee_update",
        request=EmployeeUpdateSerializer,
        responses={200: EmployeeSerializer, **ERRORS},
    )
    def put(self, request, pk: int):
        data = _valid(EmployeeUpdateSerializer, request)
        employee = staff.update_employee(request.user, pk, ip=audit.client_ip(request), **data)
        return Response(EmployeeSerializer(present.employee_row(employee)).data)


class StaffOptionsView(APIView):
    """أسماء الموظفين النشطين لمن يُعدّ سنداً أو سجلاً. بلا مرتب ولا درجة."""

    @extend_schema(
        operation_id="payroll_staff", responses={200: EmployeeRefSerializer(many=True), **ERRORS}
    )
    def get(self, request):
        reading.require_financial(request.user)
        rows = [present.employee_ref(row) for row in staff.search(active=True)]
        return Response(EmployeeRefSerializer(rows, many=True).data)


# ---------- الدرجات ----------


class GradeAmountSerializer(serializers.Serializer):
    component = serializers.IntegerField(source="component_id", min_value=1)
    amount = MoneyField()


class GradeSerializer(serializers.Serializer):
    """الدرجة بلا مبلغ: مبالغها في الهيكل الراتبي (السؤال 295)."""

    id = serializers.IntegerField()
    category = serializers.ChoiceField(choices=StaffCategory.choices)
    category_label = serializers.CharField(source="get_category_display")
    name = serializers.CharField()
    position = serializers.IntegerField()
    is_active = serializers.BooleanField()
    revision = serializers.IntegerField()
    # النشطون عليها الآن.
    holders = serializers.IntegerField()


class GradesSerializer(serializers.Serializer):
    can_edit = serializers.BooleanField()
    rows = GradeSerializer(many=True)


class GradeCreateSerializer(serializers.Serializer):
    category = serializers.ChoiceField(choices=StaffCategory.choices)
    name = serializers.CharField(max_length=100)
    position = serializers.IntegerField(min_value=0, max_value=999)


class GradeUpdateSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=100)
    position = serializers.IntegerField(min_value=0, max_value=999)
    is_active = serializers.BooleanField()
    # مراجعة الدرجة كما قُرئت. حُفظت بعدها من نافذة أخرى: 409.
    revision = serializers.IntegerField(min_value=1)


def _grades_body(user) -> dict:
    return GradesSerializer(
        {"can_edit": _is(user, Role.PAYROLL_CLERK), "rows": grades.catalog()}
    ).data


class GradesView(_WriteView):
    """الدرجات العلمية والوظيفية: لمن يقرأ المرتبات. يُنشئها معدّ الرواتب."""

    @extend_schema(operation_id="payroll_grades", responses={200: GradesSerializer, **ERRORS})
    def get(self, request):
        reading.require_records(request.user)
        return Response(_grades_body(request.user))

    @extend_schema(
        operation_id="payroll_grade_create",
        request=GradeCreateSerializer,
        responses={201: GradesSerializer, **ERRORS},
    )
    def post(self, request):
        data = _valid(GradeCreateSerializer, request)
        grades.save_grade(request.user, ip=audit.client_ip(request), **data)
        return Response(_grades_body(request.user), status=201)


class GradeView(_WriteView):
    @extend_schema(
        operation_id="payroll_grade_update",
        request=GradeUpdateSerializer,
        responses={200: GradesSerializer, **ERRORS},
    )
    def put(self, request, pk: int):
        data = _valid(GradeUpdateSerializer, request)
        grades.save_grade(request.user, pk, ip=audit.client_ip(request), **data)
        return Response(_grades_body(request.user))


# ---------- البدلات والبنود ----------


class PositionSerializer(PositionOptionSerializer):
    amount = MoneyField()
    holders = serializers.IntegerField()


class AllowanceGradeSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    category = serializers.ChoiceField(choices=StaffCategory.choices)
    name = serializers.CharField()
    is_active = serializers.BooleanField()
    amounts = GradeAmountSerializer(many=True)


class SalaryItemSerializer(ComponentSerializer):
    # له مبلغ في درجة أو سطر في مرتب: لا يتغير من يستحقه ولا دخوله البديل النقدي.
    in_use = serializers.BooleanField()

    class Meta(ComponentSerializer.Meta):
        fields = [*ComponentSerializer.Meta.fields, "in_use"]
        read_only_fields = fields


class AllowancesSerializer(serializers.Serializer):
    can_edit = serializers.BooleanField()
    # بصمة المبالغ المعروضة: تُرسل مع القرار، فلا يُبنى على مبالغ قديمة.
    version = serializers.CharField()
    earliest_month = serializers.DateField()
    items = SalaryItemSerializer(many=True)
    grades = AllowanceGradeSerializer(many=True)
    positions = PositionSerializer(many=True)
    cash_substitute = serializers.BooleanField()
    # طلب مرتبات ينتظر: لا يُسجَّل قرار بدلات قبل البت فيه.
    request_waiting = serializers.BooleanField()


class AllowanceAmountSerializer(serializers.Serializer):
    grade = serializers.IntegerField(min_value=1)
    component = serializers.IntegerField(min_value=1)
    # الصفر: الدرجة بلا هذا البدل.
    amount = MoneyField()


class PositionAmountSerializer(serializers.Serializer):
    position = serializers.IntegerField(min_value=1)
    amount = MoneyField()


class AllowanceAmountsSerializer(serializers.Serializer):
    """ما يتغير وحده، وما لم يُذكر يبقى."""

    grades = AllowanceAmountSerializer(many=True, max_length=5000)
    positions = PositionAmountSerializer(many=True, max_length=500)
    cash_substitute = serializers.BooleanField()


class AllowanceDecisionSerializer(AllowanceAmountsSerializer):
    version = serializers.CharField(max_length=64)
    decision_ref = serializers.CharField(max_length=200)
    effective_from = serializers.DateField()
    note = serializers.CharField(max_length=500, allow_blank=True, required=False, default="")
    attachment = serializers.IntegerField(required=False, allow_null=True, default=None)


class AllowanceEffectSerializer(serializers.Serializer):
    employees = serializers.IntegerField()
    difference = MoneyField()
    # بدلهم الساري غير بدل درجاتهم: لا يمسهم القرار، ويدخل مرتبهم في طلبه.
    left_out = EmployeeRefSerializer(many=True)


class SalaryItemWriteSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=100)
    entitled = serializers.ChoiceField(choices=Entitled.choices)
    in_cash_base = serializers.BooleanField()
    in_insurance_base = serializers.BooleanField()
    in_tax_base = serializers.BooleanField()


class SalaryItemCreateSerializer(SalaryItemWriteSerializer):
    kind = serializers.ChoiceField(choices=ComponentKind.choices)


class SalaryItemUpdateSerializer(SalaryItemWriteSerializer):
    is_active = serializers.BooleanField()


class PositionCreateSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=100)


class PositionUpdateSerializer(PositionCreateSerializer):
    is_active = serializers.BooleanField()


def _allowances_body(user) -> dict:
    return AllowancesSerializer(
        {
            "can_edit": _is(user, Role.FINANCE_MANAGER),
            "version": allowances.version(),
            "earliest_month": staff.earliest_open_month(),
            "items": allowances.items(),
            "grades": grades.catalog(),
            "positions": allowances.positions(),
            "cash_substitute": allowances.cash_is_open(),
            "request_waiting": allowances.request_waiting(),
        }
    ).data


class AllowancesView(_WriteView):
    """بنود المرتب والوظائف الإدارية ومبالغ البدلات (السؤال 294): يكتبها المدير المالي."""

    @extend_schema(
        operation_id="payroll_allowances", responses={200: AllowancesSerializer, **ERRORS}
    )
    def get(self, request):
        reading.require_records(request.user)
        return Response(_allowances_body(request.user))

    @extend_schema(
        operation_id="payroll_allowances_change",
        request=AllowanceDecisionSerializer,
        responses={201: AllowancesSerializer, **ERRORS},
    )
    def post(self, request):
        data = _valid(AllowanceDecisionSerializer, request)
        allowances.change(
            request.user,
            effective_from=data["effective_from"],
            decision_ref=data["decision_ref"],
            attachment_id=data["attachment"],
            seen=data["version"],
            grades=data["grades"],
            wanted_positions=data["positions"],
            cash_substitute=data["cash_substitute"],
            note=data["note"],
            ip=audit.client_ip(request),
        )
        return Response(_allowances_body(request.user), status=201)


class AllowancesPreviewView(_WriteView):
    @extend_schema(
        operation_id="payroll_allowances_preview",
        request=AllowanceAmountsSerializer,
        responses={200: AllowanceEffectSerializer, **ERRORS},
    )
    def post(self, request):
        data = _valid(AllowanceAmountsSerializer, request)
        effect = allowances.preview(
            request.user,
            grades=data["grades"],
            wanted_positions=data["positions"],
            cash_substitute=data["cash_substitute"],
        )
        body = {
            "employees": effect.employees,
            "difference": effect.difference,
            "left_out": [present.employee_ref(row) for row in effect.left_out],
        }
        return Response(AllowanceEffectSerializer(body).data)


class SalaryItemsView(_WriteView):
    @extend_schema(
        operation_id="payroll_salary_item_create",
        request=SalaryItemCreateSerializer,
        responses={201: AllowancesSerializer, **ERRORS},
    )
    def post(self, request):
        data = _valid(SalaryItemCreateSerializer, request)
        allowances.save_item(request.user, ip=audit.client_ip(request), **data)
        return Response(_allowances_body(request.user), status=201)


class SalaryItemView(_WriteView):
    @extend_schema(
        operation_id="payroll_salary_item_update",
        request=SalaryItemUpdateSerializer,
        responses={200: AllowancesSerializer, **ERRORS},
    )
    def put(self, request, pk: int):
        data = _valid(SalaryItemUpdateSerializer, request)
        allowances.save_item(request.user, pk, ip=audit.client_ip(request), **data)
        return Response(_allowances_body(request.user))


class PositionsView(_WriteView):
    @extend_schema(
        operation_id="payroll_position_create",
        request=PositionCreateSerializer,
        responses={201: AllowancesSerializer, **ERRORS},
    )
    def post(self, request):
        data = _valid(PositionCreateSerializer, request)
        allowances.save_position(request.user, ip=audit.client_ip(request), **data)
        return Response(_allowances_body(request.user), status=201)


class PositionView(_WriteView):
    @extend_schema(
        operation_id="payroll_position_update",
        request=PositionUpdateSerializer,
        responses={200: AllowancesSerializer, **ERRORS},
    )
    def put(self, request, pk: int):
        data = _valid(PositionUpdateSerializer, request)
        allowances.save_position(request.user, pk, ip=audit.client_ip(request), **data)
        return Response(_allowances_body(request.user))


# ---------- الهيكل الراتبي ----------


class StructureLineSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    component = ComponentSerializer()
    amount = MoneyField()
    effective_from = serializers.DateField()
    effective_to = serializers.DateField(allow_null=True)


class StructureChangeLineSerializer(serializers.Serializer):
    employee = EmployeeRefSerializer()
    component = ComponentSerializer()
    before = MoneyField()
    after = MoneyField()


class StructureChangeSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    decision_ref = serializers.CharField()
    effective_from = serializers.DateField()
    note = serializers.CharField(allow_blank=True)
    # قرار بدلات، أو هيكل الدرجات، أو مرتبات أسماء أُرسلت للاعتماد.
    source = serializers.ChoiceField(choices=StructureSource.choices)
    # من اعتمده، ومعدّ الرواتب الذي أرسله (فارغ لقرار بدلات ولما قبل طلبات الاعتماد).
    created_by = serializers.CharField()
    prepared_by = serializers.CharField(allow_blank=True)
    created_at = serializers.DateTimeField()
    attachment = AttachmentRefSerializer()
    lines = StructureChangeLineSerializer(many=True)


class PayChangeLineSerializer(serializers.Serializer):
    component = ComponentSerializer()
    before = MoneyField()
    after = MoneyField()


class PayChangeGroupSerializer(serializers.Serializer):
    kind = serializers.ChoiceField(choices=ComponentKind.choices)
    label = serializers.CharField()
    before = MoneyField()
    after = MoneyField()


class PayChangeSerializer(serializers.Serializer):
    employee = EmployeeRefSerializer()
    category_label = serializers.CharField()
    grade_name = serializers.CharField()
    family_status_label = serializers.CharField()
    admin_position_name = serializers.CharField(allow_blank=True)
    # مجموع المرتب الشهري، ومجموعاته، وسطوره مكوّناته كلها.
    before = MoneyField()
    after = MoneyField()
    difference = MoneyField()
    groups = PayChangeGroupSerializer(many=True)
    lines = PayChangeLineSerializer(many=True)


class SalaryRequestSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    status = serializers.ChoiceField(choices=PayRequestStatus.choices)
    status_label = serializers.CharField()
    decision_ref = serializers.CharField()
    effective_from = serializers.DateField()
    note = serializers.CharField(allow_blank=True)
    attachment = AttachmentRefSerializer()
    created_by = serializers.CharField()
    created_at = serializers.DateTimeField()
    decided_by = serializers.CharField(allow_blank=True)
    reason = serializers.CharField(allow_blank=True)
    stale = serializers.BooleanField()
    people = PayChangeSerializer(many=True)
    difference = MoneyField()


class SalaryRequestWriteSerializer(serializers.Serializer):
    employees = serializers.ListField(
        child=serializers.IntegerField(min_value=1), max_length=1000, allow_empty=False
    )
    decision_ref = serializers.CharField(max_length=200)
    effective_from = serializers.DateField()
    note = serializers.CharField(max_length=500, allow_blank=True, required=False, default="")
    attachment = serializers.IntegerField(required=False, allow_null=True, default=None)


class SalaryRequestReturnSerializer(serializers.Serializer):
    reason = serializers.CharField(max_length=500)


class StructureRowSerializer(EmployeeClassSerializer):
    employee = EmployeeRefSerializer()
    # أين مرتبه من مبالغ درجته.
    state = serializers.ChoiceField(choices=pay_requests.PayState.choices)
    state_label = serializers.CharField()
    salary_account = serializers.CharField()
    groups = KindTotalSerializer(many=True)
    lines = StructureLineSerializer(many=True)
    total = MoneyField()


class PeoplePaySerializer(serializers.Serializer):
    # أول يوم في الشهر الجاري: المرتبات المعروضة هي السارية فيه.
    month = serializers.DateField()
    last_paid_month = serializers.DateField(allow_null=True)
    earliest_month = serializers.DateField()
    # يرسلها معدّ الرواتب، ويعتمدها المدير المالي.
    can_prepare = serializers.BooleanField()
    can_decide = serializers.BooleanField()
    rows = StructureRowSerializer(many=True)
    total = MoneyField()
    proposals = PayChangeSerializer(many=True)
    requests = SalaryRequestSerializer(many=True)
    # منذ آخر كشف صُرف.
    changes = StructureChangeSerializer(many=True)


def _people_pay(user) -> dict:
    return PeoplePaySerializer(
        {
            **present.people_pay(),
            "can_prepare": _is(user, Role.PAYROLL_CLERK),
            "can_decide": _is(user, Role.FINANCE_MANAGER),
        }
    ).data


class PeoplePayView(_WriteView):
    """مرتبات العاملين بأسمائهم، وما ينتظر الاعتماد منها. الهيكل نفسه بالدرجات."""

    @extend_schema(
        operation_id="payroll_people_pay", responses={200: PeoplePaySerializer, **ERRORS}
    )
    def get(self, request):
        reading.require_records(request.user)
        return Response(_people_pay(request.user))


# ---------- الهيكل بالدرجات ----------


class ScaleCellSerializer(serializers.Serializer):
    component = serializers.IntegerField()
    before = MoneyField()
    after = MoneyField()


class ScaleRowSerializer(serializers.Serializer):
    # درجة، أو وظيفة إدارية في قرار بدلات (`grade` فارغة).
    grade = serializers.IntegerField(allow_null=True)
    name = serializers.CharField()
    category_label = serializers.CharField()
    cells = ScaleCellSerializer(many=True)


class ScaleDecisionSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    kind = serializers.ChoiceField(choices=ScaleKind.choices)
    kind_label = serializers.CharField()
    status = serializers.ChoiceField(choices=PayRequestStatus.choices)
    status_label = serializers.CharField()
    decision_ref = serializers.CharField()
    effective_from = serializers.DateField()
    note = serializers.CharField(allow_blank=True)
    attachment = AttachmentRefSerializer()
    created_by = serializers.CharField()
    created_at = serializers.DateTimeField()
    decided_by = serializers.CharField(allow_blank=True)
    decided_at = serializers.DateTimeField(allow_null=True)
    reason = serializers.CharField(allow_blank=True)
    stale = serializers.BooleanField()
    # فتح به صرف البديل النقدي أو أوقفه. فارغ: لم يمسّه.
    cash_substitute = serializers.BooleanField(allow_null=True)
    items = ComponentSerializer(many=True)
    rows = ScaleRowSerializer(many=True)
    # عدد من يتغير مرتبه، والفرق الشهري، ومن لا يمسه حتى يُعتمد مرتبه. بلا أسماء.
    employees = serializers.IntegerField()
    difference = MoneyField()
    left_out = serializers.IntegerField()


class StructureGradeLineSerializer(serializers.Serializer):
    component = ComponentSerializer()
    amount = MoneyField()


class StructureGradeSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    category = serializers.ChoiceField(choices=StaffCategory.choices)
    name = serializers.CharField()
    is_active = serializers.BooleanField()
    holders = serializers.IntegerField()
    amounts = GradeAmountSerializer(many=True)
    lines = StructureGradeLineSerializer(many=True)
    groups = KindTotalSerializer(many=True)
    total = MoneyField()


class StructureSerializer(serializers.Serializer):
    """الهيكل الراتبي: الدرجات ومبالغها المعتمدة، بلا أسماء (السؤال 295)."""

    can_prepare = serializers.BooleanField()
    can_decide = serializers.BooleanField()
    # بصمة المبالغ المعروضة: تُرسل مع الطلب، فلا يُبنى على مبالغ قديمة.
    version = serializers.CharField()
    last_paid_month = serializers.DateField(allow_null=True)
    earliest_month = serializers.DateField()
    # ما يكتبه معدّ الرواتب: بنود الراتب الأساسي والعلاوات. البدلات في شاشتها.
    items = ComponentSerializer(many=True)
    grades = StructureGradeSerializer(many=True)
    # ينتظر المدير المالي، أو أرجعه، أو سحبه معدّ الرواتب.
    request = ScaleDecisionSerializer(allow_null=True)


class ScaleAmountSerializer(serializers.Serializer):
    grade = serializers.IntegerField(min_value=1)
    component = serializers.IntegerField(min_value=1)
    # الصفر: الدرجة بلا هذا البند.
    amount = MoneyField()


class ScaleAmountsSerializer(serializers.Serializer):
    """ما يتغير وحده، وما لم يُذكر يبقى."""

    grades = ScaleAmountSerializer(many=True, max_length=5000)


class ScaleEffectSerializer(serializers.Serializer):
    """عدد من يتغير مرتبه، والفرق الشهري، ومن لا يمسه حتى يُعتمد مرتبه. بلا أسماء."""

    employees = serializers.IntegerField()
    difference = MoneyField()
    left_out = serializers.IntegerField()


class ScaleRequestSerializer(ScaleAmountsSerializer):
    version = serializers.CharField(max_length=64)
    decision_ref = serializers.CharField(max_length=200)
    effective_from = serializers.DateField()
    note = serializers.CharField(max_length=500, allow_blank=True, required=False, default="")
    attachment = serializers.IntegerField(required=False, allow_null=True, default=None)


def _structure_body(user) -> dict:
    return StructureSerializer(
        {
            **present.structure(),
            "can_prepare": _is(user, Role.PAYROLL_CLERK),
            "can_decide": _is(user, Role.FINANCE_MANAGER),
        }
    ).data


class StructureView(_WriteView):
    @extend_schema(operation_id="payroll_structure", responses={200: StructureSerializer, **ERRORS})
    def get(self, request):
        reading.require_reader(request.user)
        return Response(_structure_body(request.user))


class ScaleRequestsView(_WriteView):
    """معدّ الرواتب يرسل مبالغ الدرجات، ولا تسري حتى يعتمدها المدير المالي (R30)."""

    @extend_schema(
        operation_id="payroll_scale_submit",
        request=ScaleRequestSerializer,
        responses={201: StructureSerializer, **ERRORS},
    )
    def post(self, request):
        data = _valid(ScaleRequestSerializer, request)
        scale.submit(
            request.user,
            grades=data["grades"],
            effective_from=data["effective_from"],
            decision_ref=data["decision_ref"],
            attachment_id=data["attachment"],
            seen=data["version"],
            note=data["note"],
            ip=audit.client_ip(request),
        )
        return Response(_structure_body(request.user), status=201)


class ScalePreviewView(_WriteView):
    @extend_schema(
        operation_id="payroll_scale_preview",
        request=ScaleAmountsSerializer,
        responses={200: ScaleEffectSerializer, **ERRORS},
    )
    def post(self, request):
        data = _valid(ScaleAmountsSerializer, request)
        effect = scale.preview(request.user, grades=data["grades"])
        body = {
            "employees": effect.employees,
            "difference": effect.difference,
            "left_out": len(effect.left_out),
        }
        return Response(ScaleEffectSerializer(body).data)


class ScaleApproveView(_WriteView):
    @extend_schema(
        operation_id="payroll_scale_approve",
        request=None,
        responses={200: StructureSerializer, **ERRORS},
    )
    def post(self, request, pk: int):
        scale.approve(request.user, pk, ip=audit.client_ip(request))
        return Response(_structure_body(request.user))


class ScaleReturnView(_WriteView):
    @extend_schema(
        operation_id="payroll_scale_return",
        request=SalaryRequestReturnSerializer,
        responses={200: StructureSerializer, **ERRORS},
    )
    def post(self, request, pk: int):
        data = _valid(SalaryRequestReturnSerializer, request)
        scale.send_back(request.user, pk, data["reason"], ip=audit.client_ip(request))
        return Response(_structure_body(request.user))


class ScaleWithdrawView(_WriteView):
    @extend_schema(
        operation_id="payroll_scale_withdraw",
        request=None,
        responses={200: StructureSerializer, **ERRORS},
    )
    def post(self, request, pk: int):
        scale.withdraw(request.user, pk, ip=audit.client_ip(request))
        return Response(_structure_body(request.user))


class ScaleHistoryCursor(Cursor):
    ordering = ("-id",)


class ScaleHistoryView(ListAPIView):
    """قرارات الهيكل المعتمدة، ومعها قرارات البدلات. بلا أسماء."""

    serializer_class = ScaleDecisionSerializer
    pagination_class = ScaleHistoryCursor

    def get_queryset(self):
        reading.require_reader(self.request.user)
        return scale.history()

    def paginate_queryset(self, queryset):
        page = super().paginate_queryset(queryset)
        return [present.scale_decision(row) for row in page] if page is not None else None

    @extend_schema(operation_id="payroll_structure_history")
    def get(self, request, *args, **kwargs):
        return super().get(request, *args, **kwargs)


# ---------- مرتبات الأسماء ----------


class PayRequestsView(_WriteView):
    """معدّ الرواتب يرسل مرتبات من درجاتها، ولا تسري حتى يعتمدها المدير المالي (R30)."""

    @extend_schema(
        operation_id="payroll_pay_request_submit",
        request=SalaryRequestWriteSerializer,
        responses={201: PeoplePaySerializer, **ERRORS},
    )
    def post(self, request):
        data = _valid(SalaryRequestWriteSerializer, request)
        pay_requests.submit(
            request.user,
            employees=data["employees"],
            effective_from=data["effective_from"],
            decision_ref=data["decision_ref"],
            attachment_id=data["attachment"],
            note=data["note"],
            ip=audit.client_ip(request),
        )
        return Response(_people_pay(request.user), status=201)


class PayRequestApproveView(_WriteView):
    @extend_schema(
        operation_id="payroll_pay_request_approve",
        request=None,
        responses={200: PeoplePaySerializer, **ERRORS},
    )
    def post(self, request, pk: int):
        pay_requests.approve(request.user, pk, ip=audit.client_ip(request))
        return Response(_people_pay(request.user))


class PayRequestReturnView(_WriteView):
    @extend_schema(
        operation_id="payroll_pay_request_return",
        request=SalaryRequestReturnSerializer,
        responses={200: PeoplePaySerializer, **ERRORS},
    )
    def post(self, request, pk: int):
        data = _valid(SalaryRequestReturnSerializer, request)
        pay_requests.send_back(request.user, pk, data["reason"], ip=audit.client_ip(request))
        return Response(_people_pay(request.user))


class PayRequestWithdrawView(_WriteView):
    @extend_schema(
        operation_id="payroll_pay_request_withdraw",
        request=None,
        responses={200: PeoplePaySerializer, **ERRORS},
    )
    def post(self, request, pk: int):
        pay_requests.withdraw(request.user, pk, ip=audit.client_ip(request))
        return Response(_people_pay(request.user))


class PayHistoryCursor(Cursor):
    ordering = ("-effective_from", "-id")


class PayHistoryView(ListAPIView):
    serializer_class = StructureChangeSerializer
    pagination_class = PayHistoryCursor

    def get_queryset(self):
        reading.require_records(self.request.user)
        return staff.that_moved_pay(staff.changes())

    def paginate_queryset(self, queryset):
        page = super().paginate_queryset(queryset)
        return [present.structure_change(row) for row in page] if page is not None else None

    @extend_schema(operation_id="payroll_pay_history")
    def get(self, request, *args, **kwargs):
        return super().get(request, *args, **kwargs)


class StructureAnnualItemSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    code = serializers.CharField()
    name = serializers.CharField()


class StructureAnnualSerializer(serializers.Serializer):
    item = StructureAnnualItemSerializer()
    amount = MoneyField()


class StructureAnnualView(APIView):
    """القسم 10.1: مجموع الهيكل السنوي على بنود المرتبات، بجانب سقوفها عند إدخال الموازنة."""

    @extend_schema(
        operation_id="payroll_structure_annual",
        parameters=[OpenApiParameter("year", int, required=True)],
        responses={200: StructureAnnualSerializer(many=True), **ERRORS},
    )
    def get(self, request):
        if not authority.can_read_payroll(request.user):
            raise AppError("PERMISSION_DENIED", "ليست لديك صلاحية لهذه الشاشة.", status_code=403)
        year = serializers.IntegerField(min_value=2000, max_value=2200).run_validation(
            request.query_params.get("year")
        )
        rows = staff.annual_totals(year)
        items = BudgetItem.objects.in_bulk([row["item"] for row in rows])
        body = [{"item": items[row["item"]], "amount": row["amount"]} for row in rows]
        body.sort(key=lambda row: row["item"].code)
        return Response(StructureAnnualSerializer(body, many=True).data)


# ---------- الكشف ----------


class PayrollRunSummarySerializer(serializers.Serializer):
    id = serializers.IntegerField()
    year = serializers.IntegerField()
    month = serializers.IntegerField()
    label = serializers.CharField()
    employees = serializers.IntegerField()
    gross_total = MoneyField()
    deductions_total = MoneyField()
    # تغيّرت مصادره بعد توليده: لا يُعتمد ولا يُصرف حتى يُعاد توليده.
    stale = serializers.BooleanField()
    voucher = VoucherSummarySerializer()


class PayrollMonthSerializer(serializers.Serializer):
    year = serializers.IntegerField()
    month = serializers.IntegerField()
    label = serializers.CharField()


class PayrollRunsSerializer(serializers.Serializer):
    can_create = serializers.BooleanField()
    # شهور بدأت وبلا كشف قائم، الأحدث أولاً.
    open_months = PayrollMonthSerializer(many=True)
    rows = PayrollRunSummarySerializer(many=True)


class PayrollRunCreateSerializer(serializers.Serializer):
    year = serializers.IntegerField(min_value=2000, max_value=2200)
    month = serializers.IntegerField(min_value=1, max_value=12)


class PayrollItemSerializer(serializers.Serializer):
    # فارغ للاستقطاع النظامي: يُحسب ولا يُعدَّل.
    id = serializers.IntegerField(allow_null=True)
    kind = serializers.ChoiceField(choices=ItemKind.choices)
    label = serializers.CharField()
    reason = serializers.CharField(allow_blank=True)
    account = serializers.CharField()
    amount = MoneyField()
    base = MoneyField(allow_null=True)
    source_type = serializers.ChoiceField(choices=SourceType.choices)
    source_label = serializers.CharField()
    # المبلغ المولَّد قبل تعديله بيد.
    generated_amount = MoneyField(allow_null=True)
    edited = serializers.BooleanField()
    editable = serializers.BooleanField()
    attachment = AttachmentRefSerializer(allow_null=True)


class PayrollVarianceSerializer(serializers.Serializer):
    level = serializers.ChoiceField(choices=VarianceLevel.choices)
    level_label = serializers.CharField()
    kind = serializers.ChoiceField(choices=VarianceKind.choices)
    kind_label = serializers.CharField()
    # اسم البند الذي أحدثه. فارغ لغير المفسَّر، ولسجل لم يدخل الكشف.
    name = serializers.CharField(allow_blank=True)
    amount = MoneyField()
    source_type = serializers.CharField(allow_blank=True)
    source_label = serializers.CharField(allow_blank=True)
    explained = serializers.BooleanField()


class PayrollColumnSerializer(serializers.Serializer):
    key = serializers.CharField()
    # مجموعة البند، فارغة لما ليس من بنود المرتب.
    kind = serializers.ChoiceField(choices=ComponentKind.choices, allow_blank=True)
    label = serializers.CharField()
    amount = MoneyField()


class PayrollPersonSerializer(serializers.Serializer):
    employee = EmployeeRefSerializer()
    # كما كانا يوم توليد الكشف.
    category = serializers.ChoiceField(choices=StaffCategory.choices, allow_blank=True)
    category_label = serializers.CharField()
    grade_name = serializers.CharField(allow_blank=True)
    structure_total = MoneyField()
    gross = MoneyField()
    deductions = MoneyField()
    net = MoneyField()
    employer = MoneyField()
    earnings_by_component = PayrollColumnSerializer(many=True)
    earnings_by_kind = PayrollColumnSerializer(many=True)
    deductions_by_kind = PayrollColumnSerializer(many=True)
    items = PayrollItemSerializer(many=True)
    variances = PayrollVarianceSerializer(many=True)
    unexplained_gross = MoneyField()
    unexplained_net = MoneyField()
    has_unexplained = serializers.BooleanField()


class PayrollTotalsSerializer(serializers.Serializer):
    structure = MoneyField()
    gross = MoneyField()
    deductions = MoneyField()
    net = MoneyField()
    employer = MoneyField()


class PayrollGroupSerializer(serializers.Serializer):
    category = serializers.ChoiceField(choices=StaffCategory.choices, allow_blank=True)
    label = serializers.CharField()
    total_label = serializers.CharField()
    employees = serializers.IntegerField()
    earning_columns = PayrollColumnSerializer(many=True)
    # الراتب الأساسي والعلاوات والبدلات مجموعةً، ثم الإضافي والإضافات.
    kind_columns = PayrollColumnSerializer(many=True)
    deduction_columns = PayrollColumnSerializer(many=True)
    totals = PayrollTotalsSerializer()


class PayrollLeftOutSerializer(EmployeeRefSerializer):
    # له غياب أو خصم أو قسط في الشهر ولم يدخل الكشف.
    has_records = serializers.BooleanField()


class InstallmentSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    advance = serializers.IntegerField()
    employee = EmployeeRefSerializer()
    number = serializers.IntegerField()
    count = serializers.IntegerField()
    month = serializers.DateField()
    amount = MoneyField()
    original_amount = MoneyField()
    status = serializers.ChoiceField(choices=InstallmentStatus.choices)
    status_label = serializers.CharField()
    deferred_to = serializers.DateField(allow_null=True)
    defer_reason = serializers.CharField(allow_blank=True)
    defer_attachment = AttachmentRefSerializer(allow_null=True)


class PayrollRunSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    year = serializers.IntegerField()
    month = serializers.IntegerField()
    label = serializers.CharField()
    generated_at = serializers.DateTimeField()
    computed_on = serializers.DateField()
    stale = serializers.BooleanField()
    can_edit = serializers.BooleanField()
    employees = PayrollPersonSerializer(many=True)
    # أعمدة الكشف ومجاميعها: مكوّنات الاستحقاق، ثم أنواع الخصوم.
    earning_columns = PayrollColumnSerializer(many=True)
    # الراتب الأساسي والعلاوات والبدلات مجموعةً، ثم الإضافي والإضافات.
    kind_columns = PayrollColumnSerializer(many=True)
    deduction_columns = PayrollColumnSerializer(many=True)
    totals = PayrollTotalsSerializer()
    # قسم لكل تصنيف، والموظفون مرتبون بترتيبها.
    groups = PayrollGroupSerializer(many=True)
    unexplained_count = serializers.IntegerField()
    # موظفون نشطون بلا هيكل في هذا الشهر.
    left_out = PayrollLeftOutSerializer(many=True)
    # أقساط أُجّلت من هذا الشهر أو قبله إلى ما بعده.
    deferred = InstallmentSerializer(many=True)
    # تغييرات الهيكل التي دخلت هذا الكشف منذ سابقه.
    structure_changes = StructureChangeSerializer(many=True)
    voucher = VoucherSerializer()


class PayrollRunUpdateSerializer(serializers.Serializer):
    description = serializers.CharField(max_length=500)
    cash_account = serializers.IntegerField(min_value=1, allow_null=True)
    payment_method = serializers.ChoiceField(choices=PaymentMethod.choices, allow_blank=True)
    reference_no = serializers.CharField(
        max_length=64, allow_blank=True, required=False, default=""
    )
    # مراجعة سند الكشف كما قُرئت. حُفظ بعدها من نافذة أخرى: 409.
    revision = serializers.IntegerField(min_value=1)


class PayrollItemWriteSerializer(serializers.Serializer):
    amount = MoneyField()


class PayrollPrintSerializer(serializers.Serializer):
    org = OrgHeaderSerializer()
    printed_at = serializers.DateTimeField()
    printed_by = serializers.CharField()
    run = PayrollRunSerializer()


class PayrollOptionsSerializer(serializers.Serializer):
    cash_accounts = CashAccountSerializer(many=True)
    payment_methods = ChoiceSerializer(many=True)


def _run(request, run_id: int, status: int = 200) -> Response:
    run = reading.run_for(request.user, run_id)
    return Response(PayrollRunSerializer(present.run_detail(request.user, run)).data, status=status)


class PayrollRunsView(_WriteView):
    @extend_schema(operation_id="payroll_runs", responses={200: PayrollRunsSerializer, **ERRORS})
    def get(self, request):
        rows = reading.runs(request.user)
        body = {
            "can_create": _is(request.user, Role.PAYROLL_CLERK),
            "open_months": [
                {"year": month[0], "month": month[1], "label": months.label(month)}
                for month in runs.open_months()
            ],
            "rows": [present.run_summary(run) for run in rows],
        }
        return Response(PayrollRunsSerializer(body).data)

    @extend_schema(
        operation_id="payroll_run_create",
        request=PayrollRunCreateSerializer,
        responses={201: PayrollRunSerializer, **ERRORS},
    )
    def post(self, request):
        data = _valid(PayrollRunCreateSerializer, request)
        run = runs.create_run(request.user, ip=audit.client_ip(request), **data)
        return _run(request, run.pk, 201)


class PayrollOptionsView(APIView):
    @extend_schema(
        operation_id="payroll_options", responses={200: PayrollOptionsSerializer, **ERRORS}
    )
    def get(self, request):
        reading.require_reader(request.user)
        body = {
            "cash_accounts": rules.cash_accounts(VoucherType.PAYROLL),
            "payment_methods": [
                {"value": value, "label": label} for value, label in PaymentMethod.choices
            ],
        }
        return Response(PayrollOptionsSerializer(body).data)


class PayrollRunView(_WriteView):
    @extend_schema(operation_id="payroll_run", responses={200: PayrollRunSerializer, **ERRORS})
    def get(self, request, pk: int):
        return _run(request, pk)

    @extend_schema(
        operation_id="payroll_run_update",
        request=PayrollRunUpdateSerializer,
        responses={200: PayrollRunSerializer, **ERRORS},
    )
    def put(self, request, pk: int):
        data = _valid(PayrollRunUpdateSerializer, request)
        runs.update_run(request.user, pk, ip=audit.client_ip(request), **data)
        return _run(request, pk)


class PayrollRegenerateView(_WriteView):
    @extend_schema(
        operation_id="payroll_run_regenerate",
        request=None,
        responses={200: PayrollRunSerializer, **ERRORS},
    )
    def post(self, request, pk: int):
        runs.regenerate(request.user, pk, ip=audit.client_ip(request))
        return _run(request, pk)


class PayrollItemView(_WriteView):
    @extend_schema(
        operation_id="payroll_item_update",
        request=PayrollItemWriteSerializer,
        responses={200: PayrollRunSerializer, **ERRORS},
    )
    def put(self, request, pk: int, item: int):
        data = _valid(PayrollItemWriteSerializer, request)
        runs.edit_item(request.user, pk, item, data["amount"], ip=audit.client_ip(request))
        return _run(request, pk)


class PayrollPrintView(APIView):
    @extend_schema(
        operation_id="payroll_run_print", responses={200: PayrollPrintSerializer, **ERRORS}
    )
    def get(self, request, pk: int):
        run = reading.run_for(request.user, pk)
        return Response(PayrollPrintSerializer(present.printable(request.user, run)).data)


_FILE = {(200, export.MIME): OpenApiResponse(OpenApiTypes.BINARY), **ERRORS}


def _download(content: bytes, name: str) -> HttpResponse:
    response = HttpResponse(content, content_type=export.MIME)
    response["Content-Disposition"] = f'attachment; filename="{name}.xlsx"'
    return response


class PayrollExportView(APIView):
    @extend_schema(operation_id="payroll_run_export", responses=_FILE)
    def get(self, request, pk: int):
        run = reading.run_for(request.user, pk)
        content = export.payroll_book(request.user, run, ip=audit.client_ip(request))
        return _download(content, f"payroll-{run.year}-{run.month:02d}")


class InsuranceRowSerializer(serializers.Serializer):
    employee = EmployeeRefSerializer()
    base = MoneyField()
    employee_share = MoneyField()
    college_share = MoneyField()
    total = MoneyField()


class InsuranceTotalsSerializer(serializers.Serializer):
    base = MoneyField()
    employee_share = MoneyField()
    college_share = MoneyField()
    total = MoneyField()


class InsuranceSerializer(serializers.Serializer):
    run = serializers.IntegerField()
    label = serializers.CharField()
    status_label = serializers.CharField()
    # صُرف كشفه، فأرقامه نهائية ومستحقة التوريد.
    posted = serializers.BooleanField()
    rows = InsuranceRowSerializer(many=True)
    totals = InsuranceTotalsSerializer()


class PayrollInsuranceView(APIView):
    @extend_schema(
        operation_id="payroll_run_insurance", responses={200: InsuranceSerializer, **ERRORS}
    )
    def get(self, request, pk: int):
        run = reading.run_for(request.user, pk)
        return Response(InsuranceSerializer(present.insurance(run)).data)


class PayrollInsuranceExportView(APIView):
    @extend_schema(operation_id="payroll_run_insurance_export", responses=_FILE)
    def get(self, request, pk: int):
        run = reading.run_for(request.user, pk)
        content = export.insurance_book(request.user, run, ip=audit.client_ip(request))
        return _download(content, f"insurance-{run.year}-{run.month:02d}")


# ---------- السلف ----------


class AdvanceSummarySerializer(serializers.Serializer):
    id = serializers.IntegerField()
    employee = EmployeeRefSerializer()
    amount = MoneyField()
    # ما لم يُخصم من أقساطها بعد.
    balance = MoneyField()
    installments = serializers.IntegerField()
    first_month = serializers.DateField()
    status = serializers.ChoiceField(choices=AdvanceStatus.choices)
    status_label = serializers.CharField()
    opening = serializers.BooleanField()
    voucher = serializers.IntegerField(allow_null=True)
    voucher_number = serializers.IntegerField(allow_null=True)
    voucher_year = serializers.IntegerField(allow_null=True)
    paid_on = serializers.DateField(allow_null=True)


class AdvancesSerializer(serializers.Serializer):
    can_defer = serializers.BooleanField()
    rows = AdvanceSummarySerializer(many=True)
    total_balance = MoneyField()


class AdvanceSerializer(AdvanceSummarySerializer):
    schedule = InstallmentSerializer(many=True)


class DeferSerializer(serializers.Serializer):
    to_month = serializers.DateField()
    reason = serializers.CharField(max_length=300)
    attachment = serializers.IntegerField(required=False, allow_null=True, default=None)


class ScheduleRequestSerializer(serializers.Serializer):
    amount = MoneyField()
    installments = serializers.IntegerField(min_value=1, max_value=advances.MAX_INSTALLMENTS)
    first_month = serializers.DateField()


class ScheduleRowSerializer(serializers.Serializer):
    month = serializers.DateField()
    amount = MoneyField()


def _advances_reader(user) -> None:
    """السلف أسماء ومبالغ: أدوار الإشراف ومعدّ الرواتب، و`VIEWER` بصلاحية المرتبات."""
    if not authority.can_read_payroll(user):
        raise AppError("PERMISSION_DENIED", "ليست لديك صلاحية لهذه الشاشة.", status_code=403)


_ADVANCE = ("employee__payee", "voucher__fiscal_year")


class AdvancesView(APIView):
    @extend_schema(
        operation_id="payroll_advances",
        parameters=[OpenApiParameter("status", str, enum=AdvanceStatus.values)],
        responses={200: AdvancesSerializer, **ERRORS},
    )
    def get(self, request):
        _advances_reader(request.user)
        rows = StaffAdvance.objects.select_related(*_ADVANCE)
        status = request.query_params.get("status", "")
        if status in AdvanceStatus.values:
            rows = rows.filter(status=status)
        rows = list(rows)
        balances = advances.balances_of(rows)
        body = {
            "can_defer": _is(request.user, Role.PAYROLL_CLERK),
            "rows": [
                present.advance_summary(row, balances.get(row.pk, advances.ZERO)) for row in rows
            ],
            "total_balance": sum(balances.values(), advances.ZERO),
        }
        return Response(AdvancesSerializer(body).data)


class AdvanceView(APIView):
    @extend_schema(operation_id="payroll_advance", responses={200: AdvanceSerializer, **ERRORS})
    def get(self, request, pk: int):
        _advances_reader(request.user)
        advance = StaffAdvance.objects.select_related(*_ADVANCE).filter(pk=pk).first()
        if advance is None:
            raise AppError("NOT_FOUND", "السلفة غير موجودة.", status_code=404)
        return Response(AdvanceSerializer(present.advance_detail(advance)).data)


class InstallmentDeferView(_WriteView):
    @extend_schema(
        operation_id="payroll_installment_defer",
        request=DeferSerializer,
        responses={200: AdvanceSerializer, **ERRORS},
    )
    def post(self, request, pk: int):
        data = _valid(DeferSerializer, request)
        row = advances.defer(
            request.user,
            pk,
            to_month=data["to_month"],
            reason=data["reason"],
            attachment_id=data["attachment"],
            ip=audit.client_ip(request),
        )
        advance = StaffAdvance.objects.select_related(*_ADVANCE).get(pk=row.advance_id)
        return Response(AdvanceSerializer(present.advance_detail(advance)).data)


class AdvanceScheduleView(APIView):
    """جدول أقساط مبلغ، كما سيُنشأ عند الصرف. يحسب ولا يكتب."""

    @extend_schema(
        operation_id="payroll_advance_schedule",
        request=ScheduleRequestSerializer,
        responses={200: ScheduleRowSerializer(many=True), **ERRORS},
    )
    def post(self, request):
        reading.require_financial(request.user)
        data = _valid(ScheduleRequestSerializer, request)
        slots = advances.split(data["amount"], data["installments"], months.of(data["first_month"]))
        rows = [{"month": months.first_day(slot.month), "amount": slot.amount} for slot in slots]
        return Response(ScheduleRowSerializer(rows, many=True).data)


class OpenAdvancesView(APIView):
    """السلف القائمة لمستفيد، ليُربط بها سطر سند القبض (D42)."""

    @extend_schema(
        operation_id="payroll_advances_open",
        parameters=[OpenApiParameter("payee", int, required=True)],
        responses={200: AdvanceSummarySerializer(many=True), **ERRORS},
    )
    def get(self, request):
        role = authority.reading_role(request.user)
        if role not in OVERSIGHT_ROLES and role not in (Role.REVENUE_CLERK, Role.PAYROLL_CLERK):
            raise AppError("PERMISSION_DENIED", "ليست لديك صلاحية لهذه الشاشة.", status_code=403)
        payee_id = serializers.IntegerField(min_value=1).run_validation(
            request.query_params.get("payee")
        )
        payee = Payee.objects.select_related("merged_into").filter(pk=payee_id).first()
        rows = StaffAdvance.objects.none()
        if payee is not None:
            rows = StaffAdvance.objects.select_related(*_ADVANCE).filter(
                employee__payee=payee.root, status=AdvanceStatus.ACTIVE
            )
        balances = advances.balances_of(rows)
        body = [present.advance_summary(row, balances.get(row.pk, advances.ZERO)) for row in rows]
        return Response(AdvanceSummarySerializer(body, many=True).data)


# ---------- سجلات الشهر ----------


class RecordSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    employee = EmployeeRefSerializer()
    month = serializers.DateField()
    amount = MoneyField()
    attachment = AttachmentRefSerializer()
    entered_by = serializers.CharField()
    created_at = serializers.DateTimeField()
    # شهره لم يُصرف كشفه، والمستخدم معدّ الرواتب.
    can_delete = serializers.BooleanField()


class AbsenceSerializer(RecordSerializer):
    days = serializers.IntegerField()


class OvertimeSerializer(RecordSerializer):
    order_ref = serializers.CharField()
    status = serializers.ChoiceField(choices=OvertimeStatus.choices)
    status_label = serializers.CharField()


class AdjustmentSerializer(RecordSerializer):
    kind = serializers.ChoiceField(choices=AdjustmentKind.choices)
    kind_label = serializers.CharField()
    reason = serializers.CharField()


class RecordWriteSerializer(serializers.Serializer):
    employee = serializers.IntegerField(min_value=1)
    month = serializers.DateField()
    amount = MoneyField()
    attachment = serializers.IntegerField(required=False, allow_null=True, default=None)


class AbsenceWriteSerializer(RecordWriteSerializer):
    days = serializers.IntegerField(min_value=1, max_value=31)


class OvertimeWriteSerializer(RecordWriteSerializer):
    order_ref = serializers.CharField(max_length=200)


class AdjustmentWriteSerializer(RecordWriteSerializer):
    kind = serializers.ChoiceField(choices=AdjustmentKind.choices)
    reason = serializers.CharField(max_length=300)


class RecordsSerializer(serializers.Serializer):
    """سجلات شهر واحد."""

    month = serializers.DateField()
    label = serializers.CharField()
    can_record = serializers.BooleanField()
    # صُرف كشف الشهر، فأُقفلت سجلاته.
    closed = serializers.BooleanField()
    overtime_mode = serializers.ChoiceField(choices=OvertimeMode.choices)
    absences = AbsenceSerializer(many=True)
    overtime = OvertimeSerializer(many=True)
    adjustments = AdjustmentSerializer(many=True)


def _record_row(row, can_delete: bool) -> dict:
    body = {**present.record(row), "can_delete": can_delete}
    if isinstance(row, AbsenceRecord):
        body["days"] = row.days
    elif isinstance(row, OvertimeOrder):
        body.update(
            order_ref=row.order_ref,
            status=row.status,
            status_label=row.get_status_display(),
            can_delete=can_delete
            and row.status == OvertimeStatus.OPEN
            and not used_by_other_voucher(row, None),
        )
    else:
        body.update(kind=row.kind, kind_label=row.get_kind_display(), reason=row.reason)
    return body


def _records_body(user, month: months.Month) -> dict:
    closed = records.month_closed(month)
    clerk = _is(user, Role.PAYROLL_CLERK)

    def rows(model):
        found = model.objects.filter(year=month[0], month=month[1]).select_related(
            "employee__payee", "attachment", "entered_by"
        )
        return [_record_row(row, clerk and not closed) for row in found]

    return {
        "month": months.first_day(month),
        "label": months.label(month),
        "can_record": clerk and not closed,
        "closed": closed,
        "overtime_mode": FinancialPolicy.load().overtime_mode,
        "absences": rows(AbsenceRecord),
        "overtime": rows(OvertimeOrder),
        "adjustments": rows(PayrollAdjustment),
    }


class RecordsView(APIView):
    @extend_schema(
        operation_id="payroll_records",
        parameters=[OpenApiParameter("month", str, description="أول يوم في الشهر")],
        responses={200: RecordsSerializer, **ERRORS},
    )
    def get(self, request):
        reading.require_records(request.user)
        asked = request.query_params.get("month")
        month = (
            months.of(serializers.DateField().run_validation(asked))
            if asked
            else records.default_month()
        )
        return Response(RecordsSerializer(_records_body(request.user, month)).data)


class _RecordCreateView(_WriteView):
    serializer = None
    service = None

    def _create(self, request) -> Response:
        data = _valid(self.serializer, request)
        row = type(self).service(request.user, ip=audit.client_ip(request), **data)
        return Response(RecordsSerializer(_records_body(request.user, row.period)).data, status=201)


class AbsencesView(_RecordCreateView):
    serializer = AbsenceWriteSerializer
    service = staticmethod(records.record_absence)

    @extend_schema(
        operation_id="payroll_absence_create",
        request=AbsenceWriteSerializer,
        responses={201: RecordsSerializer, **ERRORS},
    )
    def post(self, request):
        return self._create(request)


class OvertimeView(_RecordCreateView):
    serializer = OvertimeWriteSerializer
    service = staticmethod(records.record_overtime)

    @extend_schema(
        operation_id="payroll_overtime_create",
        request=OvertimeWriteSerializer,
        responses={201: RecordsSerializer, **ERRORS},
    )
    def post(self, request):
        return self._create(request)


class AdjustmentsView(_RecordCreateView):
    serializer = AdjustmentWriteSerializer
    service = staticmethod(records.record_adjustment)

    @extend_schema(
        operation_id="payroll_adjustment_create",
        request=AdjustmentWriteSerializer,
        responses={201: RecordsSerializer, **ERRORS},
    )
    def post(self, request):
        return self._create(request)


_RECORDS = {
    "absences": AbsenceRecord,
    "overtime": OvertimeOrder,
    "adjustments": PayrollAdjustment,
}


class RecordView(_WriteView):
    @extend_schema(
        operation_id="payroll_record_delete",
        parameters=[OpenApiParameter("kind", str, OpenApiParameter.PATH, enum=list(_RECORDS))],
        responses={204: None, **ERRORS},
    )
    def delete(self, request, kind: str, pk: int):
        model = _RECORDS.get(kind)
        if model is None:
            raise AppError("NOT_FOUND", "المطلوب غير موجود.", status_code=404)
        records.remove(model, request.user, pk, ip=audit.client_ip(request))
        return Response(status=204)


class PayableOvertimeSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    employee = EmployeeRefSerializer()
    month = serializers.DateField()
    amount = MoneyField()
    order_ref = serializers.CharField()


class PayableOvertimeView(APIView):
    """أوامر العمل الإضافي التي تنتظر سند صرف، حين تكون السياسة بسند مستقل (القسم 10.2)."""

    @extend_schema(
        operation_id="payroll_overtime_payable",
        # سند يُعدَّل: أوامره المربوطة به تبقى في القائمة ليُعرف أيها اختير.
        parameters=[OpenApiParameter("voucher", int)],
        responses={200: PayableOvertimeSerializer(many=True), **ERRORS},
    )
    def get(self, request):
        reading.require_financial(request.user)
        pk = request.query_params.get("voucher", "")
        voucher = Voucher.objects.filter(pk=int(pk)).first() if pk.isdecimal() else None
        rows = records.payable_overtime(voucher)
        return Response(PayableOvertimeSerializer(rows, many=True).data)
