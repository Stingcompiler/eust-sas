"""دفتر الأستاذ وميزان المراجعة (القسم 18). قراءة فقط: القيد يُنشأ من الخدمات، لا من منفذ."""

import datetime

from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.models import Account, AccountType, NormalBalance, Payee
from core import time
from core.api.access import ERRORS
from core.errors import AppError
from ledger import balances, reading
from ledger.models import EntrySource

_MONEY = {"max_digits": 18, "decimal_places": 2}
PAGE_SIZE = 200
MAX_PAGE_SIZE = 500


class _RangeSerializer(serializers.Serializer):
    date_from = serializers.DateField(required=False)
    date_to = serializers.DateField(required=False)

    def validate(self, data):
        # المدى الافتراضي: من أول سنة التاريخ إلى اليوم. السنة المالية هي الميلادية (القسم 2.1).
        date_to = data.get("date_to") or time.today()
        date_from = data.get("date_from") or datetime.date(date_to.year, 1, 1)
        if date_from > date_to:
            raise serializers.ValidationError({"date_from": "بداية المدى بعد نهايته."})
        return {**data, "date_from": date_from, "date_to": date_to}


def _params(serializer_class, request) -> dict:
    data = serializer_class(data=request.query_params)
    data.is_valid(raise_exception=True)
    return data.validated_data


# ---------- ميزان المراجعة ----------


class TrialBalanceQuerySerializer(_RangeSerializer):
    level = serializers.IntegerField(min_value=1, max_value=4, default=4)


class TrialRowSerializer(serializers.Serializer):
    account_id = serializers.IntegerField(source="account.pk")
    code = serializers.CharField(source="account.code")
    name = serializers.CharField(source="account.name")
    level = serializers.IntegerField(source="account.level")
    type = serializers.ChoiceField(source="account.type", choices=AccountType.choices)
    normal_balance = serializers.ChoiceField(
        source="account.normal_balance", choices=NormalBalance.choices
    )
    opening_debit = serializers.DecimalField(source="opening.debit", **_MONEY)
    opening_credit = serializers.DecimalField(source="opening.credit", **_MONEY)
    debit = serializers.DecimalField(source="movement.debit", **_MONEY)
    credit = serializers.DecimalField(source="movement.credit", **_MONEY)
    closing_debit = serializers.DecimalField(source="closing.debit", **_MONEY)
    closing_credit = serializers.DecimalField(source="closing.credit", **_MONEY)
    # الرصيد الختامي يخالف طبيعة الحساب.
    abnormal = serializers.BooleanField()


class TrialTotalsSerializer(serializers.Serializer):
    opening_debit = serializers.DecimalField(source="opening.debit", **_MONEY)
    opening_credit = serializers.DecimalField(source="opening.credit", **_MONEY)
    debit = serializers.DecimalField(source="movement.debit", **_MONEY)
    credit = serializers.DecimalField(source="movement.credit", **_MONEY)
    closing_debit = serializers.DecimalField(source="closing.debit", **_MONEY)
    closing_credit = serializers.DecimalField(source="closing.credit", **_MONEY)


class TrialBalanceSerializer(serializers.Serializer):
    date_from = serializers.DateField()
    date_to = serializers.DateField()
    level = serializers.IntegerField()
    rows = TrialRowSerializer(many=True)
    totals = TrialTotalsSerializer(source="*")
    balanced = serializers.BooleanField()


class TrialBalanceView(APIView):
    """تقرير إجمالي: يقرؤه أصحاب أدوار الإشراف و VIEWER، ولا يقرؤه مدير النظام."""

    @extend_schema(
        operation_id="ledger_trial_balance",
        parameters=[
            OpenApiParameter("date_from", OpenApiTypes.DATE),
            OpenApiParameter("date_to", OpenApiTypes.DATE),
            OpenApiParameter("level", int),
        ],
        responses={200: TrialBalanceSerializer, **ERRORS},
    )
    def get(self, request):
        reading.require_trial_balance_reader(request.user)
        params = _params(TrialBalanceQuerySerializer, request)
        trial = balances.trial_balance(
            date_from=params["date_from"], date_to=params["date_to"], level=params["level"]
        )
        return Response(TrialBalanceSerializer(trial).data)


# ---------- دفتر الأستاذ ----------


class StatementQuerySerializer(_RangeSerializer):
    payee = serializers.IntegerField(required=False, min_value=1)
    offset = serializers.IntegerField(min_value=0, default=0)
    limit = serializers.IntegerField(min_value=1, max_value=MAX_PAGE_SIZE, default=PAGE_SIZE)


class StatementAccountSerializer(serializers.ModelSerializer):
    class Meta:
        model = Account
        fields = ["id", "code", "name", "type", "normal_balance", "currency", "requires_payee"]


