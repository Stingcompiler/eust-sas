"""مسارات السندات وصندوق الوارد والأرصدة الافتتاحية. رقيقة: صلاحية، تحقق، استدعاء خدمة.

كل مبلغ في الطلب نص، وكل رقم مشتق في الرد من الخادم (ARCHITECTURE 3.1). إجراءات الموافقة
والصرف والتأكيد بمفتاح عدم التكرار (3.4).
"""

from decimal import Decimal

from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers
from rest_framework.generics import ListAPIView
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts import fiscal_service
from accounts.models import AccountKind, NormalBalance, PaymentClass
from core import audit, authority, idempotency
from core.api.access import ERRORS, _valid
from core.api.common import Cursor, MoneyField
from core.errors import AppError
from core.permissions import FinancialWrite
from core.roles import FINANCIAL_ROLES, OVERSIGHT_ROLES, Role
from deductions.models import BorneBy
from registers.models import AssetStatus
from vouchers import opening, present, reading, rules, services
from vouchers.models import (
    EDITABLE,
    POSTED,
    JournalPurpose,
    LineKind,
    PaymentMethod,
    Recovery,
    ReversalCase,
    ReversalStatus,
    Voucher,
    VoucherStatus,
    VoucherType,
)
from workflow.paths import Action, Path, Station

ZERO = Decimal("0.00")

_RATE = {"max_digits": 18, "decimal_places": 6}
# ما يعرضه السند من أزرار للمستخدم (services.actions_for).
VOUCHER_ACTIONS = [
    (name, name)
    for name in (
        "EDIT",
        "SUBMIT",
        "DELETE",
        "CANCEL",
        "APPROVE",
        "RETURN",
        "PAY",
        "CONFIRM",
        # سند مرحَّل يستطيع المستخدم طلب عكسه (القسم 14.3).
        "REVERSE",
    )
]
ROUTE_STATES = [("DONE", "وقّعت"), ("CURRENT", "عندها السند"), ("PENDING", "لم يصلها")]


def _require_reader(user) -> None:
    """قوائم السندات: الأدوار المالية، و`VIEWER` بصلاحية `VIEW_DETAILS`. لا مدير النظام (R52)."""
    role = authority.reading_role(user)
    if role not in FINANCIAL_ROLES and not authority.can_read_documents(user):
        raise AppError("PERMISSION_DENIED", "ليست لديك صلاحية لهذه الشاشة.", status_code=403)


# ---------- أشكال مشتركة ----------


class AccountRefSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    code = serializers.CharField()
    name = serializers.CharField()


class CashAccountSerializer(AccountRefSerializer):
    kind = serializers.ChoiceField(choices=AccountKind.choices)
    currency = serializers.CharField(allow_blank=True)


class PayeeRefSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    name = serializers.CharField()


class EntryLineSerializer(serializers.Serializer):
    line_no = serializers.IntegerField()
    account = AccountRefSerializer()
    debit = MoneyField()
    credit = MoneyField()
    description = serializers.CharField(allow_blank=True)
    payee = PayeeRefSerializer(allow_null=True)
    # سطر على حساب عملة أجنبية: مبلغه بعملته وسعره (القسم 13.1).
    fc_amount = MoneyField(allow_null=True)
    fx_rate = serializers.DecimalField(allow_null=True, **_RATE)


class PayeeNetSerializer(serializers.Serializer):
    payee = PayeeRefSerializer(allow_null=True)
    gross = MoneyField()
    deductions = MoneyField()
    net = MoneyField()


class DeductionLineSerializer(serializers.Serializer):
    kind = serializers.ChoiceField(choices=LineKind.choices)
    account = AccountRefSerializer()
    amount = MoneyField()
    payee = PayeeRefSerializer(allow_null=True)
    description = serializers.CharField(allow_blank=True)
    rule_code = serializers.CharField(allow_blank=True)
    rule_effective_from = serializers.DateField(allow_null=True)


class IssueSerializer(serializers.Serializer):
    code = serializers.CharField()
    message = serializers.CharField()
    field = serializers.CharField(allow_blank=True)
    line = serializers.IntegerField(allow_null=True)
    # مخالفة تمنع الحفظ، لا نقص تُصلحه التكملة.
    blocks_save = serializers.BooleanField()


class RuleTotalSerializer(serializers.Serializer):
    rule_code = serializers.CharField()
    name = serializers.CharField()
    borne_by = serializers.ChoiceField(choices=BorneBy.choices)
    account = AccountRefSerializer()
    amount = MoneyField()
    # عدد السطور المولَّدة منها: عدد المستفيدين حين يتحملها المستفيد.
    count = serializers.IntegerField()


class LineNetSerializer(serializers.Serializer):
    # رقم السطر في الطلب أو في السند المحفوظ، من 1. سطر بلا مبلغ لا يظهر.
    line_no = serializers.IntegerField()
    amount = MoneyField()
    deductions = MoneyField()
    net = MoneyField()


class VoucherBudgetItemSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    code = serializers.CharField()
    name = serializers.CharField()


class BudgetShareSerializer(serializers.Serializer):
    """نصيب بند من السند في سنة: ما يُحفظ مع النسخة ومع خطوة المراجع (R48)."""

    item = VoucherBudgetItemSerializer()
    year = serializers.IntegerField(allow_null=True)
    amount = MoneyField()


class BudgetPositionSerializer(serializers.Serializer):
    """موقف بند يمسه السند الآن. `overrun` ما يتجاوز به السند المتاح، و`exceeds` أنه يتجاوز."""

    item = VoucherBudgetItemSerializer()
    year = serializers.IntegerField(allow_null=True)
    # R45: بلا موازنة معتمدة للسنة لا أرقام، والسند ينتظر عند المراجع.
    approved = serializers.BooleanField()
    ceiling = MoneyField()
    spent = MoneyField()
    committed = MoneyField()
    available = MoneyField()
    required = MoneyField()
    own = MoneyField()
    overrun = MoneyField()
    exceeds = serializers.BooleanField()


class FcMoveSerializer(serializers.Serializer):
    """حركة السند على حساب العملة الأجنبية (القسم 13.2). كل رقم فيها من الخادم (R64)."""

    currency = serializers.CharField()
    fc_amount = MoneyField()
    fx_rate = serializers.DecimalField(**_RATE)
    # قيمة = مبلغ العملة × سعر اليوم.
    value = MoneyField()
    # لما يخرج من الحساب: سعر الخروج، ودفتريّه، وفرقهما الذاهب إلى 21201.
    exit_rate = serializers.DecimalField(allow_null=True, **_RATE)
    book = MoneyField(allow_null=True)
    difference = MoneyField(allow_null=True)


class PreviewSerializer(serializers.Serializer):
    gross_total = MoneyField()
    deductions_total = MoneyField()
    net_total = MoneyField()
    college_cost = MoneyField()
    currency = serializers.CharField(allow_blank=True)
    payees = PayeeNetSerializer(many=True)
    lines = LineNetSerializer(many=True)
    deductions = DeductionLineSerializer(many=True)
    rules = RuleTotalSerializer(many=True)
    entry = EntryLineSerializer(many=True)
    fc = FcMoveSerializer(allow_null=True)
    # موقف كل بند يمسه السند، لسند لم يُرحَّل.
    budget = BudgetPositionSerializer(many=True)
    issues = IssueSerializer(many=True)
    can_submit = serializers.BooleanField()


