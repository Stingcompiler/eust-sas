"""السلف وأقساطها (القسم 10.4، D42، I6)."""

import datetime
from decimal import Decimal

import pytest

from core import time
from core.invariants import check_all
from core.models import FinancialPolicy
from ledger import balances
from ledger.models import JournalEntry
from payroll import advances, present, runs, sources
from payroll.models import AdvanceInstallment, PayrollRun, StaffAdvance
from tests.factories import account
from tests.payroll.helpers import (
    advance_body,
    advance_voucher,
    document,
    give_advance,
    hire,
    month,
    nets,
    new_run,
    paid_run,
    ready,
    repay,
    repayment_row,
    schedule,
    settle_cash,
    submitted_run,
)
from tests.vouchers.flow import attach, entry_lines, payee, receipt, receipt_body, refused, row
from vouchers import opening, services
from vouchers.models import VoucherType

D = Decimal
pytestmark = pytest.mark.usefixtures("invariants_hold")


def _balance(employee) -> Decimal:
    return balances.balance(account("11301"), payee=employee.payee)


def _to_month(people, offset: int) -> None:
    people.clock.to(month(offset) + datetime.timedelta(days=4))


def _defer(people, installment, to, **fields):
    return advances.defer(
        people.payroll,
        installment.pk,
        to_month=to,
        reason=fields.get("reason", "ظرف طارئ للموظف"),
        attachment_id=fields.get("attachment", None) or document(people.payroll),
    )


def test_advance_of_100000_over_three_months_ends_at_zero(pair):
    loan = give_advance(pair, pair.ahmed, 100000, 3)
    # أصل الدين باسم الموظف، من الخزينة.
    assert entry_lines(loan.voucher) == [
        ("11301", D("100000"), D("0"), pair.ahmed.payee_id),
        ("11101", D("0"), D("100000"), None),
    ]
    assert schedule(loan) == [
        (1, D("33333.33"), "DUE"),
        (2, D("33333.33"), "DUE"),
        (3, D("33333.34"), "DUE"),
    ]
    left = [D("66666.67"), D("33333.34"), D("0")]
    for index, expected in enumerate(left):
        paid_run(pair)
        assert _balance(pair.ahmed) == expected == advances.outstanding(loan)
        assert check_all() == []
        if index < 2:
            _to_month(pair, 1)
    loan.refresh_from_db()
    assert loan.status == "SETTLED"
    # الشهر الرابع بلا قسط.
    _to_month(pair, 1)
    assert nets(new_run(pair))["أحمد عثمان"] == D("141999")


def test_advance_stamp_is_paid_by_the_employee_and_the_debt_stays_whole(pair):
    FinancialPolicy.objects.update(advance_stamp=True)
    loan = give_advance(pair, pair.ahmed, 100000, 3)
    assert [line[:3] for line in entry_lines(loan.voucher)] == [
        ("11301", D("100000"), D("0")),
        ("11101", D("0"), D("99999")),
        ("21105", D("0"), D("1")),
    ]
    assert sum(amount for _, amount, _ in schedule(loan)) == D("100000") == loan.amount


def test_advance_needs_an_employee_a_schedule_and_one_line(pair):
    stranger = payee(pair.clerk, "مورد")
    good = advance_body(pair.ahmed, 1000, 2, month())
    with refused("ADVANCE_NOT_EMPLOYEE"):
        services.create_voucher(pair.clerk, {**good, "lines": [row("11301", 1000, payee=stranger)]})
    with refused("ADVANCE_SINGLE_LINE"):
        services.create_voucher(
            pair.clerk,
            {
                **good,
                "lines": [
                    row("11301", 500, payee=pair.ahmed.payee),
                    row("11301", 500, payee=pair.sara.payee),
                ],
            },
        )
    with refused("ACCOUNT_NOT_ALLOWED"):
        services.create_voucher(pair.clerk, {**good, "lines": [row("54201", 1000)]})
    # أقل من قرش للقسط.
    with refused("INSTALLMENTS_TOO_MANY"):
        services.create_voucher(pair.clerk, advance_body(pair.ahmed, "0.05", 6, month()))
    # عدد الأقساط وشهرها يُكملان قبل الإرسال.
    for data, code in (
        (advance_body(pair.ahmed, 1000, None, month()), "INSTALLMENTS_REQUIRED"),
        (advance_body(pair.ahmed, 1000, 2, None), "FIRST_MONTH_REQUIRED"),
        (advance_body(pair.ahmed, 1000, 2, month(-1)), "FIRST_MONTH_INVALID"),
    ):
        voucher = services.create_voucher(pair.clerk, data)
        attach(pair.clerk, voucher)
        with refused(code):
            services.submit(pair.clerk, voucher.pk)
    assert not StaffAdvance.objects.exists()


