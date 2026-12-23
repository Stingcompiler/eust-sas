from django.apps import AppConfig


class BudgetsConfig(AppConfig):
    name = "budgets"
    verbose_name = "الموازنة"

    def ready(self) -> None:
        # I4 و I5 في فحص الثوابت (R61).
        from budgets import invariants  # noqa: F401
