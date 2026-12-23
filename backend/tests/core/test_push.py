"""إشعارات الجهاز (السؤال 263): من يفعّلها، وماذا يصل، ومتى تتوقف."""

import json
from datetime import timedelta

import http_ece
import pytest
import requests
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from py_vapid import Vapid02, b64urldecode, b64urlencode

from core import jobs, notify, push
from core.models import Job, JobStatus, Notification, PushSubscription
from tests.factories import client_for, post

pytestmark = pytest.mark.django_db

SERVICE = "https://fcm.googleapis.com/fcm/send/"
AUTH = b"0123456789abcdef"


class Device:
    """متصفح: مفتاحه عنده، ويفك ما يصله."""

    def __init__(self, name="phone", service=SERVICE):
        self.key = ec.generate_private_key(ec.SECP256R1())
        self.endpoint = service + name

    def body(self, **changes):
        point = self.key.public_key().public_bytes(Encoding.X962, PublicFormat.UncompressedPoint)
        return {
            "endpoint": self.endpoint,
            "p256dh": b64urlencode(point),
            "auth": b64urlencode(AUTH),
            **changes,
        }

    def read(self, sent):
        plain = http_ece.decrypt(sent["data"], private_key=self.key, auth_secret=AUTH)
        return json.loads(plain)


@pytest.fixture(autouse=True)
def configured(settings):
    settings.PUSH_KEY = b64urlencode(b"\x01" * 32)
    settings.PUSH_CONTACT = "https://finance.example.test"


@pytest.fixture
def service(monkeypatch):
    """خدمة المتصفح: تسجّل ما وصلها وترد بما يُطلب منها."""

    class Service:
        status = 201
        error = None
        sent: list = []

    fake = Service()
    fake.sent = []

    def answer(session, url, data=None, headers=None, timeout=None, **_):
        fake.sent.append(
            {"url": url, "data": data, "headers": headers, "redirects": session.max_redirects}
        )
        if fake.error:
            raise fake.error
        response = requests.Response()
        response.status_code = fake.status
        response._content = b"secret detail"
        return response

    monkeypatch.setattr(requests.Session, "post", answer)
    return fake


def _enable(user, device):
    response = post(client_for(user), "/api/push/", device.body())
    assert response.status_code == 204, response.content


def _run_jobs():
    while (job := jobs.claim()) is not None:
        jobs.execute(job)


def test_enabled_device_gets_a_generic_text_only_it_can_read(staff, service):
    device = Device()
    _enable(staff.dean, device)
    notify.send(
        [staff.dean, staff.vice],
        kind="X",
        title="عقد إيجار ينتظر تأكيدك: أحمد",
        body="5,000",
        link="/confirmations/",
    )
    assert Notification.objects.filter(kind="X").count() == 2
    _run_jobs()
    [sent] = service.sent
    assert sent["url"] == device.endpoint and sent["redirects"] == 0
    # لا اسم ولا مبلغ ولا عنوان: الشاشة المقفلة يراها غير صاحبها.
    assert device.read(sent) == {"text": "طلب ينتظر تأكيدك.", "link": "/confirmations/"}
    assert "أحمد".encode() not in sent["data"]

    header = {k.lower(): v for k, v in sent["headers"].items()}["authorization"]
    token = header.split("t=")[1].split(",")[0]
    claims = json.loads(b64urldecode(token.split(".")[1].encode()))
    assert claims["aud"] == "https://fcm.googleapis.com"
    assert claims["sub"] == "https://finance.example.test"
    assert f"k={push.public_key()}" in header and Vapid02.verify(header)


def test_other_links_get_the_general_text(staff, service):
    device = Device()
    _enable(staff.fm, device)
    notify.send([staff.fm], kind="X", title="موازنة", link="/budget/?year=3")
    notify.send([staff.fm], kind="X", title="بلا رابط")
    notify.send([staff.fm], kind="X", title="سند 12", link="/vouchers/view/?id=12")
    _run_jobs()
    assert [device.read(s) for s in service.sent] == [
        {"text": push.GENERIC, "link": "/budget/?year=3"},
        {"text": push.GENERIC, "link": "/"},
        {"text": push.BY_PATH["/vouchers/view/"], "link": "/vouchers/view/?id=12"},
    ]