# ---------- الطلب ----------


class AssetCardWriteSerializer(serializers.Serializer):
    """بطاقة أصل على سطر حساب أصل ثابت (R40)."""

    description = serializers.CharField(max_length=300, allow_blank=True)
    cost = MoneyField(required=False, allow_null=True)
    serial_no = serializers.CharField(max_length=100, allow_blank=True, required=False)
    location = serializers.CharField(max_length=200, allow_blank=True, required=False)
    keeper = serializers.CharField(max_length=200, allow_blank=True, required=False)
    # لبطاقات الافتتاح وحدها. بطاقة الشراء تاريخها يوم الصرف.
    acquired_on = serializers.DateField(required=False, allow_null=True)


class LineWriteSerializer(serializers.Serializer):
    # قبض بالعملة الأجنبية بلا حساب: دائنه 21201 دائماً، يضعه الخادم (القسم 13.2).
    account = serializers.IntegerField(min_value=1, required=False, allow_null=True)
    amount = MoneyField(required=False, allow_null=True)
    # سند على حساب عملة أجنبية: المبلغ بالعملة، وقيمته بالجنيه يحسبها الخادم بسعر السند.
    fc_amount = MoneyField(required=False, allow_null=True)
    debit = MoneyField(required=False, allow_null=True)
    credit = MoneyField(required=False, allow_null=True)
    description = serializers.CharField(max_length=300, allow_blank=True, required=False)
    payee = serializers.IntegerField(min_value=1, required=False, allow_null=True)
    # قبض على 11301: السلفة التي يسددها. وصرف على 52204: أمر العمل الإضافي.
    staff_advance = serializers.IntegerField(min_value=1, required=False, allow_null=True)
    overtime_order = serializers.IntegerField(min_value=1, required=False, allow_null=True)
    # قبض على 41202: العقد وأول يوم في الشهر المدفوع عنه. وعلى 21102: عقد التأمين.
    lease = serializers.IntegerField(min_value=1, required=False, allow_null=True)
    rent_month = serializers.DateField(required=False, allow_null=True)
    assets = AssetCardWriteSerializer(many=True, required=False, max_length=500)


class VoucherWriteSerializer(serializers.Serializer):
    type = serializers.ChoiceField(choices=VoucherType.choices)
    description = serializers.CharField(max_length=500, allow_blank=True, trim_whitespace=True)
    cash_account = serializers.IntegerField(min_value=1, required=False, allow_null=True)
    payment_method = serializers.ChoiceField(
        choices=PaymentMethod.choices, required=False, allow_blank=True
    )
    reference_no = serializers.CharField(max_length=64, required=False, allow_blank=True)
    party = serializers.CharField(max_length=200, required=False, allow_blank=True)
    approval_ref = serializers.CharField(max_length=200, required=False, allow_blank=True)
    # R14: تاريخ بلا وقت، بصيغة YYYY-MM-DD وحدها في الـ API. الواجهة تعرضه وتقرؤه يوماً أولاً.
    effective_date = serializers.DateField(required=False, allow_null=True)
    journal_purpose = serializers.ChoiceField(
        choices=JournalPurpose.choices, required=False, allow_blank=True
    )
    corrects_voucher = serializers.IntegerField(min_value=1, required=False, allow_null=True)
    late_entry = serializers.BooleanField(required=False, default=False)
    late_entry_reason = serializers.CharField(max_length=500, required=False, allow_blank=True)
    paper_ref = serializers.CharField(max_length=64, required=False, allow_blank=True)
    # سند السلفة: عدد أقساطها، وأول يوم في شهر أول قسط.
    advance_installments = serializers.IntegerField(
        min_value=1, max_value=120, required=False, allow_null=True
    )
    advance_first_month = serializers.DateField(required=False, allow_null=True)
    # سندا العهدة: الأمين، ثم في الصرف سقف جديد أو التسوية المستعاضة، وفي التسوية النقد المُعاد.
    custodian = serializers.IntegerField(min_value=1, required=False, allow_null=True)
    new_custody_ceiling = MoneyField(required=False, allow_null=True)
    replenishes = serializers.IntegerField(min_value=1, required=False, allow_null=True)
    cash_returned = MoneyField(required=False, allow_null=True)
    # سعر صرف اليوم لسند على حساب عملة أجنبية، يُدخله المُعدّ (القسم 13.1).
    fx_rate = serializers.DecimalField(required=False, allow_null=True, **_RATE)
    # العمولة البنكية: المطابقة التي ظهرت فيها (القسم 14.1).
    reconciliation = serializers.IntegerField(min_value=1, required=False, allow_null=True)
    lines = LineWriteSerializer(many=True, required=False, max_length=500)


class PreviewRequestSerializer(VoucherWriteSerializer):
    # السند المحفوظ الذي تُعاين مسودته، ليُحسب معه مرفقاته وما سبقه.
    voucher = serializers.IntegerField(min_value=1, required=False, allow_null=True)


class RevisionSerializer(serializers.Serializer):
    # مراجعة المسودة التي يراها المُعدّ. إن حُفظت بعدها من نافذة أخرى يُرفض الطلب ويُعاد قراءتها.
    # إلزامية: طلب لا يقول ما رآه صاحبه لا يُحفظ فوق المسودة ولا يرسلها (القسم 8.3).
    revision = serializers.IntegerField(min_value=1)


class VoucherUpdateSerializer(VoucherWriteSerializer, RevisionSerializer):
    """تعديل مسودة قائمة. الإنشاء لا مسودة قبله، فلا مراجعة له."""


class VersionedSerializer(serializers.Serializer):
    # النسخة التي رآها المستخدم. إن تغيّر السند بعدها يُرفض الإجراء ويُعاد قراءته.
    version = serializers.IntegerField(min_value=1)


class ApproveSerializer(VersionedSerializer):
    # يلزم لسند أُدخل متأخراً وحده: تاريخ توقيع المحطة على المستند الورقي (القسم 8.5).
    paper_signed_on = serializers.DateField(required=False, allow_null=True, default=None)


class ReturnSerializer(VersionedSerializer):
    reason = serializers.CharField(max_length=500)


class PaySerializer(VersionedSerializer):
    effective_date = serializers.DateField(required=False, allow_null=True)
    cash_account = serializers.IntegerField(min_value=1, required=False, allow_null=True)
    payment_method = serializers.ChoiceField(
        choices=PaymentMethod.choices, required=False, allow_blank=True
    )
    reference_no = serializers.CharField(max_length=64, required=False, allow_blank=True)


class CancelSerializer(serializers.Serializer):
    """لسند خرج ماله قبل الفحص: سبب الإلغاء ومرفق يثبت رد المبلغ (القسم 12.5). لغيره فارغان."""

    reason = serializers.CharField(
        max_length=500, required=False, allow_blank=True, default="", trim_whitespace=True
    )
    attachment = serializers.IntegerField(
        min_value=1, required=False, allow_null=True, default=None
    )