def test_advance_ceiling_follows_the_policy_and_does_not_tell_the_salary(pair):
    FinancialPolicy.objects.update(advance_max_months=2)
    assert give_advance(pair, pair.ahmed, 300000, 3).amount == D("300000")
    with refused("ADVANCE_CEILING") as caught:
        services.create_voucher(pair.clerk, advance_body(pair.ahmed, "300000.01", 3, month()))
    error = caught.value
    assert "150" not in error.message and "300" not in error.message
    assert error.details == {"months": 2, "line": 1}


# ---------- السداد المباشر (D42) ----------


def test_full_repayment_settles_the_advance_and_nothing_is_deducted_later(pair):
    loan = give_advance(pair, pair.ahmed, 40000, 2)
    voucher = repay(pair, loan, 40000)
    assert entry_lines(voucher)[1] == ("11301", D("0"), D("40000"), pair.ahmed.payee_id)
    loan.refresh_from_db()
    assert (loan.status, _balance(pair.ahmed)) == ("SETTLED", D("0"))
    assert schedule(loan) == [(1, D("0"), "REPAID"), (2, D("0"), "REPAID")]
    assert nets(paid_run(pair))["أحمد عثمان"] == D("141999")
    _to_month(pair, 1)
    assert nets(paid_run(pair))["أحمد عثمان"] == D("141999")


def test_partial_repayment_shortens_the_schedule_from_its_end(pair):
    loan = give_advance(pair, pair.ahmed, 40000, 2)
    repay(pair, loan, 15000)
    assert schedule(loan) == [(1, D("20000"), "DUE"), (2, D("5000"), "DUE")]
    assert _balance(pair.ahmed) == D("25000") == advances.outstanding(loan)
    # يُغطّي القسط الأخير كله وبعض الأول.
    repay(pair, loan, 6000)
    assert schedule(loan) == [(1, D("19000"), "DUE"), (2, D("0"), "REPAID")]
    assert nets(paid_run(pair))["أحمد عثمان"] == D("122999")
    loan.refresh_from_db()
    assert (loan.status, _balance(pair.ahmed)) == ("SETTLED", D("0"))


def test_repayment_over_the_advance_balance_or_without_its_advance_is_refused(pair):
    loan = give_advance(pair, pair.ahmed, 40000, 2)
    other = give_advance(pair, pair.ahmed, 10000, 1)
    # رصيد الموظف 50,000، والحد رصيد السلفة المختارة وحدها.
    with refused("BALANCE_EXCEEDED") as caught:
        services.create_voucher(pair.revenue, receipt_body([repayment_row(loan, "40000.01")]))
    assert caught.value.details["balance"] == "40000.00"
    with refused("BALANCE_EXCEEDED"):
        services.create_voucher(
            pair.revenue, receipt_body([repayment_row(loan, 30000), repayment_row(loan, 10001)])
        )
    give_advance(pair, pair.sara, 100, 1)
    with refused("STAFF_ADVANCE_MISMATCH"):
        services.create_voucher(
            pair.revenue,
            receipt_body([row("11301", 100, payee=pair.sara.payee, staff_advance=loan.pk)]),
        )
    with refused("STAFF_ADVANCE_NOT_ALLOWED"):
        services.create_voucher(
            pair.revenue, receipt_body([row("41101", 100, staff_advance=loan.pk)])
        )
    draft = services.create_voucher(
        pair.revenue, receipt_body([row("11301", 100, payee=pair.ahmed.payee)])
    )
    with refused("STAFF_ADVANCE_REQUIRED"):
        services.submit(pair.revenue, draft.pk)
    # سلفتان في سند واحد: كل سطر يسدد سلفته.
    receipt(pair, [repayment_row(loan, 5000), repayment_row(other, 10000)])
    assert (advances.outstanding(loan), advances.outstanding(other)) == (D("35000"), D("0"))


