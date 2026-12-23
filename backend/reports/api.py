"""التقارير ولوحة التحكم (القسم 18)، بحدود الاطلاع (R52). الأرقام تُحسب من سطور القيود (R8).

منفذ واحد لكل التقارير: القائمة، والتقرير، وتصديره. ما في كل تقرير وصلاحيته في وحدات `reports`.
"""

import datetime
from decimal import Decimal

from django.db.models import Sum
from django.http import HttpResponse
from drf_spectacular.utils import OpenApiParameter, OpenApiTypes, extend_schema
from rest_framework import serializers
from rest_framework.response import Response
from rest_framework.views import APIView

from core import audit, authority, time
from core.api.access import ERRORS, _valid
from core.api.common import MoneyField
from core.errors import AppError
from core.permissions import FinancialWrite
from ledger.models import JournalEntry, JournalLine
from reports import dashboard, engine, excel, settlement


class OverviewSerializer(serializers.Serializer):
    entries = serializers.IntegerField()
    debit_total = serializers.DecimalField(max_digits=18, decimal_places=2)
    credit_total = serializers.DecimalField(max_digits=18, decimal_places=2)


class OverviewView(APIView):
    """إجمالي بلا أسماء أفراد: يقرؤه أصحاب أدوار الإشراف و VIEWER، ولا يقرؤه مدير النظام."""

    @extend_schema(operation_id="reports_overview", responses={200: OverviewSerializer})
    def get(self, request):
        if not authority.can_read_aggregates(request.user):
            raise AppError("PERMISSION_DENIED", "ليست لديك صلاحية لهذا التقرير.", status_code=403)
        totals = JournalLine.objects.aggregate(debit=Sum("debit"), credit=Sum("credit"))
        zero = Decimal("0.00")
        return Response(
            OverviewSerializer(
                {
                    "entries": JournalEntry.objects.count(),
                    "debit_total": totals["debit"] or zero,
                    "credit_total": totals["credit"] or zero,
                }
            ).data
        )


# ---------- المرحلة 9: تقارير التسويات (الأقسام 12.5 و13 و14.2 و14.4) ----------


class _AccountRef(serializers.Serializer):
    id = serializers.IntegerField()
    code = serializers.CharField()
    name = serializers.CharField()


class _PayeeRef(serializers.Serializer):
    id = serializers.IntegerField()
    name = serializers.CharField()


class ReceivableRowSerializer(serializers.Serializer):
    payee = _PayeeRef()
    balance = MoneyField()
    # تاريخ أقدم مبلغ لم يُسدَّد، وعمره بالأيام حتى اليوم.
    since = serializers.DateField(allow_null=True)
    age_days = serializers.IntegerField(allow_null=True)


class ReceivableSectionSerializer(serializers.Serializer):
    account = _AccountRef()
    total = MoneyField()
    rows = ReceivableRowSerializer(many=True)


class ReceivablesSerializer(serializers.Serializer):
    as_of = serializers.DateField()
    total = MoneyField()
    sections = ReceivableSectionSerializer(many=True)


class ReceivablesView(APIView):
    @extend_schema(
        operation_id="reports_receivables", responses={200: ReceivablesSerializer, **ERRORS}
    )
    def get(self, request):
        return Response(ReceivablesSerializer(settlement.receivables(request.user)).data)


class DeductionMonthSerializer(serializers.Serializer):
    year = serializers.IntegerField()
    month = serializers.IntegerField()
    withheld = MoneyField()
    remitted = MoneyField()
    # الرصيد حتى آخر هذا الشهر.
    balance = MoneyField()


class DeductionDueSerializer(serializers.Serializer):
    account = _AccountRef()
    balance = MoneyField()
    # ما في سندات توريد لم تُرحَّل بعد.
    pending = MoneyField()
    can_remit = serializers.BooleanField()
    months = DeductionMonthSerializer(many=True)


class DeductionsDueSerializer(serializers.Serializer):
    as_of = serializers.DateField()
    total = MoneyField()
    sections = DeductionDueSerializer(many=True)


