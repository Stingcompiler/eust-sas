"""لوحة مدير النظام: تقدّم الإعداد، والمستخدمون، وصحة النظام (القسمان 18 و19.1)، بلا مبلغ (R31)."""

import datetime
from unittest.mock import patch

import pytest
from django.core.management import call_command
from django_otp.plugins.otp_totp.models import TOTPDevice

from core import audit, jobs, system_status, time
from core.models import (
    AuditLog,
    BackupRun,
    BackupStatus,
    InvariantRun,
    OrgSettings,
    RequestStatus,
    RoleAssignment,
    User,
)
from core.roles import Permission, Role
from tests.factories import UserFactory, client_for, grant

pytestmark = pytest.mark.django_db


def cards(user) -> dict:
    board = client_for(user).get("/api/dashboard/").json()
    assert board["tiles"] == []
    return {
        card["key"]: {row["label"]: row for row in card["rows"]}
        for card in board["cards"]
        if card["more"] == 0
    }


@pytest.fixture
def admin(db):
    return UserFactory(username="root", role=Role.SYS_ADMIN)


def _name_org():
    org = OrgSettings.load()
    org.name = "مؤسسة الاختبار"
    org.save()


def test_setup_card_points_at_the_next_step(admin):
    rows = cards(admin)["setup"]
    assert [row["value"] for row in rows.values()] == [
        "الخطوة التالية",
        "لم تبدأ",
        "لم تبدأ",
        "لم تبدأ",
        "لم يبدأ",
    ]
    assert rows["بيانات المؤسسة"]["href"] == "/admin/setup/"
    _name_org()
    rows = cards(admin)["setup"]
    assert rows["بيانات المؤسسة"]["value"] == "تمت"
    assert rows["بيانات المؤسسة"]["tone"] == "success"
    assert rows["حساب العميد"]["value"] == "الخطوة التالية"
    assert rows["حساب العميد"]["tone"] == "warning"


def test_setup_asks_for_the_permissions_that_no_role_brings(books):
    """خطوات القسم المالي 2 و4 و6 تحتاجها، ولم يكن مدير النظام يعرف (مراجعة تجربة الاستخدام)."""
    _name_org()
    label = "صلاحيات الإعداد المالي"
    rows = cards(books.admin)["setup"]
    assert rows[label]["value"] == "الخطوة التالية"
    assert all(p.label in rows[label]["hint"] for p in system_status.SETUP_PERMISSIONS)
    grant(books.fm, Permission.MANAGE_CHART)
    asked = grant(books.fm, Permission.SET_DEDUCTION_RULES)
    limits = grant(books.fm, Permission.MANAGE_CUSTODY_LIMITS)
    type(asked).objects.filter(pk=asked.pk).update(status=RequestStatus.PENDING_DEAN)
    status = client_for(books.admin).get("/api/admin/setup/").json()
    assert (status["permissions_missing"], status["permissions_pending"]) == ([], 1)
    assert "تأكيد العميد" in cards(books.admin)["setup"][label]["hint"]
    type(asked).objects.filter(pk=asked.pk).update(status=RequestStatus.ACTIVE)
    assert client_for(books.admin).get("/api/admin/setup/").json()["permissions_done"] is True
    # حساب معطَّل لا يعمل بصلاحيته، فهي غير موجودة.
    type(asked).objects.filter(pk=limits.pk).update(user=UserFactory(is_active=False))
    assert client_for(books.admin).get("/api/admin/setup/").json()["permissions_missing"] == [
        Permission.MANAGE_CUSTODY_LIMITS.label
    ]


