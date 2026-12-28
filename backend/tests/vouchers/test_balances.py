"""R60: حد الرصيد على رصيد المستفيد لا رصيد الحساب، وسطوره تُجمع، والفحص يُعاد عند الترحيل."""

import datetime
import threading
from decimal import Decimal

import pytest
from django.core.management import call_command
from django.db import connections

from accounts import fiscal_service, payee_service
from core import time
from core.errors import AppError
from core.invariants import check_all
from core.roles import Role
from ledger import balances
from ledger.models import JournalEntry
from tests.factories import UserFactory, account, entry, line
from tests.vouchers.flow import (
    SIGNERS,
    advance,
    draft_payment,
    entry_lines,
    journal_body,
    paid_payment,
    payee,
    payment_body,
    receipt,
    receipt_body,
    refused,
    row,
    submitted_payment,
)
from vouchers import opening, services
from vouchers.models import JournalPurpose, LineKind, VoucherLine, VoucherStatus


def _two_deposits(people):
    """أمانتان في 21102: 20,000 لمستفيد و80,000 لآخر."""
    first = payee(people.clerk, "مودع أول")
    second = payee(people.clerk, "مودع ثانٍ")
    receipt(people, [row("21102", 20000, payee=first)])
    receipt(people, [row("21102", 80000, payee=second)])
    return first, second


def _deposit(who):
    return balances.balance(account("21102"), payee=who)


def test_R60_deposit_refund_is_limited_by_the_payees_balance_not_the_accounts(office):
    first, second = _two_deposits(office)
    assert balances.balance(account("21102")) == Decimal("100000")
    assert (_deposit(first), _deposit(second)) == (Decimal("20000"), Decimal("80000"))

    # رد 60,000 للأول يُرفض ولو كان رصيد الحساب 100,000.
    with refused("BALANCE_EXCEEDED") as caught:
        services.create_voucher(office.clerk, payment_body([row("21102", 60000, payee=first)]))
    assert caught.value.details == {
        "account": "21102",
        "payee": first.pk,
        "balance": "20000.00",
        "requested": "60000.00",
        "line": 1,
    }
    # سطران له مجموعهما أكبر من رصيده يُرفضان: سطور المستفيد نفسه تُجمع.
    with refused("BALANCE_EXCEEDED") as caught:
        services.create_voucher(
            office.clerk,
            payment_body([row("21102", 12000, payee=first), row("21102", 9000, payee=first)]),
        )
    assert caught.value.details["requested"] == "21000.00"
    # كل مستفيد بحدّه: الأول برصيده كله في سطرين، والثاني بجزء من رصيده.
    voucher = draft_payment(
        office.clerk,
        [
            row("21102", 12000, payee=first),
            row("21102", 8000, payee=first),
            row("21102", 70000, payee=second),
        ],
    )
    with refused("BALANCE_EXCEEDED"):
        services.update_voucher(
            office.clerk,
            voucher.pk,
            payment_body([row("21102", 20001, payee=first)]),
        )
    # القبض يزيد الأمانة فلا حد عليه. وسطر بلا مستفيد يُحفظ مسودة ولا يُرسل.
    assert services.create_voucher(
        office.revenue, receipt_body([row("21102", 999999, payee=first)])
    )
    unnamed = draft_payment(office.clerk, [row("21102", 10)])
    with refused("PAYEE_REQUIRED"):
        services.submit(office.clerk, unnamed.pk)


def test_R60_limit_is_checked_again_when_the_voucher_is_paid(office):
    first, second = _two_deposits(office)
    one = advance(office, submitted_payment(office.clerk, [row("21102", 15000, payee=first)]))
    two = advance(office, submitted_payment(office.clerk, [row("21102", 15000, payee=first)]))
    one = services.pay(office.treasurer, one.pk, version=1)
    assert entry_lines(one) == [
        ("21102", Decimal("15000"), Decimal("0"), first.pk),
        ("11104", Decimal("0"), Decimal("15000"), None),
    ]
    with refused("BALANCE_EXCEEDED") as caught:
        services.pay(office.treasurer, two.pk, version=1)
    assert caught.value.details["balance"] == "5000.00"
    two.refresh_from_db()
    assert (two.status, two.number) == (VoucherStatus.READY_TO_PAY, None)
    assert (_deposit(first), _deposit(second)) == (Decimal("5000"), Decimal("80000"))
    # سند مُرجَع يُعاد إرساله: الحد يُفحص عند الإرسال أيضاً.
    services.return_voucher(office.treasurer, two.pk, reason="تجاوز رصيد الأمانة", version=1)
    with refused("BALANCE_EXCEEDED"):
        services.submit(office.clerk, two.pk)


