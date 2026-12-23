from django.apps import AppConfig


class ClosingConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "closing"
    verbose_name = "الإقفال السنوي"

    def ready(self) -> None:
        # R38: كل قيد يُرحَّل في سنة مقفلة مبدئياً يتبعه إقفاله التكميلي في المعاملة نفسها.
        from closing import entries, present  # noqa: F401
