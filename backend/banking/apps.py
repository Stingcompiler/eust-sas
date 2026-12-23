from django.apps import AppConfig


class BankingConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "banking"
    verbose_name = "مطابقة البنك"

    def ready(self) -> None:
        # R51: كل قيد يمس حساب بنك يعيد فتح مطابقات شهره وما بعده. وقاعدة فتح كشف البنك المرفق.
        from banking import extension, reading, services  # noqa: F401
