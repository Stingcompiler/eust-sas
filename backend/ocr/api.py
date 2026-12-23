"""مسارات قراءة المستندات (القسم 19.3)."""

from decimal import Decimal

from drf_spectacular.utils import extend_schema, extend_schema_field
from rest_framework import serializers
from rest_framework.parsers import MultiPartParser
from rest_framework.response import Response
from rest_framework.views import APIView

from core import audit
from core.api.access import ERRORS, _valid
from core.api.common import AttachmentRefSerializer
from core.models import OcrProviderName
from core.permissions import FinancialWrite
from ocr import providers, services
from ocr.models import OcrStatus


class OcrFieldSerializer(serializers.Serializer):
    # التاريخ والمبلغ نصان بصيغة الـ API نفسها.
    value = serializers.CharField()
    # ثقته دون الحد: يُلوَّن ليُراجع.
    low = serializers.BooleanField()


class OcrFieldsSerializer(serializers.Serializer):
    date = OcrFieldSerializer(allow_null=True)
    amount = OcrFieldSerializer(allow_null=True)
    party = OcrFieldSerializer(allow_null=True)
    description = OcrFieldSerializer(allow_null=True)
    doc_no = OcrFieldSerializer(allow_null=True)


class OcrVoucherRefSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    description = serializers.CharField(allow_blank=True)
    date = serializers.DateField()


class OcrDuplicateSerializer(serializers.Serializer):
    uploaded_at = serializers.DateTimeField()
    vouchers = OcrVoucherRefSerializer(many=True)


class OcrDocumentSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    file = AttachmentRefSerializer()
    provider = serializers.ChoiceField(choices=OcrProviderName.choices)
    status = serializers.ChoiceField(choices=OcrStatus.choices)
    status_label = serializers.CharField(source="get_status_display")
    suggestions = serializers.SerializerMethodField()
    raw_text = serializers.CharField(allow_blank=True)
    error = serializers.CharField(allow_blank=True)
    duplicate = serializers.SerializerMethodField()

    @extend_schema_field(OcrFieldsSerializer)
    def get_suggestions(self, document) -> dict:
        found = {}
        for name in providers.FIELDS:
            row = document.fields.get(name)
            found[name] = row and {
                "value": row["value"],
                "low": Decimal(row["confidence"]) < services.LOW_CONFIDENCE,
            }
        return OcrFieldsSerializer(found).data

    @extend_schema_field(OcrDuplicateSerializer(allow_null=True))
    def get_duplicate(self, document) -> dict | None:
        found = services.duplicate(self.context["user"], document)
        return OcrDuplicateSerializer(found).data if found else None


class OcrUploadSerializer(serializers.Serializer):
    file = serializers.FileField()


def _present(request, document, status: int = 200) -> Response:
    data = OcrDocumentSerializer(document, context={"user": request.user}).data
    return Response(data, status=status)


class OcrDocumentsView(APIView):
    financial = True
    permission_classes = [FinancialWrite]
    parser_classes = [MultiPartParser]

    @extend_schema(
        operation_id="ocr_upload",
        request={"multipart/form-data": OcrUploadSerializer},
        responses={201: OcrDocumentSerializer, **ERRORS},
    )
    def post(self, request):
        data = _valid(OcrUploadSerializer, request)
        document = services.upload(request.user, data["file"], ip=audit.client_ip(request))
        return _present(request, document, 201)


class OcrDocumentView(APIView):
    @extend_schema(operation_id="ocr_document", responses={200: OcrDocumentSerializer, **ERRORS})
    def get(self, request, pk: int):
        return _present(request, services.get_for(request.user, pk))
