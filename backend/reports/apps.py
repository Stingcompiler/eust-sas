from django.apps import AppConfig


class ReportsConfig(AppConfig):
    name = "reports"

    def ready(self) -> None:
        # كل وحدة تسجّل تقاريرها عند استيرادها، وترتيبها هنا ترتيبها في القائمة.
        from reports import (  # noqa: F401
            books,  # isort: skip
            budgeting,  # isort: skip
            people,  # isort: skip
            records,  # isort: skip
            statements,  # isort: skip
            treasury,  # isort: skip
        )
