from django.apps import AppConfig


class CustodyConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "custody"
    verbose_name = "العهد"

    def ready(self) -> None:
        # ما تضيفه العهدة إلى مسار السند: R12 و R43 والسقف.
        from custody import extension  # noqa: F401
