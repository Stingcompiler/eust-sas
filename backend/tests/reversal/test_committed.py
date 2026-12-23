"""R35 تحت التزامن: طلبا استرداد على السطر نفسه في اللحظة نفسها ينجح أحدهما ويُرفض الآخر.

في قاعدة مستقلة تُحذف بعد الاختبار (`committed_db`)، كما في `tests/budgets/test_committed.py`.
"""

import threading
from types import SimpleNamespace

import pytest
from django.core.management import call_command
from django.db import connections

from accounts import fiscal_service
from core import time
from core.errors import AppError
from core.invariants import check_all
from core.roles import Role
from tests.budgets.helpers import approved_budget
from tests.factories import UserFactory
from tests.reversal import helpers
from tests.vouchers.flow import paid_payment, row
from vouchers.models import (
    REVERSAL_OPEN,
    ReversalCase,
    ReversalLine,
    ReversalRequest,
    ReversalStatus,
)


@pytest.fixture
def people(committed_db):
    roles = {
        "dean": Role.DEAN,
        "vice": Role.VICE_DEAN,
        "fm": Role.FINANCE_MANAGER,
        "auditor": Role.INTERNAL_AUDITOR,
        "treasurer": Role.TREASURER,
        "clerk": Role.EXPENSE_CLERK,
        "clerk2": Role.EXPENSE_CLERK,
    }
    staff = SimpleNamespace(
        **{name: UserFactory(username=name, role=role) for name, role in roles.items()}
    )
    call_command("seed_deduction_rules", verbosity=0)
    fiscal_service.set_go_live(staff.fm, time.today().replace(month=1, day=1))
    approved_budget(staff)
    return staff


def _together(jobs) -> tuple[list[str], list[BaseException]]:
    start = threading.Barrier(len(jobs))
    outcomes: list[str] = []
    errors: list[BaseException] = []

    def run(job) -> None:
        try:
            start.wait(timeout=30)
            job()
            outcomes.append("OK")
        except AppError as error:
            outcomes.append(error.app_code)
        except BaseException as error:  # noqa: BLE001 - يُعاد رفعه في الخيط الرئيسي
            errors.append(error)
        finally:
            connections.close_all()

    threads = [threading.Thread(target=run, args=(job,)) for job in jobs]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=120)
    return outcomes, errors


def test_R35_two_recovery_requests_for_one_line_at_the_same_instant(people):
    voucher = paid_payment(people, [row("54201", 100000)])
    target = helpers.line_of(voucher, "54201")
    supplier_free = [(target, None)]

    outcomes, errors = _together(
        [
            lambda: helpers.ask(people.clerk, voucher, ReversalCase.RECOVERED, supplier_free),
            lambda: helpers.ask(people.clerk2, voucher, ReversalCase.RECOVERED, supplier_free),
        ]
    )
    assert not errors, errors
    assert sorted(outcomes) == ["OK", "REVERSAL_PENDING"]
    (request,) = ReversalRequest.objects.all()
    assert ReversalLine.objects.filter(request__status__in=REVERSAL_OPEN).count() == 1

    # وموافقتان متزامنتان على الطلب نفسه: واحدة تمر، والأخرى تجد حالته تغيّرت.
    outcomes, errors = _together(
        [
            lambda: helpers.reversal.approve(people.fm, request.pk, version=request.version)
            for _ in range(2)
        ]
    )
    assert not errors, errors
    assert sorted(outcomes) == ["OK", "REVERSAL_CHANGED"]
    request.refresh_from_db()
    assert request.status == ReversalStatus.FM_APPROVED
    request = helpers.reversal.approve(people.auditor, request.pk, version=request.version)
    # واستلامان متزامنان للنقد: قيد عكسي واحد.
    outcomes, errors = _together(
        [
            lambda: helpers.reversal.receive(people.treasurer, request.pk, version=request.version)
            for _ in range(2)
        ]
    )
    assert not errors, errors
    assert sorted(outcomes) == ["OK", "REVERSAL_CHANGED"]
    target.refresh_from_db()
    assert target.recovered_amount == target.amount
    assert check_all() == []
