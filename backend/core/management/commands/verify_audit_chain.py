from django.core.management.base import BaseCommand, CommandError

from core.audit import verify_chain


class Command(BaseCommand):
    help = "يتحقق من سلسلة بصمات سجل التدقيق (R15)."

    def add_arguments(self, parser):
        parser.add_argument("--database", default="default")

    def handle(self, *args, **options):
        breaks = verify_chain(using=options["database"])
        if breaks:
            for item in breaks:
                self.stderr.write(f"سجل {item.log_id}: {item.reason}")
            raise CommandError(f"سلسلة التدقيق مكسورة في {len(breaks)} موضع.")
        self.stdout.write("سلسلة التدقيق سليمة.")
