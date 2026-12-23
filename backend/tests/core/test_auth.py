"""الدخول والتحقق بخطوتين والجلسة (القسم 3.2، ARCHITECTURE 2.2 و12)."""

import datetime

import pytest
from django.test import Client
from django_otp.oath import totp
from freezegun import freeze_time

from core import time
from core.models import AuditLog, User
from core.roles import Role
from core.totp import pending_device
from tests.factories import PASSWORD, UserFactory

pytestmark = pytest.mark.django_db


def _login(client, username, password=PASSWORD):
    return client.post(
        "/api/auth/login/",
        {"username": username, "password": password},
        content_type="application/json",
    )


def _token(device) -> str:
    from binascii import unhexlify

    return (
        f"{totp(unhexlify(device.key), step=device.step, t0=device.t0, digits=device.digits):06d}"
    )


def test_me_without_session_is_401_with_error_shape(client):
    response = client.get("/api/auth/me/")
    assert response.status_code == 401
    body = response.json()
    assert set(body) == {"code", "message", "fields", "details"}
    assert body["code"] == "NOT_AUTHENTICATED"


def test_login_for_optional_totp_role_completes_and_me_returns_today(client):
    UserFactory(username="clerk", role=Role.EXPENSE_CLERK)
    response = _login(client, "clerk")
    assert response.json() == {"next": "DONE"}
    me = client.get("/api/auth/me/").json()
    assert me["user"]["username"] == "clerk"
    assert me["user"]["role_label"] == "موظف المصروفات"
    assert me["today"] == time.today().isoformat()
    assert me["nav"][0]["items"][0]["href"] == "/"
    assert AuditLog.objects.filter(action="LOGIN").count() == 1


def test_wrong_password_gives_arabic_error(client):
    UserFactory(username="clerk")
    response = _login(client, "clerk", "not-the-password-1")
    assert response.status_code == 400
    assert response.json()["code"] == "INVALID_CREDENTIALS"


def test_lock_after_five_failures_even_with_right_password(client):
    user = UserFactory(username="target")
    for _ in range(5):
        _login(client, "target", "wrong-password-11")
    user.refresh_from_db()
    assert user.locked_until is not None
    response = _login(client, "target")
    assert response.status_code == 403
    assert response.json()["code"] == "ACCOUNT_LOCKED"
    assert AuditLog.objects.filter(action="ACCOUNT_LOCKED", object_id=str(user.pk)).exists()
    with freeze_time(user.locked_until + datetime.timedelta(seconds=1)):
        assert _login(client, "target").status_code == 200


@pytest.mark.parametrize(
    "role",
    [
        Role.SYS_ADMIN,
        Role.DEAN,
        Role.VICE_DEAN,
        Role.FINANCE_MANAGER,
        Role.INTERNAL_AUDITOR,
        Role.TREASURER,
    ],
)
def test_totp_is_mandatory_for_signing_roles(client, role):
    UserFactory(username="signer", role=role)
    assert _login(client, "signer").json() == {"next": "TOTP_SETUP"}
    # كلمة المرور وحدها لا تفتح الـ API.
    response = client.get("/api/auth/me/")
    assert response.status_code == 401
    assert response.json()["code"] == "OTP_REQUIRED"

    setup = client.post("/api/auth/totp/setup/").json()
    assert setup["otpauth_url"].startswith("otpauth://totp/")
    user = User.objects.get(username="signer")
    device = pending_device(user)
    bad = client.post(
        "/api/auth/totp/confirm/", {"token": "000000"}, content_type="application/json"
    )
    assert bad.status_code == 400 and bad.json()["code"] == "INVALID_TOTP"
    # بعد رمز خاطئ يفرض django-otp مهلة قصيرة قبل المحاولة التالية.
    with freeze_time(time.now() + datetime.timedelta(seconds=5)):
        ok = client.post(
            "/api/auth/totp/confirm/", {"token": _token(device)}, content_type="application/json"
        )
        assert ok.status_code == 200, ok.json()
        assert client.get("/api/auth/me/").status_code == 200

    # الدخول التالي يطلب الرمز.
    client.post("/api/auth/logout/")
    other = Client()
    assert _login(other, "signer").json() == {"next": "TOTP"}
    device.refresh_from_db()
    with freeze_time(time.now() + datetime.timedelta(seconds=60)):
        verified = other.post(
            "/api/auth/totp/verify/", {"token": _token(device)}, content_type="application/json"
        )
        assert verified.status_code == 200, verified.json()
        assert other.get("/api/auth/me/").status_code == 200


