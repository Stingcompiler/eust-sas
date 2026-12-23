"""السيناريو المرجعي: الافتتاح، الخطوة أ (قبض 41)، الخطوة ب (الاستقطاعات)، الخطوة ج (الموازنة)،
الخطوة د (المرتبات)، الخطوة هـ (مطابقة البنك)."""

import datetime
from decimal import Decimal

import pytest
from freezegun import freeze_time

from accounts.models import Period, PeriodStatus
from banking import services as banking
from banking.models import ReconciliationStatus
from budgets import availability
from budgets.models import BudgetItem, Commitment, CommitmentStatus
from core import time
from core.errors import AppError
from core.roles import Role
from ledger import balances
from ledger.models import JournalEntry, JournalLine
from tests import scenario
from tests.factories import UserFactory, account
from vouchers import calc, ports
from vouchers.drafts import Draft
from workflow.paths import Station


@pytest.fixture
def people(staff, chart):
    """منتصف الشهر الأخير من السنة الجارية، وتاريخ البدء أول ذلك الشهر."""
    middle = time.today().replace(month=12, day=15)
    moment = datetime.datetime.combine(middle, datetime.time(9, 0), tzinfo=datetime.UTC)
    with freeze_time(moment):
        staff.revenue = UserFactory(username="revenue", role=Role.REVENUE_CLERK)
        scenario.go_live(staff)
        yield staff


def _lines(voucher):
    return [
        (line.account.code, line.debit, line.credit)
        for line in voucher.journal_entry.lines.select_related("account").order_by("line_no")
    ]


def test_scenario_step_a_opening_then_receipt_41(people, invariants_hold):
    start = time.today().replace(day=1)
    opened = scenario.opening_entry(people)
    assert (opened.journal_entry.source, opened.journal_entry.date) == ("OPENING", start)
    assert sorted(_lines(opened)) == [
        ("11101", Decimal("2000000"), Decimal("0")),
        ("11104", Decimal("50000000"), Decimal("0")),
        ("31101", Decimal("0"), Decimal("52000000")),
    ]

    scenario.budget(people)
    received = scenario.step_a(people)
    # قبض 41: مدين 11104 بـ 2,000,000 / دائن 41101 بـ 2,000,000، يؤكده المدير المالي.
    assert _lines(received) == [
        ("11104", Decimal("2000000"), Decimal("0")),
        ("41101", Decimal("0"), Decimal("2000000")),
    ]
    assert (received.number, received.journal_entry.source) == (1, "RECEIPT")
    confirm = received.steps.get(action="CONFIRM")
    assert (confirm.station, confirm.actor) == (Station.FINANCE_MANAGER, people.fm)
    # لا استقطاع على سند قبض (R27)، ولا أثر له على الموازنة.
    draft = Draft.from_voucher(received)
    assert ports.deduction_lines(draft, time.today()) == []
    entry = calc.compute(draft, on_date=time.today()).entry
    assert ports.budget_positions(draft, entry, time.today()) == []
    assert ports.budget_distribution(draft, entry, time.today()) == []
    assert (received.deductions_total, received.net_total) == (Decimal("0"), Decimal("2000000"))

    assert balances.balance(account("11104")) == Decimal("52000000")
    assert balances.balance(account("11101")) == Decimal("2000000")
    assert balances.balance(account("31101")) == Decimal("52000000")
    assert balances.balance(account("41101")) == Decimal("2000000")
    # البنكان 11102 و11103 بلا رصيد ولا حركة.
    assert not JournalLine.objects.filter(account__code__in=("11102", "11103")).exists()
    trial = balances.trial_balance()
    assert trial.balanced
    # كل حركات السيناريو في الشهر الأخير، ولا شهر مفتوحاً قبله.
    assert set(JournalEntry.objects.values_list("period__month", flat=True)) == {12}
    earlier = Period.objects.filter(month__lt=12)
    assert set(earlier.values_list("status", flat=True)) == {PeriodStatus.CLOSED}
    assert Period.objects.get(month=12).status == PeriodStatus.OPEN


