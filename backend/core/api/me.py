"""رد /api/auth/me/ (ARCHITECTURE 2.2): المستخدم ودوره وصلاحياته وقائمته وتاريخ اليوم.

الواجهة لا تحسب تاريخ اليوم من ساعة الجهاز، تأخذه من هنا (R62).
"""

from accounts import fiscal_service
from core import authority, time
from core.models import Notification, OrgSettings
from core.nav import nav_for
from core.totp import has_confirmed_device


def _delegation(user, cap) -> dict | None:
    if cap.delegation is not None:
        d = cap.delegation
        return {
            "id": d.pk,
            "side": "DEPUTY",
            "counterpart": d.principal.full_name,
            "end_date": d.end_date,
        }
    if cap.suspended_by is not None:
        d = cap.suspended_by
        return {
            "id": d.pk,
            "side": "PRINCIPAL",
            "counterpart": d.deputy.full_name,
            "end_date": d.end_date,
        }
    return None


def build_me(request) -> dict:
    user = request.user
    cap = authority.capacity(user)
    org = OrgSettings.load()
    return {
        "user": {
            "id": user.pk,
            "username": user.username,
            "full_name": user.full_name,
            "role": user.role,
            "role_label": user.get_role_display() if user.role else None,
            "is_deputy": user.is_deputy,
            "must_change_password": user.must_change_password,
        },
        # الصفة التي ينفّذ بها اليوم. فارغة: نائب خامل، أو أصيل معطَّل التوقيع، أو بلا دور (R34).
        "acting_role": cap.role,
        "delegation": _delegation(user, cap),
        "permissions": sorted(authority.effective_permissions(user)),
        "nav": nav_for(user, cap),
        "open_years": [
            {"year": year.year, "status": year.status} for year in fiscal_service.open_years()
        ],
        "ui_theme": user.ui_theme,
        "ui_weight": user.ui_weight,
        "totp_enabled": has_confirmed_device(user),
        "today": time.today(),
        "unread_notifications": Notification.objects.filter(
            user=user, read_at__isnull=True
        ).count(),
        "org": {"name": org.name, "logo": org.logo_url},
    }
