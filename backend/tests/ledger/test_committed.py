"""ما لا يُرى إلا بمعاملات تُثبَّت فعلاً: التزامن بخيوط (R7)، والرفض عند التثبيت (R1)، وختم القيد (R6).

كل اختبار في قاعدة مستقلة تُحذف بعده (`committed_db`)، فلا تنظيف يتجاوز حماية الجداول.
"""

import threading
from decimal import Decimal

import pytest
from django.core.management import call_command
from django.db import connection, connections, transaction
from django.db.utils import DatabaseError, IntegrityError

from accounts import fiscal_service
from core import time
from core.invariants import check_all
from core.roles import Role
from ledger import balances, services
from ledger.models import JournalEntry, JournalLine, Sequence
from tests import timing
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


def test_trial_balance_and_ledger_take_under_two_seconds_on_100_000_lines(fm):
    """ميزان المراجعة ودفتر الأستاذ في أقل من ثانيتين على 100,000 سطر قيد (tests/timing.py)."""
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
    timing.analyze()

    year_start, today = time.today().replace(month=1, day=1), time.today()
    with timing.under(2, "ميزان المراجعة") as trial_time:
        trial = balances.trial_balance(date_from=year_start, date_to=today, level=4)
    assert trial.balanced
    with timing.under(2, "دفتر الأستاذ") as ledger_time:
        ledger = balances.statement(
            bank, date_from=year_start, date_to=today, offset=24_000, limit=200
        )
    assert ledger.count == 25_001 and len(ledger.lines) == 200
    print(f"ميزان المراجعة {trial_time.seconds:.3f}s، دفتر الأستاذ {ledger_time.seconds:.3f}s")


def test_q291_opening_reversal_and_the_right_entry_commit_together_through_the_guards(fm):
    """تصحيح الأرصدة الافتتاحية (QUESTIONS 291): قيد العكس والقيد الصحيح يثبتان في معاملة واحدة،
    وحماية الجداول تقبلهما. وما فشل بعد قيد العكس لا يترك منه شيئاً."""
    date = time.today().replace(month=1, day=1)
    original = entry(fm, [("11104", 900, 0), ("31101", 0, 900)], source="OPENING", date=date)
    right = [("11104", 700, 0), ("11101", 50, 0), ("31101", 0, 750)]

    with pytest.raises(RuntimeError), transaction.atomic():
        services.reverse_opening(original, description="عكس لتصحيحه", posted_by=fm)
        raise RuntimeError("تعذر القيد الصحيح")
    assert JournalEntry.objects.count() == 1
    assert balances.balance(account("11104")) == Decimal("900")

    with transaction.atomic():
        counter = services.reverse_opening(original, description="عكس لتصحيحه", posted_by=fm)
        correct = entry(fm, right, source="OPENING", date=date)
    assert (counter.reverses_id, correct.reverses_id) == (original.pk, None)
    assert [item.number for item in JournalEntry.objects.order_by("number")] == [1, 2, 3]
    assert balances.balance(account("11104")) == Decimal("700")
    assert balances.balance(account("31101")) == Decimal("750")
    assert balances.trial_balance().balanced
    assert check_all() == []