class DeductionsDueView(APIView):
    @extend_schema(
        operation_id="reports_deductions_due", responses={200: DeductionsDueSerializer, **ERRORS}
    )
    def get(self, request):
        return Response(DeductionsDueSerializer(settlement.deductions_due(request.user)).data)


class RemitRequestSerializer(serializers.Serializer):
    account = serializers.IntegerField(min_value=1)


class RemitDraftSerializer(serializers.Serializer):
    # مسودة سند التوريد: يكملها المُعدّ (حساب الصرف وطريقته) ثم يرسلها.
    voucher = serializers.IntegerField()


class DeductionsRemitView(APIView):
    financial = True
    permission_classes = [FinancialWrite]

    @extend_schema(
        operation_id="reports_deductions_remit",
        request=RemitRequestSerializer,
        responses={201: RemitDraftSerializer, **ERRORS},
    )
    def post(self, request):
        data = _valid(RemitRequestSerializer, request)
        voucher = settlement.remit_draft(request.user, data["account"], ip=audit.client_ip(request))
        return Response(RemitDraftSerializer({"voucher": voucher.pk}).data, status=201)


class _ItemRef(serializers.Serializer):
    id = serializers.IntegerField()
    code = serializers.CharField()
    name = serializers.CharField()


class OverrunVoucherSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    type = serializers.CharField()
    type_label = serializers.CharField()
    number = serializers.IntegerField(allow_null=True)
    date = serializers.DateField()
    status = serializers.CharField()
    status_label = serializers.CharField()
    amount = MoneyField()


class OverrunItemSerializer(serializers.Serializer):
    item = _ItemRef()
    effective = MoneyField()
    actual = MoneyField()
    committed = MoneyField()
    available = MoneyField()
    # مبلغ العجز: مقدار سلبية المتاح (القسم 12.5).
    deficit = MoneyField()
    bank_charges = OverrunVoucherSerializer(many=True)
    held_settlements = OverrunVoucherSerializer(many=True)


class OverrunYearSerializer(serializers.Serializer):
    year = serializers.IntegerField()
    deficit = MoneyField()
    items = OverrunItemSerializer(many=True)


class OverrunsSerializer(serializers.Serializer):
    years = OverrunYearSerializer(many=True)


class OverrunsView(APIView):
    @extend_schema(
        operation_id="reports_overruns",
        parameters=[OpenApiParameter("year", int)],
        responses={200: OverrunsSerializer, **ERRORS},
    )
    def get(self, request):
        year = request.query_params.get("year")
        if year is not None and not year.isdigit():
            raise AppError("VALIDATION_ERROR", "السنة رقم.", fields={"year": ["السنة رقم."]})
        body = settlement.overruns(request.user, int(year) if year else None)
        return Response(OverrunsSerializer(body).data)


class FcAccountSerializer(serializers.Serializer):
    account = _AccountRef()
    currency = serializers.CharField()
    is_active = serializers.BooleanField()
    fc_balance = MoneyField()
    book_balance = MoneyField()
    # سعر الخروج الآن. فارغ حين لا رصيد بالعملة.
    exit_rate = serializers.DecimalField(max_digits=18, decimal_places=6, allow_null=True)


class FcHoldingSerializer(serializers.Serializer):
    account = _AccountRef()
    balance = MoneyField()


class FcTreasurySerializer(serializers.Serializer):
    as_of = serializers.DateField()
    accounts = FcAccountSerializer(many=True)
    holding = FcHoldingSerializer(allow_null=True)
    # R37: يُحوَّل كامل الرصيد بتاريخ لا يتجاوزه.
    convert_by = serializers.DateField(allow_null=True)


class FcTreasuryView(APIView):
    @extend_schema(
        operation_id="reports_fc_treasury", responses={200: FcTreasurySerializer, **ERRORS}
    )
    def get(self, request):
        return Response(FcTreasurySerializer(settlement.fc_treasury(request.user)).data)


# ---------- المرحلة 11: محرّك التقارير ولوحة التحكم ----------

_DECIMALS = {engine.Kind.MONEY: "0.01", engine.Kind.RATE: "0.000001"}


