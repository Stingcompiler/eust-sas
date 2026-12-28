"""عكس كشف المرتبات لموظف بعينه وإعدام السلف (القسمان 14.3 و14.4): مثال أحمد، و R35 و R59."""

from decimal import Decimal

import pytest

from core import time
from core.errors import AppError
from ledger import balances
from payroll import advances
from payroll.models import AdvanceStatus, InstallmentStatus, PayrollLine
from tests.factories import account
from tests.payroll import helpers as pay
from tests.reversal import helpers
from tests.reversal.helpers import BANK
from tests.vouchers import flow
from vouchers import services
from vouchers.models import Recovery, ReversalCase, VoucherStatus

D = Decimal
RECOVERED, NOT_RECOVERED = ReversalCase.RECOVERED, ReversalCase.NOT_RECOVERED


def _refused(code: str):
    return pytest.raises(AppError, check=lambda error: error.app_code == code)


def _unit(run, employee) -> PayrollLine:
    return run.lines.get(employee=employee)


def _reverse(people, run, employee, case=RECOVERED, **fields):
    request = helpers.ask(
        people.payroll, run.voucher, case, employees=[_unit(run, employee).pk], **fields
    )
    return helpers.finish(people, request)


def test_R59_reversing_ahmed_alone_matches_section_14_3_line_by_line(office, invariants_hold):
    """عكس أحمد وحده من كشف القسم 10.5: يطابق القيد سطراً سطراً، وسطور سارة لا تُمس."""
    ahmed, sara = pay.ahmed_and_sara(office)
    run = pay.paid_run(office)
    voucher = run.voucher
    assert balances.balance(account("21103")) == D("40000")
    assert balances.balance(account("21105")) == D("2")

    back = _reverse(office, run, ahmed)
    assert sorted(helpers.entry_of(back)) == sorted(
        [
            (BANK, D("141999"), D("0")),
            ("21103", D("25000"), D("0")),
            ("21105", D("1"), D("0")),
            ("52101", D("0"), D("100000")),
            ("52102", D("0"), D("50000")),
            ("52104", D("0"), D("17000")),
        ]
    )
    # يبقى لسارة 15,000 في 21103 و1 في 21105.
    assert balances.balance(account("21103")) == D("15000")
    assert balances.balance(account("21105")) == D("1")
    # القيد على 52101 و52102 مع أنهما لا يقبلان سطوراً إلا من سند مرتبات.
    assert account("52101").payroll_only and account("52102").payroll_only
    assert back.net_amount == D("141999")
    voucher.refresh_from_db()
    assert voucher.status == VoucherStatus.PAID
    assert _unit(run, ahmed).recovery == Recovery.RECOVERED
    assert _unit(run, sara).recovery == Recovery.NONE
    # سطور الكشف المجمّعة يتراكم فيها ما استُرد من موظفيها.
    salaries = voucher.lines.get(account__code="52101")
    assert (salaries.recovered_amount, salaries.amount) == (D("100000"), D("160000"))

    # R35: حق الموظف مرة واحدة، ولا إعادة تصنيف لسطور الكشف.
    for case in (RECOVERED, NOT_RECOVERED):
        with _refused("LINE_ALREADY_RECOVERED"):
            helpers.ask(office.payroll, voucher, case, employees=[_unit(run, ahmed).pk])
    with _refused("REVERSAL_PAYROLL_RECLASSIFY"):
        helpers.ask(
            office.payroll,
            voucher,
            ReversalCase.RECLASSIFY,
            employees=[_unit(run, sara).pk],
            target_account="52201",
        )
    # يطلبه معدّ الرواتب، لا موظف المصروفات.
    with _refused("PERMISSION_DENIED"):
        helpers.ask(office.clerk, voucher, RECOVERED, employees=[_unit(run, sara).pk])

    # عكس سارة بعده: الكشف كله معكوس، ولا يبقى من أثره شيء.
    _reverse(office, run, sara)
    voucher.refresh_from_db()
    assert voucher.status == VoucherStatus.REVERSED
    for code in ("52101", "52102", "52104", "21103", "21105", BANK):
        assert balances.balance(account(code)) == D("0"), code
    salaries.refresh_from_db()
    assert salaries.recovered_amount == salaries.amount


