"""مسارات البيانات التاريخية (القسم 19.2). رقيقة: صلاحية، تحقق، استدعاء خدمة."""

from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers
from rest_framework.parsers import MultiPartParser
from rest_framework.response import Response
from rest_framework.views import APIView

from budgets.models import BudgetItem
from core import audit, idempotency
from core.api.access import ERRORS, _valid
from core.api.common import AttachmentRefSerializer, Cursor, MoneyField
from core.permissions import FinancialWrite
from importer import reading, services
from importer.models import BatchStatus, EntryStatus, Flag, WrittenState
from importer.workbook import MAX_COLUMNS, SheetLayout
from vouchers.api import AccountRefSerializer

_KEY = OpenApiParameter(
    idempotency.HEADER, str, OpenApiParameter.HEADER, required=True, description="مفتاح عدم التكرار"
)
HISTORY_ACTIONS = [(name, name) for name in reading.ACTIONS]
RESOLUTIONS = [
    (EntryStatus.READY.value, EntryStatus.READY.label),
    (EntryStatus.SKIPPED.value, EntryStatus.SKIPPED.label),
]


class _WriteView(APIView):
    financial = True
    permission_classes = [FinancialWrite]


# ---------- الأشكال ----------


class HistoryBatchSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    file = AttachmentRefSerializer()
    year = serializers.IntegerField(allow_null=True)
    status = serializers.ChoiceField(choices=BatchStatus.choices)
    status_label = serializers.CharField()
    uploaded_by = serializers.CharField()
    uploaded_at = serializers.DateTimeField()
    published_by = serializers.CharField(allow_null=True)
    published_at = serializers.DateTimeField(allow_null=True)
    withdrawn_by = serializers.CharField(allow_null=True)
    withdrawn_at = serializers.DateTimeField(allow_null=True)
    waiting = serializers.IntegerField()
    ready = serializers.IntegerField()
    skipped = serializers.IntegerField()
    # مجموع الحركات الجاهزة.
    total = MoneyField()


class HistoryListSerializer(serializers.Serializer):
    can_upload = serializers.BooleanField()
    batches = HistoryBatchSerializer(many=True)


class HistoryUnreadSerializer(serializers.Serializer):
    cell = serializers.CharField()
    text = serializers.CharField()


class HistorySheetReportSerializer(serializers.Serializer):
    sheet = serializers.CharField()
    month = serializers.IntegerField(allow_null=True)
    entries = serializers.IntegerField()
    total = MoneyField()
    # الإجمالي المكتوب في خلية صف الإجمالي، والفرق: مجموع الحركات ناقص المكتوب. بلا قيمة إن لم يُقرأ.
    written_total = MoneyField(allow_null=True)
    difference = MoneyField(allow_null=True)
    written_state = serializers.ChoiceField(choices=WrittenState.choices)
    written_cell = serializers.CharField(allow_null=True)
    # مجموع خلايا أعمدة البنود في صف الإجمالي، ومجموع خانات الإجمالي في صفوف الحركات.
    columns_total = MoneyField(allow_null=True)
    columns_difference = MoneyField(allow_null=True)
    rows_total = MoneyField(allow_null=True)
    rows_difference = MoneyField(allow_null=True)
    total_rows = serializers.ListField(child=serializers.IntegerField())
    formulas = serializers.IntegerField()
    unread_count = serializers.IntegerField()
    unread = HistoryUnreadSerializer(many=True)


class HistoryColumnSerializer(serializers.Serializer):
    header = serializers.CharField()
    entries = serializers.IntegerField()
    total = MoneyField()
    accounts = AccountRefSerializer(many=True)


class HistoryFlagCountSerializer(serializers.Serializer):
    flag = serializers.ChoiceField(choices=Flag.choices)
    label = serializers.CharField()
    entries = serializers.IntegerField()
    blocked = serializers.IntegerField()


class HistoryDetailSerializer(HistoryBatchSerializer):
    actions = serializers.ListField(child=serializers.ChoiceField(choices=HISTORY_ACTIONS))
    sheets = HistorySheetReportSerializer(many=True)
    columns = HistoryColumnSerializer(many=True)
    flags = HistoryFlagCountSerializer(many=True)
    same_file = serializers.ListField(child=serializers.IntegerField())
    same_year = serializers.ListField(child=serializers.IntegerField())


class HistoryUploadSerializer(serializers.Serializer):
    file = serializers.FileField()


class HistoryLayoutSerializer(serializers.Serializer):
    sheet = serializers.CharField(max_length=64)
    header_row = serializers.IntegerField(min_value=1)
    date_column = serializers.IntegerField(min_value=1, max_value=MAX_COLUMNS)
    description_column = serializers.IntegerField(
        min_value=1, max_value=MAX_COLUMNS, allow_null=True
    )
    item_columns = serializers.ListField(
        child=serializers.IntegerField(min_value=1, max_value=MAX_COLUMNS), allow_empty=False
    )


