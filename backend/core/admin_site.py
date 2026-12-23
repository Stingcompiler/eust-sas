"""لوحة Django admin (القسم 3.2، R31).

مسار غير افتراضي، لمدير النظام وحده بعد دخول مكتمل من شاشة النظام، وللعرض فقط.
لا يُسجَّل فيها جدول مالي ولا مستفيد ولا موظف ولا المستخدمون: تغيير الأدوار يمر بتأكيد العميد،
ولا يُفتح له باب جانبي من هنا. الاختبار يقارن المسجَّل بالقائمة المسموحة أدناه.
"""

from pathlib import Path

import django.contrib.admin
from django.conf import settings
from django.contrib import admin
from django.shortcuts import redirect
from django.views.static import serve

from core.models import Job, OrgSettings, WorkerHeartbeat
from core.permissions import otp_satisfied

ALLOWED_MODELS = frozenset({OrgSettings, Job, WorkerHeartbeat})


class SysAdminSite(admin.AdminSite):
    site_header = "إدارة النظام"
    site_title = "إدارة النظام"
    index_title = "حالة النظام"
    url_prefix = settings.ADMIN_PATH

    def has_permission(self, request) -> bool:
        user = request.user
        return bool(
            user.is_authenticated
            and user.is_staff
            and otp_satisfied(user)
            and not user.must_change_password
        )

    def login(self, request, extra_context=None):
        # لا دخول من هنا: الدخول من شاشة النظام وحدها، بقفلها وتحديد معدلها وتحققها بخطوتين.
        return redirect("/login/")


class ReadOnlyAdmin(admin.ModelAdmin):
    def has_add_permission(self, request) -> bool:
        return False

    def has_change_permission(self, request, obj=None) -> bool:
        return False

    def has_delete_permission(self, request, obj=None) -> bool:
        return False

    def has_view_permission(self, request, obj=None) -> bool:
        return True

    def has_module_permission(self, request) -> bool:
        return True


class OrgSettingsAdmin(ReadOnlyAdmin):
    fields = ["name", "base_currency_label", "ocr_provider"]
    list_display = ["name", "base_currency_label"]


class JobAdmin(ReadOnlyAdmin):
    # بلا payload ولا error: قد يحملان بيانات من الجداول المالية.
    fields = ["kind", "status", "attempts", "max_attempts", "locked_at", "finished_at"]
    list_display = ["id", "kind", "status", "attempts", "finished_at"]
    list_filter = ["status", "kind"]


class WorkerHeartbeatAdmin(ReadOnlyAdmin):
    fields = ["name", "beat_at"]
    list_display = ["name", "beat_at"]


admin_site = SysAdminSite(name="sysadmin")
admin_site.register(OrgSettings, OrgSettingsAdmin)
admin_site.register(Job, JobAdmin)
admin_site.register(WorkerHeartbeat, WorkerHeartbeatAdmin)

_STATIC_ROOT = Path(django.contrib.admin.__file__).parent / "static"


def admin_static(request, path: str):
    """ملفات اللوحة الثابتة من حزمة Django نفسها، فلا تحتاج خدمة ملفات أخرى."""
    return serve(request, path, document_root=_STATIC_ROOT)
