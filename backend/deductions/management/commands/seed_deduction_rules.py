from django.core.management.base import BaseCommand

from accounts.seeding import seed_chart
from budgets.seeding import seed_template
from deductions.seeding import seed_rules


class Command(BaseCommand):
    help = "يزرع قواعد الاستقطاع بقيمها المقررة (القسم 9.1). يُعاد بلا ضرر."

    def handle(self, *args, **options):
        # حسابات الالتزام والمصروف من الشجرة، فتُزرع قبلها أياً كان ترتيب الأوامر.
        seed_template()
        seed_chart()
        self.stdout.write(f"قواعد الاستقطاع: أُضيف {seed_rules()} قاعدة.")
