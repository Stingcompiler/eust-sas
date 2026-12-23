from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from core import backup, system_status


class Command(BaseCommand):
    help = (
        "يستعيد نسخة احتياطية إلى قاعدة فارغة ثم يتحقق منها (docs/DEPLOY.md). "
        "مع --rehearse يستعيدها إلى قاعدة مؤقتة يحذفها بعد التحقق، ولا يمس القاعدة العاملة."
    )
    # يعمل قبل أن توجد جداول.
    requires_system_checks = []

    def add_arguments(self, parser):
        parser.add_argument("snapshot", nargs="?", default="latest", help="رقم النسخة، أو latest.")
        parser.add_argument("--external", action="store_true", help="من الوجهة الخارجية.")
        parser.add_argument("--rehearse", action="store_true", help="تجربة على قاعدة مؤقتة.")
        parser.add_argument("--list", action="store_true", help="يعرض النسخ المتاحة ولا يستعيد.")

    def handle(self, *args, **options):
        if not settings.BACKUP_KEY:
            raise CommandError("BACKUP_KEY غير مضبوط.")
        repository = backup.external() if options["external"] else backup.local()
        if repository is None:
            raise CommandError("BACKUP_TARGET غير مضبوط.")
        try:
            if options["list"]:
                for row in repository.snapshots(""):
                    self.stdout.write(f"{row['short_id']}  {row['time'][:19]}")
                return
            if "owner" not in settings.DATABASES:
                raise CommandError("الاستعادة بدور المالك: DATABASE_OWNER_URL غير مضبوط هنا.")
            if options["rehearse"]:
                with backup.rehearsal() as folder:
                    done = self._restore(repository, options["snapshot"], folder)
                system_status.note_rehearsal(done.snapshot, external=options["external"])
            else:
                done = self._restore(repository, options["snapshot"], Path(settings.FILES_DIR))
        except backup.BackupError as error:
            raise CommandError(str(error)) from error
        self.stdout.write(
            f"{'نجحت تجربة الاستعادة' if options['rehearse'] else 'استُعيدت النسخة'} "
            f"{done.snapshot[:8]} المأخوذة في {done.taken[:19]}: "
            f"{done.facts['entries']} قيد، مدين {done.facts['debit']} ودائن {done.facts['credit']}، "
            f"{done.facts['vouchers']} سند، {done.files} ملف مرفق. "
            "الثوابت وسلسلة التدقيق سليمة."
        )

    def _restore(self, repository, snapshot: str, folder: Path) -> backup.Restored:
        done = backup.restore(repository, snapshot, folder)
        backup.finish()
        return done