def test_scenario_step_b_deductions(people, invariants_hold):
    """سندات الصرف 152 و153 و154 فوق الافتتاح والخطوة أ، وتوريد الدمغة يصفّر 21105."""
    scenario.opening_entry(people)
    scenario.budget(people)
    scenario.step_a(people)
    incentive, prints, remittance = scenario.step_b(people)

    # صرف 152: حافز 300,000 نقداً، والدمغة من المستفيد.
    assert _lines(incentive) == [
        ("52201", Decimal("300000"), Decimal("0")),
        ("11101", Decimal("0"), Decimal("299999")),
        ("21105", Decimal("0"), Decimal("1")),
    ]
    # صرف 153: مطبوعات 500,000 بشيك، والدمغة على الكلية.
    assert _lines(prints) == [
        ("54201", Decimal("500000"), Decimal("0")),
        ("54210", Decimal("1"), Decimal("0")),
        ("11104", Decimal("0"), Decimal("500000")),
        ("21105", Decimal("0"), Decimal("1")),
    ]
    # صرف 154: توريد الدمغة 2، بلا دمغة عليه.
    assert _lines(remittance) == [
        ("21105", Decimal("2"), Decimal("0")),
        ("11104", Decimal("0"), Decimal("2")),
    ]
    assert [v.number for v in (incentive, prints, remittance)] == [1, 2, 3]
    expected = {
        "11101": 2000000 - 299999,
        "11104": 52000000 - 500000 - 2,
        "21105": 0,
        "52201": 300000,
        "54201": 500000,
        "54210": 1,
    }
    for code, amount in expected.items():
        assert balances.balance(account(code)) == Decimal(amount), code
    assert balances.trial_balance().balanced


def test_scenario_step_c_budget(people, invariants_hold):
    """الافتتاح، ثم موازنة معتمدة بسقوف واسعة واحتياط صفر، ثم الخطوتان أ وب مرة واحدة."""
    scenario.opening_entry(people)
    budget = scenario.budget(people)
    # احتياط صفر: لا قيد تخصيص (R53). والقيد الوحيد حتى الآن قيد الافتتاح.
    assert budget.earmark_entry is None
    assert list(JournalEntry.objects.values_list("source", flat=True)) == ["OPENING"]
    scenario.step_a(people)
    scenario.step_b(people)

    # سندات الخطوة ب رُحّلت مرة واحدة: ثلاثة سندات صرف وقيودها.
    assert JournalEntry.objects.filter(source="PAYMENT").count() == 3
    actual = availability.actuals(budget.fiscal_year)
    by_code = {item.code: actual.get(item.pk, Decimal("0")) for item in BudgetItem.objects.all()}
    assert by_code["2-08"] == Decimal("300000")
    assert by_code["2-17"] == Decimal("500000")
    assert by_code["2-40"] == Decimal("1")
    # لا فعلي على بند غيرها: الافتتاح والقبض وتوريد الدمغة لا تمس الموازنة.
    assert {code for code, amount in by_code.items() if amount} == {"2-08", "2-17", "2-40"}
    # كل حجز استُهلك مع قيده، فالمتاح نقص بالفعلي وحده.
    assert not Commitment.objects.exclude(status=CommitmentStatus.CONSUMED).exists()
    positions = availability.positions(budget)
    for code in ("2-08", "2-17", "2-40"):
        row = positions[BudgetItem.objects.get(code=code).pk]
        assert (row.committed, row.available) == (Decimal("0"), row.ceiling - by_code[code])


def test_scenario_step_d_payroll(people, invariants_hold):
    """صرف 155: كشف المرتبات بمثال القسم 10.5، وميزان المراجعة بعده كما في الملحق."""
    scenario.opening_entry(people)
    budget = scenario.budget(people)
    scenario.step_a(people)
    scenario.step_b(people)
    payroll = scenario.step_d(people)

    assert (payroll.type, payroll.number, payroll.journal_entry.source) == ("PAYROLL", 1, "PAYROLL")
    assert sorted(_lines(payroll)) == [
        ("11104", Decimal("0"), Decimal("217198")),
        ("21103", Decimal("0"), Decimal("40000")),
        ("21105", Decimal("0"), Decimal("2")),
        ("52101", Decimal("160000"), Decimal("0")),
        ("52102", Decimal("70000"), Decimal("0")),
        ("52104", Decimal("27200"), Decimal("0")),
    ]
    trial = balances.trial_balance()
    rows = {r.account.code: (r.closing.debit, r.closing.credit) for r in trial.rows}
    expected = {
        "11104": (51282800, 0),
        "11101": (1700001, 0),
        "21103": (0, 40000),
        "21105": (0, 2),
        "31101": (0, 52000000),
        "41101": (0, 2000000),
        "52101": (160000, 0),
        "52102": (70000, 0),
        "52104": (27200, 0),
        "52201": (300000, 0),
        "54201": (500000, 0),
        "54210": (1, 0),
    }
    zero = (Decimal("0"), Decimal("0"))
    assert {code: pair for code, pair in rows.items() if pair != zero} == {
        code: (Decimal(debit), Decimal(credit)) for code, (debit, credit) in expected.items()
    }
    assert sum(debit for debit, _ in rows.values()) == Decimal("54040002")
    assert sum(credit for _, credit in rows.values()) == Decimal("54040002")
    # الكشف على بنود المرتبات: 52101 و52102 و52104 كل على بنده.
    actual = availability.actuals(budget.fiscal_year)
    spent = {
        code: actual.get(account(code).budget_item_id, Decimal("0"))
        for code in ("52101", "52102", "52104")
    }
    by_item: dict[int, Decimal] = {}
    for code, amount in (("52101", 160000), ("52102", 70000), ("52104", 27200)):
        key = account(code).budget_item_id
        by_item[key] = by_item.get(key, Decimal("0")) + Decimal(amount)
    assert spent == {code: by_item[account(code).budget_item_id] for code in spent}


