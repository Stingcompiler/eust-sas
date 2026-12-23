from django.apps import AppConfig


class VouchersConfig(AppConfig):
    name = "vouchers"
    verbose_name = "السندات"

    def ready(self) -> None:
        # قاعدة فتح مرفقات السندات (R52)، و I8 وسلاسل السندات في فحص الثوابت (R61).
        # و`services` و`rollover` يسجّلان ما تفعله السندات حين تتغير الموازنة أو السنة.
        from vouchers import invariants, reading, rollover, services  # noqa: F401
