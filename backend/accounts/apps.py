from django.apps import AppConfig


class AccountsConfig(AppConfig):
    name = "accounts"
    verbose_name = "الحسابات والسنوات"

    def ready(self) -> None:
        # إنشاء السنة المالية في يومها الأول إن لم توجد (القسم 15.5).
        from accounts import fiscal_service  # noqa: F401
