"""العملة الأجنبية (القسم 13، D28): R36 ومثال القسم 13.3 سطراً سطراً، والثابت I9."""

from decimal import Decimal

import pytest

from core import time
from core.errors import AppError
from core.invariants import check_all
from core.models import FinancialPolicy, OfflinePaymentPolicy
from ledger import balances
from ledger.models import JournalLine
from reports import settlement
from tests.budgets.helpers import item_of, position
from tests.factories import account, entry, line
from tests.vouchers import flow
from vouchers import services
from vouchers.models import VoucherStatus, VoucherType
from workflow.paths import Station

D = Decimal
USD, HOLDING, FC_REVENUE = "11105", "21201", "41203"


def _refused(code: str):
    return pytest.raises(AppError, check=lambda error: error.app_code == code)


def _fc_row(amount, code: str | None = None, **extra) -> dict:
    row = {"fc_amount": D(str(amount)), **extra}
    if code is not None:
        row["account"] = account(code).pk
    return row


def fc_receipt(people, amount, rate, **fields):
    body = flow.body(
        VoucherType.RECEIPT,
        [_fc_row(amount)],
        cash=USD,
        payment_method="CASH",
        effective_date=time.today(),
        fx_rate=D(str(rate)),
        description="رسوم طالب وافد بالدولار",
        **fields,
    )
    voucher = services.submit(people.revenue, services.create_voucher(people.revenue, body).pk)
    signer = getattr(people, flow.SIGNERS[voucher.current_station])
    return services.confirm(signer, voucher.pk, version=voucher.version)


def fc_payment_body(amount, rate, code="54209", **fields) -> dict:
    return flow.body(
        VoucherType.PAYMENT,
        [_fc_row(amount, code)],
        cash=USD,
        payment_method="CASH",
        fx_rate=D(str(rate)),
        description="استضافة الموقع بالدولار",
        **fields,
    )


def fc_payment(people, amount, rate, code="54209"):
    voucher = services.create_voucher(people.clerk, fc_payment_body(amount, rate, code))
    flow.attach(people.clerk, voucher)
    voucher = flow.advance(people, services.submit(people.clerk, voucher.pk))
    return services.pay(people.treasurer, voucher.pk, version=voucher.version)


def conversion_body(amount, rate, to="11101", **fields) -> dict:
    return flow.body(
        VoucherType.FC_CONVERSION,
        [_fc_row(amount, to)],
        cash=USD,
        fx_rate=D(str(rate)),
        description="بيع دولار إلى الجنيه",
        **fields,
    )


def fc_conversion(people, amount, rate, to="11101"):
    voucher = services.create_voucher(people.clerk, conversion_body(amount, rate, to))
    flow.attach(people.clerk, voucher)
    voucher = flow.advance(people, services.submit(people.clerk, voucher.pk))
    if voucher.status == VoucherStatus.READY_TO_PAY:
        return services.pay(people.treasurer, voucher.pk, version=voucher.version)
    signer = getattr(people, flow.SIGNERS[voucher.current_station])
    return services.confirm(signer, voucher.pk, version=voucher.version)


def _standing() -> tuple:
    usd = account(USD)
    return (
        balances.fc_balance(usd),
        balances.balance(usd),
        balances.balance(account(HOLDING)),
    )


def _fc(voucher) -> list[tuple]:
    """سطور القيد على حساب العملة: (مدين، دائن، مبلغ العملة، السعر)."""
    return [
        (line.debit, line.credit, line.fc_amount, line.fx_rate)
        for line in voucher.journal_entry.lines.filter(account=account(USD))
    ]


