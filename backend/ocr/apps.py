from django.apps import AppConfig


class OcrConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "ocr"
    verbose_name = "قراءة المستندات"

    def ready(self) -> None:
        # معالج المهمة في الطابور.
        from ocr import services  # noqa: F401