def test_reversing_an_employee_returns_his_installment_and_charges_his_net(office, invariants_hold):
    """قسط سلفته يعود `DUE` ويرجع رصيد 11301، والصافي غير المسترد ذمة عليه في 11303."""
    ahmed, _ = pay.ahmed_and_sara(office)
    advance = pay.give_advance(office, ahmed, 60000, 3)
    run = pay.paid_run(office)
    person = ahmed.payee
    assert advances.outstanding(advance) == D("40000")
    assert balances.balance(account("11301"), payee=person) == D("40000")
    net = _unit(run, ahmed).net
    assert net == D("121999")

    back = _reverse(office, run, ahmed, NOT_RECOVERED)
    lines = {
        (line.account.code, line.debit, line.credit, line.payee_id)
        for line in back.journal_entry.lines.select_related("account")
    }
    assert ("11301", D("20000"), D("0"), person.pk) in lines
    assert ("11303", net, D("0"), person.pk) in lines
    assert balances.balance(account("11301"), payee=person) == D("60000")
    assert balances.balance(account("11303"), payee=person) == net
    advance.refresh_from_db()
    assert advance.status == AdvanceStatus.ACTIVE
    assert advances.outstanding(advance) == D("60000")
    first = advance.schedule.order_by("number").first()
    assert (first.status, first.payroll_item) == (InstallmentStatus.DUE, None)
    assert _unit(run, ahmed).recovery == Recovery.RECEIVABLE


def test_whole_run_is_reversed_for_all_its_employees_at_once(office, invariants_hold):
    pay.ahmed_and_sara(office)
    run = pay.paid_run(office)
    back = helpers.finish(office, helpers.ask(office.payroll, run.voucher, RECOVERED))
    cash = back.journal_entry.lines.get(account__code=BANK)
    assert cash.debit == sum(pay.nets(run).values())
    run.voucher.refresh_from_db()
    assert run.voucher.status == VoucherStatus.REVERSED
    assert set(run.lines.values_list("recovery", flat=True)) == {Recovery.RECOVERED}


# ---------- إعدام السلفة (القسم 14.4) ----------


def _write_off(people, advance, amount, **changes):
    row = flow.row("11301", credit=amount, payee=advance.employee.payee, staff_advance=advance.pk)
    row.update(changes)
    # الإعدام يؤرَّخ يوم وقوعه: السلفة صُرفت اليوم، ولا رصيد لها قبله (R60).
    body = flow.journal_body(
        "WRITE_OFF", [flow.row("54211", debit=amount), row], effective_date=time.today()
    )
    journal = services.create_voucher(people.fm, body)
    flow.attach(people.fm, journal)
    journal = services.submit(people.fm, journal.pk)
    journal = services.approve(people.auditor, journal.pk, version=journal.version)
    return services.confirm(people.dean, journal.pk, version=journal.version)


def test_advance_write_off_cancels_installments_from_the_last(office, invariants_hold):
    """الأقساط غير المخصومة تُلغى بقدر المبلغ المعدوم من الأخير إلى الأول، وإعدام الكل يُنهي السلفة."""
    ahmed, sara = pay.ahmed_and_sara(office)
    advance = pay.give_advance(office, ahmed, 100000, 4)
    person = ahmed.payee
    journal = _write_off(office, advance, 40000)
    # العميد يؤكد الإعدام.
    assert journal.steps.get(action="CONFIRM").actor == office.dean
    assert [(number, amount, status) for number, amount, status in pay.schedule(advance)] == [
        (1, D("25000"), InstallmentStatus.DUE),
        (2, D("25000"), InstallmentStatus.DUE),
        (3, D("10000"), InstallmentStatus.DUE),
        (4, D("0"), InstallmentStatus.CANCELLED),
    ]
    assert advances.outstanding(advance) == D("60000")
    assert balances.balance(account("11301"), payee=person) == D("60000")
    advance.refresh_from_db()
    assert advance.status == AdvanceStatus.ACTIVE

    # لا يتجاوز الإعدام رصيد السلفة، وهو لصاحبها وبربطها.
    with _refused("BALANCE_EXCEEDED"):
        _write_off(office, advance, 60001)
    # لسارة سلفتها: سلفة أحمد لا تُعدم باسمها.
    pay.give_advance(office, sara, 20000, 2)
    with _refused("STAFF_ADVANCE_MISMATCH"):
        _write_off(office, advance, 1000, payee=sara.payee.pk)
    with _refused("WRITE_OFF_ADVANCE_LINK"):
        _write_off(office, advance, 1000, staff_advance=None)

    _write_off(office, advance, 60000)
    advance.refresh_from_db()
    assert advance.status == AdvanceStatus.WRITTEN_OFF
    assert advances.outstanding(advance) == D("0")
    assert balances.balance(account("11301"), payee=person) == D("0")
    assert balances.balance(account("54211")) == D("100000")
    # فلا يُخصم منها شيء في كشف لاحق.
    run = pay.paid_run(office)
    assert pay.nets(run)[ahmed.name] == D("141999")
    assert pay.nets(run)[sara.name] == D("75199") - D("10000")
