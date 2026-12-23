"""الأرصدة ودفتر الأستاذ وميزان المراجعة: R8، وقبول المرحلة 3 (500 قيد عشوائي متوازن)."""

import datetime
import random
import time as clock
from decimal import Decimal

import pytest
from django.db import connection, transaction
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from accounts.models import Account, AccountKind, Payee
from core import time
from ledger import balances
from ledger.models import JournalEntry, JournalLine, Sequence
from tests.factories import account, entry, line

pytestmark = pytest.mark.django_db

D = Decimal


def year_start() -> datetime.date:
    return time.today().replace(month=1, day=1)


def random_entry(rng: random.Random, accounts: list[Account]) -> list[tuple]:
    """قيد متوازن بسطرين إلى ستة: مبالغ مدينة عشوائية، ودائن يقسم مجموعها."""
    debits = [D(rng.randint(1, 5_000_000)) / 100 for _ in range(rng.randint(1, 3))]
    total = sum(debits)
    cuts = sorted(D(rng.randint(1, int(total * 100) - 1)) / 100 for _ in range(rng.randint(0, 2)))
    credits = [b - a for a, b in zip([D(0), *cuts], [*cuts, total], strict=True) if b > a]
    lines = [(rng.choice(accounts), amount, 0) for amount in debits]
    lines += [(rng.choice(accounts), 0, amount) for amount in credits]
    return lines


def plain_accounts() -> list[Account]:
    """حسابات ترحيل نشطة لا يلزمها مستفيد ولا عملة ولا هي للمرتبات وحدها.

    حساب الاحتياطي 31103 خارجها: لا يتحرك إلا بقيود الاحتياط، ورصيده يطابق متاحه (I4).
    وحسابات الأصول الثابتة كذلك: رصيدها يطابق بطاقاتها (I7)، والقيد المباشر بلا بطاقات.
    """
    return list(
        Account.objects.filter(
            is_postable=True, is_active=True, requires_payee=False, currency="", payroll_only=False
        )
        .exclude(code="31103")
        .exclude(kind=AccountKind.FIXED_ASSET)
        .order_by("code")
    )


# ---------- R8 ----------


def test_R8_no_stored_totals_anywhere():
    """لا حقل رصيد ولا مجموع في أي جدول: القيد وسطوره وسلسلة الترقيم والحساب."""
    stored = {
        field.name
        for model in (JournalEntry, JournalLine, Sequence, Account, Payee)
        for field in model._meta.get_fields()
    }
    assert not {name for name in stored if "balance" in name.replace("normal_balance", "")}
    assert not {name for name in stored if "total" in name}


def test_R8_balances_are_aggregated_from_lines_at_the_moment_of_asking(books):
    bank, expense = account("11102"), account("54201")
    assert balances.balance(bank) == D("0.00")
    entry(books.fm, [(bank, 1000, 0), ("41101", 0, 1000)], source="RECEIPT")
    assert balances.balance(bank) == D("1000.00")
    entry(books.fm, [(expense, "250.25", 0), (bank, 0, "250.25")], source="PAYMENT")
    assert balances.balance(bank) == D("749.75")
    assert balances.balance(expense) == D("250.25")
    # حساب دائن الطبيعة: رصيده موجب في الدائن.
    assert balances.balance(account("41101")) == D("1000.00")
    # رصيد سالب يخالف الطبيعة: صرف أكثر مما في الخزينة.
    entry(books.fm, [(expense, 50, 0), ("11101", 0, 50)], source="PAYMENT")
    assert balances.balance(account("11101")) == D("-50.00")


def test_R8_balance_as_of_a_date_and_per_payee(books):
    today = time.today()
    first, second = Payee.objects.bulk_create(
        [
            Payee(name="أمين أول", search_name="امين اول", kind="STAFF"),
            Payee(name="أمين ثانٍ", search_name="امين ثان", kind="STAFF"),
        ]
    )
    custody = account("11201")
    entry(books.fm, [line(custody, 500, 0, payee=first), ("11101", 0, 500)], date=year_start())
    entry(books.fm, [line(custody, 300, 0, payee=second), ("11101", 0, 300)], date=today)
    entry(books.fm, [("54201", 120, 0), line(custody, 0, 120, payee=first)], date=today)
    assert balances.balance(custody) == D("680.00")
    assert balances.balance(custody, payee=first) == D("380.00")
    assert balances.balance(custody, payee=second) == D("300.00")
    assert balances.payee_balances(custody) == {first.pk: D("380.00"), second.pk: D("300.00")}
    if today > year_start():
        before = today - datetime.timedelta(days=1)
        assert balances.balance(custody, as_of=before) == D("500.00")
        assert balances.payee_balances(custody, as_of=before) == {first.pk: D("500.00")}