def test_R36_example_of_section_13_3_line_by_line(office, invariants_hold):
    # قبض 1,000 دولار بسعر 570.
    received = fc_receipt(office, 1000, 570)
    assert flow.entry_lines(received) == [
        (USD, D("570000"), D("0"), None),
        (HOLDING, D("0"), D("570000"), None),
    ]
    assert _fc(received) == [(D("570000"), D("0"), D("1000"), D("570"))]
    assert _standing() == (D("1000"), D("570000"), D("570000"))

    # صرف 200 دولار استضافة بسعر 600: سعر الخروج 570، والفرق 6,000 إلى 21201.
    hosting = item_of("54209")
    paid = fc_payment(office, 200, 600)
    assert sorted(flow.entry_lines(paid)) == sorted(
        [
            ("54209", D("120000"), D("0"), None),
            ("54210", D("1"), D("0"), None),
            (HOLDING, D("120000"), D("0"), None),
            (USD, D("0"), D("114000"), None),
            (HOLDING, D("0"), D("6000"), None),
            (FC_REVENUE, D("0"), D("120000"), None),
            ("21105", D("0"), D("1"), None),
        ]
    )
    assert _fc(paid) == [(D("0"), D("114000"), D("200"), D("570"))]
    assert _standing() == (D("800"), D("456000"), D("456000"))
    # فحص الموازنة على القيمة بسعر اليوم.
    assert position(hosting.code).spent == D("120000")
    assert (paid.gross_total, paid.fx_rate) == (D("120000"), D("600"))

    # آخر يوم: بيع 800 دولار بسعر 650 إلى الخزينة الرئيسية.
    office.clock.to(time.today().replace(month=12, day=31))
    sold = fc_conversion(office, 800, 650)
    assert sorted(flow.entry_lines(sold)) == sorted(
        [
            ("11101", D("520000"), D("0"), None),
            (USD, D("0"), D("456000"), None),
            (HOLDING, D("0"), D("64000"), None),
        ]
    )
    assert _fc(sold) == [(D("0"), D("456000"), D("800"), D("570"))]
    assert _standing() == (D("0"), D("0"), D("520000"))
    assert balances.balance(account("11101")) == D("520000")
    # R36: لا فرق سعر على إيراد ولا مصروف. الإيراد يقابل المصروف بالعملة وحده.
    assert balances.balance(account(FC_REVENUE)) == D("120000")
    touched = set(
        JournalLine.objects.filter(entry__voucher__in=[received, sold]).values_list(
            "account__code", flat=True
        )
    )
    assert touched == {USD, HOLDING, "11101"}


def test_R36_rate_below_the_exit_rate_debits_the_holding_account(office, invariants_hold):
    fc_receipt(office, 1000, 600)
    sold = fc_conversion(office, 400, 550)
    # دفتري 240,000 وقيمة 220,000: الفرق السالب مدين 21201.
    assert sorted(flow.entry_lines(sold)) == sorted(
        [
            ("11101", D("220000"), D("0"), None),
            (HOLDING, D("20000"), D("0"), None),
            (USD, D("0"), D("240000"), None),
        ]
    )
    assert _standing() == (D("600"), D("360000"), D("580000"))


def test_exit_rate_is_the_weighted_average_at_posting(office, invariants_hold):
    fc_receipt(office, 1000, 570)
    fc_receipt(office, 500, 630)
    # الدفتري 885,000 ÷ 1,500 = 590.
    report = settlement.fc_treasury(office.fm)
    (row,) = report["accounts"]
    assert (row["fc_balance"], row["book_balance"], row["exit_rate"]) == (
        D("1500"),
        D("885000"),
        D("590"),
    )
    assert report["holding"]["balance"] == D("885000")
    assert report["convert_by"] == time.today().replace(month=12, day=31)
    sold = fc_conversion(office, 300, 600)
    assert _fc(sold) == [(D("0"), D("177000"), D("300"), D("590"))]


def test_I9_selling_the_whole_balance_takes_the_rounding_remainder_with_it(office, invariants_hold):
    fc_receipt(office, "1000.01", "570.333333")
    fc_conversion(office, "333.34", 600)
    fc_conversion(office, "333.33", 600)
    last = fc_conversion(office, "333.34", 600)
    # إخراج رصيد العملة كله يُخرج رصيده الدفتري كله: لا كسر يبقى على الحساب.
    assert _standing()[:2] == (D("0"), D("0"))
    assert _fc(last)[0][1] == balances.account_totals(account(USD)).debit - sum(
        line.credit
        for line in JournalLine.objects.filter(account=account(USD)).exclude(
            entry=last.journal_entry
        )
    )
    assert check_all() == []


