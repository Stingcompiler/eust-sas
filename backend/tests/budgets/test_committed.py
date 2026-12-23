"""ما لا يُرى إلا بمعاملات تُثبَّت فعلاً: موافقتان في اللحظة نفسها على بند لا يتسع إلا لواحدة (R47)،
وزمن تقرير الأداء على 100,000 سطر قيد (القسم 22).

في قاعدة مستقلة تُحذف بعد الاختبار (`committed_db`)، كما في `tests/ledger/test_committed.py`.
"""

import threading
from decimal import Decimal
from types import SimpleNamespace

import pytest
from django.core.management import call_command
from django.db import connection, connections, transaction

from accounts import fiscal_service
from accounts.models import Account
from budgets import reporting
from budgets.models import Commitment, CommitmentStatus
from core import time
from core.errors import AppError
from core.invariants import check_all
from core.roles import Role
from tests import timing
from tests.budgets.helpers import approved_budget, available, item
from tests.factories import UserFactory, account
from tests.vouchers.flow import advance, row, submitted_payment
from vouchers import services
from vouchers.models import Voucher, VoucherStatus
from workflow.paths import Action, Station

D = Decimal
PRINTS = "2-17"


@pytest.fixture
def people(committed_db):
    """أصحاب المناصب ودفاتر مفتوحة وشجرة كاملة، مثبَّتة في القاعدة المستقلة."""
    roles = {
        "dean": Role.DEAN,
        "vice": Role.VICE_DEAN,
        "fm": Role.FINANCE_MANAGER,
        "auditor": Role.INTERNAL_AUDITOR,
        "treasurer": Role.TREASURER,
        "clerk": Role.EXPENSE_CLERK,
    }
    staff = SimpleNamespace(
        **{name: UserFactory(username=name, role=role) for name, role in roles.items()}
    )
    call_command("seed_deduction_rules", verbosity=0)
    fiscal_service.set_go_live(staff.fm, time.today().replace(month=1, day=1))
    return staff


def test_R47_two_approvals_at_the_same_instant_reserve_only_once(people):
    """متاح 200,000 وسندان بـ 150,000 يوافق عليهما المراجع في اللحظة نفسها: حجز واحد ينجح."""
    approved_budget(people, {PRINTS: 200000})
    vouchers = [
        advance(
            people,
            submitted_payment(people.clerk, [row("54201", 150000)]),
            until=Station.INTERNAL_AUDITOR,
        )
        for _ in range(2)
    ]
    start = threading.Barrier(len(vouchers))
    outcomes: list[str] = []
    errors: list[BaseException] = []

    def approve_one(voucher: Voucher) -> None:
        try:
            start.wait(timeout=30)
            services.approve(people.auditor, voucher.pk, version=voucher.version)
            outcomes.append("APPROVED")
        except AppError as error:
            outcomes.append(error.app_code)
        except BaseException as error:  # noqa: BLE001 - يُعاد رفعه في الخيط الرئيسي
            errors.append(error)
        finally:
            connections.close_all()

    threads = [threading.Thread(target=approve_one, args=(voucher,)) for voucher in vouchers]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=120)
    assert not errors, errors
    assert sorted(outcomes) == ["APPROVED", "BUDGET_EXCEEDED"]

    statuses = sorted(Voucher.objects.values_list("status", flat=True))
    assert statuses == [VoucherStatus.ON_HOLD_BUDGET, VoucherStatus.READY_TO_PAY]
    # حجز واحد على البند، والسند الآخر عُلِّق وثبت تعليقه مع رفضه.
    live = Commitment.objects.filter(item=item(PRINTS), status=CommitmentStatus.ACTIVE)
    assert [row.amount for row in live] == [D("150000")]
    held = Voucher.objects.get(status=VoucherStatus.ON_HOLD_BUDGET)
    assert held.steps.filter(action=Action.HOLD).count() == 1
    assert not Commitment.objects.filter(voucher=held).exists()
    assert available(PRINTS) == D("50000")
    assert check_all() == []


# ---------- الأداء (القسم 22) ----------


def test_budget_performance_report_takes_under_two_seconds_on_100_000_lines(people):
    """تقرير أداء الموازنة في أقل من ثانيتين على 100,000 سطر قيد، نصفها على بنود الموازنة."""
    budget = approved_budget(people)
    today = time.today()
    period = budget.fiscal_year.periods.get(month=today.month)
    bank = account("11102")
    spending = list(
        Account.objects.filter(
            is_postable=True,
            is_active=True,
            budget_item__isnull=False,
            requires_payee=False,
            currency="",
            payroll_only=False,
        )
        .order_by("code")
        .values_list("pk", "budget_item_id")
    )
    accounts, items = [pk for pk, _ in spending], [item_id for _, item_id in spending]
    assert len(set(items)) > 20
    # القيد يُختم عند تثبيته (R6): القيود وسطورها في معاملة واحدة.
    with transaction.atomic(), connection.cursor() as cursor:
        # 1000 قيد خام متوازن: 50 سطراً مديناً على حسابات البنود، و50 دائناً على البنك.
        cursor.execute(
            """
            INSERT INTO ledger_journalentry
                (fiscal_year_id, period_id, number, date, description, source, posted_by_id,
                 posted_at, created_at, updated_at)
            SELECT %s, %s, n, %s, 'قيد أداء', 'JOURNAL', %s, now(), now(), now()
            FROM generate_series(1, 1000) AS n
            """,
            [budget.fiscal_year_id, period.pk, today, people.fm.pk],
        )
        cursor.execute(
            """
            INSERT INTO ledger_journalline
                (entry_id, line_no, date, account_id, budget_item_id, debit, credit, description,
                 created_at, updated_at)
            SELECT e.id, k, e.date,
                   CASE WHEN k %% 2 = 1 THEN (%s::bigint[])[1 + (e.number + k) %% %s] ELSE %s END,
                   CASE WHEN k %% 2 = 1 THEN (%s::bigint[])[1 + (e.number + k) %% %s] END,
                   CASE WHEN k %% 2 = 1 THEN 10 + k ELSE 0 END,
                   CASE WHEN k %% 2 = 0 THEN 9 + k ELSE 0 END,
                   '', now(), now()
            FROM ledger_journalentry e CROSS JOIN generate_series(1, 100) AS k
            """,
            [accounts, len(accounts), bank.pk, items, len(items)],
        )
    timing.analyze()

    with timing.under(2, "تقرير أداء الموازنة") as year_time:
        report = reporting.performance(budget)
    # 1000 قيد، في كل منها مدين مجموعه 3,000 على البنود.
    assert report["items_total"]["actual"] == D("3000000")
    assert sum(
        1 for c in report["chapters"] for s in c["sections"] for r in s["items"] if r["actual"]
    ) == len(set(items))
    with timing.under(2, "تقرير أداء الموازنة لشهر") as month_time:
        month = reporting.performance(budget, month=today.month)
    assert month["items_total"]["actual"] == D("3000000")
    print(f"أداء الموازنة: السنة {year_time.seconds:.3f}s، الشهر {month_time.seconds:.3f}s")