def _text(value, kind: str) -> str | None:
    """كل قيمة نص: المبلغ بخانتين (ARCHITECTURE 3.1)، والتاريخ ISO. لا رقم JSON يصير float."""
    if value is None or value == "":
        return None
    if kind in _DECIMALS:
        return str(Decimal(value).quantize(Decimal(_DECIMALS[kind])))
    if isinstance(value, datetime.datetime):
        # بمنطقة المؤسسة (D46): الواجهة تعرض النص كما هو.
        return value.astimezone(time.org_tz()).isoformat()
    if isinstance(value, datetime.date):
        return value.isoformat()
    return str(value)


class ReportRefSerializer(serializers.Serializer):
    key = serializers.CharField()
    title = serializers.CharField()
    description = serializers.CharField(allow_blank=True)


class ReportGroupSerializer(serializers.Serializer):
    key = serializers.CharField()
    label = serializers.CharField()
    reports = ReportRefSerializer(many=True)


class ReportCatalogView(APIView):
    @extend_schema(
        operation_id="reports_catalog",
        responses={200: ReportGroupSerializer(many=True), **ERRORS},
    )
    def get(self, request):
        return Response(ReportGroupSerializer(engine.catalog(request.user), many=True).data)


class ReportOptionSerializer(serializers.Serializer):
    value = serializers.CharField()
    label = serializers.CharField()
    code = serializers.CharField(allow_blank=True)


class ReportFieldSerializer(serializers.Serializer):
    key = serializers.CharField()
    label = serializers.CharField()
    kind = serializers.ChoiceField(choices=engine.ParamKind.choices)
    value = serializers.CharField(allow_blank=True)
    # اسم خيار "الكل". فارغ حين يلزم الاختيار.
    blank = serializers.CharField(allow_blank=True)
    options = ReportOptionSerializer(many=True)


class ReportColumnSerializer(serializers.Serializer):
    key = serializers.CharField()
    label = serializers.CharField()
    kind = serializers.ChoiceField(choices=engine.Kind.choices)


class ReportCellSerializer(serializers.Serializer):
    value = serializers.CharField(allow_null=True)
    href = serializers.CharField(allow_null=True)
    tone = serializers.ChoiceField(choices=engine.Tone.choices, allow_blank=True)


class ReportRowSerializer(serializers.Serializer):
    style = serializers.ChoiceField(choices=engine.Style.choices, allow_blank=True)
    indent = serializers.IntegerField()
    cells = ReportCellSerializer(many=True)


class ReportTableSerializer(serializers.Serializer):
    key = serializers.CharField()
    title = serializers.CharField()
    empty = serializers.CharField()
    columns = ReportColumnSerializer(many=True)
    rows = ReportRowSerializer(many=True)
    footer = ReportRowSerializer(allow_null=True)


class ReportTileSerializer(serializers.Serializer):
    label = serializers.CharField()
    value = serializers.CharField(allow_null=True)
    kind = serializers.ChoiceField(choices=engine.Kind.choices)
    hint = serializers.CharField(allow_blank=True)
    tone = serializers.ChoiceField(choices=engine.Tone.choices, allow_blank=True)
    href = serializers.CharField(allow_null=True)


class ReportSerializer(serializers.Serializer):
    key = serializers.CharField()
    title = serializers.CharField()
    subtitle = serializers.CharField(allow_blank=True)
    # تقرير بأعمدة مبالغ كثيرة: يُطبع بالعرض.
    wide = serializers.BooleanField()
    # يُفتح من رقم في تقرير آخر، ولا يظهر في القائمة.
    is_detail = serializers.BooleanField()
    prompt = serializers.CharField(allow_blank=True)
    filters = ReportFieldSerializer(many=True)
    tiles = ReportTileSerializer(many=True)
    tables = ReportTableSerializer(many=True)
    notes = serializers.ListField(child=serializers.CharField())
    printed_at = serializers.DateTimeField()
    printed_by = serializers.CharField()


def _tile(tile: engine.Tile) -> dict:
    return {
        "label": tile.label,
        "value": _text(tile.value, tile.kind),
        "kind": tile.kind,
        "hint": tile.hint,
        "tone": tile.tone,
        "href": tile.href,
    }


