from django.apps import AppConfig


class RegistersConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "registers"
    verbose_name = "السجلات المساندة"

    def ready(self) -> None:
        # R40 و R60 للعقد في مسار السند، و I7 (R61)، وإشعارات العقود اليومية، وقواعد فتح المرفقات.
        from registers import extension, invariants, lease_jobs, reading  # noqa: F401
