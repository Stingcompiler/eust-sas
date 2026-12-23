"""ما لا يُرى إلا بمعاملات تُثبَّت فعلاً: التزامن بخيوط (R7)، والرفض عند التثبيت (R1)، وختم القيد (R6).

كل اختبار في قاعدة مستقلة تُحذف بعده (`committed_db`)، فلا تنظيف يتجاوز حماية الجداول.
"""

import threading
import time as clock
from decimal import Decimal

import pytest
from django.core.management import call_command
from django.db import connection, connections, transaction
from django.db.utils import DatabaseError, IntegrityError
from django.test.utils import CaptureQueriesContext

from accounts import fiscal_service
from core import time
from core.invariants import check_all
from core.roles import Role
from ledger import balances
from ledger.models import JournalEntry, JournalLine, Sequence
from tests.factories import UserFactory, account, entry, plain_accounts


@pytest.fixture
def fm(committed_db):
    """مدير مالي ودفاتر مفتوحة، مثبَّتة في القاعدة المستقلة."""
    user = UserFactory(username="fm", role=Role.FINANCE_MANAGER)
    call_command("seed_chart", verbosity=0)
    fiscal_service.set_go_live(user, time.today().replace(month=1, day=1))
    return user


def test_R7_twenty_parallel_postings_take_twenty_numbers_without_duplicate_or_gap(fm):
    """20 ترحيلاً متوازياً بخيوط فعلية على PostgreSQL: لا رقم مكرر ولا فجوة."""
    workers = 20
    start = threading.Barrier(workers)
    numbers: list[int] = []
    errors: list[BaseException] = []

    def post_one(index: int) -> None:
        try:
            start.wait(timeout=30)
            made = entry(fm, [("54201", index + 1, 0), ("11102", 0, index + 1)])
            numbers.append(made.number)
        except BaseException as error:  # noqa: BLE001 - يُعاد رفعه في الخيط الرئيسي
            errors.append(error)
        finally:
            connections.close_all()

    threads = [threading.Thread(target=post_one, args=(index,)) for index in range(workers)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=120)
    assert not errors, errors
    assert sorted(numbers) == list(range(1, workers + 1))
    assert Sequence.objects.get().last_value == workers
    assert JournalEntry.objects.count() == workers
    assert balances.trial_balance().balanced
    assert balances.balance(account("54201")) == Decimal(sum(range(1, workers + 1)))
    assert check_all() == []