def _row(row: engine.Row, columns: list[engine.Column]) -> dict:
    return {
        "style": row.style,
        "indent": row.indent,
        "cells": [
            {"value": _text(cell.value, column.kind), "href": cell.href, "tone": cell.tone}
            for cell, column in zip(row.cells, columns, strict=True)
        ],
    }


def _table(table: engine.Table) -> dict:
    return {
        "key": table.key,
        "title": table.title,
        "empty": table.empty,
        "columns": [{"key": c.key, "label": c.label, "kind": c.kind} for c in table.columns],
        "rows": [_row(row, table.columns) for row in table.rows],
        "footer": _row(table.footer, table.columns) if table.footer is not None else None,
    }


def _field(item: engine.Field) -> dict:
    param = item.param
    return {
        "key": param.key,
        "label": param.label,
        "kind": param.kind,
        "value": _text(item.value, param.kind) or "",
        "blank": param.blank,
        "options": [
            {"value": option.value, "label": option.label, "code": option.code}
            for option in item.options
        ],
    }


_QUERY = OpenApiParameter(
    "params",
    {"type": "object", "additionalProperties": {"type": "string"}},
    explode=True,
    style="form",
    description="معاملات التقرير كما في `filters`، ومعاملات رابط التتبّع.",
)


class ReportView(APIView):
    @extend_schema(
        operation_id="reports_view",
        parameters=[_QUERY],
        responses={200: ReportSerializer, **ERRORS},
    )
    def get(self, request, key: str):
        result = engine.run(request.user, key, request.query_params)
        spec, body = result.spec, result.report
        return Response(
            ReportSerializer(
                {
                    "key": spec.key,
                    "title": spec.title,
                    "subtitle": body.subtitle,
                    "wide": spec.wide,
                    "is_detail": spec.hidden,
                    "prompt": body.prompt,
                    "filters": [_field(item) for item in result.fields if not item.param.hidden],
                    "tiles": [_tile(tile) for tile in body.tiles],
                    "tables": [_table(table) for table in body.tables],
                    "notes": body.notes,
                    "printed_at": time.now(),
                    "printed_by": request.user.full_name,
                }
            ).data
        )


class ReportExportView(APIView):
    """القسم 17.4: كل تصدير يُسجَّل، ولا يصدر عمود لا يظهر على الشاشة."""

    @extend_schema(
        operation_id="reports_export",
        parameters=[_QUERY],
        responses={(200, excel.MIME): OpenApiTypes.BINARY, **ERRORS},
    )
    def get(self, request, key: str):
        result = engine.run(request.user, key, request.query_params)
        content = excel.export(request.user, result, ip=audit.client_ip(request))
        response = HttpResponse(content, content_type=excel.MIME)
        name = f"{key}-{time.today():%Y-%m-%d}.xlsx"
        response["Content-Disposition"] = f'attachment; filename="{name}"'
        return response


class DashboardRowSerializer(serializers.Serializer):
    label = serializers.CharField()
    value = serializers.CharField(allow_null=True)
    kind = serializers.ChoiceField(choices=engine.Kind.choices)
    hint = serializers.CharField(allow_blank=True)
    tone = serializers.ChoiceField(choices=engine.Tone.choices, allow_blank=True)
    href = serializers.CharField(allow_null=True)


class DashboardCardSerializer(serializers.Serializer):
    key = serializers.CharField()
    title = serializers.CharField()
    href = serializers.CharField()
    rows = DashboardRowSerializer(many=True)
    more = serializers.IntegerField()


class DashboardSerializer(serializers.Serializer):
    tiles = ReportTileSerializer(many=True)
    cards = DashboardCardSerializer(many=True)


class DashboardView(APIView):
    """بحسب الدور: مدير النظام لا يصله رقم (R31)."""

    @extend_schema(operation_id="dashboard_get", responses={200: DashboardSerializer, **ERRORS})
    def get(self, request):
        board = dashboard.board_for(request.user)
        cards = [
            {
                "key": card.key,
                "title": card.title,
                "href": card.href,
                "rows": [_tile(row) for row in card.rows],
                "more": card.more,
            }
            for card in board.cards
        ]
        body = {"tiles": [_tile(tile) for tile in board.tiles], "cards": cards}
        return Response(DashboardSerializer(body).data)