def test_foreign_currency_account_has_a_currency_balance_and_a_book_balance(books):
    usd = account("11105")
    entry(
        books.fm,
        [line(usd, 6000, 0, fc_amount=D("10"), fx_rate=D("600")), ("21201", 0, 6000)],
        source="RECEIPT",
    )
    entry(
        books.fm,
        [line(usd, 2600, 0, fc_amount=D("4"), fx_rate=D("650")), ("21201", 0, 2600)],
        source="RECEIPT",
    )
    entry(
        books.fm,
        [("11102", 1900, 0), line(usd, 0, 1843, fc_amount=D("3"), fx_rate=D("633.333333"))]
        + [("21201", 0, 57)],
        source="FC_CONVERSION",
    )
    assert balances.fc_balance(usd) == D("11.00")
    assert balances.balance(usd) == D("6757.00")


# ---------- دفتر الأستاذ ----------


def test_statement_has_opening_running_and_closing_balances(books):
    today = time.today()
    bank = account("11102")
    entry(books.fm, [(bank, 1000, 0), ("41101", 0, 1000)], date=year_start(), source="RECEIPT")
    second = entry(books.fm, [("54201", 300, 0), (bank, 0, 300)], date=today, source="PAYMENT")
    third = entry(books.fm, [(bank, 50, 0), ("41101", 0, 50)], date=today, source="RECEIPT")
    whole = balances.statement(bank, date_from=year_start(), date_to=today)
    assert (whole.opening, whole.closing, whole.count) == (D("0.00"), D("750.00"), 3)
    assert (whole.movement.debit, whole.movement.credit) == (D("1050.00"), D("300.00"))
    assert [row.balance for row in whole.lines] == [D("1000.00"), D("700.00"), D("750.00")]
    assert [row.number for row in whole.lines] == [1, second.number, third.number]
    assert whole.lines[1].source == "PAYMENT" and whole.lines[1].credit == D("300.00")
    # الصفحة الثانية تحمل الرصيد المتحرك نفسه.
    page = balances.statement(bank, date_from=year_start(), date_to=today, offset=1, limit=1)
    assert [(row.number, row.balance) for row in page.lines] == [(second.number, D("700.00"))]
    assert (page.count, page.closing) == (3, D("750.00"))
    if today > year_start():
        late = balances.statement(bank, date_from=today, date_to=today)
        assert (late.opening, late.closing) == (D("1000.00"), D("750.00"))
        assert [row.balance for row in late.lines] == [D("700.00"), D("750.00")]


def test_statement_filters_by_payee_and_falls_back_to_the_entry_description(books):
    today = time.today()
    first = Payee.objects.create(name="أمين أول", search_name="امين اول", kind="STAFF")
    second = Payee.objects.create(name="أمين ثانٍ", search_name="امين ثان", kind="STAFF")
    custody = account("11201")
    entry(
        books.fm,
        [line(custody, 500, 0, payee=first, description="صرف عهدة"), ("11101", 0, 500)],
        description="قيد عهدة",
    )
    entry(books.fm, [line(custody, 300, 0, payee=second), ("11101", 0, 300)], description="ثانٍ")
    entry(books.fm, [("54201", 120, 0), line(custody, 0, 120, payee=first)], description="تسوية")
    mine = balances.statement(custody, date_from=year_start(), date_to=today, payee=first)
    assert [(row.description, row.payee_name, row.balance) for row in mine.lines] == [
        ("صرف عهدة", "أمين أول", D("500.00")),
        ("تسوية", "أمين أول", D("380.00")),
    ]
    assert mine.closing == D("380.00")