def test_R7_parallel_postings_with_failures_leave_no_gap(fm):
    """نصف الخيوط يُرفض قيده ونصفها يتراجع بعد أخذ الرقم: الأرقام الباقية متصلة."""
    workers = 18
    start = threading.Barrier(workers)
    numbers: list[int] = []
    errors: list[BaseException] = []

    class Abort(Exception):
        pass

    def post_one(index: int) -> None:
        try:
            start.wait(timeout=30)
            if index % 3 == 0:
                made = entry(fm, [("54201", 10, 0), ("11102", 0, 10)])
                numbers.append(made.number)
            elif index % 3 == 1:
                with pytest.raises(Exception, match="غير متوازن"):
                    entry(fm, [("54201", 10, 0), ("11102", 0, 9)])
            else:
                with pytest.raises(Abort), transaction.atomic():
                    entry(fm, [("54201", 10, 0), ("11102", 0, 10)])
                    raise Abort
        except BaseException as error:  # noqa: BLE001 - يُعاد رفعه في الخيط الرئيسي
            errors.append(error)
        finally:
            connections.close_all()

    threads = [threading.Thread(target=post_one, args=(index,)) for index in range(workers)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=120)
    assert not errors, errors
    assert sorted(numbers) == list(range(1, workers // 3 + 1))
    assert check_all() == []


def _raw_entry(fm, number: int) -> JournalEntry:
    today = time.today()
    period = fiscal_service.open_years().get().periods.get(month=today.month)
    return JournalEntry.objects.create(
        fiscal_year=period.fiscal_year,
        period=period,
        number=number,
        date=today,
        description="قيد خام",
        source="JOURNAL",
        posted_by=fm,
        posted_at=time.now(),
    )


def test_R1_unbalanced_entry_is_rejected_when_its_transaction_commits(fm):
    """قيد غير متوازن يتجاوز post_entry(): يُقبل إدخاله، ويُرفض تثبيت معاملته."""
    with pytest.raises(IntegrityError) as error, transaction.atomic():
        made = _raw_entry(fm, 1)
        JournalLine.objects.create(
            entry=made, line_no=1, date=made.date, account=account("54201"), debit=100
        )
        JournalLine.objects.create(
            entry=made, line_no=2, date=made.date, account=account("11102"), credit=60
        )
        # داخل المعاملة القيد موجود: الفحص مؤجَّل إلى التثبيت.
        assert JournalEntry.objects.filter(pk=made.pk).exists()
    assert "R1" in str(error.value)
    assert not JournalEntry.objects.exists() and not JournalLine.objects.exists()
    # قيد بلا سطور يُرفض كذلك (R53).
    with pytest.raises(IntegrityError) as error, transaction.atomic():
        _raw_entry(fm, 1)
    assert "R53" in str(error.value)
    assert not JournalEntry.objects.exists()
    assert check_all() == []


def test_R6_committed_entry_takes_no_more_lines_and_no_change(fm):
    made = entry(fm, [("54201", 100, 0), ("11102", 0, 100)])
    extra = [
        {"line_no": 3, "account": account("54201"), "debit": 5},
        {"line_no": 4, "account": account("11102"), "credit": 5},
    ]
    # حتى سطران متوازنان لا يُضافان إلى قيد ثُبّت.
    with pytest.raises(DatabaseError) as error, transaction.atomic():
        for fields in extra:
            JournalLine.objects.create(entry=made, date=made.date, **fields)
    assert "R6" in str(error.value)
    with pytest.raises(DatabaseError), transaction.atomic():
        JournalEntry.objects.filter(pk=made.pk).update(description="معدَّل")
    with pytest.raises(DatabaseError), transaction.atomic():
        made.lines.all().delete()
    stored = JournalEntry.objects.get(pk=made.pk)
    assert stored.description == "قيد اختبار" and stored.lines.count() == 2
    assert balances.balance(account("54201")) == Decimal("100.00")
    assert check_all() == []


# ---------- الأداء (القسم 22) ----------


def _slowest_plan(queries: list[dict]) -> str:
    """خطة أبطأ استعلام كما نفّذتها قاعدة البيانات: تُقرأ في رسالة الفشل، فلا يُخمَّن سببه."""
    slowest = max(queries, key=lambda query: float(query["time"]))
    with connection.cursor() as cursor:
        cursor.execute("EXPLAIN (ANALYZE, BUFFERS) " + slowest["sql"])
        return "\n".join(row[0] for row in cursor.fetchall())


def test_trial_balance_and_ledger_take_under_two_seconds_on_100_000_lines(fm):
    """ميزان المراجعة ودفتر الأستاذ في أقل من ثانيتين على 100,000 سطر قيد.

    السطور مثبَّتة وإحصاءاتها مجموعة بدور المالك، كما يكون الجدول في التشغيل. دور التشغيل لا يملك
    الجداول، فـ ANALYZE منه يُتخطى بتحذير، وخطة استعلام بلا إحصاءات تخمين يتبدل من جهاز إلى آخر.
    """
    made = entry(fm, [("54201", 1, 0), ("11102", 0, 1)])
    bank = account("11102")
    accounts = [target.pk for target in plain_accounts() if target.pk != bank.pk][:40]
    # القيد يُختم عند تثبيته (R6): القيود وسطورها في معاملة واحدة.
    with transaction.atomic(), connection.cursor() as cursor:
        # 1000 قيد خام متوازن، في كل منها 50 سطراً مديناً و50 دائناً: ربعها على البنك.
        cursor.execute(
            """
            INSERT INTO ledger_journalentry
                (fiscal_year_id, period_id, number, date, description, source, posted_by_id,
                 posted_at, created_at, updated_at)
            SELECT %s, %s, n + 1, %s, 'قيد أداء', 'JOURNAL', %s, now(), now(), now()
            FROM generate_series(1, 1000) AS n
            """,
            [made.fiscal_year_id, made.period_id, made.date, fm.pk],
        )
        cursor.execute(
            """
            INSERT INTO ledger_journalline
                (entry_id, line_no, date, account_id, debit, credit, description,
                 created_at, updated_at)
            SELECT e.id, k, e.date,
                   CASE WHEN k %% 4 = 0 THEN %s ELSE (%s::bigint[])[1 + (e.number + k) %% %s] END,
                   CASE WHEN k %% 2 = 1 THEN 10 + k ELSE 0 END,
                   CASE WHEN k %% 2 = 0 THEN 9 + k ELSE 0 END,
                   '', now(), now()
            FROM ledger_journalentry e CROSS JOIN generate_series(1, 100) AS k
            WHERE e.number > 1
            """,
            [bank.pk, accounts, len(accounts)],
        )
    assert JournalLine.objects.count() == 100_002
    with connections["owner"].cursor() as cursor:
        cursor.execute("ANALYZE")
        cursor.execute("SELECT reltuples FROM pg_class WHERE oid = 'ledger_journalline'::regclass")
        assert cursor.fetchone()[0] > 90_000

    year_start, today = time.today().replace(month=1, day=1), time.today()
    with CaptureQueriesContext(connection) as trial_queries:
        started = clock.perf_counter()
        trial = balances.trial_balance(date_from=year_start, date_to=today, level=4)
        trial_seconds = clock.perf_counter() - started
    assert trial.balanced

    with CaptureQueriesContext(connection) as ledger_queries:
        started = clock.perf_counter()
        ledger = balances.statement(
            bank, date_from=year_start, date_to=today, offset=24_000, limit=200
        )
        ledger_seconds = clock.perf_counter() - started
    assert ledger.count == 25_001 and len(ledger.lines) == 200
    assert trial_seconds < 2, (trial_seconds, _slowest_plan(trial_queries.captured_queries))
    assert ledger_seconds < 2, (ledger_seconds, _slowest_plan(ledger_queries.captured_queries))
    print(f"ميزان المراجعة {trial_seconds:.3f}s، دفتر الأستاذ {ledger_seconds:.3f}s")
