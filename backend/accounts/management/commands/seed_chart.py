from django.core.management.base import BaseCommand

from accounts.seeding import seed_chart
from budgets.seeding import seed_template


class Command(BaseCommand):
    help = "يزرع شجرة الحسابات الأولية وربطها بالبنود (القسمان 5 و6). يُعاد بلا ضرر."

    def handle(self, *args, **options):
        # الربط يحتاج البنود، فيُزرع القالب قبل الشجرة أياً كان ترتيب الأوامر.
        seed_template()
        self.stdout.write(f"شجرة الحسابات: أُضيف {seed_chart()} حساباً.")
