"""حسبة الاستقطاع والدمغة (القسم 9): R26 و R27، وأمثلة القسم 9.3 كما هي."""

import datetime
from decimal import Decimal

import pytest

from core import time
from core.models import FinancialPolicy
from deductions.models import DeductionRule
from ledger import balances
from tests.factories import account
from tests.vouchers.flow import (
    advance,
    draft_payment,
    entry_lines,
    paid_payment,
    payee,
    payment_body,
    receipt,
    refused,
    revise,
    row,
    submitted_payment,
)
from vouchers import calc, ports, present, services
from vouchers.drafts import Draft, LineInput
from vouchers.models import LineKind, VoucherLine, VoucherType

DAY = datetime.timedelta(days=1)
D = Decimal


def _by_account(voucher) -> dict[str, tuple[Decimal, Decimal]]:
    totals: dict[str, tuple[Decimal, Decimal]] = {}
    for code, debit, credit, _ in entry_lines(voucher):
        before = totals.get(code, (D(0), D(0)))
        totals[code] = (before[0] + debit, before[1] + credit)
    return totals


def _draft(kind: str, code: str, amount=1000, person=None) -> Draft:
    line = LineInput(account=account(code), amount=D(amount), payee=person)
    return Draft(type=kind, lines=(line,), cash_account=account("11104"))


# ---------- أمثلة القسم 9.3 ----------


def test_R27_example_incentive_for_one_payee_in_cash(office):
    person = payee(office.clerk, "موظف")
    voucher = paid_payment(
        office, [row("52201", 300000, payee=person)], cash="11101", method="CASH"
    )
    assert entry_lines(voucher) == [
        ("52201", D(300000), D(0), person.pk),
        ("11101", D(0), D(299999), None),
        ("21105", D(0), D(1), person.pk),
    ]
    assert (voucher.gross_total, voucher.deductions_total, voucher.net_total) == (300000, 1, 299999)


def test_R27_example_incentive_for_three_payees_one_stamp_from_each(office):
    people = [payee(office.clerk, f"موظف {name}") for name in ("أول", "ثان", "ثالث")]
    voucher = paid_payment(office, [row("52201", 1000, payee=person) for person in people])
    stamps = [line for line in entry_lines(voucher) if line[0] == "21105"]
    assert stamps == [("21105", D(0), D(1), person.pk) for person in people]
    nets = services.describe(voucher).computation.payees
    assert [(net.payee, net.net) for net in nets] == [(person, D(999)) for person in people]


def test_R27_payee_with_two_lines_pays_one_stamp_in_the_voucher(office):
    one, two = payee(office.clerk, "موظف أول"), payee(office.clerk, "موظف ثان")
    lines = [
        row("52201", 1000, payee=one),
        row("52202", 500, payee=two),
        row("52201", 700, payee=one),
    ]
    voucher = submitted_payment(office.clerk, lines)
    assert voucher.deductions_total == 2
    shown = services.describe(voucher).computation.lines
    assert [(n.line_no, n.deductions, n.net) for n in shown] == [
        (1, D(1), D(999)),
        (2, D(1), D(499)),
        (3, D(0), D(700)),
    ]


def test_R27_example_purchase_by_cheque_the_college_bears_one_stamp(office):
    voucher = paid_payment(office, [row("54201", 300000), row("54202", 200000)])
    assert _by_account(voucher) == {
        "54201": (D(300000), D(0)),
        "54202": (D(200000), D(0)),
        "54210": (D(1), D(0)),
        "11104": (D(0), D(500000)),
        "21105": (D(0), D(1)),
    }
    # المورّد يقبض مبلغه كاملاً، والدمغة تكلفة على الكلية.
    assert (voucher.deductions_total, voucher.net_total) == (0, 500000)
    assert services.describe(voucher).computation.college_cost == 500001


def test_R27_example_fee_refund_for_two_students(office):
    receipt(office, [row("41101", 500000)], cash="11101", method="CASH")
    students = [payee(office.clerk, f"طالب {name}", "STUDENT") for name in ("أول", "ثان")]
    voucher = paid_payment(
        office,
        [row("41901", 50000, payee=student) for student in students],
        cash="11101",
        method="CASH",
    )
    assert _by_account(voucher) == {
        "41901": (D(100000), D(0)),
        "11101": (D(0), D(99998)),
        "21105": (D(0), D(2)),
    }
    assert [net.net for net in services.describe(voucher).computation.payees] == [49999, 49999]


def test_R27_example_remitting_the_stamp_carries_no_stamp(office, invariants_hold):
    for _ in range(2):
        paid_payment(office, [row("54201", 1000)])
    assert balances.balance(account("21105")) == 2
    voucher = paid_payment(office, [row("21105", 2)], attached=False)
    assert entry_lines(voucher) == [
        ("21105", D(2), D(0), None),
        ("11104", D(0), D(2), None),
    ]
    assert balances.balance(account("21105")) == 0


# ---------- R27: جدول القسم 9.2 ----------