def test_R60_receivable_collection_and_write_off_stay_within_the_debtors_balance(office):
    debtor = payee(office.clerk, "مدين")
    other = payee(office.clerk, "مدين أخرى")
    entry(
        office.fm,
        [
            line("11303", 300, 0, payee=debtor),
            line("11303", 5000, 0, payee=other),
            line("11104", 0, 5300),
        ],
    )
    with refused("BALANCE_EXCEEDED"):
        services.create_voucher(office.revenue, receipt_body([row("11303", 301, payee=debtor)]))
    paid = receipt(office, [row("11303", 300, payee=debtor)])
    assert entry_lines(paid)[1] == ("11303", Decimal("0"), Decimal("300"), debtor.pk)
    with refused("BALANCE_EXCEEDED"):
        services.create_voucher(office.revenue, receipt_body([row("11303", 1, payee=debtor)]))
    assert balances.balance(account("11303"), payee=other) == Decimal("5000")


def test_R60_merged_payee_is_limited_by_the_balance_of_the_record_he_joined(office):
    first, second = _two_deposits(office)
    payee_service.merge_payees(office.fm, first.pk, second.pk)
    first.refresh_from_db()
    assert (first.merged_into, first.is_active) == (second, False)
    # رصيد المدموج يُقرأ في أصله، والقيود القديمة لم تُمس.
    assert _deposit(second) == Decimal("100000")
    assert JournalEntry.objects.filter(lines__payee=first).count() == 1
    with refused("PAYEE_MERGED"):
        services.create_voucher(office.clerk, payment_body([row("21102", 10, payee=first)]))
    with refused("BALANCE_EXCEEDED"):
        services.create_voucher(office.clerk, payment_body([row("21102", 100001, payee=second)]))
    voucher = paid_payment(office, [row("21102", 100000, payee=second)])
    assert voucher.status == VoucherStatus.PAID
    assert _deposit(second) == Decimal("0") == balances.balance(account("21102"))
    assert check_all() == []


def test_R60_opening_stamp_liability_is_remitted_once_and_no_manual_deduction_line(office):
    """افتتاح فيه رصيد دائن 500 في 21105: يتولد سطره، ويُورَّد مرة واحدة."""
    saved = opening.save(
        office.fm,
        [
            {"account": account("11104").pk, "amount": Decimal("10000")},
            {"account": account("21105").pk, "amount": Decimal("500")},
        ],
    )
    generated = {
        (item.account.code, item.debit, item.credit)
        for item in saved.lines.select_related("account")
    }
    assert generated == {
        ("11104", Decimal("10000"), Decimal("0")),
        ("21105", Decimal("0"), Decimal("500")),
        ("31101", Decimal("0"), Decimal("9500")),
    }
    saved = services.submit(office.fm, saved.pk)
    saved = services.confirm(office.auditor, saved.pk, version=1)
    assert saved.journal_entry.source == "OPENING"
    assert balances.balance(account("21105")) == Decimal("500")

    with refused("BALANCE_EXCEEDED") as caught:
        services.create_voucher(office.clerk, payment_body([row("21105", 501)]))
    assert caught.value.details["payee"] is None and caught.value.details["balance"] == "500.00"
    remittance = paid_payment(office, [row("21105", 500)])
    assert entry_lines(remittance) == [
        ("21105", Decimal("500"), Decimal("0"), None),
        ("11104", Decimal("0"), Decimal("500"), None),
    ]
    assert balances.balance(account("21105")) == Decimal("0")
    # طلب توريد ثانٍ يُرفض: لا رصيد يُورَّد.
    for amount in (500, 1):
        with refused("BALANCE_EXCEEDED"):
            services.create_voucher(office.clerk, payment_body([row("21105", amount)]))

    # إنشاء سطر استقطاع يدوي ما زال مرفوضاً في كل سند.
    with refused("ACCOUNT_NOT_ALLOWED"):
        services.create_voucher(office.revenue, receipt_body([row("21105", 5)]))
    with refused("DEDUCTION_LINE_MANUAL"):
        services.create_voucher(
            office.fm,
            journal_body(
                JournalPurpose.YEAR_END_ADJUSTMENT,
                [row("54201", debit=5), row("21105", credit=5)],
                effective_date=time.today(),
            ),
        )
    assert not VoucherLine.objects.exclude(kind=LineKind.NORMAL).exists()
    assert check_all() == []


# ---------- الرصيد في تاريخ القيد، لا رصيد اليوم (المراجعة 07) ----------