class AttachSerializer(serializers.Serializer):
    attachment = serializers.IntegerField(min_value=1)


# ---------- الرد ----------


class VoucherSummarySerializer(serializers.Serializer):
    id = serializers.IntegerField()
    type = serializers.ChoiceField(choices=VoucherType.choices)
    type_label = serializers.CharField()
    status = serializers.ChoiceField(choices=VoucherStatus.choices)
    status_label = serializers.CharField()
    version = serializers.IntegerField()
    revision = serializers.IntegerField()
    # R20: فارغان حتى الصرف أو التأكيد.
    number = serializers.IntegerField(allow_null=True)
    year = serializers.IntegerField(allow_null=True)
    payment_order_no = serializers.IntegerField(allow_null=True)
    payment_order_year = serializers.IntegerField(allow_null=True)
    date = serializers.DateField()
    effective_date = serializers.DateField(allow_null=True)
    description = serializers.CharField()
    net_total = MoneyField()
    cash_account = CashAccountSerializer(allow_null=True)
    journal_purpose = serializers.ChoiceField(choices=JournalPurpose.choices, allow_blank=True)
    journal_purpose_label = serializers.CharField(allow_blank=True)
    current_station = serializers.ChoiceField(choices=Station.choices, allow_blank=True)
    current_station_label = serializers.CharField(allow_blank=True)
    created_by = serializers.CharField()
    late_entry = serializers.BooleanField()
    waiting_since = serializers.DateTimeField(allow_null=True)
    # عمر السند عند محطته بالأيام، يحسبه الخادم.
    age_days = serializers.IntegerField(allow_null=True)


class AssetCardSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    description = serializers.CharField()
    cost = MoneyField()
    serial_no = serializers.CharField(allow_blank=True)
    location = serializers.CharField(allow_blank=True)
    keeper = serializers.CharField(allow_blank=True)
    acquired_on = serializers.DateField(allow_null=True)
    status = serializers.ChoiceField(choices=AssetStatus.choices)
    status_label = serializers.CharField(source="get_status_display")


class LineLeaseSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    tenant = serializers.CharField()
    premises = serializers.CharField()


class VoucherLineSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    line_no = serializers.IntegerField()
    account = CashAccountSerializer()
    amount = MoneyField()
    debit = MoneyField()
    credit = MoneyField()
    description = serializers.CharField(allow_blank=True)
    payee = PayeeRefSerializer(allow_null=True)
    kind = serializers.ChoiceField(choices=LineKind.choices)
    fc_amount = MoneyField(allow_null=True)
    fx_rate = serializers.DecimalField(allow_null=True, **_RATE)
    staff_advance = serializers.IntegerField(allow_null=True)
    overtime_order = serializers.IntegerField(allow_null=True)
    lease = LineLeaseSerializer(allow_null=True)
    rent_month = serializers.DateField(allow_null=True)
    assets = AssetCardSerializer(many=True)
    # القسم 14.3: حق الاسترداد وما استُرد، وهل أُعيد تصنيف السطر، والحساب الذي يحمله الآن.
    recovery = serializers.ChoiceField(choices=Recovery.choices)
    recovery_label = serializers.CharField(allow_blank=True)
    recovered_amount = MoneyField()
    reclassified = serializers.BooleanField()
    bearing_account = AccountRefSerializer(allow_null=True)


class VoucherReconciliationSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    account = AccountRefSerializer()
    year = serializers.IntegerField()
    month = serializers.IntegerField()
    status = serializers.CharField()
    status_label = serializers.CharField()


class VoucherReversalRefSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    case = serializers.ChoiceField(choices=ReversalCase.choices)
    case_label = serializers.CharField()
    status = serializers.ChoiceField(choices=ReversalStatus.choices)
    status_label = serializers.CharField()
    requested_at = serializers.DateTimeField()


class VoucherAttachmentSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    original_name = serializers.CharField()
    mime = serializers.CharField()
    size = serializers.IntegerField()
    # حُذف من النسخة الحالية وبقي لنسخة سابقة اعتُمدت به.
    removed = serializers.BooleanField()


class RouteStationSerializer(serializers.Serializer):
    station = serializers.ChoiceField(choices=Station.choices)
    station_label = serializers.CharField()
    role_label = serializers.CharField(allow_blank=True)
    state = serializers.ChoiceField(choices=ROUTE_STATES)
    signer = serializers.CharField(allow_null=True)
    acting_for = serializers.CharField(allow_null=True)
    # سند أُدخل متأخراً: تاريخ توقيع المحطة على الورق (القسم 8.5).
    paper_signed_on = serializers.DateField(allow_null=True)
    at = serializers.DateTimeField(allow_null=True)


class StepSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    version = serializers.IntegerField()
    station = serializers.ChoiceField(choices=Station.choices)
    station_label = serializers.CharField()
    action = serializers.ChoiceField(choices=Action.choices)
    action_label = serializers.CharField()
    actor = serializers.CharField()
    actor_id = serializers.IntegerField()
    acting_for = serializers.CharField(allow_null=True)
    reason = serializers.CharField(allow_blank=True)
    paper_signed_on = serializers.DateField(allow_null=True)
    # سنة الموازنة التي فُحص عليها السند أو رُحّل فيها بهذه الخطوة. فارغ: خطوة بلا فحص.
    budget_year = serializers.IntegerField(allow_null=True)
    at = serializers.DateTimeField()


class VersionRefSerializer(serializers.Serializer):
    version = serializers.IntegerField()
    submitted_at = serializers.DateTimeField()
    starts_at_station = serializers.ChoiceField(choices=Station.choices)
    sha256 = serializers.CharField()


class PostedEntrySerializer(serializers.Serializer):
    number = serializers.IntegerField()
    year = serializers.IntegerField()
    date = serializers.DateField()
    source = serializers.CharField()
    lines = EntryLineSerializer(many=True)


class CorrectedVoucherSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    type = serializers.ChoiceField(choices=VoucherType.choices)
    type_label = serializers.CharField()
    number = serializers.IntegerField(allow_null=True)
    year = serializers.IntegerField(allow_null=True)
    description = serializers.CharField()
    cash_account = CashAccountSerializer(allow_null=True)
    net_total = MoneyField()


class VoucherCustodianSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    name = serializers.CharField()
    account = CashAccountSerializer()


class PayeeChangeSerializer(serializers.Serializer):
    payee = PayeeRefSerializer(allow_null=True)
    before = MoneyField()
    after = MoneyField()


class RecheckSerializer(serializers.Serializer):
    from_version = serializers.IntegerField()
    net_before = MoneyField()
    net_after = MoneyField()
    college_cost_before = MoneyField()
    college_cost_after = MoneyField()
    payees = PayeeChangeSerializer(many=True)