def _change(client, **body):
    return client.post("/api/auth/totp/change/", body, content_type="application/json")


def _confirm(client, device):
    return client.post(
        "/api/auth/totp/confirm/", {"token": _token(device)}, content_type="application/json"
    )


def test_optional_role_links_an_app_from_the_account_with_the_password(client):
    """السؤال 266: كلمة المرور شرط، والدخول التالي يطلب رمز التطبيق."""
    user = UserFactory(username="clerk", role=Role.EXPENSE_CLERK)
    _login(client, "clerk")
    assert client.get("/api/auth/me/").json()["totp_enabled"] is False
    # مسار خطوة الدخول لا يفتح ربطاً بلا كلمة مرور.
    assert client.post("/api/auth/totp/setup/").json()["code"] == "TOTP_NOT_REQUIRED"
    wrong = _change(client, current_password="wrong-1234")
    assert wrong.status_code == 400 and "current_password" in wrong.json()["fields"]
    assert pending_device(user) is None

    setup = _change(client, current_password=PASSWORD).json()
    assert f"secret={setup['secret']}" in setup["otpauth_url"]
    # قبل التأكيد لا يتغير شيء.
    assert client.get("/api/auth/me/").json()["totp_enabled"] is False
    done = _confirm(client, pending_device(user))
    assert done.status_code == 200 and done.json()["totp_enabled"] is True
    assert client.get("/api/auth/me/").status_code == 200
    assert _login(Client(), "clerk").json() == {"next": "TOTP"}
    assert AuditLog.objects.filter(action="TOTP_ENABLED", object_id=str(user.pk)).count() == 1


def test_changing_the_app_needs_the_current_code_and_retires_the_old_app(client):
    """السؤال 266: القديم يعمل حتى يُؤكَّد الجديد، ثم يتوقف وتتوقف معه الجلسات الأخرى."""
    user = UserFactory(username="signer", role=Role.TREASURER)
    _login(client, "signer")
    client.post("/api/auth/totp/setup/")
    old = pending_device(user)
    assert _confirm(client, old).status_code == 200

    # جلسة أخرى تحققت بالتطبيق القديم، وثالثة عرفت كلمة المرور وحدها.
    elsewhere, thief = Client(), Client()
    start = time.now()
    with freeze_time(start + datetime.timedelta(seconds=60)):
        _login(elsewhere, "signer")
        old.refresh_from_db()
        elsewhere.post(
            "/api/auth/totp/verify/", {"token": _token(old)}, content_type="application/json"
        )
        assert elsewhere.get("/api/auth/me/").status_code == 200
        _login(thief, "signer")
        assert _change(thief, current_password=PASSWORD).status_code == 401
        assert thief.post("/api/auth/totp/setup/").json()["code"] == "TOTP_ALREADY_SET"

    with freeze_time(start + datetime.timedelta(seconds=120)):
        missing = _change(client, current_password=PASSWORD)
        assert missing.status_code == 400 and "token" in missing.json()["fields"]
        assert pending_device(user) is None
    with freeze_time(start + datetime.timedelta(seconds=180)):
        old.refresh_from_db()
        assert _change(client, current_password=PASSWORD, token=_token(old)).status_code == 200
        new = pending_device(user)
        assert new.key != old.key
        assert elsewhere.get("/api/auth/me/").status_code == 200
        assert _confirm(client, new).status_code == 200
        assert client.get("/api/auth/me/").status_code == 200
        assert elsewhere.get("/api/auth/me/").json()["code"] == "OTP_REQUIRED"
        note = client.get("/api/notifications/").json()["items"][0]
        assert note["title"] == "تغيّر تطبيق المصادقة لحسابك"
    with freeze_time(start + datetime.timedelta(seconds=240)):
        refused = elsewhere.post(
            "/api/auth/totp/verify/", {"token": _token(old)}, content_type="application/json"
        )
        assert refused.status_code == 400
    with freeze_time(start + datetime.timedelta(seconds=300)):
        new.refresh_from_db()
        accepted = elsewhere.post(
            "/api/auth/totp/verify/", {"token": _token(new)}, content_type="application/json"
        )
        assert accepted.status_code == 200
    assert AuditLog.objects.filter(action="TOTP_CHANGED", object_id=str(user.pk)).count() == 1


def test_deputy_needs_totp_too(client):
    UserFactory(username="deputy", role=Role.TREASURER, is_deputy=True)
    assert _login(client, "deputy").json() == {"next": "TOTP_SETUP"}


