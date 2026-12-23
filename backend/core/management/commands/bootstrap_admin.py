import getpass

from django.core.management.base import BaseCommand, CommandError

from core import user_service
from core.errors import AppError


class Command(BaseCommand):
    help = "ينشئ أول مدير نظام. يُشغَّل مرة واحدة على الخادم، وكلمة المرور تُسأل ولا تُكتب في الأمر."

    def add_arguments(self, parser):
        parser.add_argument("--username", required=True)
        parser.add_argument("--full-name", required=True)

    def handle(self, *args, **options):
        password = getpass.getpass("كلمة المرور المؤقتة: ")
        if password != getpass.getpass("أعدها: "):
            raise CommandError("الكلمتان لا تتطابقان.")
        try:
            user = user_service.bootstrap_admin(
                username=options["username"], full_name=options["full_name"], password=password
            )
        except AppError as error:
            detail = " ".join(m for msgs in error.fields.values() for m in msgs)
            raise CommandError(f"{error.message} {detail}".strip()) from error
        self.stdout.write(f"أُنشئ مدير النظام {user.username}. سيُطلب منه تغيير كلمة المرور.")
