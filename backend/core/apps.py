from django.apps import AppConfig


class CoreConfig(AppConfig):
    name = "core"
    verbose_name = "الأساسيات"

    def ready(self) -> None:
        # تسجيل أعمال اليوم التي ينفّذها العامل.
        from core import backup_service, delegation_service, invariants  # noqa: F401
