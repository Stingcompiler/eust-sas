"""ما تشترك فيه مسارات الـ API: الترقيم بالمؤشر (ARCHITECTURE 3.5) وأشكال متكررة."""

import re
from decimal import Decimal

from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers
from rest_framework.pagination import CursorPagination

from core.models import Attachment, User


class Cursor(CursorPagination):
    page_size = 50
    ordering = "-id"


class NoteSerializer(serializers.Serializer):
    note = serializers.CharField(max_length=500, allow_blank=True, required=False, default="")


class PersonSerializer(serializers.ModelSerializer):
    role_label = serializers.CharField(source="get_role_display", allow_null=True)

    class Meta:
        model = User
        fields = ["id", "username", "full_name", "role", "role_label", "is_deputy"]
        read_only_fields = fields


class AttachmentRefSerializer(serializers.ModelSerializer):
    class Meta:
        model = Attachment
        fields = ["id", "original_name", "mime", "size"]
        read_only_fields = fields


_MONEY = re.compile(r"^[0-9]{1,16}(\.[0-9]{1,2})?$")


@extend_schema_field(OpenApiTypes.STR)
class MoneyField(serializers.Field):
    """مبلغ في JSON: نص بخانتين عشريتين (ARCHITECTURE 3.1). رقم JSON يُرفض، فلا يمر float."""

    default_error_messages = {
        "invalid": "اكتب المبلغ نصاً بأرقام وخانتين عشريتين على الأكثر، مثل 1500.00.",
    }

    def to_internal_value(self, data) -> Decimal:
        if not isinstance(data, str) or not _MONEY.match(data.strip()):
            self.fail("invalid")
        return Decimal(data.strip()).quantize(Decimal("0.01"))

    def to_representation(self, value) -> str:
        return f"{Decimal(value):.2f}"
