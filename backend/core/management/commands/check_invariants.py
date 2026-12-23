from django.core.management.base import BaseCommand, CommandError

from core.invariants import CHECKS, check_all


class Command(BaseCommand):
    help = "يفحص ثوابت القسم 22.1 ويعيد ما انكسر (R61)."

    def add_arguments(self, parser):
        parser.add_argument("--database", default="default")

    def handle(self, *args, **options):
        violations = check_all(options["database"])
        if violations:
            for item in violations:
                self.stderr.write(f"{item.invariant} {item.subject}: {item.message}")
            raise CommandError(f"{len(violations)} ثابت مكسور.")
        self.stdout.write(f"الثوابت سليمة: {', '.join(sorted(CHECKS))}.")
