"""أشكال الردود في المخطط المولَّد (D47). الواجهة لا تكتب نوع رد بيدها."""

from rest_framework import serializers

from accounts.models import YearStatus
from core.roles import Role

DELEGATION_SIDES = [("DEPUTY", "DEPUTY"), ("PRINCIPAL", "PRINCIPAL")]


class ErrorSerializer(serializers.Serializer):
    code = serializers.CharField()
    message = serializers.CharField()
    fields = serializers.DictField(child=serializers.ListField(child=serializers.CharField()))
    details = serializers.DictField()


class MeUserSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    username = serializers.CharField()
    full_name = serializers.CharField()
    role = serializers.ChoiceField(choices=Role.choices, allow_null=True)
    role_label = serializers.CharField(allow_null=True)
    is_deputy = serializers.BooleanField()
    must_change_password = serializers.BooleanField()


class MeDelegationSerializer(serializers.Serializer):
    """إنابة سارية اليوم تمس المستخدم: نائباً ينفّذ بها، أو أصيلاً تعطّل توقيعه (R34)."""

    id = serializers.IntegerField()
    side = serializers.ChoiceField(choices=DELEGATION_SIDES)
    counterpart = serializers.CharField()
    end_date = serializers.DateField()


class NavItemSerializer(serializers.Serializer):
    key = serializers.CharField()
    label = serializers.CharField()
    href = serializers.CharField()
    icon = serializers.CharField()


class NavGroupSerializer(serializers.Serializer):
    key = serializers.CharField()
    label = serializers.CharField()
    items = NavItemSerializer(many=True)


class OpenYearSerializer(serializers.Serializer):
    year = serializers.IntegerField()
    status = serializers.ChoiceField(choices=YearStatus.choices)


class OrgPublicSerializer(serializers.Serializer):
    name = serializers.CharField(allow_blank=True)
    # رابط الشعار من الخادم نفسه، أو فارغ.
    logo = serializers.CharField(allow_blank=True)


class MeSerializer(serializers.Serializer):
    user = MeUserSerializer()
    acting_role = serializers.ChoiceField(choices=Role.choices, allow_null=True)
    delegation = MeDelegationSerializer(allow_null=True)
    permissions = serializers.ListField(child=serializers.CharField())
    nav = NavGroupSerializer(many=True)
    open_years = OpenYearSerializer(many=True)
    ui_theme = serializers.ChoiceField(choices=["SYSTEM", "LIGHT", "DARK"])
    ui_weight = serializers.ChoiceField(choices=["NORMAL", "MEDIUM", "HEAVY"])
    totp_enabled = serializers.BooleanField()
    today = serializers.DateField()
    unread_notifications = serializers.IntegerField()
    org = OrgPublicSerializer()
