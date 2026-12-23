from django.core.management.base import BaseCommand

from accounts.seeding import seed_chart
from budgets.seeding import seed_template
from payroll.seeding import seed_components


class Command(BaseCommand):
    help = "يزرع مكوّنات المرتب الثلاثة بحساباتها (القسم 4.7). يُعاد بلا ضرر."

    def handle(self, *args, **options):
        # حسابات المكوّنات من الشجرة، فتُزرع قبلها أياً كان ترتيب الأوامر.
        seed_template()
        seed_chart()
        self.stdout.write(f"مكوّنات المرتب: أُضيف {seed_components()} مكوّن.")