class VoucherSerializer(VoucherSummarySerializer):
    path = serializers.ChoiceField(choices=Path.choices)
    path_label = serializers.CharField()
    confirmed_at = serializers.DateTimeField(allow_null=True)
    payment_method = serializers.ChoiceField(choices=PaymentMethod.choices, allow_blank=True)
    payment_method_label = serializers.CharField(allow_blank=True)
    reference_no = serializers.CharField(allow_blank=True)
    party = serializers.CharField(allow_blank=True)
    approval_ref = serializers.CharField(allow_blank=True)
    gross_total = MoneyField()
    deductions_total = MoneyField()
    late_entry_reason = serializers.CharField(allow_blank=True)
    paper_ref = serializers.CharField(allow_blank=True)
    corrects_voucher = CorrectedVoucherSerializer(allow_null=True)
    created_by_id = serializers.IntegerField()
    advance_installments = serializers.IntegerField(allow_null=True)
    advance_first_month = serializers.DateField(allow_null=True)
    custodian = VoucherCustodianSerializer(allow_null=True)
    new_custody_ceiling = MoneyField(allow_null=True)
    replenishes = CorrectedVoucherSerializer(allow_null=True)
    cash_returned = MoneyField()
    fx_rate = serializers.DecimalField(allow_null=True, **_RATE)
    reconciliation = VoucherReconciliationSerializer(allow_null=True)
    # طلبات العكس على السند، الأحدث أولاً.
    reversals = VoucherReversalRefSerializer(many=True)
    cancel_needs_proof = serializers.BooleanField()
    # كشف المرتبات الذي هذا سنده، وتفصيله في مساره.
    payroll_run = serializers.IntegerField(allow_null=True)
    lines = VoucherLineSerializer(many=True)
    attachments = VoucherAttachmentSerializer(many=True)
    route = RouteStationSerializer(many=True)
    steps = StepSerializer(many=True)
    versions = VersionRefSerializer(many=True)
    # الحسبة والقيد المتوقع كما يُرحَّلان، وما يمنع الإرسال (R64).
    preview = PreviewSerializer()
    # تغيّرت قاعدة بعد الإرسال: الصرف اليوم يفتح نسخة جديدة ولا يصرف (D36).
    will_recheck = serializers.BooleanField()
    # ما اختلف في نسخة فتحتها إعادة الحسبة عن سابقتها.
    recheck = RecheckSerializer(allow_null=True)
    # القيد المرحَّل، بعد الصرف أو التأكيد.
    entry = PostedEntrySerializer(allow_null=True)
    # ما يستطيعه المستخدم على السند الآن.
    actions = serializers.ListField(child=serializers.ChoiceField(choices=VOUCHER_ACTIONS))
    in_approval = serializers.BooleanField()


class SnapshotLineSerializer(serializers.Serializer):
    line_no = serializers.IntegerField()
    account = AccountRefSerializer()
    amount = MoneyField()
    debit = MoneyField()
    credit = MoneyField()
    description = serializers.CharField(allow_blank=True)
    payee = PayeeRefSerializer(allow_null=True)
    fc_amount = MoneyField(allow_null=True, required=False)


class SnapshotAttachmentSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    sha256 = serializers.CharField()
    name = serializers.CharField()


class SnapshotTotalsSerializer(serializers.Serializer):
    gross = MoneyField()
    deductions = MoneyField()
    net = MoneyField()


class SnapshotCustodianSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    name = serializers.CharField()


class SnapshotCustodySerializer(serializers.Serializer):
    custodian = SnapshotCustodianSerializer()
    new_ceiling = MoneyField(allow_null=True)
    cash_returned = MoneyField()
    replenishes = serializers.IntegerField(allow_null=True)


class SnapshotLeaseSerializer(serializers.Serializer):
    line_no = serializers.IntegerField()
    lease = serializers.IntegerField()
    label = serializers.CharField()
    rent_month = serializers.DateField(allow_null=True)


class SnapshotAssetSerializer(serializers.Serializer):
    line_no = serializers.IntegerField()
    description = serializers.CharField()
    serial_no = serializers.CharField(allow_blank=True)
    location = serializers.CharField(allow_blank=True)
    keeper = serializers.CharField(allow_blank=True)
    cost = MoneyField()


class SnapshotSerializer(serializers.Serializer):
    """ما ثُبّت عند الإرسال (R48)."""

    type = serializers.ChoiceField(choices=VoucherType.choices)
    path = serializers.ChoiceField(choices=Path.choices)
    version = serializers.IntegerField()
    route = serializers.ListField(child=serializers.ChoiceField(choices=Station.choices))
    computed_on = serializers.DateField()
    description = serializers.CharField()
    date = serializers.DateField()
    effective_date = serializers.DateField(allow_null=True)
    cash_account = AccountRefSerializer(allow_null=True)
    currency = serializers.CharField(allow_blank=True)
    payment_method = serializers.CharField(allow_blank=True)
    reference_no = serializers.CharField(allow_blank=True)
    party = serializers.CharField(allow_blank=True)
    approval_ref = serializers.CharField(allow_blank=True)
    journal_purpose = serializers.CharField(allow_blank=True)
    corrects_voucher = serializers.IntegerField(allow_null=True)
    late_entry = serializers.BooleanField()
    late_entry_reason = serializers.CharField(allow_blank=True)
    paper_ref = serializers.CharField(allow_blank=True)
    # نسخ ثُبّتت قبل المرحلة 9 لا تحمل هذه الحقول.
    fx_rate = serializers.DecimalField(allow_null=True, required=False, **_RATE)
    fc_amount = MoneyField(allow_null=True, required=False)
    reconciliation = serializers.IntegerField(allow_null=True, required=False)
    lines = SnapshotLineSerializer(many=True)
    attachments = SnapshotAttachmentSerializer(many=True)
    deductions = DeductionLineSerializer(many=True)
    totals = SnapshotTotalsSerializer()
    payees = PayeeNetSerializer(many=True)
    college_cost = MoneyField()
    budget_distribution = BudgetShareSerializer(many=True)
    entry = EntryLineSerializer(many=True)
    # سطور القبض المربوطة بعقد إيجار، وبطاقات سطور الأصول الثابتة.
    leases = SnapshotLeaseSerializer(many=True, required=False)
    assets = SnapshotAssetSerializer(many=True, required=False)
    # في سندي العهدة وحدهما.
    custody = SnapshotCustodySerializer(required=False)


class VoucherVersionSerializer(VersionRefSerializer):
    is_current = serializers.BooleanField()
    snapshot = SnapshotSerializer()
    route = RouteStationSerializer(many=True)
    steps = StepSerializer(many=True)


class OrgHeaderSerializer(serializers.Serializer):
    name = serializers.CharField(allow_blank=True)
    logo = serializers.CharField(allow_blank=True)


class VoucherPrintSerializer(serializers.Serializer):
    org = OrgHeaderSerializer()
    printed_at = serializers.DateTimeField()
    printed_by = serializers.CharField()
    voucher = VoucherSerializer()


def _detail(request, voucher: Voucher, status: int = 200) -> Response:
    voucher = reading.get_for(request.user, voucher.pk)
    return Response(VoucherSerializer(present.detail(request.user, voucher)).data, status=status)


