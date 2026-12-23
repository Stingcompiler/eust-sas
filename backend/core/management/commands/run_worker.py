import signal
import socket
import time as clock

from django.core.management.base import BaseCommand

from core import jobs, system_status


class Command(BaseCommand):
    help = "العامل الوحيد للمهام الخلفية: يسحب من جدول Job."

    def add_arguments(self, parser):
        parser.add_argument("--once", action="store_true", help="دورة واحدة ثم خروج.")
        parser.add_argument("--idle-sleep", type=float, default=2.0)
        parser.add_argument("--name", default=socket.gethostname())

    def handle(self, *args, **options):
        self._stop = False
        signal.signal(signal.SIGTERM, self._request_stop)
        signal.signal(signal.SIGINT, self._request_stop)
        name = options["name"]
        if options["once"]:
            jobs.run_once(name)
            return
        system_status.note_build()
        while not self._stop:
            worked = jobs.run_once(name)
            if not worked:
                clock.sleep(options["idle_sleep"])

    def _request_stop(self, *_):
        self._stop = True
