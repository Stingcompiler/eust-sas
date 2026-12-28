from django.core.management.base import BaseCommand, CommandError

from core import backup, backup_service


class Command(BaseCommand):
    help = (
        "نسخة احتياطية قبل التحديث، وbackend و worker متوقفان (scripts/deploy.sh). "
        "يفشل إن لم يثبت أنها آخر ما في النظام."
    )
    # يعمل قبل أن توجد جداول.
    requires_system_checks = []

    def add_arguments(self, parser):
        parser.add_argument(
            "--wait", type=float, default=60, help="أقصى انتظار لانتهاء ما بدأ من كتابة، بالثواني."
        )
        parser.add_argument("--timeout", type=float, default=3600, help="أقصى مدة بالثواني.")

    def handle(self, *args, **options):
        try:
            if not backup_service.configured():
                raise CommandError("BACKUP_KEY غير مضبوط، فلا تُؤخذ نسخة.")
            done = backup_service.take_before_deploy(
                wait=options["wait"], timeout=options["timeout"]
            )
        except backup.BackupError as error:
            raise CommandError(str(error)) from error
        if done is None:
            self.stdout.write("تركيب أول: قاعدة البيانات فارغة، ولا شيء يُنسخ.")
            return
        self.stdout.write(f"على الخادم: أُخذت النسخة {done.snapshot[:8]}، وفيها آخر ما كُتب.")
        if done.external_error:
            self.stderr.write(
                f"الوجهة الخارجية: لم تصلها بعد. {done.external_error} يكمل العامل نقلها."
            )
        elif backup.external():
            self.stdout.write("الوجهة الخارجية: وصلتها.")
        else:
            self.stderr.write("الوجهة الخارجية: غير مضبوطة. النسخة على الخادم وحده.")
        if not done.logged:
            self.stderr.write("لم تُسجَّل في شاشة النسخ: جدولها ينتظر ترحيل هذا التحديث.")