class StatementLineSerializer(serializers.Serializer):
    id = serializers.IntegerField(source="line_id")
    entry_id = serializers.IntegerField()
    year = serializers.IntegerField()
    number = serializers.IntegerField()
    date = serializers.DateField()
    source = serializers.ChoiceField(choices=EntrySource.choices)
    description = serializers.CharField(allow_blank=True)
    payee_id = serializers.IntegerField(allow_null=True)
    payee_name = serializers.CharField(allow_blank=True)
    debit = serializers.DecimalField(**_MONEY)
    credit = serializers.DecimalField(**_MONEY)
    # الرصيد بعد السطر بإشارة طبيعة الحساب: السالب رصيد يخالفها.
    balance = serializers.DecimalField(**_MONEY)
    # تفاصيل سطر المرتبات محجوبة عن هذا القارئ (R52).
    masked = serializers.BooleanField()


class StatementSerializer(serializers.Serializer):
    account = StatementAccountSerializer()
    date_from = serializers.DateField()
    date_to = serializers.DateField()
    payee_id = serializers.IntegerField(allow_null=True)
    opening = serializers.DecimalField(**_MONEY)
    debit = serializers.DecimalField(**_MONEY)
    credit = serializers.DecimalField(**_MONEY)
    closing = serializers.DecimalField(**_MONEY)
    abnormal = serializers.BooleanField()
    # رصيد حساب العملة الأجنبية بعملته في آخر المدى. فارغ في غيره وعند التصفية بمستفيد.
    fc_closing = serializers.DecimalField(allow_null=True, **_MONEY)
    count = serializers.IntegerField()
    offset = serializers.IntegerField()
    limit = serializers.IntegerField()
    lines = StatementLineSerializer(many=True)


class AccountStatementView(APIView):
    """كشف حساب ترحيل لمدى، مع تصفية بالمستفيد. تفصيل، فيتبع حدود قراءة السندات."""

    @extend_schema(
        operation_id="ledger_account_statement",
        parameters=[
            OpenApiParameter("date_from", OpenApiTypes.DATE),
            OpenApiParameter("date_to", OpenApiTypes.DATE),
            OpenApiParameter("payee", int),
            OpenApiParameter("offset", int),
            OpenApiParameter("limit", int),
        ],
        responses={200: StatementSerializer, **ERRORS},
    )
    def get(self, request, pk: int):
        params = _params(StatementQuerySerializer, request)
        account = Account.objects.filter(pk=pk).first()
        payee = None
        if "payee" in params:
            payee = Payee.objects.filter(pk=params["payee"]).first()
        # الصلاحية قبل الوجود: من لا يقرأ لا يعرف أي حساب موجود.
        if account is None or ("payee" in params and payee is None):
            if not reading.can_read_any_statement(request.user):
                raise AppError(
                    "PERMISSION_DENIED", "ليست لديك صلاحية لكشف هذا الحساب.", status_code=403
                )
            raise AppError("NOT_FOUND", "الحساب أو المستفيد غير موجود.", status_code=404)
        mask_payroll = reading.require_statement_reader(request.user, account, payee)
        if not account.is_postable:
            raise AppError("ACCOUNT_IS_GROUP", "كشف الحساب لحسابات الترحيل. اختر حساباً تحته.")
        result = balances.statement(
            account,
            date_from=params["date_from"],
            date_to=params["date_to"],
            payee=payee,
            offset=params["offset"],
            limit=params["limit"],
        )
        lines = []
        payroll = (
            reading.payroll_entries(line.entry_id for line in result.lines)
            if mask_payroll
            else frozenset()
        )
        for line in result.lines:
            masked = line.entry_id in payroll
            lines.append(
                {
                    "line_id": line.line_id,
                    "entry_id": line.entry_id,
                    "year": line.year,
                    "number": line.number,
                    "date": line.date,
                    "source": line.source,
                    "description": "" if masked else line.description,
                    "payee_id": None if masked else line.payee_id,
                    "payee_name": "" if masked else line.payee_name,
                    "debit": line.debit,
                    "credit": line.credit,
                    "balance": line.balance,
                    "masked": masked,
                }
            )
        fc_closing = None
        if account.currency and payee is None:
            fc_closing = balances.fc_balance(account, as_of=params["date_to"])
        return Response(
            StatementSerializer(
                {
                    "account": account,
                    "date_from": result.date_from,
                    "date_to": result.date_to,
                    "payee_id": payee.pk if payee else None,
                    "opening": result.opening,
                    "debit": result.movement.debit,
                    "credit": result.movement.credit,
                    "closing": result.closing,
                    "abnormal": result.closing < 0,
                    "fc_closing": fc_closing,
                    "count": result.count,
                    "offset": params["offset"],
                    "limit": params["limit"],
                    "lines": lines,
                }
            ).data
        )