@pytest.mark.parametrize(
    ("kind", "code"),
    [
        (VoucherType.TRANSFER, "11102"),
        (VoucherType.RECEIPT, "41101"),
        (VoucherType.JOURNAL, "54201"),
        (VoucherType.CUSTODY_ISSUE, "11101"),
        (VoucherType.BANK_CHARGE, "54208"),
        (VoucherType.FC_CONVERSION, "11105"),
        (VoucherType.PAYMENT, "21102"),
        (VoucherType.PAYMENT, "21105"),
    ],
)
def test_R27_internal_movements_and_unclassified_lines_carry_no_stamp(office, kind, code):
    assert ports.deduction_lines(_draft(kind, code), time.today()) == []


def test_R27_rule_is_chosen_by_voucher_type_before_payment_class(office):
    """تسوية العهدة سطورها مشتريات، ولا تُطبَّق عليها دمغة المشتريات. والسلفة بحسب السياسة."""
    settlement = _draft(VoucherType.CUSTODY_SETTLEMENT, "54201")
    assert [
        (g.rule.code, g.kind, g.amount) for g in ports.deduction_lines(settlement, time.today())
    ] == [("STAMP_CUSTODY_SETTLEMENT", LineKind.COLLEGE_STAMP, D(1))]

    person = payee(office.clerk, "موظف")
    advance_draft = _draft(VoucherType.ADVANCE, "11301", 100000, person)
    assert ports.deduction_lines(advance_draft, time.today()) == []
    FinancialPolicy.load()
    FinancialPolicy.objects.update(advance_stamp=True)
    computed = calc.compute(advance_draft, on_date=time.today())
    assert [(g.rule.code, g.payee) for g in computed.generated] == [("STAMP_ADVANCE", person)]
    # أصل الدين كاملاً، والمستلم ناقص الدمغة.
    assert [(e.account.code, e.debit, e.credit) for e in computed.entry] == [
        ("11301", D(100000), D(0)),
        ("11104", D(0), D(99999)),
        ("21105", D(0), D(1)),
    ]


# ---------- R26 ----------


def test_R26_generated_lines_are_written_by_the_system_with_their_rule(office):
    person = payee(office.clerk, "موظف")
    voucher = draft_payment(office.clerk, [row("52201", 1000, payee=person)])
    line = voucher.lines.get(kind=LineKind.DEDUCTION)
    assert (line.account.code, line.amount, line.payee, line.rule.code) == (
        "21105",
        D(1),
        person,
        "STAMP_PERSONAL",
    )
    # ما يعود للنموذج ليُعدَّل هو سطور المُعدّ وحدها.
    assert [row_["kind"] for row_ in present.detail(office.clerk, voucher)["lines"]] == ["NORMAL"]
    # تعديل السند يعيد توليدها، ولا يكتبها المستخدم: نوع السطر ومبلغ الدمغة ليسا من حقول الطلب.
    lines = [row("54201", 800, kind=LineKind.DEDUCTION, rule=line.rule_id)]
    voucher = services.update_voucher(office.clerk, voucher.pk, payment_body(lines))
    kinds = VoucherLine.objects.filter(voucher=voucher).values_list("kind", "account__code")
    assert list(kinds) == [("NORMAL", "54201"), ("COLLEGE_STAMP", "54210")]
    # حساب مصروف الدمغة نفسه لا يُكتب عليه بيد (القسم 8.7).
    with refused("ACCOUNT_NOT_ALLOWED"):
        services.create_voucher(office.clerk, payment_body([row("54210", 1)]))


def test_R26_posted_entry_lines_point_at_their_voucher_lines(office):
    voucher = paid_payment(office, [row("54201", 1000)])
    stamp = voucher.lines.get(kind=LineKind.COLLEGE_STAMP)
    linked = voucher.journal_entry.lines.filter(voucher_line=stamp)
    assert set(linked.values_list("account__code", flat=True)) == {"54210", "21105"}


def test_R26_rules_in_effect_on_the_payment_date_are_used(office):
    """يُحسب بقاعدة يوم الصرف الذي يدوّنه أمين الخزينة، لا بقاعدة يوم الإدخال."""
    person = payee(office.clerk, "موظف")
    voucher = advance(office, submitted_payment(office.clerk, [row("52201", 1000, payee=person)]))
    signed_on = time.today()
    revise(office, "STAMP_PERSONAL", amount=D(5), on=signed_on + DAY)
    office.clock.days(3)
    voucher = services.pay(office.treasurer, voucher.pk, version=1, effective_date=signed_on)
    assert (voucher.status, voucher.net_total) == ("PAID", 999)


