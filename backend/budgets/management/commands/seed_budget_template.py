from django.core.management.base import BaseCommand

from budgets.seeding import seed_template


class Command(BaseCommand):
    help = "يزرع قالب الموازنة: الفصول والأقسام والبنود بلا مبالغ (القسم 6). يُعاد بلا ضرر."

    def handle(self, *args, **options):
        self.stdout.write(f"قالب الموازنة: أُضيف {seed_template()} بنداً.")