# ---------- خيارات النموذج ----------


class TypeOptionSerializer(serializers.Serializer):
    value = serializers.ChoiceField(choices=VoucherType.choices)
    label = serializers.CharField()
    path = serializers.ChoiceField(choices=Path.choices)


class ChoiceSerializer(serializers.Serializer):
    value = serializers.CharField()
    label = serializers.CharField()


class LineAccountSerializer(AccountRefSerializer):
    kind = serializers.ChoiceField(choices=AccountKind.choices)
    # حساب نقد بعملة أجنبية: سنده يحمل سعراً وسطوره بمبلغ العملة.
    currency = serializers.CharField(allow_blank=True)
    requires_payee = serializers.BooleanField()
    requires_attachment = serializers.BooleanField()
    payment_class = serializers.ChoiceField(choices=PaymentClass.choices)


class VoucherOptionsSerializer(serializers.Serializer):
    # الأنواع التي يُعدّها المستخدم بدوره اليوم.
    types = TypeOptionSerializer(many=True)
    purposes = ChoiceSerializer(many=True)
    payment_methods = ChoiceSerializer(many=True)
    # حسابات السطور والصرف المسموحة للنوع المطلوب (القسم 8.7).
    line_accounts = LineAccountSerializer(many=True)
    cash_accounts = LineAccountSerializer(many=True)


class VoucherOptionsView(APIView):
    @extend_schema(
        operation_id="vouchers_options",
        parameters=[
            OpenApiParameter("type", str, enum=VoucherType.values),
            OpenApiParameter("purpose", str, enum=JournalPurpose.values),
        ],
        responses={200: VoucherOptionsSerializer, **ERRORS},
    )
    def get(self, request):
        _require_reader(request.user)
        role = authority.capacity(request.user).role
        kind = request.query_params.get("type", "")
        purpose = request.query_params.get("purpose", "")
        body = {
            "types": [
                {"value": value, "label": VoucherType(value).label, "path": rules.type_path(value)}
                for value in rules.FORM_TYPES
                if role in rules.PREPARERS[value]
            ],
            "purposes": [
                {"value": value, "label": JournalPurpose(value).label}
                for value in rules.MANUAL_PURPOSES
            ],
            "payment_methods": [
                {"value": value, "label": label} for value, label in PaymentMethod.choices
            ],
            "line_accounts": rules.line_accounts(kind, purpose) if kind in rules.FORM_TYPES else [],
            "cash_accounts": rules.cash_accounts(kind) if kind in rules.PREPARERS else [],
        }
        return Response(VoucherOptionsSerializer(body).data)


# ---------- القائمة والسند ----------


class VoucherFilterSerializer(serializers.Serializer):
    type = serializers.ChoiceField(choices=VoucherType.choices, required=False)
    status = serializers.ChoiceField(choices=VoucherStatus.choices, required=False)
    mine = serializers.BooleanField(required=False, default=False)
    q = serializers.CharField(required=False, allow_blank=True, max_length=100)
    date_from = serializers.DateField(required=False)
    date_to = serializers.DateField(required=False)


class VouchersView(ListAPIView):
    financial = True
    permission_classes = [FinancialWrite]
    serializer_class = VoucherSummarySerializer
    pagination_class = Cursor

    def get_queryset(self):
        _require_reader(self.request.user)
        data = VoucherFilterSerializer(data=self.request.query_params)
        data.is_valid(raise_exception=True)
        filters = data.validated_data
        rows = reading.visible(self.request.user).select_related(
            "cash_account", "created_by", "fiscal_year"
        )
        if filters.get("type"):
            rows = rows.filter(type=filters["type"])
        if filters.get("status"):
            rows = rows.filter(status=filters["status"])
        if filters.get("mine"):
            rows = rows.filter(created_by=self.request.user)
        if filters.get("date_from"):
            rows = rows.filter(date__gte=filters["date_from"])
        if filters.get("date_to"):
            rows = rows.filter(date__lte=filters["date_to"])
        text = (filters.get("q") or "").strip()
        if text.isdigit():
            rows = rows.filter(number=int(text))
        elif text:
            rows = rows.filter(description__icontains=text)
        return rows

    def paginate_queryset(self, queryset):
        page = super().paginate_queryset(queryset)
        return [present.summary(voucher) for voucher in page] if page is not None else None

    @extend_schema(
        operation_id="vouchers_list",
        parameters=[
            OpenApiParameter("type", str, enum=VoucherType.values),
            OpenApiParameter("status", str, enum=VoucherStatus.values),
            OpenApiParameter("mine", bool),
            OpenApiParameter("q", str),
            OpenApiParameter("date_from", str),
            OpenApiParameter("date_to", str),
        ],
    )
    def get(self, request, *args, **kwargs):
        return super().get(request, *args, **kwargs)

    @extend_schema(
        operation_id="vouchers_create",
        request=VoucherWriteSerializer,
        responses={201: VoucherSerializer, **ERRORS},
    )
    def post(self, request):
        data = _valid(VoucherWriteSerializer, request)
        voucher = services.create_voucher(request.user, data, ip=audit.client_ip(request))
        return _detail(request, voucher, 201)


class VoucherPreviewView(APIView):
    """ARCHITECTURE 3.2: معاينة مسودة بعد كل تغيير مؤثر. تحسب ولا تكتب."""

    @extend_schema(
        operation_id="vouchers_preview",
        request=PreviewRequestSerializer,
        responses={200: PreviewSerializer, **ERRORS},
    )
    def post(self, request):
        data = _valid(PreviewRequestSerializer, request)
        result = services.preview(request.user, data)
        return Response(PreviewSerializer(present.preview(result)).data)


class VoucherView(APIView):
    financial = True
    permission_classes = [FinancialWrite]

    @extend_schema(operation_id="vouchers_get", responses={200: VoucherSerializer, **ERRORS})
    def get(self, request, pk: int):
        return _detail(request, reading.get_for(request.user, pk))

    @extend_schema(
        operation_id="vouchers_update",
        request=VoucherUpdateSerializer,
        responses={200: VoucherSerializer, **ERRORS},
    )
    def put(self, request, pk: int):
        data = _valid(VoucherUpdateSerializer, request)
        voucher = services.update_voucher(
            request.user,
            pk,
            data,
            revision=data.pop("revision"),
            ip=audit.client_ip(request),
        )
        return _detail(request, voucher)

    @extend_schema(operation_id="vouchers_delete", responses={204: None, **ERRORS})
    def delete(self, request, pk: int):
        services.delete_draft(request.user, pk, ip=audit.client_ip(request))
        return Response(status=204)


class VoucherVersionView(APIView):
    @extend_schema(
        operation_id="vouchers_version", responses={200: VoucherVersionSerializer, **ERRORS}
    )
    def get(self, request, pk: int, version: int):
        voucher = reading.get_for(request.user, pk)
        body = present.version(voucher, version)
        if body is None:
            raise AppError("NOT_FOUND", "النسخة غير موجودة.", status_code=404)
        return Response(VoucherVersionSerializer(body).data)