def _debt(people, who, amount, on=None):
    """ذمة على 11303 للمستفيد بتاريخها."""
    return entry(
        people.fm, [line("11303", amount, 0, payee=who), line("11104", 0, amount)], date=on
    )


def _owed(who, as_of=None):
    return balances.balance(account("11303"), payee=who, as_of=as_of)


def test_R60_collection_dated_before_the_debt_arose_is_refused(office, invariants_hold):
    office.clock.to(time.today().replace(month=6, day=10))
    today = time.today()
    yesterday = today - datetime.timedelta(days=1)
    debtor, other = payee(office.clerk, "مدين"), payee(office.clerk, "مدين أخرى")
    _debt(office, debtor, 300)
    _debt(office, other, 5000, on=yesterday)
    entries = JournalEntry.objects.count()

    # الذمة نشأت اليوم: تحصيلها بتاريخ أمس يجعل رصيد أمس سالب 300.
    early = receipt_body([row("11303", 300, payee=debtor)], effective_date=yesterday)
    with refused("BALANCE_EXCEEDED") as caught:
        services.create_voucher(office.revenue, early)
    assert caught.value.details == {
        "account": "11303",
        "payee": debtor.pk,
        "balance": "0.00",
        "requested": "300.00",
        "as_of": yesterday.isoformat(),
        "line": 1,
    }
    assert JournalEntry.objects.count() == entries
    # ذمة المستفيد الآخر قائمة من أمس: تحصيلها بتاريخه يمر.
    receipt(office, [row("11303", 5000, payee=other)], effective_date=yesterday)
    # وبعد نشوء الذمة يُقبل ما دام الرصيد كافياً.
    paid = receipt(office, [row("11303", 300, payee=debtor)], effective_date=today)
    assert (paid.status, _owed(debtor), _owed(debtor, yesterday)) == (VoucherStatus.PAID, 0, 0)


def test_R60_backdated_collection_that_overdraws_a_later_day_is_refused(office, invariants_hold):
    """رصيد اليوم موجب، لكن التحصيل بأثر رجعي يجعل رصيد يوم لاحق لتاريخه سالباً."""
    office.clock.to(time.today().replace(month=6, day=10))
    today = time.today()

    def ago(days):
        return today - datetime.timedelta(days=days)

    debtor = payee(office.clerk, "مدين")
    _debt(office, debtor, 300, on=ago(5))
    receipt(office, [row("11303", 300, payee=debtor)], effective_date=ago(2))
    _debt(office, debtor, 300)
    assert (_owed(debtor, ago(4)), _owed(debtor, ago(2)), _owed(debtor)) == (300, 0, 300)

    backdated = receipt_body([row("11303", 300, payee=debtor)], effective_date=ago(4))
    with refused("BALANCE_EXCEEDED") as caught:
        services.create_voucher(office.revenue, backdated)
    assert caught.value.details["balance"] == "0.00"
    # بتاريخ اليوم الرصيد 300 ولا يوم بعده: يُقبل.
    receipt(office, [row("11303", 300, payee=debtor)], effective_date=today)
    assert _owed(debtor) == 0


def test_R60_date_of_the_entry_is_checked_again_when_the_receipt_is_confirmed(office):
    """سند أُرسل وذمته قائمة، ثم حُصّلت بتاريخ لاحق قبل تأكيده: تأكيده يُرفض بلا رقم ولا قيد."""
    office.clock.to(time.today().replace(month=6, day=10))
    today = time.today()
    debtor = payee(office.clerk, "مدين")
    _debt(office, debtor, 300, on=today - datetime.timedelta(days=5))
    waiting = services.create_voucher(
        office.revenue,
        receipt_body(
            [row("11303", 300, payee=debtor)], effective_date=today - datetime.timedelta(days=3)
        ),
    )
    waiting = services.submit(office.revenue, waiting.pk)
    # تحصيل أمس صفّر الرصيد، ثم نشأت ذمة جديدة اليوم: رصيد اليوم 300 ورصيد أمس صفر.
    receipt(
        office,
        [row("11303", 300, payee=debtor)],
        effective_date=today - datetime.timedelta(days=1),
    )
    _debt(office, debtor, 300)
    entries = JournalEntry.objects.count()
    signer = getattr(office, SIGNERS[waiting.current_station])
    with refused("BALANCE_EXCEEDED"):
        services.confirm(signer, waiting.pk, version=waiting.version)
    waiting.refresh_from_db()
    assert (waiting.number, JournalEntry.objects.count()) == (None, entries)


