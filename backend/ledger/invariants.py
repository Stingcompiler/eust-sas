"""I1 وسلسلة القيود من I2 (القسم 22.1، R61). I2 كاملاً يُسجَّل في `vouchers.invariants`.

الفحص يقرأ الجداول كما هي ولا يثق بما منعه الكود أو المحفّزات: غايته أن يكشف ما تسلل رغمها.
"""

from django.db import connections

from core.invariants import Violation, invariant
from ledger import balances

_UNBALANCED = """
SELECT e.id, y.year, e.number,
       COALESCE(SUM(l.debit), 0) AS debit, COALESCE(SUM(l.credit), 0) AS credit
FROM ledger_journalentry e
JOIN accounts_fiscalyear y ON y.id = e.fiscal_year_id
LEFT JOIN ledger_journalline l ON l.entry_id = e.id
GROUP BY e.id, y.year, e.number
HAVING COALESCE(SUM(l.debit), 0) <> COALESCE(SUM(l.credit), 0) OR COUNT(l.id) = 0
ORDER BY y.year, e.number, e.id
"""

_SERIES = """
SELECT y.year, COUNT(e.id), MIN(e.number), MAX(e.number), COUNT(DISTINCT e.number)
FROM ledger_journalentry e
JOIN accounts_fiscalyear y ON y.id = e.fiscal_year_id
GROUP BY y.year
ORDER BY y.year
"""

_FIRST_MISSING = """
SELECT MIN(n) FROM generate_series(1, %s) AS n
WHERE NOT EXISTS (
    SELECT 1 FROM ledger_journalentry e
    JOIN accounts_fiscalyear y ON y.id = e.fiscal_year_id
    WHERE y.year = %s AND e.number = n
)
"""


@invariant("I1")
def entries_and_trial_balance_balanced(using: str) -> list[Violation]:
    """كل قيد متوازن، وميزان المراجعة متوازن على كل مستوى."""
    found = []
    with connections[using].cursor() as cursor:
        cursor.execute(_UNBALANCED)
        for entry_id, year, number, debit, credit in cursor.fetchall():
            found.append(
                Violation(
                    "I1",
                    f"JournalEntry#{entry_id}",
                    f"القيد {number} لسنة {year} غير متوازن: مدينه {debit} ودائنه {credit}.",
                )
            )
    for level in (1, 2, 3, 4):
        trial = balances.trial_balance(level=level, using=using)
        if not trial.balanced:
            found.append(
                Violation(
                    "I1",
                    f"TrialBalance@{level}",
                    f"ميزان المراجعة على المستوى {level} غير متوازن: "
                    f"مدينه {trial.closing.debit} ودائنه {trial.closing.credit}.",
                )
            )
    return found


def entry_numbers_contiguous(using: str) -> list[Violation]:
    """أرقام القيود في كل سنة متصلة من 1 بلا فجوة ولا تكرار، وسلسلتها تقف عند آخرها."""
    found = []
    with connections[using].cursor() as cursor:
        cursor.execute("SELECT key, last_value FROM ledger_sequence WHERE key LIKE %s", ["JE-%"])
        sequences = dict(cursor.fetchall())
        cursor.execute(_SERIES)
        series = cursor.fetchall()
        seen = set()
        for year, count, lowest, highest, distinct in series:
            key = f"JE-{year}"
            seen.add(key)
            if distinct != count:
                found.append(Violation("I2", key, f"رقم قيد مكرر في سنة {year}."))
            if lowest != 1 or highest != distinct:
                cursor.execute(_FIRST_MISSING, [highest, year])
                missing = cursor.fetchone()[0]
                found.append(
                    Violation(
                        "I2", key, f"فجوة في أرقام قيود سنة {year}: الرقم {missing} غير موجود."
                    )
                )
            if sequences.get(key) != highest:
                found.append(
                    Violation(
                        "I2",
                        key,
                        f"السلسلة تقف عند {sequences.get(key, 0)}، "
                        f"وآخر قيد في سنة {year} رقمه {highest}.",
                    )
                )
        for key, last_value in sorted(sequences.items()):
            if key not in seen and last_value != 0:
                found.append(
                    Violation("I2", key, f"السلسلة تقف عند {last_value} ولا قيد في سنتها.")
                )
    return found
