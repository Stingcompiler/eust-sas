from time import monotonic, sleep

from django.core.management.base import BaseCommand, CommandError

from core import backup_service
from core.models import BackupStatus


class Command(BaseCommand):
    help = "يطلب نسخة احتياطية من العامل وينتظرها. يفشل إن لم تُحفظ نسخة على الخادم."

    def add_arguments(self, parser):
        parser.add_argument("--timeout", type=int, default=3600, help="أقصى انتظار بالثواني.")

    def handle(self, *args, **options):
        if not backup_service.configured():
            raise CommandError("BACKUP_KEY غير مضبوط، فلا تُؤخذ نسخة.")
        run = backup_service.request_from_server()
        deadline = monotonic() + options["timeout"]
        while run.status == BackupStatus.RUNNING:
            if run.snapshot and run.error:
                # على الخادم، والعامل يعيد نقلها إلى الوجهة الخارجية وحده.
                self.stderr.write(f"النسخة على الخادم وحده الآن: {run.error}")
                break
            if monotonic() >= deadline:
                raise CommandError("لم تنته النسخة في المهلة. هل العامل يعمل؟")
            sleep(1)
            run.refresh_from_db()
        if run.status == BackupStatus.FAILED:
            raise CommandError(f"فشلت النسخة: {run.error}")
        self.stdout.write(f"أُخذت النسخة {run.snapshot[:8]}.")
