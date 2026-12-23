"""شاشة قواعد الاستقطاع وشرائح الضريبة (القسم 20، الشاشة 10). رقيقة: صلاحية، تحقق، استدعاء خدمة."""

import re
from decimal import Decimal

from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema, extend_schema_field
from rest_framework import serializers
from rest_framework.response import Response
from rest_framework.views import APIView

from core import audit, authority
from core.api.access import ERRORS, _valid
from core.api.common import MoneyField
from core.errors import AppError
from core.permissions import FinancialWrite
from core.roles import OVERSIGHT_ROLES, Permission
from deductions import rule_service
from deductions.models import BaseComponent, BorneBy, Calc, DeductionRule, Per, Target, TaxBracket

_RATE = re.compile(r"^[0-9]{1,3}(\.[0-9]{1,4})?$")


@extend_schema_field(OpenApiTypes.STR)
class RateField(serializers.Field):
    """نسبة مئوية نصاً: "8" تعني 8%. بلا أصفار زائدة في الرد، ولا رقم JSON في الطلب."""

    default_error_messages = {
        "invalid": "اكتب النسبة المئوية رقماً بأربع خانات عشرية على الأكثر، مثل 8 أو 7.5."
    }

    def to_internal_value(self, data) -> Decimal:
        if not isinstance(data, str) or not _RATE.match(data.strip()):
            self.fail("invalid")
        value = Decimal(data.strip())
        if value > 100:
            self.fail("invalid")
        return value

    def to_representation(self, value) -> str:
        return f"{Decimal(value).normalize():f}"


class RuleAccountSerializer(serializers.Serializer):
    code = serializers.CharField()
    name = serializers.CharField()


class BracketSerializer(serializers.ModelSerializer):
    from_amount = MoneyField()
    to_amount = MoneyField(allow_null=True)
    rate = RateField()
    fixed_amount = MoneyField()

    class Meta:
        model = TaxBracket
        fields = ["from_amount", "to_amount", "rate", "fixed_amount"]


class RuleVersionSerializer(serializers.ModelSerializer):
    rate = RateField(allow_null=True)
    amount = MoneyField(allow_null=True)
    brackets = BracketSerializer(many=True)
    created_by = serializers.CharField(source="created_by.full_name", allow_null=True, default=None)

    class Meta:
        model = DeductionRule
        fields = [
            "id",
            "is_active",
            "effective_from",
            "effective_to",
            "rate",
            "amount",
            "brackets",
            "created_by",
            "created_at",
        ]
        read_only_fields = fields


class DeductionRuleSerializer(serializers.Serializer):
    code = serializers.CharField()
    name = serializers.CharField(source="rule.name")
    applies_to_label = serializers.SerializerMethodField()
    base_label = serializers.SerializerMethodField()
    calc = serializers.ChoiceField(source="rule.calc", choices=Calc.choices)
    calc_label = serializers.CharField(source="rule.get_calc_display")
    borne_by = serializers.ChoiceField(source="rule.borne_by", choices=BorneBy.choices)
    borne_by_label = serializers.CharField(source="rule.get_borne_by_display")
    per = serializers.ChoiceField(source="rule.per", choices=Per.choices)
    per_label = serializers.CharField(source="rule.get_per_display")
    liability_account = RuleAccountSerializer(source="rule.liability_account")
    expense_account = RuleAccountSerializer(source="rule.expense_account", allow_null=True)
    # مفعَّلة اليوم. دمغة السلفة تتبع السياسة المالية.
    is_active = serializers.BooleanField()
    follows_policy = serializers.BooleanField()
    current = RuleVersionSerializer()
    # نسخة أُدخلت ولم يحن تاريخ سريانها.
    next = RuleVersionSerializer(allow_null=True)
    versions = RuleVersionSerializer(many=True)
    # سندات في مسارها تُعاد حسبتها إن تغيّرت القاعدة قبل صرفها (D36).
    waiting_vouchers = serializers.IntegerField()
    # آخر ترحيل تمسه القاعدة: تاريخ السريان الجديد بعده.
    last_posted = serializers.DateField(allow_null=True)

    def get_applies_to_label(self, row) -> str:
        return "، ".join(Target(target).label for target in row["rule"].applies_to)

    def get_base_label(self, row) -> str:
        return "، ".join(BaseComponent(name).label for name in row["rule"].base_components)


class DeductionRulesSerializer(serializers.Serializer):
    can_manage = serializers.BooleanField()
    rules = DeductionRuleSerializer(many=True)


class BracketWriteSerializer(serializers.Serializer):
    from_amount = MoneyField()
    to_amount = MoneyField(allow_null=True, required=False, default=None)
    rate = RateField()
    fixed_amount = MoneyField(required=False, default=Decimal("0.00"))


class RuleReviseSerializer(serializers.Serializer):
    # النسخة الأخيرة التي رآها المستخدم. إن أُضيفت بعدها نسخة يُرفض الطلب.
    based_on = serializers.IntegerField(min_value=1)
    effective_from = serializers.DateField()
    is_active = serializers.BooleanField()
    rate = RateField(allow_null=True, required=False, default=None)
    amount = MoneyField(allow_null=True, required=False, default=None)
    brackets = BracketWriteSerializer(many=True, required=False, max_length=50)


def _body(user) -> dict:
    granted = authority.effective_permissions(user)
    body = {
        "can_manage": Permission.SET_DEDUCTION_RULES in granted,
        "rules": rule_service.catalog(),
    }
    return DeductionRulesSerializer(body).data


class DeductionRulesView(APIView):
    @extend_schema(operation_id="deduction_rules_list", responses={200: DeductionRulesSerializer})
    def get(self, request):
        if authority.reading_role(request.user) not in OVERSIGHT_ROLES:
            raise AppError("PERMISSION_DENIED", "ليست لديك صلاحية لهذه الشاشة.", status_code=403)
        return Response(_body(request.user))


class DeductionRuleVersionsView(APIView):
    financial = True
    permission_classes = [FinancialWrite]

    @extend_schema(
        operation_id="deduction_rules_revise",
        request=RuleReviseSerializer,
        responses={201: DeductionRulesSerializer, **ERRORS},
    )
    def post(self, request, code: str):
        data = _valid(RuleReviseSerializer, request)
        rule_service.revise(request.user, code, ip=audit.client_ip(request), **data)
        return Response(_body(request.user), status=201)


class DeductionRuleVersionView(APIView):
    financial = True
    permission_classes = [FinancialWrite]

    @extend_schema(
        operation_id="deduction_rules_withdraw",
        request=None,
        responses={200: DeductionRulesSerializer, **ERRORS},
    )
    def delete(self, request, pk: int):
        rule_service.withdraw(request.user, pk, ip=audit.client_ip(request))
        return Response(_body(request.user))


class DeductionsReviewView(APIView):
    financial = True
    permission_classes = [FinancialWrite]

    @extend_schema(
        operation_id="financial_setup_deductions_reviewed",
        request=None,
        responses={204: None, **ERRORS},
    )
    def post(self, request):
        rule_service.mark_reviewed(request.user, ip=audit.client_ip(request))
        return Response(status=204)