def test_repayment_after_generation_makes_the_run_stale_until_regenerated(pair):
    loan = give_advance(pair, pair.ahmed, 40000, 2)
    run = submitted_run(pair)
    assert nets(run)["أحمد عثمان"] == D("121999")
    voucher = ready(pair, run)
    repay(pair, loan, 40000)
    assert sources.is_stale(PayrollRun.objects.get(pk=run.pk))
    assert present.run_summary(PayrollRun.objects.get(pk=run.pk))["stale"] is True
    with refused("PAYROLL_STALE", 409):
        services.pay(pair.treasurer, voucher.pk, version=voucher.version)
    services.return_voucher(pair.treasurer, voucher.pk, reason="سدد الموظف سلفته", version=1)
    runs.regenerate(pair.payroll, run.pk)
    run.voucher = services.submit(pair.payroll, voucher.pk)
    assert nets(run)["أحمد عثمان"] == D("141999")
    voucher = ready(pair, run)
    services.pay(pair.treasurer, voucher.pk, version=2)
    assert _balance(pair.ahmed) == D("0")


def test_repayment_of_the_last_installment_leaves_this_month_run_valid(pair):
    """سداد 15,000 يمس القسط الأخير وحده، فكشف الشهر الحالي على حاله."""
    loan = give_advance(pair, pair.ahmed, 40000, 2)
    run = submitted_run(pair)
    repay(pair, loan, 15000)
    voucher = ready(pair, run)
    services.pay(pair.treasurer, voucher.pk, version=1)
    assert schedule(loan) == [(1, D("20000"), "DEDUCTED"), (2, D("5000"), "DUE")]


# ---------- التأجيل ----------


def test_deferred_installment_moves_to_its_new_month_and_is_shown_to_the_stations(pair):
    loan = give_advance(pair, pair.ahmed, 40000, 2)
    run = new_run(pair)
    first = loan.schedule.get(number=1)
    _defer(pair, first, month(2))
    with refused("PAYROLL_STALE", 409):
        services.submit(pair.payroll, run.voucher_id)
    runs.regenerate(pair.payroll, run.pk)
    assert nets(run)["أحمد عثمان"] == D("141999")
    detail = present.run_detail(pair.auditor, run)
    assert [(r["number"], r["deferred_to"], r["defer_reason"]) for r in detail["deferred"]] == [
        (1, month(2), "ظرف طارئ للموظف")
    ]
    assert _balance(pair.ahmed) == D("40000") == advances.outstanding(loan)
    run.voucher = services.submit(pair.payroll, run.voucher_id)
    voucher = ready(pair, run)
    services.pay(pair.treasurer, voucher.pk, version=1)
    _to_month(pair, 1)
    assert nets(paid_run(pair))["أحمد عثمان"] == D("121999")
    _to_month(pair, 1)
    assert nets(paid_run(pair))["أحمد عثمان"] == D("121999")
    loan.refresh_from_db()
    assert loan.status == "SETTLED"


def test_deferral_needs_the_clerk_a_reason_a_document_and_a_later_month(pair):
    loan = give_advance(pair, pair.ahmed, 40000, 2)
    first = loan.schedule.get(number=1)
    for user in (pair.vice, pair.fm, pair.clerk, pair.admin):
        with refused("PERMISSION_DENIED", 403):
            advances.defer(user, first.pk, to_month=month(1), reason="سبب", attachment_id=None)
    with refused("ATTACHMENT_REQUIRED"):
        advances.defer(
            pair.payroll, first.pk, to_month=month(1), reason="سبب مكتوب", attachment_id=None
        )
    with refused("DEFER_REASON_REQUIRED"):
        _defer(pair, first, month(1), reason=" لا ")
    with refused("DEFER_MONTH_INVALID"):
        _defer(pair, first, month())
    paid_run(pair)
    with refused("INSTALLMENT_CLOSED", 409):
        _defer(pair, first, month(1))


# ---------- السلف الافتتاحية ----------


def _opening_rows(employee, amount, *slots):
    return [
        {"account": account("11104").pk, "amount": D("5000000")},
        {
            "account": account("11301").pk,
            "amount": D(amount),
            "payee": employee.payee_id,
            "schedule": [{"month": on, "amount": D(value)} for on, value in slots],
        },
    ]