# ---------- ميزان المراجعة ----------


def test_trial_balance_columns_levels_and_abnormal_flag(books):
    today = time.today()
    entry(books.fm, [("11102", 1000, 0), ("41101", 0, 1000)], date=year_start(), source="RECEIPT")
    entry(books.fm, [("54201", 300, 0), ("11102", 0, 300)], date=today, source="PAYMENT")
    # صرف من خزينة فارغة: رصيدها دائن، مخالف لطبيعتها.
    entry(books.fm, [("54202", 40, 0), ("11101", 0, 40)], date=today, source="PAYMENT")
    trial = balances.trial_balance(date_to=today, level=4)
    rows = {row.account.code: row for row in trial.rows}
    assert set(rows) == {"11101", "11102", "41101", "54201", "54202"}
    assert (rows["11102"].closing.debit, rows["11102"].closing.credit) == (D("700.00"), D("0.00"))
    assert (rows["41101"].closing.debit, rows["41101"].closing.credit) == (D("0.00"), D("1000.00"))
    assert rows["11101"].closing.credit == D("40.00") and rows["11101"].abnormal
    assert not any(rows[code].abnormal for code in ("11102", "41101", "54201", "54202"))
    assert trial.balanced and trial.closing.debit == trial.closing.credit == D("1040.00")
    assert trial.movement.debit == trial.movement.credit == D("1340.00")
    # المستويات الأعلى: الحساب التجميعي صافي ما تحته، والميزان متوازن على كل مستوى.
    for level, codes in ((3, {"111", "411", "542"}), (2, {"11", "41", "54"}), (1, {"1", "4", "5"})):
        upper = balances.trial_balance(date_to=today, level=level)
        assert {row.account.code for row in upper.rows} == codes
        assert upper.balanced
    cash_group = {row.account.code: row for row in balances.trial_balance(level=3).rows}["111"]
    assert cash_group.closing.debit == D("660.00") and not cash_group.abnormal


def test_trial_balance_splits_opening_from_the_movement_of_the_range(books):
    today = time.today()
    if today == year_start():
        pytest.skip("يلزم يومان في السنة.")
    entry(books.fm, [("11102", 1000, 0), ("41101", 0, 1000)], date=year_start(), source="RECEIPT")
    entry(books.fm, [("54201", 300, 0), ("11102", 0, 300)], date=today, source="PAYMENT")
    trial = balances.trial_balance(date_from=today, date_to=today)
    rows = {row.account.code: row for row in trial.rows}
    bank = rows["11102"]
    assert (bank.opening.debit, bank.movement.credit, bank.closing.debit) == (
        D("1000.00"),
        D("300.00"),
        D("700.00"),
    )
    assert rows["41101"].opening.credit == D("1000.00") and rows["41101"].movement.credit == 0
    assert trial.opening.debit == trial.opening.credit == D("1000.00") and trial.balanced
    # ميزان أمس لا يرى حركة اليوم.
    yesterday = balances.trial_balance(date_to=today - datetime.timedelta(days=1))
    assert {row.account.code for row in yesterday.rows} == {"11102", "41101"}


def test_trial_balance_level_is_between_1_and_4(books):
    with pytest.raises(ValueError, match="1"):
        balances.trial_balance(level=5)


# ---------- قبول المرحلة: 500 قيد عشوائي ----------


