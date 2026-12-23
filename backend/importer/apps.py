from django.apps import AppConfig


class ImporterConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "importer"
    verbose_name = "البيانات التاريخية"

    def ready(self) -> None:
        # من يفتح ملف الدفعة ومستندات حركاتها.
        from importer import reading  # noqa: F401