def test_opening_advance_enters_its_months_without_a_payment_voucher(pair):
    # الأقساط من شهر الاختبار: موعدها لا يسبق بدء التشغيل.
    rows = _opening_rows(pair.ahmed, 40000, (month(), 25000), (month(1), 15000))
    voucher = opening.save(pair.fm, rows)
    assert not StaffAdvance.objects.exists()
    voucher = services.submit(pair.fm, voucher.pk)
    services.confirm(pair.auditor, voucher.pk, version=1)
    loan = StaffAdvance.objects.get()
    assert (loan.opening, loan.voucher, loan.amount) == (True, None, D("40000"))
    assert schedule(loan) == [(1, D("25000"), "DUE"), (2, D("15000"), "DUE")]
    assert not JournalEntry.objects.filter(source="ADVANCE").exists()
    assert _balance(pair.ahmed) == D("40000")
    assert nets(paid_run(pair))["أحمد عثمان"] == D("116999")
    _to_month(pair, 1)
    assert nets(paid_run(pair))["أحمد عثمان"] == D("126999")
    assert _balance(pair.ahmed) == D("0")


def test_opening_balance_that_differs_from_its_schedules_is_refused(pair):
    for slots in ((), ((month(), 25000),), ((month(), 25000), (month(1), 15001))):
        voucher = opening.save(pair.fm, _opening_rows(pair.ahmed, 40000, *slots))
        with refused("OPENING_SCHEDULE_MISMATCH") as caught:
            services.submit(pair.fm, voucher.pk)
        assert caught.value.details["balance"] == "40000.00"
    for slots in (
        ((month(1), 20000), (month(), 20000)),
        ((month(), 20000), (month(), 20000)),
        ((month(), 40000), (month(1), 0)),
        ((month().replace(year=month().year - 1), 40000),),
    ):
        with refused("SCHEDULE_INVALID"):
            opening.save(pair.fm, _opening_rows(pair.ahmed, 40000, *slots))
    rows = _opening_rows(pair.ahmed, 40000)
    rows[0]["schedule"] = [{"month": month(), "amount": D("5000000")}]
    with refused("SCHEDULE_NOT_ALLOWED"):
        opening.save(pair.fm, rows)


# ---------- الثابت I6 ----------


def test_I6_installments_that_differ_from_the_ledger_are_reported(pair):
    loan = give_advance(pair, pair.ahmed, 40000, 2)
    assert check_all() == []
    AdvanceInstallment.objects.filter(advance=loan, number=2).update(amount=D("19999"))
    found = {(v.invariant, v.subject) for v in check_all()}
    assert found == {("I6", f"Payee#{pair.ahmed.payee_id}@11301")}
    AdvanceInstallment.objects.filter(advance=loan, number=2).update(amount=D("20000"))


def test_advance_waiting_for_payment_is_not_an_advance_yet(pair):
    voucher = advance_voucher(pair, pair.ahmed, 5000, 1)
    assert not StaffAdvance.objects.exists()
    assert nets(new_run(pair))["أحمد عثمان"] == D("141999")
    services.cancel(pair.clerk, voucher.pk, reason="عدل الموظف عن طلبه")
    assert not StaffAdvance.objects.exists()
    assert voucher.type == VoucherType.ADVANCE


def test_overdue_installment_enters_the_next_run(pair):
    """سلفة صُرفت بعد كشف شهرها: قسطها الأول يدخل الكشف التالي مع قسطه."""
    voucher = advance_voucher(pair, pair.ahmed, 40000, 2)
    paid_run(pair)
    services.pay(pair.treasurer, voucher.pk, version=1)
    _to_month(pair, 1)
    run = new_run(pair)
    settle_cash(pair, run)
    assert nets(run)["أحمد عثمان"] == D("101999")


def test_employee_with_a_new_structure_keeps_the_advance_history(office):
    worker = hire(office, "موظف واحد", BASIC=50000)
    loan = give_advance(office, worker, 9000, 2)
    detail = present.advance_detail(loan)
    assert (detail["balance"], len(detail["schedule"])) == (D("9000"), 2)
    assert detail["paid_on"] == time.today()
