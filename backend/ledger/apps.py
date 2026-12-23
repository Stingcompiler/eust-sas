from django.apps import AppConfig


class LedgerConfig(AppConfig):
    name = "ledger"
    verbose_name = "القيود"

    def ready(self) -> None:
        # تسجيل I1 في فحص الثوابت (R61). I2 بسلاسله كلها في vouchers.invariants.
        from ledger import invariants  # noqa: F401