def test_scenario_step_e_bank_reconciliation(people, invariants_hold):
    """مطابقة 11104 لآخر شهر: الفرق 594,500 يفسَّر كله، ثم تُعتمد. والميزان بعدها كما في الملحق."""
    scenario.opening_entry(people)
    scenario.budget(people)
    scenario.step_a(people)
    scenario.step_b(people)
    scenario.step_d(people)
    bank = account("11104")
    assert scenario.STATEMENT_BALANCE - balances.balance(bank) == Decimal("594500")

    rec, deposit, charge, cheque = scenario.step_e(people)
    # سند قبض 42: الثاني في سلسلته بعد قبض 41.
    assert (deposit.type, deposit.number) == ("RECEIPT", 2)
    assert _lines(deposit) == [
        ("11104", Decimal("100000"), Decimal("0")),
        ("41101", Decimal("0"), Decimal("100000")),
    ]
    # سند 156: عمولة بلا دمغة ولا فحص موازنة، يؤكدها المدير المالي.
    assert (charge.type, charge.path, charge.journal_entry.source) == (
        "BANK_CHARGE",
        "BANK_CHARGE",
        "BANK_CHARGE",
    )
    assert _lines(charge) == [
        ("54208", Decimal("5500"), Decimal("0")),
        ("11104", Decimal("0"), Decimal("5500")),
    ]
    assert charge.steps.get(action="CONFIRM").actor == people.fm
    assert balances.balance(bank) == Decimal("51377300")

    found = banking.standing(rec)
    assert (found.book_balance, found.payments_outstanding, found.deposits_outstanding) == (
        Decimal("51377300"),
        Decimal("500000"),
        Decimal("0"),
    )
    # شيك المطبعة يبقى معلّقاً، والفرق غير المفسَّر صفر.
    assert [line.pk for line in found.lines if line.pk not in found.cleared_ids] == [cheque.pk]
    assert found.unexplained == Decimal("0")
    # لا تُعتمد قبل آخر يوم في شهرها.
    with pytest.raises(
        AppError, check=lambda error: error.app_code == "RECONCILIATION_MONTH_NOT_ENDED"
    ):
        banking.approve(people.fm, rec.pk, version=rec.version)
    last = time.today().replace(day=31)
    with freeze_time(datetime.datetime.combine(last, datetime.time(15, 0), tzinfo=datetime.UTC)):
        rec = banking.approve(people.fm, rec.pk, version=rec.version)
        assert (rec.status, rec.approved_by, rec.prepared_by) == (
            ReconciliationStatus.APPROVED,
            people.fm,
            people.clerk,
        )
        # R41: لا شهر قبله يُنتظر. و11102 و11103 بلا رصيد ولا حركة: كل شهورهما معفاة.
        assert banking.awaiting_before(bank, rec.period) == []
        for code in ("11102", "11103"):
            states = {row.status for row in banking.months(account(code))}
            assert states == {banking.MonthStatus.EXEMPT}, code
            assert banking.overdue(account(code)) == []
        states = {row.period.month: row.status for row in banking.months(bank)}
        assert states.pop(12) == banking.MonthStatus.APPROVED
        assert set(states.values()) <= {banking.MonthStatus.EXEMPT}
        assert banking.overdue(bank) == []

    trial = balances.trial_balance()
    rows = {r.account.code: (r.closing.debit, r.closing.credit) for r in trial.rows}
    assert rows["11104"] == (Decimal("51377300"), Decimal("0"))
    assert rows["41101"] == (Decimal("0"), Decimal("2100000"))
    assert rows["54208"] == (Decimal("5500"), Decimal("0"))
    assert rows["21105"] == (Decimal("0"), Decimal("2"))
    expenses = sum(debit - credit for code, (debit, credit) in rows.items() if code[0] == "5")
    assert expenses == Decimal("1062701")
    assert sum(debit for debit, _ in rows.values()) == Decimal("54140002")