def test_setup_card_agrees_with_the_wizard_and_ends_in_one_quiet_line(books):
    _name_org()
    for permission in system_status.SETUP_PERMISSIONS:
        grant(books.fm, permission)
    wizard = client_for(books.admin).get("/api/admin/setup/").json()
    assert wizard["org_named"] and wizard["dean_created"] and wizard["roles_done"]
    rows = cards(books.admin)["setup"]
    assert [(row["label"], row["value"]) for row in rows.values()] == [("خطوات الإعداد", "اكتملت")]
    # دور توقيع خلا من صاحبه خطوة لم تتم، في المعالج كما في اللوحة.
    User.objects.filter(pk=books.treasurer.pk).update(is_active=False)
    assert client_for(books.admin).get("/api/admin/setup/").json()["roles_done"] is False
    rows = cards(books.admin)["setup"]
    assert "بلا صاحب" in rows["المستخدمون وأدوارهم"]["hint"]
    User.objects.filter(pk=books.treasurer.pk).update(is_active=True)
    # طلب دور جديد يعيد الخطوة إلى الظهور.
    clerk = UserFactory()
    RoleAssignment.objects.create(user=clerk, role=Role.REVENUE_CLERK, requested_by=books.admin)
    rows = cards(books.admin)["setup"]
    assert "تأكيد العميد" in rows["المستخدمون وأدوارهم"]["hint"]
    assert rows["القسم المالي"]["value"] == "بدأ"


def test_people_card_names_vacant_signing_roles(admin):
    rows = cards(admin)["people"]
    assert rows["الحسابات الفاعلة"]["value"] == "1"
    vacant = rows["أدوار توقيع شاغرة"]
    assert vacant["value"] == "5" and vacant["tone"] == "warning"
    assert vacant["hint"] == "العميد، الوكيل، المدير المالي، المراجع الداخلي، أمين الخزينة"
    # النائب لا يشغل المنصب، والحساب المعطَّل كذلك.
    UserFactory(role=Role.DEAN, is_deputy=True)
    UserFactory(role=Role.VICE_DEAN, is_active=False)
    UserFactory(role=Role.TREASURER)
    assert cards(admin)["people"]["أدوار توقيع شاغرة"]["value"] == "4"


def test_people_card_counts_what_needs_the_admin_and_is_quiet_otherwise(staff):
    User.objects.update(last_login=time.now())
    for user in User.objects.all():
        TOTPDevice.objects.get_or_create(user=user, name="default", defaults={"confirmed": True})
    rows = cards(staff.admin)["people"]
    assert list(rows) == ["الحسابات الفاعلة", "الأدوار والدخول"]
    assert rows["الأدوار والدخول"]["tone"] == "success"

    TOTPDevice.objects.filter(user__in=[staff.fm, staff.clerk]).delete()
    User.objects.filter(pk=staff.viewer.pk).update(last_login=None)
    User.objects.filter(pk=staff.clerk.pk).update(
        locked_until=time.now() + datetime.timedelta(minutes=5)
    )
    User.objects.filter(pk=staff.payroll.pk).update(
        locked_until=time.now() - datetime.timedelta(minutes=5)
    )
    RoleAssignment.objects.filter(user=staff.viewer).update(status=RequestStatus.PENDING_DEAN)
    rows = cards(staff.admin)["people"]
    # التحقق إلزامي للمدير المالي لا لموظف المصروفات.
    assert rows["حسابات بلا تحقق بخطوتين"]["value"] == "1"
    assert rows["حسابات لم تدخل قط"]["value"] == "1"
    assert rows["حسابات مقفلة الآن"]["value"] == "1"
    assert rows["طلبات تنتظر تأكيد العميد"]["value"] == "1"


def test_people_card_does_not_say_a_dean_replacement_waits_for_the_dean(staff):
    RoleAssignment.objects.create(
        user=UserFactory(), role=Role.DEAN, requested_by=staff.admin, replaces_dean=True
    )
    rows = cards(staff.admin)["people"]
    assert "طلبات تنتظر تأكيد العميد" not in rows
    assert "الوكيل والمدير المالي" in rows["طلب استبدال العميد"]["hint"]