class VoucherPrintView(APIView):
    @extend_schema(operation_id="vouchers_print", responses={200: VoucherPrintSerializer, **ERRORS})
    def get(self, request, pk: int):
        voucher = reading.get_for(request.user, pk)
        return Response(VoucherPrintSerializer(present.printable(request.user, voucher)).data)


class VoucherAttachmentsView(APIView):
    financial = True
    permission_classes = [FinancialWrite]

    @extend_schema(
        operation_id="vouchers_attach",
        request=AttachSerializer,
        responses={200: VoucherSerializer, **ERRORS},
    )
    def post(self, request, pk: int):
        data = _valid(AttachSerializer, request)
        link = services.add_attachment(
            request.user, pk, data["attachment"], ip=audit.client_ip(request)
        )
        return _detail(request, link.voucher)

    @extend_schema(
        operation_id="vouchers_detach",
        parameters=[OpenApiParameter("attachment", int, required=True)],
        responses={200: VoucherSerializer, **ERRORS},
    )
    def delete(self, request, pk: int):
        data = AttachSerializer(data=request.query_params)
        data.is_valid(raise_exception=True)
        services.remove_attachment(
            request.user, pk, data.validated_data["attachment"], ip=audit.client_ip(request)
        )
        return _detail(request, Voucher(pk=pk))


# ---------- إجراءات المسار ----------


class _ActionView(APIView):
    financial = True
    permission_classes = [FinancialWrite]


def _held(error: AppError) -> Response | None:
    """سند عُلِّق على الموازنة: الرد 409 بمبلغ التجاوز، والتعليق نفسه يثبت مع معاملة الطلب."""
    if error.app_code != "BUDGET_EXCEEDED" or not error.details.get("held"):
        return None
    body = {
        "code": error.app_code,
        "message": error.message,
        "fields": error.fields,
        "details": error.details,
    }
    return Response(body, status=error.status_code)


class VoucherSubmitView(_ActionView):
    @extend_schema(
        operation_id="vouchers_submit",
        request=RevisionSerializer,
        responses={200: VoucherSerializer, **ERRORS},
    )
    def post(self, request, pk: int):
        data = _valid(RevisionSerializer, request)
        voucher = services.submit(
            request.user, pk, revision=data["revision"], ip=audit.client_ip(request)
        )
        return _detail(request, voucher)


_KEY = OpenApiParameter(
    idempotency.HEADER, str, OpenApiParameter.HEADER, required=True, description="مفتاح عدم التكرار"
)


class VoucherApproveView(_ActionView):
    @extend_schema(
        operation_id="vouchers_approve",
        parameters=[_KEY],
        request=ApproveSerializer,
        responses={200: VoucherSerializer, **ERRORS},
    )
    def post(self, request, pk: int):
        data = _valid(ApproveSerializer, request)

        def action():
            try:
                voucher = services.approve(
                    request.user,
                    pk,
                    version=data["version"],
                    paper_signed_on=data["paper_signed_on"],
                    ip=audit.client_ip(request),
                )
            except AppError as error:
                held = _held(error)
                if held is None:
                    raise
                return held
            return _detail(request, voucher)

        return idempotency.run(request, action)


class VoucherReturnView(_ActionView):
    @extend_schema(
        operation_id="vouchers_return",
        request=ReturnSerializer,
        responses={200: VoucherSerializer, **ERRORS},
    )
    def post(self, request, pk: int):
        data = _valid(ReturnSerializer, request)
        voucher = services.return_voucher(
            request.user,
            pk,
            reason=data["reason"],
            version=data["version"],
            ip=audit.client_ip(request),
        )
        return _detail(request, voucher)


class VoucherPayView(_ActionView):
    @extend_schema(
        operation_id="vouchers_pay",
        parameters=[_KEY],
        request=PaySerializer,
        responses={200: VoucherSerializer, **ERRORS},
    )
    def post(self, request, pk: int):
        data = _valid(PaySerializer, request)

        def action():
            voucher = services.pay(
                request.user,
                pk,
                version=data["version"],
                effective_date=data.get("effective_date"),
                cash_account=data.get("cash_account"),
                payment_method=data.get("payment_method") or None,
                reference_no=data.get("reference_no"),
                ip=audit.client_ip(request),
            )
            return _detail(request, voucher)

        return idempotency.run(request, action)


class VoucherConfirmView(_ActionView):
    @extend_schema(
        operation_id="vouchers_confirm",
        parameters=[_KEY],
        request=VersionedSerializer,
        responses={200: VoucherSerializer, **ERRORS},
    )
    def post(self, request, pk: int):
        data = _valid(VersionedSerializer, request)

        def action():
            try:
                voucher = services.confirm(
                    request.user, pk, version=data["version"], ip=audit.client_ip(request)
                )
            except AppError as error:
                held = _held(error)
                if held is None:
                    raise
                return held
            return _detail(request, voucher)

        return idempotency.run(request, action)


class VoucherCancelView(_ActionView):
    @extend_schema(
        operation_id="vouchers_cancel",
        request=CancelSerializer,
        responses={200: VoucherSerializer, **ERRORS},
    )
    def post(self, request, pk: int):
        data = _valid(CancelSerializer, request)
        voucher = services.cancel(
            request.user,
            pk,
            reason=data["reason"],
            attachment_id=data["attachment"],
            ip=audit.client_ip(request),
        )
        return _detail(request, voucher)


# ---------- صندوق الوارد ----------


class InboxItemSerializer(VoucherSummarySerializer):
    actions = serializers.ListField(child=serializers.ChoiceField(choices=VOUCHER_ACTIONS))


class InboxCursor(Cursor):
    # الأقدم عند المحطة أولاً.
    ordering = ("arrived_at", "id")


class InboxView(ListAPIView):
    serializer_class = InboxItemSerializer
    pagination_class = InboxCursor

    def get_queryset(self):
        _require_reader(self.request.user)
        return services.inbox(self.request.user)

    def paginate_queryset(self, queryset):
        page = super().paginate_queryset(queryset)
        if page is None:
            return None
        user = self.request.user
        return [
            {**present.summary(voucher), "actions": services.actions_for(user, voucher)}
            for voucher in page
        ]

    @extend_schema(operation_id="inbox_list")
    def get(self, request, *args, **kwargs):
        return super().get(request, *args, **kwargs)


class BulkItemSerializer(VersionedSerializer):
    id = serializers.IntegerField(min_value=1)


class BulkApproveSerializer(serializers.Serializer):
    items = BulkItemSerializer(many=True, min_length=1, max_length=50)


class BulkResultSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    ok = serializers.BooleanField()
    code = serializers.CharField(allow_blank=True)
    message = serializers.CharField(allow_blank=True)
    status = serializers.ChoiceField(choices=VoucherStatus.choices, allow_null=True)
    current_station = serializers.CharField(allow_blank=True)


class BulkApproveResponseSerializer(serializers.Serializer):
    results = BulkResultSerializer(many=True)
    approved = serializers.IntegerField()
    refused = serializers.IntegerField()