def test_fc_voucher_needs_a_rate_and_stays_within_the_fc_balance(office):
    fc_receipt(office, 1000, 570)
    without_rate = fc_payment_body(200, 600)
    without_rate["fx_rate"] = None
    with _refused("FX_RATE_REQUIRED"):
        services.create_voucher(office.clerk, without_rate)
    # صرف من حساب العملة يقبل سطور المشتريات وحدها.
    person = flow.payee(office.clerk, "مدرّب زائر", "STAFF")
    personal = fc_payment_body(100, 600, "52201")
    personal["lines"][0]["payee"] = person.pk
    with _refused("FC_PURCHASE_ONLY"):
        services.create_voucher(office.clerk, personal)
    with _refused("FC_BALANCE_EXCEEDED"):
        services.create_voucher(office.clerk, fc_payment_body("1000.01", 600))
    with _refused("FC_BALANCE_EXCEEDED"):
        services.create_voucher(office.clerk, conversion_body(1001, 600))
    # التحويل من حساب العملة وحده، وإلى حساب نقدي بالجنيه.
    with _refused("FC_ACCOUNT_REQUIRED"):
        services.create_voucher(
            office.clerk,
            flow.body(VoucherType.FC_CONVERSION, [flow.row("11101", 10)], cash="11104"),
        )
    with _refused("ACCOUNT_NOT_ALLOWED"):
        services.create_voucher(office.clerk, conversion_body(10, 600, to="54201"))
    # وأنواع السندات الأخرى لا تمس حساب العملة.
    with _refused("FC_NOT_AVAILABLE"):
        services.create_voucher(
            office.clerk, flow.body(VoucherType.TRANSFER, [flow.row("11101", 10)], cash=USD)
        )


def test_R36_late_fc_payment_leaves_at_the_exit_rate_of_its_own_day(office, invariants_hold):
    """القسم 8.5: صرف بالعملة وقع على الورق ثم أُدخل يخرج بسعر يومه الفعلي. ما قُبض بعده لا يدخل
    في سعره ويبقى بسعره، والفرق كله إلى 21201."""
    policy = FinancialPolicy.load()
    policy.offline_payment_policy = OfflinePaymentPolicy.PAPER_THEN_ENTER
    policy.save()
    fc_receipt(office, 100, 570)
    paid_on = time.today()
    office.clock.days(6)
    fc_receipt(office, 100, 600)

    late = {"late_entry": True, "late_entry_reason": "انقطع الاتصال", "paper_ref": "ورقي-9"}
    voucher = services.create_voucher(office.clerk, fc_payment_body(100, 610, **late))
    flow.attach(office.clerk, voucher)
    submitted = services.submit(office.clerk, voucher.pk)
    voucher = flow.advance(office, submitted, paper_signed_on=paid_on)
    voucher = services.pay(
        office.treasurer, voucher.pk, version=voucher.version, effective_date=paid_on
    )
    # خرج بسعر 570 لا بمتوسط الرصيدين: 57,000 دفترياً، والفرق 4,000 إلى 21201.
    assert _fc(voucher) == [(D("0"), D("57000"), D("100"), D("570"))]
    usd = account(USD)
    assert (balances.fc_balance(usd), balances.balance(usd)) == (D("100"), D("60000"))
    on_day = (balances.fc_balance(usd, as_of=paid_on), balances.balance(usd, as_of=paid_on))
    assert on_day == (D("0"), D("0"))
    # 21201 يساوي دفتري ما بقي من العملة، كما في مثال القسم 13.3.
    assert balances.balance(account(HOLDING)) == D("60000")


def _approved_conversion(people, amount, rate):
    voucher = services.create_voucher(people.clerk, conversion_body(amount, rate))
    flow.attach(people.clerk, voucher)
    voucher = flow.advance(people, services.submit(people.clerk, voucher.pk))
    assert voucher.status == VoucherStatus.READY_TO_PAY
    return voucher


def test_R36_conversion_paid_with_an_earlier_date_leaves_at_the_rate_of_that_day(
    office, invariants_hold
):
    """المراجعة 03: تحويل اعتُمد في يوم وسُجّل صرفه بعده بتاريخ يومه. ما قُبض بين اليومين لا يدخل
    في سعر خروجه: يخرج بدفتري يومه كله، ويبقى القبض اللاحق بسعره."""
    fc_receipt(office, 100, 500)
    first = time.today()
    voucher = _approved_conversion(office, 100, 520)
    office.clock.days(1)
    fc_receipt(office, 100, 700)

    paid = services.pay(office.treasurer, voucher.pk, version=1, effective_date=first)
    assert paid.journal_entry.date == first
    # خرج بسعر 500: دفتريه 50,000 لا متوسط الرصيدين 60,000.
    assert _fc(paid) == [(D("0"), D("50000"), D("100"), D("500"))]
    usd = account(USD)
    assert (balances.fc_balance(usd, as_of=first), balances.balance(usd, as_of=first)) == (
        D("0"),
        D("0"),
    )
    assert (balances.fc_balance(usd), balances.balance(usd)) == (D("100"), D("70000"))