def test_state_lists_my_devices_only_by_fingerprint(staff):
    mine, other = Device("mine"), Device("other")
    _enable(staff.dean, mine)
    _enable(staff.fm, other)
    response = client_for(staff.dean).get("/api/push/")
    assert response.json() == {
        "enabled": True,
        "public_key": push.public_key(),
        "devices": [push.fingerprint(mine.endpoint)],
    }
    assert mine.endpoint not in response.content.decode()
    assert len(b64urldecode(push.public_key().encode())) == 65


def test_shared_device_moves_to_who_enabled_it_last(staff, service):
    device = Device()
    _enable(staff.dean, device)
    notify.send([staff.dean], kind="X", title="للعميد")
    _enable(staff.fm, device)
    # ما كان في الطابور لصاحبه الأول لا يصل إلى الثاني.
    _run_jobs()
    assert service.sent == []
    assert PushSubscription.objects.get().user == staff.fm


def test_only_the_owner_turns_a_device_off(staff):
    device = Device()
    _enable(staff.dean, device)
    body = {"endpoint": device.endpoint}
    assert post(client_for(staff.fm), "/api/push/forget/", body).status_code == 204
    assert PushSubscription.objects.count() == 1
    assert post(client_for(staff.dean), "/api/push/forget/", body).status_code == 204
    assert not PushSubscription.objects.exists()


@pytest.mark.parametrize(
    "endpoint",
    [
        "http://fcm.googleapis.com/fcm/send/x",
        "https://127.0.0.1/x",
        "https://db:5432/x",
        "https://fcm.googleapis.com.evil.test/x",
        "https://evil.test/?fcm.googleapis.com",
        "https://fcm.googleapis.com@evil.test/x",
        "https://user@fcm.googleapis.com/x",
        "https://fcm.googleapis.com:8443/x",
        "https://push.apple.com.evil.test/x",
    ],
)
def test_server_never_calls_an_address_that_is_not_a_push_service(staff, endpoint):
    response = post(client_for(staff.dean), "/api/push/", Device().body(endpoint=endpoint))
    assert response.status_code == 400
    assert not PushSubscription.objects.exists()


@pytest.mark.parametrize(
    "service_url",
    [
        "https://updates.push.services.mozilla.com/wpush/v2/",
        "https://web.push.apple.com/",
        "https://wns2-par02p.notify.windows.com/w/?token=",
    ],
)
def test_services_of_the_known_browsers_are_accepted(staff, service_url):
    _enable(staff.dean, Device(service=service_url))


def test_key_that_is_not_a_point_is_refused(staff):
    body = Device().body(p256dh=b64urlencode(b"\x04" + b"\x01" * 64))
    response = post(client_for(staff.dean), "/api/push/", body)
    assert response.status_code == 400 and response.json()["code"] == "PUSH_KEY_INVALID"


@pytest.mark.parametrize("status", [404, 410])
def test_device_that_withdrew_permission_is_forgotten(staff, service, status):
    _enable(staff.dean, Device())
    service.status = status
    notify.send([staff.dean], kind="X", title="t")
    _run_jobs()
    assert not PushSubscription.objects.exists()
    assert Job.objects.get(kind=push.JOB).status == JobStatus.DONE


@pytest.mark.parametrize("failure", [500, requests.ConnectionError("fcm/send/phone")])
def test_failed_delivery_is_retried_and_keeps_the_address_out_of_the_log(staff, service, failure):
    _enable(staff.dean, Device())
    if isinstance(failure, int):
        service.status = failure
    else:
        service.error = failure
    notify.send([staff.dean], kind="X", title="t")
    _run_jobs()
    job = Job.objects.get(kind=push.JOB)
    assert job.status == JobStatus.QUEUED and job.attempts == 1 and job.run_after is not None
    assert "fcm/send" not in job.error and "secret detail" not in job.error
    assert PushSubscription.objects.exists()
    # الإشعار داخل النظام لا يتأثر.
    assert Notification.objects.filter(user=staff.dean, kind="X").exists()