class HistoryParseSerializer(serializers.Serializer):
    sheets = HistoryLayoutSerializer(many=True, allow_empty=False)


class HistoryColumnRefSerializer(serializers.Serializer):
    index = serializers.IntegerField()
    letter = serializers.CharField()


class HistorySampleSerializer(serializers.Serializer):
    row = serializers.IntegerField()
    cells = serializers.ListField(child=serializers.CharField(allow_blank=True))


class HistoryOutlineSheetSerializer(serializers.Serializer):
    sheet = serializers.CharField()
    month = serializers.IntegerField(allow_null=True)
    rows = serializers.IntegerField()
    selected = serializers.BooleanField()
    header_row = serializers.IntegerField(allow_null=True)
    date_column = serializers.IntegerField(allow_null=True)
    description_column = serializers.IntegerField(allow_null=True)
    item_columns = serializers.ListField(child=serializers.IntegerField())
    columns = HistoryColumnRefSerializer(many=True)
    sample = HistorySampleSerializer(many=True)


class HistoryOutlineSerializer(serializers.Serializer):
    sheets = HistoryOutlineSheetSerializer(many=True)


class HistoryFlagSerializer(serializers.Serializer):
    flag = serializers.ChoiceField(choices=Flag.choices)
    label = serializers.CharField()


class HistoryItemRefSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    code = serializers.CharField()
    name = serializers.CharField()


class HistoryEntrySerializer(serializers.Serializer):
    id = serializers.IntegerField()
    sheet = serializers.CharField()
    row = serializers.IntegerField()
    column = serializers.CharField()
    raw_date = serializers.CharField(allow_blank=True)
    date = serializers.DateField(allow_null=True)
    amount = MoneyField()
    raw_description = serializers.CharField(allow_blank=True)
    description = serializers.CharField(allow_blank=True)
    account = AccountRefSerializer(allow_null=True)
    budget_item = HistoryItemRefSerializer(allow_null=True)
    flags = HistoryFlagSerializer(many=True)
    status = serializers.ChoiceField(choices=EntryStatus.choices)
    status_label = serializers.CharField()
    document = AttachmentRefSerializer(allow_null=True)


class HistoryEntryPageSerializer(serializers.Serializer):
    next = serializers.CharField(allow_null=True)
    previous = serializers.CharField(allow_null=True)
    results = HistoryEntrySerializer(many=True)


class HistoryEntryFilterSerializer(serializers.Serializer):
    status = serializers.ChoiceField(choices=EntryStatus.choices, required=False, default="")
    flag = serializers.ChoiceField(choices=Flag.choices, required=False, default="")
    column = serializers.CharField(max_length=200, required=False, default="")
    search = serializers.CharField(max_length=200, required=False, default="")


class HistoryEntryWriteSerializer(serializers.Serializer):
    date = serializers.DateField(required=False)
    description = serializers.CharField(max_length=1000, allow_blank=True, required=False)
    account = serializers.IntegerField(min_value=1, allow_null=True, required=False)
    budget_item = serializers.IntegerField(min_value=1, allow_null=True, required=False)
    status = serializers.ChoiceField(choices=RESOLUTIONS, required=False)
    # مستند قُرئ بـ OCR واقتُرح منه البيان.
    document = serializers.IntegerField(min_value=1, required=False)


class HistoryMapSerializer(serializers.Serializer):
    header = serializers.CharField(max_length=200)
    account = serializers.IntegerField(min_value=1, allow_null=True)


class HistoryResolveSerializer(serializers.Serializer):
    status = serializers.ChoiceField(choices=RESOLUTIONS)
    flag = serializers.ChoiceField(choices=Flag.choices, required=False, default="")
    column = serializers.CharField(max_length=200, required=False, default="")


class HistoryAccountSerializer(AccountRefSerializer):
    budget_item = serializers.IntegerField(source="budget_item_id", allow_null=True)


class HistoryOptionsSerializer(serializers.Serializer):
    accounts = HistoryAccountSerializer(many=True)
    items = HistoryItemRefSerializer(many=True)


def _detail(request, pk: int, status: int = 200) -> Response:
    data = reading.detail(request.user, pk)
    return Response(HistoryDetailSerializer(data).data, status=status)


# ---------- المسارات ----------