def test_R36_exit_dated_before_a_posted_exit_is_refused_and_posts_nothing(office):
    """السؤال 232: سعر الخروج المرحَّل حُسب على رصيد فيه هذا المبلغ، والقيد لا يُعدَّل."""
    fc_receipt(office, 200, 500)
    first = time.today()
    voucher = _approved_conversion(office, 100, 520)
    office.clock.days(1)
    fc_conversion(office, 50, 520)
    entries = JournalLine.objects.count()
    with _refused("FC_LATER_EXIT"):
        services.pay(office.treasurer, voucher.pk, version=1, effective_date=first)
    voucher.refresh_from_db()
    assert (voucher.status, JournalLine.objects.count()) == (VoucherStatus.READY_TO_PAY, entries)
    # بتاريخ اليوم يُصرف: لا خروج بعده.
    paid = services.pay(office.treasurer, voucher.pk, version=1)
    assert paid.status == VoucherStatus.PAID


def test_R36_exit_dated_earlier_is_bound_by_the_balance_of_its_day(office):
    """رصيد اليوم يكفي بما قُبض بعد الاعتماد، ورصيد يوم الصرف لا يكفي."""
    fc_receipt(office, 100, 500)
    first = time.today()
    small = _approved_conversion(office, 100, 520)
    office.clock.days(1)
    fc_receipt(office, 100, 700)
    big = _approved_conversion(office, 150, 520)
    office.clock.days(1)
    with _refused("PAY_DATE_BEFORE_APPROVAL"):
        services.pay(office.treasurer, big.pk, version=1, effective_date=first)
    # الأول يخرج بتاريخ يومه، فلا يبقى في يوم الثاني إلا 100.
    services.pay(office.treasurer, small.pk, version=1, effective_date=first)
    with _refused("FC_BALANCE_EXCEEDED"):
        services.pay(office.treasurer, big.pk, version=1)


def test_I9_fc_balance_that_was_zero_on_a_past_day_with_a_book_balance_is_reported(office):
    """الثابت يُفحص في نهاية كل يوم تحرّك فيه الحساب، لا في آخره وحده."""
    first = time.today()
    entry(
        office.fm,
        [line(USD, 50000, 0, fc_amount=D("100"), fx_rate=D("500")), (HOLDING, 0, 50000)],
    )
    office.clock.days(1)
    entry(
        office.fm,
        [line(USD, 70000, 0, fc_amount=D("100"), fx_rate=D("700")), (HOLDING, 0, 70000)],
    )
    assert check_all() == []
    # خروج بتاريخ اليوم الأول بمتوسط الرصيدين: في نهاية ذلك اليوم العملة صفر والدفتري −10,000.
    entry(
        office.fm,
        [line(USD, 0, 60000, fc_amount=D("100"), fx_rate=D("600")), (HOLDING, 60000, 0)],
        date=first,
    )
    [found] = check_all()
    assert (found.invariant, found.subject) == ("I9", f"Account#{USD}")
    assert f"{first:%d/%m/%Y}" in found.message


def test_fc_receipt_always_credits_the_holding_account(office):
    """القبض بالعملة دائنه 21201 دائماً: حساب إيراد في الطلب لا يُؤخذ به."""
    body = flow.body(
        VoucherType.RECEIPT,
        [_fc_row(100, "41101")],
        cash=USD,
        payment_method="CASH",
        effective_date=time.today(),
        fx_rate=D("570"),
    )
    voucher = services.create_voucher(office.revenue, body)
    (line,) = voucher.lines.all()
    assert (line.account.code, line.amount, line.fc_amount) == (HOLDING, D("57000"), D("100"))
    assert balances.balance(account("41101")) == D("0")


def test_fc_conversion_passes_its_stations_and_shows_the_rate(office):
    fc_receipt(office, 1000, 570)
    voucher = services.create_voucher(office.clerk, conversion_body(400, 650))
    flow.attach(office.clerk, voucher)
    described = services.describe(voucher)
    move = described.computation.fc
    # يراه كل من في المسار: السعر وسعر الخروج والفرق الذاهب إلى 21201.
    assert (move.fx_rate, move.exit_rate, move.value, move.book, move.difference) == (
        D("650"),
        D("570"),
        D("260000"),
        D("228000"),
        D("32000"),
    )
    voucher = services.submit(office.clerk, voucher.pk)
    assert voucher.current_station != Station.TREASURER
    snapshot = services.current_snapshot(voucher)
    assert (D(snapshot["fx_rate"]), snapshot["fc_amount"]) == (D("650"), "400.00")
