from django.apps import AppConfig


class PayrollConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "payroll"
    verbose_name = "المرتبات"

    def ready(self) -> None:
        # قاعدة فتح مرفقات المرتبات (R52)، و I6 (R61)، وما يضيفه الكشف والسلف إلى مسار السند.
        from payroll import extension, invariants, reading  # noqa: F401