def test_idle_timeout_and_passive_requests_do_not_extend_session(client):
    UserFactory(username="clerk", role=Role.REVENUE_CLERK)
    start = time.now()
    with freeze_time(start):
        _login(client, "clerk")
    # سؤال الاتصال الدوري بعد 20 دقيقة لا يمدّ الجلسة.
    with freeze_time(start + datetime.timedelta(minutes=20)):
        assert client.get("/api/auth/me/", HTTP_X_ACTIVITY="passive").status_code == 200
    with freeze_time(start + datetime.timedelta(minutes=31)):
        assert client.get("/api/auth/me/").status_code == 401


def test_active_requests_extend_session(client):
    UserFactory(username="clerk", role=Role.REVENUE_CLERK)
    start = time.now()
    with freeze_time(start):
        _login(client, "clerk")
    with freeze_time(start + datetime.timedelta(minutes=20)):
        assert client.get("/api/auth/me/").status_code == 200
    with freeze_time(start + datetime.timedelta(minutes=45)):
        assert client.get("/api/auth/me/").status_code == 200


def test_R68_api_responses_are_no_store_and_carry_build_id(client, settings):
    settings.BUILD_ID = "build-xyz"
    for path in ("/api/auth/me/", "/api/healthz/", "/api/org/public/"):
        response = client.get(path)
        assert response["Cache-Control"] == "no-store", path
        assert response["X-Build-Id"] == "build-xyz"


def test_ui_theme_persists_across_new_login(client):
    UserFactory(username="clerk", role=Role.EXPENSE_CLERK)
    _login(client, "clerk")
    client.patch("/api/auth/me/preferences/", {"ui_theme": "DARK"}, content_type="application/json")
    client.post("/api/auth/logout/")
    assert client.get("/api/auth/me/").status_code == 401
    fresh = Client()
    _login(fresh, "clerk")
    assert fresh.get("/api/auth/me/").json()["ui_theme"] == "DARK"


def test_font_weight_belongs_to_its_owner_alone(client):
    """السؤال 265: يتبع صاحبه إلى أي جهاز، ولا يصل غيره، ولا يغيّر تفضيله الآخر."""
    owner = UserFactory(username="clerk", role=Role.EXPENSE_CLERK, ui_theme="DARK")
    other = UserFactory(username="other", role=Role.EXPENSE_CLERK)
    _login(client, "clerk")
    assert client.get("/api/auth/me/").json()["ui_weight"] == "NORMAL"
    audited = AuditLog.objects.count()
    response = client.patch(
        "/api/auth/me/preferences/",
        # رقم مستخدم آخر في الطلب لا أثر له: التفضيل لصاحب الجلسة وحده.
        {"ui_weight": "HEAVY", "user": other.pk, "username": "other"},
        content_type="application/json",
    )
    assert response.status_code == 200
    assert response.json() == {"ui_theme": "DARK", "ui_weight": "HEAVY"}
    assert AuditLog.objects.count() == audited
    fresh = Client()
    _login(fresh, "clerk")
    assert fresh.get("/api/auth/me/").json()["ui_weight"] == "HEAVY"
    # الجهاز نفسه يدخل منه مستخدم آخر.
    client.post("/api/auth/logout/")
    _login(client, "other")
    assert client.get("/api/auth/me/").json()["ui_weight"] == "NORMAL"
    owner.refresh_from_db()
    other.refresh_from_db()
    assert (owner.ui_weight, other.ui_weight) == ("HEAVY", "NORMAL")


@pytest.mark.parametrize("body", [{}, {"ui_weight": "900"}, {"ui_weight": None}])
def test_font_weight_rejects_what_is_not_offered(client, body):
    user = UserFactory(username="clerk", role=Role.EXPENSE_CLERK)
    _login(client, "clerk")
    response = client.patch("/api/auth/me/preferences/", body, content_type="application/json")
    assert response.status_code == 400
    user.refresh_from_db()
    assert user.ui_weight == "NORMAL"


def test_login_requires_csrf_token():
    UserFactory(username="clerk")
    strict = Client(enforce_csrf_checks=True)
    assert _login(strict, "clerk").status_code == 403
    strict.get("/api/auth/csrf/")
    token = strict.cookies["csrftoken"].value
    response = strict.post(
        "/api/auth/login/",
        {"username": "clerk", "password": PASSWORD},
        content_type="application/json",
        HTTP_X_CSRFTOKEN=token,
    )
    assert response.status_code == 200


def test_health_reports_worker_heartbeat(client):
    from core import jobs

    assert client.get("/api/healthz/").json()["status"] == "degraded"
    jobs.beat("worker")
    body = client.get("/api/healthz/").json()
    assert body["database"] is True and body["status"] == "ok"