class InboxApproveView(_ActionView):
    """القسم 20: موافقة جماعية، وكل سند في معاملة مستقلة: رفض واحد لا يوقف الباقي."""

    @extend_schema(
        operation_id="inbox_approve",
        parameters=[_KEY],
        request=BulkApproveSerializer,
        responses={200: BulkApproveResponseSerializer, **ERRORS},
    )
    def post(self, request):
        data = _valid(BulkApproveSerializer, request)
        key = idempotency.key_from(request)
        results = []
        for item in data["items"]:

            def action(item=item):
                try:
                    voucher = services.approve(
                        request.user,
                        item["id"],
                        version=item["version"],
                        ip=audit.client_ip(request),
                    )
                except AppError as error:
                    if _held(error) is None:
                        raise
                    # التعليق يثبت مع معاملة هذا السند، ويُعرض في نتيجته.
                    return Response(
                        {
                            "id": item["id"],
                            "ok": False,
                            "code": error.app_code,
                            "message": error.message,
                            "status": VoucherStatus.ON_HOLD_BUDGET,
                            "current_station": Station.INTERNAL_AUDITOR,
                        }
                    )
                return Response(
                    {
                        "id": voucher.pk,
                        "ok": True,
                        "code": "",
                        "message": "",
                        "status": voucher.status,
                        "current_station": voucher.current_station,
                    }
                )

            try:
                response = idempotency.run(
                    request, action, key=f"{key}:{item['id']}", scope=str(item["id"])
                )
                results.append(response.data)
            except AppError as error:
                results.append(
                    {
                        "id": item["id"],
                        "ok": False,
                        "code": error.app_code,
                        "message": error.message,
                        "status": None,
                        "current_station": "",
                    }
                )
        approved = sum(1 for row in results if row["ok"])
        body = {"results": results, "approved": approved, "refused": len(results) - approved}
        return Response(BulkApproveResponseSerializer(body).data)


# ---------- الأرصدة الافتتاحية (الخطوة 3 من المعالج) ----------


class OpeningInstallmentSerializer(serializers.Serializer):
    # أول يوم في شهر القسط.
    month = serializers.DateField()
    amount = MoneyField()


class OpeningRowWriteSerializer(serializers.Serializer):
    account = serializers.IntegerField(min_value=1)
    # الرصيد بطبيعة حسابه. لحساب العملة الأجنبية يُحسب من مبلغ العملة وسعرها.
    amount = MoneyField(required=False, allow_null=True)
    payee = serializers.IntegerField(min_value=1, required=False, allow_null=True)
    fc_amount = MoneyField(required=False, allow_null=True)
    fx_rate = serializers.DecimalField(required=False, allow_null=True, min_value=0, **_RATE)
    # لرصيد سلفة موظف (11301): أقساطها المتبقية.
    schedule = OpeningInstallmentSerializer(many=True, required=False, max_length=120)
    # لرصيد أصل ثابت: بطاقاته، ومجموعها يساويه (R40).
    assets = AssetCardWriteSerializer(many=True, required=False, max_length=2000)


class OpeningWriteSerializer(serializers.Serializer):
    rows = OpeningRowWriteSerializer(many=True, max_length=500)
    # مراجعة القيد الافتتاحي التي تعرضها الشاشة، و0 إن لم تعرض قيداً بعد. إن حُفظ أو نشأ من
    # نافذة أخرى بعدها يُرفض الحفظ ويُعاد قراءته.
    revision = serializers.IntegerField(min_value=0)
    # معرّف القيد الذي تعرضه الشاشة، وفارغ إن لم تعرض قيداً. قيد حُذف وأُدخل غيره من نافذة أخرى
    # يحمل رقم المراجعة نفسه، فلا يُعرف إلا بمعرّفه.
    voucher = serializers.IntegerField(min_value=1, allow_null=True)


class OpeningCorrectionWriteSerializer(OpeningWriteSerializer):
    """الأرصدة الصحيحة كلها، لا الفرق. `revision` و`voucher` للتصحيح المعروض لا للقيد الساري."""

    reason = serializers.CharField(max_length=500, trim_whitespace=True)


class OpeningRowSerializer(serializers.Serializer):
    account = CashAccountSerializer()
    amount = MoneyField()
    side = serializers.ChoiceField(choices=NormalBalance.choices)
    payee = PayeeRefSerializer(allow_null=True)
    fc_amount = MoneyField(allow_null=True)
    fx_rate = serializers.DecimalField(allow_null=True, **_RATE)
    schedule = OpeningInstallmentSerializer(many=True)
    assets = AssetCardSerializer(many=True)


class OpeningAccountSerializer(CashAccountSerializer):
    normal_balance = serializers.ChoiceField(choices=NormalBalance.choices)
    requires_payee = serializers.BooleanField()
    # رصيد مستفيده سلفة لها أقساط متبقية.
    requires_schedule = serializers.BooleanField()


class OpeningVoucherSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    status = serializers.ChoiceField(choices=VoucherStatus.choices)
    status_label = serializers.CharField()
    version = serializers.IntegerField()
    revision = serializers.IntegerField()
    actions = serializers.ListField(child=serializers.ChoiceField(choices=VOUCHER_ACTIONS))


class OpeningChangeSerializer(serializers.Serializer):
    """رصيد حساب في القيد الساري وفي تصحيحه، بطبيعة الحساب. الفرق سالب إن نقص."""

    account = CashAccountSerializer()
    payee = PayeeRefSerializer(allow_null=True)
    before = MoneyField()
    after = MoneyField()
    difference = MoneyField()
    changed = serializers.BooleanField()
    # سطر 31101 الذي يكوّنه النظام.
    system = serializers.BooleanField()


class OpeningCorrectionSerializer(serializers.Serializer):
    voucher = OpeningVoucherSerializer()
    # سبب التصحيح: بيان قيده.
    reason = serializers.CharField()
    can_edit = serializers.BooleanField()
    rows = OpeningRowSerializer(many=True)
    equity_debit = MoneyField()
    equity_credit = MoneyField()
    total = MoneyField()
    attachments = serializers.IntegerField()
    issues = IssueSerializer(many=True)
    changes = OpeningChangeSerializer(many=True)


class OpeningReversedSerializer(serializers.Serializer):
    """قيد افتتاحي عُكس بتصحيحه: يبقى بقيده وقيد عكسه وما حل محله."""

    id = serializers.IntegerField()
    number = serializers.IntegerField()
    year = serializers.IntegerField()
    status = serializers.ChoiceField(choices=VoucherStatus.choices)
    status_label = serializers.CharField()
    total = MoneyField()
    entry_number = serializers.IntegerField()
    reversal_entry_number = serializers.IntegerField(allow_null=True)
    reversed_at = serializers.DateTimeField(allow_null=True)
    replaced_by = serializers.IntegerField(allow_null=True)
    replaced_by_number = serializers.IntegerField(allow_null=True)
    reason = serializers.CharField(allow_blank=True)