def test_old_alert_is_dropped_not_delivered_late(staff, service):
    _enable(staff.dean, Device())
    notify.send([staff.dean], kind="X", title="t")
    job = Job.objects.get(kind=push.JOB)
    Job.objects.filter(pk=job.pk).update(
        created_at=job.created_at - push.STALE_AFTER - timedelta(minutes=1)
    )
    _run_jobs()
    assert service.sent == []


@pytest.mark.parametrize("action", ["deactivate", "reset-password", "reset-totp"])
def test_account_shut_out_of_its_sessions_stops_getting_alerts(staff, action):
    _enable(staff.clerk, Device())
    body = {"password": "Another-pass-97531"} if action == "reset-password" else {}
    response = post(client_for(staff.admin), f"/api/users/{staff.clerk.pk}/{action}/", body)
    assert response.status_code == 200, response.content
    assert not PushSubscription.objects.exists()


def test_test_button_reaches_every_device_once(staff, service):
    phone, laptop = Device("phone"), Device("laptop")
    _enable(staff.dean, phone)
    _enable(staff.dean, laptop)
    client = client_for(staff.dean)
    assert post(client, "/api/push/test/").json() == {"devices": 2}
    # ضغطة ثانية قبل أن يرسل العامل لا تضاعفها.
    assert post(client, "/api/push/test/").json() == {"devices": 2}
    _run_jobs()
    assert sorted(s["url"] for s in service.sent) == sorted([phone.endpoint, laptop.endpoint])
    assert phone.read(next(s for s in service.sent if s["url"] == phone.endpoint)) == {
        "text": push.TEST,
        "link": "/",
    }


def test_devices_of_one_user_are_limited(staff):
    for number in range(push.MAX_DEVICES + 2):
        _enable(staff.dean, Device(f"d{number}"))
    left = set(PushSubscription.objects.values_list("endpoint", flat=True))
    assert len(left) == push.MAX_DEVICES
    assert SERVICE + "d0" not in left and SERVICE + f"d{push.MAX_DEVICES + 1}" in left


def test_without_a_key_nothing_is_offered_or_queued(staff, settings):
    _enable(staff.dean, Device())
    settings.PUSH_KEY = ""
    client = client_for(staff.dean)
    assert client.get("/api/push/").json() == {
        "enabled": False,
        "public_key": "",
        "devices": [push.fingerprint(SERVICE + "phone")],
    }
    assert post(client, "/api/push/", Device("b").body()).json()["code"] == "PUSH_DISABLED"
    notify.send([staff.dean], kind="X", title="t")
    assert not Job.objects.filter(kind=push.JOB).exists()


def test_mark_all_reads_what_was_seen_and_not_what_came_after(staff):
    """العدد على الجرس يُصفَّر بضغطة، ولا يُخفى إشعار وصل والنافذة مفتوحة."""
    for title in ("1", "2", "3"):
        notify.send([staff.dean, staff.fm], kind="X", title=title)
    client = client_for(staff.dean)
    seen = client.get("/api/notifications/").json()["items"][0]["id"]
    notify.send([staff.dean], kind="X", title="بعدها")
    assert post(client, "/api/notifications/read/", {"up_to": seen}).status_code == 204
    after = client.get("/api/notifications/").json()
    assert after["unread"] == 1 and after["items"][0]["read_at"] is None
    assert client_for(staff.fm).get("/api/notifications/").json()["unread"] == 3
    # بلا شيء يُعلَّم لا يُعلَّم شيء.
    assert post(client, "/api/notifications/read/", {}).status_code == 204
    assert client.get("/api/notifications/").json()["unread"] == 1


def test_push_needs_a_signed_in_user(client, db):
    assert client.get("/api/push/").status_code == 401