def test_R26_later_rate_does_not_change_a_voucher_paid_before_it(office):
    """تغيير نسبة بتاريخ سريان لاحق لا يغيّر سنداً صُرف قبله: لا قيده ولا ما يُعرض منه."""
    revise(office, "INCENTIVE_WITHHOLDING", rate=D(5))
    person = payee(office.clerk, "موظف")
    lines = [row("52201", 1000, payee=person)]
    voucher = paid_payment(office, lines)
    assert voucher.net_total == D(949)
    before = present.detail(office.fm, voucher)
    hashed = voucher.versions.get().sha256

    revise(office, "INCENTIVE_WITHHOLDING", rate=D(10), on=time.today() + DAY)
    revise(office, "STAMP_PERSONAL", amount=D(3), on=time.today() + DAY)
    office.clock.days(2)
    after = present.detail(office.fm, voucher)
    for part in ("preview", "entry", "net_total", "deductions_total"):
        assert after[part] == before[part]
    assert voucher.versions.get().sha256 == hashed
    # والسند الجديد بالقاعدة الجديدة: 100 خصم و3 دمغة.
    assert paid_payment(office, lines).net_total == D(897)


def test_R26_percentage_is_per_payee_and_rounds_to_two_places(office):
    revise(office, "INCENTIVE_WITHHOLDING", rate=D("5"))
    person = payee(office.clerk, "موظف")
    lines = [row("52201", "33.33", payee=person), row("52202", "66.60", payee=person)]
    voucher = submitted_payment(office.clerk, lines)
    computed = services.describe(voucher).computation
    # 5% من 99.93 = 4.9965، يُقرَّب نصف القرش إلى أعلى مرة واحدة على مجموع المستفيد.
    assert [(g.rule.code, g.amount) for g in computed.generated] == [
        ("STAMP_PERSONAL", D("1")),
        ("INCENTIVE_WITHHOLDING", D("5.00")),
    ]
    # أنصبة السطور مجموعها هو الاستقطاع تماماً.
    assert [n.deductions for n in computed.lines] == [D("2.67"), D("3.33")]
    assert sum(n.net for n in computed.lines) == voucher.net_total == D("93.93")


def test_R26_voucher_whose_deductions_consume_the_amount_is_not_sent(office):
    person = payee(office.clerk, "موظف")
    voucher = draft_payment(office.clerk, [row("52201", 1, payee=person)])
    found = services.describe(voucher).problems
    assert [problem.code for problem in found] == ["NET_NOT_POSITIVE"]
    with refused("NET_NOT_POSITIVE"):
        services.submit(office.clerk, voucher.pk)


def test_R26_payment_stops_when_the_rules_were_never_seeded(office, monkeypatch):
    """زرع ناقص يوقف السند برسالته، ولا يمر سند بلا دمغة في صمت."""
    monkeypatch.setattr(DeductionRule, "objects", DeductionRule.objects.none())
    with refused("DEDUCTION_RULES_MISSING", 409):
        services.create_voucher(office.clerk, payment_body([row("54201", 1000)]))


# ---------- R48 ----------


def test_R48_college_cost_change_after_approval_opens_a_new_version(office):
    """الدمغة على الكلية: صافي المورّد لم يتغير، والتكلفة تغيّرت، فلا يُصرف قبل اعتمادها."""
    voucher = advance(office, submitted_payment(office.clerk, [row("54201", 1000)]))
    revise(office, "STAMP_PURCHASE", amount=D(2))
    voucher = services.pay(office.treasurer, voucher.pk, version=1)
    assert (voucher.status, voucher.version, voucher.net_total) == ("IN_APPROVAL", 2, D(1000))
    changes = services.recheck_changes(voucher)
    assert (changes["college_cost_before"], changes["college_cost_after"]) == ("1001.00", "1002.00")
    assert changes["payees"] == []
    voucher = advance(office, voucher)
    voucher = services.pay(office.treasurer, voucher.pk, version=2)
    assert _by_account(voucher)["54210"] == (D(2), D(0))


def test_R48_same_value_in_a_new_rule_version_is_paid_and_keeps_the_new_rule(office):
    """نسخة بالقيمة نفسها بعد تعطيل وتفعيل: الأرقام لم تختلف، فيُصرف، ويُحفظ بأي نسخة رُحّل."""
    voucher = advance(office, submitted_payment(office.clerk, [row("54201", 1000)]))
    revise(office, "STAMP_PURCHASE", amount=D(1), is_active=False)
    revise(office, "STAMP_PURCHASE", amount=D(1), on=time.today() + DAY)
    office.clock.days(1)
    voucher = services.pay(office.treasurer, voucher.pk, version=1)
    assert voucher.status == "PAID"
    assert voucher.lines.get(kind=LineKind.COLLEGE_STAMP).rule.effective_from == time.today()
    # النسخة المعتمدة باقية بقاعدتها الأولى.
    assert services.current_snapshot(voucher)["deductions"][0]["rule_effective_from"] is None


def test_R48_returned_voucher_is_resubmitted_with_the_rules_of_its_day(office):
    person = payee(office.clerk, "موظف")
    voucher = submitted_payment(office.clerk, [row("52201", 1000, payee=person)])
    services.return_voucher(office.vice, voucher.pk, reason="أكمل البيان", version=1)
    revise(office, "STAMP_PERSONAL", amount=D(4))
    voucher = services.submit(office.clerk, voucher.pk)
    assert (voucher.version, voucher.net_total) == (2, D(996))
    assert services.recheck_changes(voucher) is None