def test_I8_payee_balance_that_was_negative_on_a_past_day_is_reported(office):
    """رصيد اليوم صفر، ورصيد أمس سالب 300: فحص الرصيد الأخير وحده لا يراه."""
    office.clock.to(time.today().replace(month=6, day=10))
    yesterday = time.today() - datetime.timedelta(days=1)
    debtor = payee(office.clerk, "مدين")
    assert check_all() == []
    _debt(office, debtor, 300)
    entry(
        office.fm,
        [line("11104", 300, 0), line("11303", 0, 300, payee=debtor)],
        date=yesterday,
    )
    assert _owed(debtor) == 0
    (violation,) = check_all()
    assert (violation.invariant, violation.subject) == ("I8", f"Payee#{debtor.pk}@11303")
    assert yesterday.strftime("%d/%m/%Y") in violation.message and "300" in violation.message


# ---------- التزامن: معاملات تُثبَّت فعلاً ----------


@pytest.fixture
def committed_office(committed_db):
    from types import SimpleNamespace

    roles = {
        "dean": Role.DEAN,
        "vice": Role.VICE_DEAN,
        "fm": Role.FINANCE_MANAGER,
        "auditor": Role.INTERNAL_AUDITOR,
        "treasurer": Role.TREASURER,
        "clerk": Role.EXPENSE_CLERK,
        "revenue": Role.REVENUE_CLERK,
    }
    people = SimpleNamespace(
        **{name: UserFactory(username=name, role=role) for name, role in roles.items()}
    )
    call_command("seed_chart", verbosity=0)
    fiscal_service.set_go_live(people.fm, time.today().replace(month=1, day=1))
    return people


def test_R60_two_concurrent_refunds_of_15000_one_succeeds_and_the_other_payee_keeps_80000(
    committed_office,
):
    """طلبان متزامنان للمستفيد نفسه بـ 15,000 كلٌّ ورصيده 20,000: ينجح واحد، بخيوط فعلية."""
    people = committed_office
    first, second = _two_deposits(people)
    vouchers = [
        advance(people, submitted_payment(people.clerk, [row("21102", 15000, payee=first)]))
        for _ in range(2)
    ]
    start = threading.Barrier(2)
    outcomes: list[str] = []
    errors: list[BaseException] = []

    def pay(voucher_id: int) -> None:
        try:
            start.wait(timeout=30)
            services.pay(people.treasurer, voucher_id, version=1)
            outcomes.append("PAID")
        except AppError as error:
            outcomes.append(error.app_code)
        except BaseException as error:  # noqa: BLE001 - يُعاد رفعه في الخيط الرئيسي
            errors.append(error)
        finally:
            connections.close_all()

    threads = [threading.Thread(target=pay, args=(voucher.pk,)) for voucher in vouchers]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=120)
    assert not errors, errors
    assert sorted(outcomes) == ["BALANCE_EXCEEDED", "PAID"]
    for voucher in vouchers:
        voucher.refresh_from_db()
    assert sorted(v.status for v in vouchers) == ["PAID", "READY_TO_PAY"]
    assert sorted(v.number or 0 for v in vouchers) == [0, 1]
    assert (_deposit(first), _deposit(second)) == (Decimal("5000"), Decimal("80000"))
    assert JournalEntry.objects.filter(source="PAYMENT").count() == 1
    assert check_all() == []


def test_R60_two_concurrent_collections_of_one_debt_one_succeeds(committed_office):
    """تحصيلان متزامنان لذمة واحدة 300: ينجح واحد، بخيوط فعلية."""
    people = committed_office
    debtor = payee(people.clerk, "مدين")
    _debt(people, debtor, 300)
    waiting = [
        services.submit(
            people.revenue,
            services.create_voucher(
                people.revenue, receipt_body([row("11303", 300, payee=debtor)])
            ).pk,
        )
        for _ in range(2)
    ]
    start = threading.Barrier(2)
    outcomes: list[str] = []
    errors: list[BaseException] = []

    def confirm(voucher) -> None:
        try:
            start.wait(timeout=30)
            signer = getattr(people, SIGNERS[voucher.current_station])
            services.confirm(signer, voucher.pk, version=voucher.version)
            outcomes.append("PAID")
        except AppError as error:
            outcomes.append(error.app_code)
        except BaseException as error:  # noqa: BLE001 - يُعاد رفعه في الخيط الرئيسي
            errors.append(error)
        finally:
            connections.close_all()

    threads = [threading.Thread(target=confirm, args=(voucher,)) for voucher in waiting]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=120)
    assert not errors, errors
    assert sorted(outcomes) == ["BALANCE_EXCEEDED", "PAID"]
    assert _owed(debtor) == 0
    assert JournalEntry.objects.filter(source="RECEIPT").count() == 1
    assert check_all() == []
