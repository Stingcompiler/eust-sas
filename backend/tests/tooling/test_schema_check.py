"""تغيير حقل في الـ API دون توليد المخطط والأنواع يُفشل الفحص المستمر (قبول المرحلة 0)."""

from tools import schema_check


def test_committed_schema_matches_generated():
    assert schema_check.matches(), "شغّل make schema"


def test_changing_an_api_field_without_regenerating_fails_the_check(monkeypatch):
    from rest_framework import serializers

    from core.api.schemas import MeUserSerializer

    fields = dict(MeUserSerializer._declared_fields)
    fields["display_name"] = serializers.CharField()
    monkeypatch.setattr(MeUserSerializer, "_declared_fields", fields)
    assert not schema_check.matches()
