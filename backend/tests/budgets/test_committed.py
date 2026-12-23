"""ما لا يُرى إلا بمعاملات تُثبَّت فعلاً: موافقتان في اللحظة نفسها على بند لا يتسع إلا لواحدة (R47).

في قاعدة مستقلة تُحذف بعد الاختبار (`committed_db`)، كما في `tests/ledger/test_committed.py`.
"""

import threading
from decimal import Decimal
from types import SimpleNamespace

import pytest
from django.core.management import call_command
from django.db import connections

from accounts import fiscal_service
from budgets.models import Commitment, CommitmentStatus
from core import time
from core.errors import AppError
from core.invariants import check_all
from core.roles import Role
from tests.budgets.helpers import approved_budget, available, item
from tests.factories import UserFactory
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
