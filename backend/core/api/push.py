"""إشعارات الجهاز: كل مستخدم يفعّلها ويوقفها لجهازه وحده (السؤال 263)."""

from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.response import Response
from rest_framework.views import APIView

from core import push
from core.api.schemas import ErrorSerializer
from core.models import PushSubscription

ERRORS = {400: ErrorSerializer, 403: ErrorSerializer, 409: ErrorSerializer}


class PushStateSerializer(serializers.Serializer):
    enabled = serializers.BooleanField()
    public_key = serializers.CharField(allow_blank=True)
    # بصمات أجهزتي المفعّلة (SHA-256 لعنوان الاشتراك): يعرف المتصفح هل هو منها.
    devices = serializers.ListField(child=serializers.CharField())


class PushSubscribeSerializer(serializers.Serializer):
    endpoint = serializers.URLField(max_length=1000)
    p256dh = serializers.RegexField(r"^[A-Za-z0-9_-]{87}=?$")
    auth = serializers.RegexField(r"^[A-Za-z0-9_-]{22}(==)?$")


class PushEndpointSerializer(serializers.Serializer):
    endpoint = serializers.CharField(max_length=1000)


class PushTestSerializer(serializers.Serializer):
    devices = serializers.IntegerField()


class PushView(APIView):
    @extend_schema(operation_id="push_state", responses={200: PushStateSerializer})
    def get(self, request):
        mine = PushSubscription.objects.filter(user=request.user)
        return Response(
            {
                "enabled": push.enabled(),
                "public_key": push.public_key() if push.enabled() else "",
                "devices": [push.fingerprint(row.endpoint) for row in mine],
            }
        )

    @extend_schema(
        operation_id="push_subscribe",
        request=PushSubscribeSerializer,
        responses={204: None, **ERRORS},
    )
    def post(self, request):
        data = PushSubscribeSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        push.subscribe(request.user, **data.validated_data)
        return Response(status=204)


class PushForgetView(APIView):
    @extend_schema(
        operation_id="push_unsubscribe",
        request=PushEndpointSerializer,
        responses={204: None, **ERRORS},
    )
    def post(self, request):
        data = PushEndpointSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        push.unsubscribe(request.user, data.validated_data["endpoint"])
        return Response(status=204)


class PushTestView(APIView):
    @extend_schema(operation_id="push_test", request=None, responses={200: PushTestSerializer})
    def post(self, request):
        return Response({"devices": push.send_test(request.user)})