class OpeningSerializer(serializers.Serializer):
    go_live_date = serializers.DateField(allow_null=True)
    can_edit = serializers.BooleanField()
    # القيد مرحَّل ولا تصحيح له قيد الإعداد: المدير المالي يبدأ تصحيحه.
    can_correct = serializers.BooleanField()
    correction = OpeningCorrectionSerializer(allow_null=True)
    reversed = OpeningReversedSerializer(many=True)
    voucher = OpeningVoucherSerializer(allow_null=True)
    rows = OpeningRowSerializer(many=True)
    # ما كوّنه النظام مقابل الأرصدة على 31101.
    equity_debit = MoneyField()
    equity_credit = MoneyField()
    total = MoneyField()
    # ما يمنع إرسال القيد مما حُفظ.
    issues = IssueSerializer(many=True)
    accounts = OpeningAccountSerializer(many=True)


def _opening_rows(voucher) -> tuple[list[dict], Decimal, Decimal]:
    """ما أدخله المدير المالي، وسطر 31101 الذي كوّنه النظام: (الأرصدة، مدينه، دائنه)."""
    rows, equity_debit, equity_credit = [], ZERO, ZERO
    schedules = dict(voucher.opening_advances.values_list("payee", "schedule"))
    for line in voucher.lines.select_related("account", "payee").prefetch_related("assets"):
        if line.account.code == rules.OPENING_EQUITY:
            equity_debit, equity_credit = line.debit, line.credit
            continue
        rows.append(
            {
                "account": line.account,
                "amount": line.debit or line.credit,
                "side": "DEBIT" if line.debit else "CREDIT",
                "payee": line.payee,
                "fc_amount": line.fc_amount,
                "fx_rate": line.fx_rate,
                "schedule": schedules.get(line.payee_id, [])
                if line.account.code == rules.ADVANCES
                else [],
                "assets": list(line.assets.all()),
            }
        )
    return rows, equity_debit, equity_credit


def _opening_voucher(user, voucher) -> dict:
    return {
        "id": voucher.pk,
        "status": voucher.status,
        "status_label": voucher.get_status_display(),
        "version": voucher.version,
        "revision": voucher.revision,
        "actions": services.actions_for(user, voucher),
    }


def _opening_correction(user, voucher, is_manager: bool) -> dict:
    rows, equity_debit, equity_credit = _opening_rows(voucher)
    lines = voucher.lines.select_related("account", "payee__merged_into")
    changes = rules.opening_changes(voucher.corrects_voucher, lines)
    return {
        "voucher": _opening_voucher(user, voucher),
        "reason": voucher.description,
        "can_edit": is_manager and voucher.status in EDITABLE,
        "rows": rows,
        "equity_debit": equity_debit,
        "equity_credit": equity_credit,
        "total": voucher.gross_total,
        "attachments": services.attachments_count(voucher),
        "issues": [present.issue(problem) for problem in services.describe(voucher).problems],
        "changes": [
            {
                "account": row.account,
                "payee": row.payee,
                "before": row.before,
                "after": row.after,
                "difference": row.difference,
                "changed": row.changed,
                "system": row.account.code == rules.OPENING_EQUITY,
            }
            for row in changes
        ],
    }


def _opening_reversed(voucher) -> dict:
    counter = voucher.journal_entry.reversed_by.first()
    replaced_by = (
        voucher.corrections.filter(status__in=POSTED).select_related("fiscal_year").first()
    )
    return {
        "id": voucher.pk,
        "number": voucher.number,
        "year": voucher.fiscal_year.year,
        "status": voucher.status,
        "status_label": voucher.get_status_display(),
        "total": voucher.gross_total,
        "entry_number": voucher.journal_entry.number,
        "reversal_entry_number": counter.number if counter is not None else None,
        "reversed_at": counter.posted_at if counter is not None else None,
        "replaced_by": replaced_by.pk if replaced_by is not None else None,
        "replaced_by_number": replaced_by.number if replaced_by is not None else None,
        "reason": replaced_by.description if replaced_by is not None else "",
    }


def _opening_body(user) -> dict:
    voucher = opening.current()
    correction = opening.correction()
    is_manager = authority.capacity(user).role == Role.FINANCE_MANAGER
    rows, issues, equity_debit, equity_credit, total = [], [], ZERO, ZERO, ZERO
    if voucher is not None:
        issues = [present.issue(problem) for problem in services.describe(voucher).problems]
        rows, equity_debit, equity_credit = _opening_rows(voucher)
        total = voucher.gross_total
    editable = voucher is None or voucher.status in EDITABLE
    posted = voucher is not None and voucher.status == VoucherStatus.PAID
    return {
        "go_live_date": fiscal_service.go_live_date(),
        "can_edit": is_manager and editable,
        "can_correct": is_manager and posted and correction is None,
        "correction": _opening_correction(user, correction, is_manager)
        if correction is not None
        else None,
        "reversed": [_opening_reversed(row) for row in opening.history()],
        "voucher": _opening_voucher(user, voucher) if voucher is not None else None,
        "rows": rows,
        "equity_debit": equity_debit,
        "equity_credit": equity_credit,
        "total": total,
        "issues": issues,
        "accounts": [
            {
                "id": account.pk,
                "code": account.code,
                "name": account.name,
                "kind": account.kind,
                "currency": account.currency,
                "normal_balance": account.normal_balance,
                "requires_payee": account.requires_payee,
                "requires_schedule": account.code == rules.ADVANCES,
            }
            for account in opening.accounts()
        ],
    }


class OpeningView(APIView):
    financial = True
    permission_classes = [FinancialWrite]

    @extend_schema(operation_id="opening_get", responses={200: OpeningSerializer, **ERRORS})
    def get(self, request):
        if authority.reading_role(request.user) not in OVERSIGHT_ROLES:
            raise AppError("PERMISSION_DENIED", "ليست لديك صلاحية لهذه الشاشة.", status_code=403)
        return Response(OpeningSerializer(_opening_body(request.user)).data)

    @extend_schema(
        operation_id="opening_save",
        request=OpeningWriteSerializer,
        responses={200: OpeningSerializer, **ERRORS},
    )
    def put(self, request):
        data = _valid(OpeningWriteSerializer, request)
        opening.save(
            request.user,
            data["rows"],
            revision=data["revision"],
            shown=data["voucher"],
            ip=audit.client_ip(request),
        )
        return Response(OpeningSerializer(_opening_body(request.user)).data)


class OpeningCorrectionView(APIView):
    """تصحيح القيد الافتتاحي المرحَّل (QUESTIONS 291). يُرسل ويُعتمد بإجراءات السند نفسها."""

    financial = True
    permission_classes = [FinancialWrite]

    @extend_schema(
        operation_id="opening_correction_save",
        request=OpeningCorrectionWriteSerializer,
        responses={200: OpeningSerializer, **ERRORS},
    )
    def put(self, request):
        data = _valid(OpeningCorrectionWriteSerializer, request)
        opening.correct(
            request.user,
            data["rows"],
            reason=data["reason"],
            revision=data["revision"],
            shown=data["voucher"],
            ip=audit.client_ip(request),
        )
        return Response(OpeningSerializer(_opening_body(request.user)).data)