def test_health_card_on_a_new_server_then_when_all_is_well(admin, settings):
    settings.BACKUP_KEY, settings.BACKUP_TARGET = "key", ""
    rows = cards(admin)["health"]
    assert rows["آخر نسخة ناجحة"]["value"] == "لم تُؤخذ بعد"
    assert rows["آخر تجربة استعادة"]["value"] == "لم تُجرَ بعد"
    assert rows["عامل المهام"]["value"] == "متوقف" and rows["عامل المهام"]["tone"] == "danger"
    assert rows["الفحص الليلي"]["value"] == "لم يُجرَ بعد"
    # غياب الوجهة الخارجية يقوله تنبيه النسخ، فلا يُكرر.
    assert "آخر نسخة خارج الخادم" not in rows

    settings.BACKUP_TARGET, settings.BUILD_ID = "s3:elsewhere", "abc1234"
    now = time.now()
    BackupRun.objects.create(status=BackupStatus.DONE, taken_at=now, external_at=now)
    InvariantRun.objects.create(checked_at=now, broken=[])
    jobs.beat("worker")
    system_status.note_build()
    system_status.note_rehearsal("0123456789abcdef", external=True)
    found = cards(admin)
    assert "backup" not in found
    rows = found["health"]
    for label in ("آخر نسخة ناجحة", "آخر نسخة خارج الخادم", "آخر تجربة استعادة", "يعمل منذ"):
        assert rows[label]["kind"] == "datetime", label
    assert (rows["عامل المهام"]["value"], rows["الفحص الليلي"]["value"]) == ("يعمل", "سليم")
    assert rows["البناء العامل"]["value"] == "abc1234"
    assert audit.verify_chain() == []


def test_R31_broken_invariant_reaches_the_admin_as_a_count_without_its_figures(admin):
    InvariantRun.objects.create(
        checked_at=time.now(),
        broken=[{"invariant": "I1", "subject": "JournalEntry#7", "message": "الفرق 987654.00"}],
    )
    response = client_for(admin).get("/api/dashboard/")
    assert "987654" not in response.content.decode()
    assert "JournalEntry" not in response.content.decode()
    assert cards(admin)["health"]["الفحص الليلي"]["value"] == "مكسور: 1"


def test_admin_cards_reach_no_other_role(staff):
    for user in (staff.dean, staff.vice, staff.fm, staff.auditor, staff.viewer, staff.dean_deputy):
        board = client_for(user).get("/api/dashboard/").json()
        assert not {"setup", "people", "health"} & {card["key"] for card in board["cards"]}


def test_a_build_is_recorded_once_and_a_rollback_again(db, settings):
    settings.BUILD_ID = "one"
    system_status.note_build()
    system_status.note_build()
    settings.BUILD_ID = "two"
    assert system_status.updated_at() is None
    system_status.note_build()
    settings.BUILD_ID = "one"
    system_status.note_build()
    logs = AuditLog.objects.filter(action="SYSTEM_UPDATED").order_by("id")
    assert [log.after["build"] for log in logs] == ["one", "two", "one"]
    assert logs[1].before == {"build": "one"}
    assert system_status.updated_at() == logs[2].at


def test_the_worker_records_its_build_when_it_starts(db, settings):
    settings.BUILD_ID = "started"

    def stop(name):
        raise KeyboardInterrupt

    # إشارات الإيقاف تخص عملية العامل، فلا تُبدَّل في عملية الاختبار.
    with (
        patch("core.management.commands.run_worker.signal.signal"),
        patch.object(jobs, "run_once", stop),
        pytest.raises(KeyboardInterrupt),
    ):
        call_command("run_worker")
    assert system_status.updated_at() is not None


def test_rehearsal_on_a_server_without_tables_is_not_an_error(db):
    with patch("core.system_status.connection.introspection.table_names", return_value=[]):
        system_status.note_rehearsal("abc", external=True)
    assert system_status.last_rehearsal() is None