def test_R1_five_hundred_random_balanced_entries_keep_the_books_balanced(books, invariants_hold):
    """500 قيد عشوائي متوازن، ثم ميزان مراجعة مدينه = دائنه، ورصيد كل حساب في الأستاذ = رصيده في الميزان."""
    rng = random.Random(20_500)
    accounts = plain_accounts()
    today = time.today()
    span = (today - year_start()).days
    expected: dict[int, Decimal] = {}
    for _ in range(500):
        lines = random_entry(rng, accounts)
        made = entry(
            books.fm, lines, date=year_start() + datetime.timedelta(days=rng.randint(0, span))
        )
        assert made is not None
        for target, debit, credit in lines:
            expected[target.pk] = expected.get(target.pk, D(0)) + D(debit) - D(credit)
    assert JournalEntry.objects.count() == 500
    numbers = list(JournalEntry.objects.order_by("number").values_list("number", flat=True))
    assert numbers == list(range(1, 501))

    trial = balances.trial_balance(date_from=year_start(), date_to=today, level=4)
    assert trial.balanced and trial.closing.debit == trial.closing.credit
    assert trial.movement.debit == trial.movement.credit
    assert trial.movement.debit == sum(JournalLine.objects.values_list("debit", flat=True), D(0))
    rows = {row.account.pk: row for row in trial.rows}
    assert set(rows) <= set(expected)
    for target in accounts:
        row = rows.get(target.pk)
        in_trial = row.closing_net if row else D(0)
        assert in_trial == expected.get(target.pk, D(0))
        # رصيد الحساب في الأستاذ = رصيده في الميزان.
        ledger = balances.statement(target, date_from=year_start(), date_to=today)
        assert ledger.closing == balances.natural(target.normal_balance, in_trial)
        assert ledger.closing == balances.balance(target, as_of=today)
        if ledger.lines:
            assert ledger.lines[-1].balance == ledger.closing
    for level in (1, 2, 3):
        upper = balances.trial_balance(date_from=year_start(), date_to=today, level=level)
        assert upper.balanced and upper.closing.debit == upper.closing.credit


@settings(
    max_examples=30,
    deadline=None,
    suppress_health_check=[HealthCheck.function_scoped_fixture],
)
@given(seed=st.integers(min_value=0, max_value=2**32), count=st.integers(min_value=1, max_value=12))
def test_R1_property_any_balanced_entries_give_a_balanced_trial_balance(books, seed, count):
    """خاصية (TOOLING 2.2): أي قيود متوازنة تترك الميزان متوازناً على كل مستوى، والثابت I1 سليماً."""
    from ledger.invariants import entries_and_trial_balance_balanced

    rng = random.Random(seed)
    accounts = plain_accounts()
    with transaction.atomic():
        for _ in range(count):
            entry(books.fm, random_entry(rng, accounts))
        for level in (1, 2, 3, 4):
            assert balances.trial_balance(level=level).balanced
        assert entries_and_trial_balance_balanced("default") == []
        transaction.set_rollback(True)


# ---------- الأداء (القسم 22) ----------


def test_trial_balance_and_ledger_take_under_two_seconds_on_100_000_lines(books):
    """ميزان المراجعة ودفتر الأستاذ في أقل من ثانيتين على 100,000 سطر قيد."""
    made = entry(books.fm, [("54201", 1, 0), ("11102", 0, 1)])
    fiscal_year, period = made.fiscal_year, made.period
    bank = account("11102")
    accounts = [target.pk for target in plain_accounts() if target.pk != bank.pk][:40]
    with connection.cursor() as cursor:
        # 1000 قيد خام متوازن، في كل منها 50 سطراً مديناً و50 دائناً: ربعها على البنك.
        cursor.execute(
            """
            INSERT INTO ledger_journalentry
                (fiscal_year_id, period_id, number, date, description, source, posted_by_id,
                 posted_at, created_at, updated_at)
            SELECT %s, %s, n + 1, %s, 'قيد أداء', 'JOURNAL', %s, now(), now(), now()
            FROM generate_series(1, 1000) AS n
            """,
            [fiscal_year.pk, period.pk, made.date, books.fm.pk],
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
        cursor.execute("ANALYZE ledger_journalline")
    assert JournalLine.objects.count() == 100_002

    started = clock.perf_counter()
    trial = balances.trial_balance(date_from=year_start(), date_to=time.today(), level=4)
    trial_seconds = clock.perf_counter() - started
    assert trial.balanced

    started = clock.perf_counter()
    ledger = balances.statement(
        bank, date_from=year_start(), date_to=time.today(), offset=24_000, limit=200
    )
    ledger_seconds = clock.perf_counter() - started
    assert ledger.count == 25_001 and len(ledger.lines) == 200
    assert trial_seconds < 2 and ledger_seconds < 2, (trial_seconds, ledger_seconds)
    print(f"ميزان المراجعة {trial_seconds:.3f}s، دفتر الأستاذ {ledger_seconds:.3f}s")
