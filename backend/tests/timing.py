"""قياس الأداء (القسم 22) كما يكون في التشغيل: سطور مثبَّتة في `committed_db`، وإحصاءات بدور المالك.

دور التشغيل لا يملك الجداول، فـ ANALYZE منه يُتخطى بتحذير، وخطة استعلام بلا إحصاءات تخمين يتبدل
من جهاز إلى آخر. وعند تجاوز الحد تُذكر خطة أبطأ استعلام كما نُفّذت، فلا يُخمَّن السبب.
"""

import time as clock
from contextlib import contextmanager
from types import SimpleNamespace

import pytest
from django.db import connection, connections
from django.test.utils import CaptureQueriesContext


def analyze() -> None:
    """إحصاءات الجداول كلها بدور المالك، بعد تثبيت بيانات الاختبار."""
    with connections["owner"].cursor() as cursor:
        cursor.execute("ANALYZE")


def _slowest_plan(queries: list[dict]) -> str:
    slowest = max(queries, key=lambda query: float(query["time"]))
    with connection.cursor() as cursor:
        cursor.execute("EXPLAIN (ANALYZE, BUFFERS) " + slowest["sql"])
        return "\n".join(row[0] for row in cursor.fetchall())


@contextmanager
def under(limit: float, what: str):
    """ما بداخله ينتهي في أقل من `limit` ثانية. الزمن في `.seconds` بعد الخروج."""
    measured = SimpleNamespace(seconds=None)
    with CaptureQueriesContext(connection) as queries:
        started = clock.perf_counter()
        yield measured
        measured.seconds = clock.perf_counter() - started
    if measured.seconds >= limit:
        plan = _slowest_plan(queries.captured_queries) if queries.captured_queries else ""
        pytest.fail(f"{what}: {measured.seconds:.3f}s، والحد {limit}s.\n{plan}")