class HistoryBatchesView(_WriteView):
    parser_classes = [MultiPartParser]

    @extend_schema(operation_id="history_batches", responses={200: HistoryListSerializer, **ERRORS})
    def get(self, request):
        data = {
            "batches": reading.batches(request.user),
            "can_upload": reading.runs(request.user),
        }
        return Response(HistoryListSerializer(data).data)

    @extend_schema(
        operation_id="history_upload",
        request={"multipart/form-data": HistoryUploadSerializer},
        responses={201: HistoryDetailSerializer, **ERRORS},
    )
    def post(self, request):
        data = _valid(HistoryUploadSerializer, request)
        batch = services.upload(request.user, data["file"], ip=audit.client_ip(request))
        return _detail(request, batch.pk, 201)


class HistoryOptionsView(APIView):
    @extend_schema(
        operation_id="history_options", responses={200: HistoryOptionsSerializer, **ERRORS}
    )
    def get(self, request):
        reading.require_reader(request.user)
        data = {
            "accounts": services.eligible_accounts().order_by("code"),
            "items": BudgetItem.objects.filter(is_reserve=False).order_by("code"),
        }
        return Response(HistoryOptionsSerializer(data).data)


class HistoryBatchView(APIView):
    @extend_schema(operation_id="history_batch", responses={200: HistoryDetailSerializer, **ERRORS})
    def get(self, request, pk: int):
        return _detail(request, pk)


class HistoryOutlineView(APIView):
    @extend_schema(
        operation_id="history_outline", responses={200: HistoryOutlineSerializer, **ERRORS}
    )
    def get(self, request, pk: int):
        data = {"sheets": services.outline(request.user, pk)}
        return Response(HistoryOutlineSerializer(data).data)


class HistoryParseView(_WriteView):
    @extend_schema(
        operation_id="history_parse",
        request=HistoryParseSerializer,
        responses={200: HistoryDetailSerializer, **ERRORS},
    )
    def post(self, request, pk: int):
        data = _valid(HistoryParseSerializer, request)
        layouts = [SheetLayout(**row) for row in data["sheets"]]
        services.parse(request.user, pk, layouts, ip=audit.client_ip(request))
        return _detail(request, pk)


class HistoryEntriesView(APIView):
    @extend_schema(
        operation_id="history_entries",
        parameters=[HistoryEntryFilterSerializer, OpenApiParameter("cursor", str)],
        responses={200: HistoryEntryPageSerializer, **ERRORS},
    )
    def get(self, request, pk: int):
        filters = HistoryEntryFilterSerializer(
            data={key: value for key, value in request.query_params.items() if value}
        )
        filters.is_valid(raise_exception=True)
        rows = reading.entries(request.user, pk, **filters.validated_data)
        pages = Cursor()
        pages.ordering = "id"
        page = pages.paginate_queryset(rows, request, view=self)
        found = [reading.entry_row(entry) for entry in page]
        return pages.get_paginated_response(HistoryEntrySerializer(found, many=True).data)


class HistoryEntryView(_WriteView):
    @extend_schema(
        operation_id="history_entry_update",
        request=HistoryEntryWriteSerializer,
        responses={200: HistoryEntrySerializer, **ERRORS},
    )
    def patch(self, request, pk: int):
        data = _valid(HistoryEntryWriteSerializer, request)
        entry = services.update_entry(request.user, pk, ip=audit.client_ip(request), **data)
        return Response(HistoryEntrySerializer(reading.entry_row(entry)).data)


class HistoryColumnsView(_WriteView):
    @extend_schema(
        operation_id="history_map_column",
        request=HistoryMapSerializer,
        responses={200: HistoryDetailSerializer, **ERRORS},
    )
    def post(self, request, pk: int):
        data = _valid(HistoryMapSerializer, request)
        services.map_column(
            request.user, pk, data["header"], data["account"], ip=audit.client_ip(request)
        )
        return _detail(request, pk)


class HistoryResolveView(_WriteView):
    @extend_schema(
        operation_id="history_resolve",
        request=HistoryResolveSerializer,
        responses={200: HistoryDetailSerializer, **ERRORS},
    )
    def post(self, request, pk: int):
        data = _valid(HistoryResolveSerializer, request)
        services.resolve(request.user, pk, ip=audit.client_ip(request), **data)
        return _detail(request, pk)


class HistoryPublishView(_WriteView):
    @extend_schema(
        operation_id="history_publish",
        parameters=[_KEY],
        request=None,
        responses={200: HistoryDetailSerializer, **ERRORS},
    )
    def post(self, request, pk: int):
        def action():
            services.publish(request.user, pk, ip=audit.client_ip(request))
            return _detail(request, pk)

        return idempotency.run(request, action)


class HistoryWithdrawView(_WriteView):
    @extend_schema(
        operation_id="history_withdraw",
        parameters=[_KEY],
        request=None,
        responses={200: HistoryDetailSerializer, **ERRORS},
    )
    def post(self, request, pk: int):
        def action():
            services.withdraw(request.user, pk, ip=audit.client_ip(request))
            return _detail(request, pk)

        return idempotency.run(request, action)
