"""migrate يعمل باتصال المالك دائماً.

اتصال التطبيق لا يملك إنشاء الجداول، وتشغيل الأمر به كان سيسجّل الترحيلات منفَّذة دون تنفيذها.
"""

from django.conf import settings
from django.core.management.base import CommandError
from django.core.management.commands.migrate import Command as MigrateCommand


class Command(MigrateCommand):
    def handle(self, *args, **options):
        if "owner" not in settings.DATABASES:
            raise CommandError("الترحيل بدور المالك: DATABASE_OWNER_URL غير مضبوط هنا (D45).")
        options["database"] = "owner"
        return super().handle(*args, **options)
