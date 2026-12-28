"""ما يُقبل في السند: البيان (R4)، المرفق (R19)، فصل المدفوعات (R42)، أغراض القيد اليدوي (R46)،
والحسابات المسموحة لكل نوع وغرض (R55، القسم 8.6 و8.7)."""

import datetime
from decimal import Decimal

import pytest

from accounts import fiscal_service
from accounts.models import FiscalYear, YearStatus
from core import time
from core.models import FinancialPolicy, OfflinePaymentPolicy
from ledger import balances
from ledger.models import JournalEntry
from tests.factories import account, entry, line
from tests.vouchers.flow import (
    advance,
    attach,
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
    swap_roles,
)
from vouchers import present, rules, services
from vouchers.models import JournalPurpose, Voucher, VoucherStatus, VoucherType
from workflow.paths import Station

DAY = datetime.timedelta(days=1)
YEAR_END = JournalPurpose.YEAR_END_ADJUSTMENT
WRITE_OFF = JournalPurpose.WRITE_OFF
CORRECTION = JournalPurpose.CASH_CORRECTION


def _journal(office, purpose, lines, *, attached=True, **fields):
    fields.setdefault("effective_date", time.today())
    voucher = services.create_voucher(office.fm, journal_body(purpose, lines, **fields))
    if attached:
        attach(office.fm, voucher)
    return voucher


def _confirmed(office, voucher):
    """القيد اليدوي: يرسله المدير المالي، يوافق المراجع أو يؤكد، ثم العميد إن لزم."""
    voucher = services.submit(office.fm, voucher.pk)
    route = services.current_snapshot(voucher)["route"]
    if route[-1] == Station.DEAN:
        voucher = services.approve(office.auditor, voucher.pk, version=voucher.version)
        return services.confirm(office.dean, voucher.pk, version=voucher.version)
    return services.confirm(office.auditor, voucher.pk, version=voucher.version)


# ---------- R4 ----------


@pytest.mark.parametrize("text", ["", "    ", "abcd", "  دفع  ", " a b "])
def test_R4_description_shorter_than_five_letters_is_refused_at_save(office, text):
    with refused("DESCRIPTION_TOO_SHORT") as caught:
        services.create_voucher(office.clerk, payment_body(description=text))
    assert "description" in caught.value.fields
    with refused("DESCRIPTION_TOO_SHORT"):
        services.create_voucher(office.revenue, receipt_body(description=text))
    with refused("DESCRIPTION_TOO_SHORT"):
        services.create_voucher(
            office.fm,
            journal_body(YEAR_END, [], description=text, effective_date=time.today()),
        )


@pytest.mark.parametrize("text", ["أ ب ج", "أب جد", "أ  ب   ج", "أ ب\tج د"])
def test_R4_spaces_inside_the_description_do_not_count_toward_five_letters(office, text):
    """المراجعة 11: «أ ب ج» ثلاثة أحرف، والفراغان بينها ليسا حرفين."""
    with refused("DESCRIPTION_TOO_SHORT"):
        services.create_voucher(office.clerk, payment_body(description=text))
    saved = draft_payment(office.clerk)
    with refused("DESCRIPTION_TOO_SHORT"):
        services.update_voucher(office.clerk, saved.pk, payment_body(description=text))
    # والإرسال يعيد الفحص: مسودة قديمة ببيان قصير لا تُرسل.
    Voucher.objects.filter(pk=saved.pk).update(description=text)
    attach(office.clerk, saved)
    with refused("DESCRIPTION_TOO_SHORT"):
        services.submit(office.clerk, saved.pk)


@pytest.mark.parametrize(
    ("text", "kept"), [("أوراق", "أوراق"), ("شراء ورق", "شراء ورق"), (" أ ب ج د هـ ", "أ ب ج د هـ")]
)
def test_R4_exactly_five_letters_pass_and_the_text_keeps_its_spaces(office, text, kept):
    voucher = services.create_voucher(office.clerk, payment_body(description=text))
    assert voucher.description == kept


def test_R4_description_of_five_letters_is_accepted_and_kept_trimmed(office):
    voucher = services.create_voucher(office.clerk, payment_body(description="  شراء   ورق  "))
    assert voucher.description == "شراء ورق"
    saved = draft_payment(office.clerk)
    with refused("DESCRIPTION_TOO_SHORT"):
        services.update_voucher(office.clerk, saved.pk, payment_body(description="abc"))


# ---------- R19 ----------


def test_R19_voucher_on_attachment_account_is_not_sent_without_an_attachment(office):
    voucher = draft_payment(office.clerk, [row("54201", 1000)], attached=False)
    issues = {p.code: p for p in services.describe(voucher).problems}
    assert issues["ATTACHMENT_REQUIRED"].incomplete is True
    with refused("ATTACHMENT_REQUIRED"):
        services.submit(office.clerk, voucher.pk)
    first = attach(office.clerk, voucher)
    services.remove_attachment(office.clerk, voucher.pk, first)
    with refused("ATTACHMENT_REQUIRED"):
        services.submit(office.clerk, voucher.pk)
    attach(office.clerk, voucher)
    assert services.submit(office.clerk, voucher.pk).status == VoucherStatus.IN_APPROVAL
    # حساب لا يلزمه مرفق: سند القبض على الرسوم يُرسل بلا مرفق.
    plain = services.create_voucher(office.revenue, receipt_body([row("41101", 10)]))
    assert services.submit(office.revenue, plain.pk).status == VoucherStatus.IN_APPROVAL


def test_R19_attachment_of_an_approved_version_stays_shown_with_it(office):
    voucher = draft_payment(office.clerk, attached=False)
    first = attach(office.clerk, voucher)
    voucher = services.submit(office.clerk, voucher.pk)
    with refused("VOUCHER_STATE", 409):
        attach(office.clerk, voucher)
    services.return_voucher(office.vice, voucher.pk, reason="الفاتورة غير واضحة", version=1)
    services.remove_attachment(office.clerk, voucher.pk, first)
    with refused("ATTACHMENT_REQUIRED"):
        services.submit(office.clerk, voucher.pk)
    second = attach(office.clerk, voucher)
    voucher = services.submit(office.clerk, voucher.pk)
    assert [a["id"] for a in present.version(voucher, 1)["snapshot"]["attachments"]] == [first]
    assert [a["id"] for a in present.version(voucher, 2)["snapshot"]["attachments"]] == [second]
    shown = {a["id"]: a["removed"] for a in present.detail(office.clerk, voucher)["attachments"]}
    assert shown == {first: True, second: False}


# ---------- R42 ----------


def test_R42_personal_and_purchase_lines_do_not_meet_in_one_voucher(office):
    teacher = payee(office.clerk, "أستاذ متعاون")
    with refused("PAYMENT_CLASSES_MIXED"):
        services.create_voucher(
            office.clerk,
            payment_body([row("51101", 400, payee=teacher), row("54201", 600)]),
        )
    personal = services.create_voucher(
        office.clerk,
        payment_body([row("51101", 400, payee=teacher), row("51101", 100, payee=teacher)]),
    )
    purchase = services.create_voucher(
        office.clerk, payment_body([row("54201", 600), row("54202", 50)])
    )
    assert (personal.gross_total, purchase.gross_total) == (Decimal("500"), Decimal("650"))
    # التعديل لا يُدخل الخلط من الباب الخلفي.
    with refused("PAYMENT_CLASSES_MIXED"):
        services.update_voucher(
            office.clerk,
            purchase.pk,
            payment_body([row("54201", 600), row("51101", 1, payee=teacher)]),
        )
    # سطر على حساب يلزمه مستفيد بلا مستفيد: يُحفظ مسودة ولا يُرسل.
    missing = draft_payment(office.clerk, [row("51101", 400)])
    with refused("PAYEE_REQUIRED"):
        services.submit(office.clerk, missing.pk)


# ---------- R46 ----------


def test_R46_manual_journal_is_taken_for_its_named_purposes_only(office):
    lines = [row("54201", debit=1000), row("11104", credit=1000)]
    today = time.today()
    with refused("PURPOSE_REQUIRED"):
        services.create_voucher(office.fm, journal_body("", lines, effective_date=today))
    # الافتتاحي يولّده المعالج، ولا يُكتب بيد.
    with refused("PURPOSE_NOT_MANUAL"):
        services.create_voucher(
            office.fm, journal_body(JournalPurpose.OPENING, lines, effective_date=today)
        )
    # القيد اليدوي بلا حساب صرف، وسطوره مدين أو دائن.
    with refused("CASH_ACCOUNT_NOT_ALLOWED"):
        services.create_voucher(
            office.fm, journal_body(YEAR_END, lines, cash="11104", effective_date=today)
        )
    with refused("LINE_SIDE_REQUIRED"):
        services.create_voucher(
            office.fm, journal_body(WRITE_OFF, [row("54211", 100)], effective_date=today)
        )
    with refused("LINE_TWO_SIDED"):
        services.create_voucher(
            office.fm,
            journal_body(WRITE_OFF, [row("54211", debit=5, credit=5)], effective_date=today),
        )
    # الغرض والسند الأصلي للقيد اليدوي وحده.
    with refused("PURPOSE_NOT_ALLOWED"):
        services.create_voucher(office.clerk, payment_body(journal_purpose=WRITE_OFF))
    # يُعدّه المدير المالي وحده.
    for other in (office.clerk, office.auditor, office.dean, office.treasurer, office.admin):
        with refused("PERMISSION_DENIED", 403):
            services.create_voucher(other, journal_body(YEAR_END, lines, effective_date=today))


def test_R46_manual_journal_debit_printing_credit_bank_in_a_running_year_is_refused(office):
    """لا يُسجَّل بالقيد اليدوي شراء ولا صرف: تسوية نهاية السنة لسنة انتهت وحدها."""
    lines = [row("54201", debit=1000), row("11104", credit=1000)]
    with refused("ADJUSTMENT_YEAR_NOT_ENDED") as caught:
        services.create_voucher(
            office.fm, journal_body(YEAR_END, lines, effective_date=time.today())
        )
    assert "effective_date" in caught.value.fields
    for purpose, code in (
        (WRITE_OFF, "ACCOUNT_NOT_ALLOWED"),
        (CORRECTION, "ACCOUNT_NOT_ALLOWED"),
    ):
        with refused(code):
            services.create_voucher(
                office.fm, journal_body(purpose, lines, effective_date=time.today())
            )
    assert JournalEntry.objects.count() == 0


def test_R46_unbalanced_journal_is_saved_as_draft_and_not_sent(office):
    voucher = _journal(office, WRITE_OFF, [row("54211", debit=300)], effective_date=time.today())
    with refused("JOURNAL_UNBALANCED"):
        services.submit(office.fm, voucher.pk)


def _into_next_year(office) -> datetime.date:
    """تنتقل الساعة إلى السنة التالية، وتعيد آخر يوم في السنة التي انتهت."""
    ended = time.today().replace(month=12, day=31)
    office.clock.to(ended + 20 * DAY)
    assert fiscal_service.ensure_current_year() == 1
    return ended


def test_R46_year_end_adjustment_is_posted_in_the_ended_year_after_auditor_confirms(office):
    ended = _into_next_year(office)
    lines = [row("54202", debit=250), row("54201", credit=250)]
    # في السنة الجديدة الجارية ما زال مرفوضاً.
    with refused("ADJUSTMENT_YEAR_NOT_ENDED"):
        services.create_voucher(
            office.fm, journal_body(YEAR_END, lines, effective_date=time.today())
        )
    voucher = _journal(office, YEAR_END, lines, attached=False, effective_date=ended)
    with refused("ATTACHMENT_REQUIRED"):
        services.submit(office.fm, voucher.pk)
    attach(office.fm, voucher)
    voucher = services.submit(office.fm, voucher.pk)
    # لا يمس نقداً ولا 21201: المراجع الداخلي يؤكده، ولا يوافق عليه موافقة.
    assert services.current_snapshot(voucher)["route"] == [
        Station.PREPARER,
        Station.INTERNAL_AUDITOR,
    ]
    # المُعدّ لا يؤكد قيده ولو صار هو المراجع (R9).
    swap_roles(office.fm, office.auditor)
    with refused("SEGREGATION_PREPARER", 403):
        services.confirm(office.fm, voucher.pk, version=1)
    swap_roles(office.fm, office.auditor)
    # سنة مقفلة مبدئياً تقبل قيد التسوية وحده (R38).
    FiscalYear.objects.filter(year=ended.year).update(status=YearStatus.SOFT_CLOSED)
    voucher = services.confirm(office.auditor, voucher.pk, version=1)
    assert (voucher.status, voucher.number) == (VoucherStatus.PAID, 1)
    assert voucher.fiscal_year.year == ended.year
    assert voucher.journal_entry.date == ended
    assert voucher.journal_entry.source == "JOURNAL"
    assert entry_lines(voucher) == [
        ("54202", Decimal("250"), Decimal("0"), None),
        ("54201", Decimal("0"), Decimal("250"), None),
    ]


def test_R46_year_end_adjustment_is_refused_in_a_finally_closed_year(office):
    ended = _into_next_year(office)
    FiscalYear.objects.filter(year=ended.year).update(status=YearStatus.CLOSED)
    with refused("YEAR_CLOSED"):
        services.create_voucher(
            office.fm,
            journal_body(
                YEAR_END,
                [row("54202", debit=250), row("54201", credit=250)],
                effective_date=ended,
            ),
        )


# ---------- R55 والقسم 8.7 ----------


def test_R55_payment_of_50000_from_bank_on_54211_is_refused_at_save(office):
    with refused("ACCOUNT_NOT_ALLOWED") as caught:
        services.create_voucher(office.clerk, payment_body([row("54211", 50000)]))
    assert caught.value.details == {"account": "54211", "line": 1}
    assert "lines.1.account" in caught.value.fields
    saved = draft_payment(office.clerk)
    with refused("ACCOUNT_NOT_ALLOWED"):
        services.update_voucher(office.clerk, saved.pk, payment_body([row("54211", 50000)]))


def test_R55_54211_is_taken_in_a_write_off_journal_only_and_dean_confirms_it(office):
    debtor = payee(office.clerk, "مدين بمبلغ صُرف خطأ")
    entry(office.fm, [line("11303", 900, 0, payee=debtor), line("11104", 0, 900)])

    for purpose in (YEAR_END, CORRECTION):
        with refused("ACCOUNT_NOT_ALLOWED"):
            services.create_voucher(
                office.fm,
                journal_body(
                    purpose,
                    [row("54211", debit=500), row("11303", credit=500, payee=debtor)],
                    effective_date=time.today(),
                ),
            )
    with refused("ACCOUNT_NOT_ALLOWED"):
        services.create_voucher(office.revenue, receipt_body([row("54211", 500)]))
    # قيد الإعدام: مدين 54211 ودائن الذمة بمستفيدها، لا غير.
    with refused("WRITE_OFF_SIDE"):
        _journal(
            office,
            WRITE_OFF,
            [row("11303", debit=500, payee=debtor), row("54211", credit=500)],
        )
    with refused("ACCOUNT_NOT_ALLOWED"):
        _journal(office, WRITE_OFF, [row("54211", debit=500), row("11104", credit=500)])
    # R60: الإعدام لا يتجاوز ذمة المستفيد.
    with refused("BALANCE_EXCEEDED"):
        _journal(
            office,
            WRITE_OFF,
            [row("54211", debit=901), row("11303", credit=901, payee=debtor)],
        )

    voucher = _journal(
        office, WRITE_OFF, [row("54211", debit=500), row("11303", credit=500, payee=debtor)]
    )
    voucher = services.submit(office.fm, voucher.pk)
    # إعدام الذمة يؤكده العميد دائماً بعد المراجع، ولا يُرحَّل قبله.
    assert services.current_snapshot(voucher)["route"][-1] == Station.DEAN
    with refused("NOT_FINAL_STATION", 409):
        services.confirm(office.auditor, voucher.pk, version=1)
    voucher = services.approve(office.auditor, voucher.pk, version=1)
    assert voucher.number is None and voucher.status == VoucherStatus.IN_APPROVAL
    voucher = services.confirm(office.dean, voucher.pk, version=1)
    assert voucher.status == VoucherStatus.PAID
    assert entry_lines(voucher) == [
        ("54211", Decimal("500"), Decimal("0"), None),
        ("11303", Decimal("0"), Decimal("500"), debtor.pk),
    ]
    assert balances.balance(account("11303"), payee=debtor) == Decimal("400")


def test_R55_manual_line_on_31103_is_always_refused(office):
    today = time.today()
    with refused("ACCOUNT_NOT_ALLOWED"):
        services.create_voucher(office.clerk, payment_body([row("31103", 100)]))
    with refused("ACCOUNT_NOT_ALLOWED"):
        services.create_voucher(office.revenue, receipt_body([row("31103", 100)]))
    with refused("ACCOUNT_NOT_ALLOWED"):
        services.create_voucher(
            office.clerk,
            {
                "type": VoucherType.TRANSFER,
                "description": "تحويل إلى الاحتياطي",
                "cash_account": account("11104").pk,
                "lines": [row("31103", 100)],
            },
        )
    for purpose in (YEAR_END, WRITE_OFF, CORRECTION):
        for lines in (
            [row("31103", debit=100)],
            [row("31103", credit=100)],
        ):
            with refused("ACCOUNT_SYSTEM") as caught:
                services.create_voucher(
                    office.fm, journal_body(purpose, lines, effective_date=today)
                )
            assert caught.value.details["account"] == "31103"
    # وحتى بعد انتهاء السنة: الاحتياطي يكتبه الإقفال وحده.
    ended = _into_next_year(office)
    with refused("ACCOUNT_SYSTEM"):
        services.create_voucher(
            office.fm,
            journal_body(
                YEAR_END,
                [row("31103", debit=100), row("54201", credit=100)],
                effective_date=ended,
            ),
        )


def test_R55_manual_line_on_21201_only_in_year_end_adjustment_and_waits_for_the_dean(office):
    today = time.today()
    with refused("ACCOUNT_NOT_ALLOWED"):
        services.create_voucher(office.clerk, payment_body([row("21201", 100)]))
    with refused("ACCOUNT_NOT_ALLOWED"):
        services.create_voucher(office.revenue, receipt_body([row("21201", 100)]))
    lines = [row("21201", debit=300), row("41201", credit=300)]
    for purpose in (WRITE_OFF, CORRECTION):
        with refused("ACCOUNT_SYSTEM"):
            services.create_voucher(office.fm, journal_body(purpose, lines, effective_date=today))
    # سنة جارية: لم تستوفِ شروط القسم 8.6.
    with refused("ADJUSTMENT_YEAR_NOT_ENDED"):
        services.create_voucher(office.fm, journal_body(YEAR_END, lines, effective_date=today))

    ended = _into_next_year(office)
    entry(office.fm, [("11104", 300, 0), ("21201", 0, 300)], date=ended)
    voucher = _journal(office, YEAR_END, lines, effective_date=ended)
    voucher = services.submit(office.fm, voucher.pk)
    assert services.current_snapshot(voucher)["route"] == [
        Station.PREPARER,
        Station.INTERNAL_AUDITOR,
        Station.DEAN,
    ]
    # موافقة المراجع لا ترحّله: لا رقم ولا قيد قبل تأكيد العميد.
    with refused("NOT_FINAL_STATION", 409):
        services.confirm(office.auditor, voucher.pk, version=1)
    voucher = services.approve(office.auditor, voucher.pk, version=1)
    assert (voucher.status, voucher.number, voucher.journal_entry) == ("IN_APPROVAL", None, None)
    assert balances.balance(account("21201")) == Decimal("300")
    with refused("PERMISSION_DENIED", 403):
        services.confirm(office.vice, voucher.pk, version=1)
    voucher = services.confirm(office.dean, voucher.pk, version=1)
    assert voucher.status == VoucherStatus.PAID and voucher.fiscal_year.year == ended.year
    assert balances.balance(account("21201")) == Decimal("0")


def test_R55_each_voucher_type_takes_its_own_accounts(office):
    """القسم 8.7: ما يعرضه نموذج كل نوع هو ما يقبله الحفظ، ولا شيء غيره."""
    by_code = {a.code: a for a in rules.line_accounts(VoucherType.PAYMENT)}
    assert {"54201", "12101", "21102", "21105", "41901", "51101"} <= set(by_code)
    for code in (
        "54211",
        "54208",
        "54210",
        "52101",
        "31101",
        "31103",
        "21201",
        "41101",
        "11104",
        "11301",
    ):
        assert code not in by_code, code
        with refused("ACCOUNT_NOT_ALLOWED"):
            services.create_voucher(office.clerk, payment_body([row(code, 10)]))

    receivable = {a.code for a in rules.line_accounts(VoucherType.RECEIPT)}
    assert {"41101", "41202", "21102", "11301", "11303"} <= receivable
    for code in ("41901", "41203", "41204", "54201", "21105", "31103", "11104", "12101"):
        assert code not in receivable, code
        with refused("ACCOUNT_NOT_ALLOWED"):
            services.create_voucher(office.revenue, receipt_body([row(code, 10)]))

    assert {a.code for a in rules.line_accounts(VoucherType.TRANSFER)} == {
        "11101",
        "11102",
        "11103",
        "11104",
    }
    assert {a.code for a in rules.line_accounts(VoucherType.JOURNAL, WRITE_OFF)} == {
        "54211",
        "11303",
    }
    assert {a.code for a in rules.line_accounts(VoucherType.JOURNAL, CORRECTION)} == {
        "11101",
        "11102",
        "11103",
        "11104",
    }
    year_end = {a.code for a in rules.line_accounts(VoucherType.JOURNAL, YEAR_END)}
    assert "21201" in year_end and "54201" in year_end
    assert not {"54211", "31101", "31102", "31103", "52101", "41203", "54210"} & year_end
    assert rules.line_accounts(VoucherType.JOURNAL, JournalPurpose.OPENING) == []
    # حساب الصرف بنك أو خزينة، وطريقة الدفع تطابقه. خزينة العملة تلزمها سعر الصرف (المرحلة 9).
    assert {a.code for a in rules.cash_accounts(VoucherType.PAYMENT)} == {
        "11101",
        "11102",
        "11103",
        "11104",
        "11105",
    }
    assert "11105" not in {a.code for a in rules.cash_accounts(VoucherType.TRANSFER)}
    for cash, method, code in (
        ("54201", "CHEQUE", "CASH_ACCOUNT_INVALID"),
        ("11105", "CASH", "FX_RATE_REQUIRED"),
        ("11106", "CASH", "CASH_ACCOUNT_INVALID"),
        ("11101", "CHEQUE", "PAYMENT_METHOD_MISMATCH"),
        ("11104", "CASH", "PAYMENT_METHOD_MISMATCH"),
    ):
        with refused(code):
            services.create_voucher(office.clerk, payment_body(cash=cash, method=method))
    with refused("LINE_SIDES_NOT_ALLOWED"):
        services.create_voucher(office.clerk, payment_body([row("54201", debit=10)]))


def test_R55_manual_deduction_line_is_refused_in_every_voucher(office):
    """سطور الاستقطاع والدمغة يولّدها النظام وحده (R26)."""
    with refused("ACCOUNT_NOT_ALLOWED"):
        services.create_voucher(office.revenue, receipt_body([row("21105", 5)]))
    ended = _into_next_year(office)
    for code in ("21103", "21104", "21105", "21106"):
        with refused("DEDUCTION_LINE_MANUAL") as caught:
            services.create_voucher(
                office.fm,
                journal_body(
                    YEAR_END,
                    [row("54201", debit=5), row(code, credit=5)],
                    effective_date=ended,
                ),
            )
        assert caught.value.details["account"] == code


# ---------- تصحيح الحساب النقدي (القسم 8.6) ----------


def test_cash_correction_needs_its_original_voucher_and_stays_within_its_amount(office):
    original = paid_payment(office, [row("54201", 1000)])  # مسجَّل على 11104
    right = [row("11104", debit=1000), row("11102", credit=1000)]
    with refused("CORRECTION_ORIGINAL_REQUIRED") as caught:
        _journal(office, CORRECTION, right)
    assert "corrects_voucher" in caught.value.fields
    with refused("CORRECTION_EXCEEDS_ORIGINAL") as caught:
        _journal(
            office,
            CORRECTION,
            [row("11104", debit=1500), row("11102", credit=1500)],
            corrects_voucher=original,
        )
    assert caught.value.details == {"remaining": "1000.00", "requested": "1500.00"}
    # الأصل سند مرحَّل: المسودة والسند في مساره لا يُصحَّحان.
    pending = draft_payment(office.clerk)
    with refused("CORRECTION_ORIGINAL_INVALID"):
        _journal(office, CORRECTION, right, corrects_voucher=pending)
    with refused("VALIDATION_ERROR"):
        services.create_voucher(
            office.fm,
            journal_body(CORRECTION, right, corrects_voucher=original.pk + 500),
        )
    # حسابان نقديان وحدهما، وسطران.
    with refused("ACCOUNT_NOT_ALLOWED"):
        _journal(
            office,
            CORRECTION,
            [row("11104", debit=100), row("54201", credit=100)],
            corrects_voucher=original,
        )
    with refused("CORRECTION_TWO_LINES"):
        _journal(
            office,
            CORRECTION,
            [row("11104", debit=100), row("11102", credit=60), row("11103", credit=40)],
            corrects_voucher=original,
        )
    with refused("CORRECTION_ORIGINAL_NOT_ALLOWED"):
        _journal(
            office,
            WRITE_OFF,
            [row("54211", debit=100)],
            corrects_voucher=original,
        )


def test_cash_correction_of_a_payment_debits_the_wrong_bank_and_credits_the_right_one(office):
    original = paid_payment(office, [row("54201", 1000)])
    # العكس مرفوض: الحساب الذي سُجّل عليه الصرف خطأً يُرد إليه مديناً.
    with refused("CORRECTION_DIRECTION"):
        _journal(
            office,
            CORRECTION,
            [row("11102", debit=1000), row("11104", credit=1000)],
            corrects_voucher=original,
        )
    # ولا حسابان غير حساب الأصل.
    with refused("CORRECTION_DIRECTION"):
        _journal(
            office,
            CORRECTION,
            [row("11103", debit=1000), row("11102", credit=1000)],
            corrects_voucher=original,
        )
    voucher = _journal(
        office,
        CORRECTION,
        [row("11104", debit=600), row("11102", credit=600)],
        corrects_voucher=original,
    )
    voucher = _confirmed(office, voucher)
    assert services.current_snapshot(voucher)["route"] == [
        Station.PREPARER,
        Station.INTERNAL_AUDITOR,
    ]
    assert entry_lines(voucher) == [
        ("11104", Decimal("600"), Decimal("0"), None),
        ("11102", Decimal("0"), Decimal("600"), None),
    ]
    assert balances.balance(account("11104")) == Decimal("-400")
    assert balances.balance(account("11102")) == Decimal("-600")
    # ما صُحّح يُطرح مما بقي من نقد الأصل.
    with refused("CORRECTION_EXCEEDS_ORIGINAL") as caught:
        _journal(
            office,
            CORRECTION,
            [row("11104", debit=500), row("11102", credit=500)],
            corrects_voucher=original,
        )
    assert caught.value.details["remaining"] == "400.00"
    rest = _journal(
        office,
        CORRECTION,
        [row("11104", debit=400), row("11103", credit=400)],
        corrects_voucher=original,
    )
    assert _confirmed(office, rest).status == VoucherStatus.PAID
    assert balances.balance(account("11104")) == Decimal("0")


def test_cash_correction_of_a_receipt_runs_in_the_opposite_direction(office):
    original = receipt(office, [row("41101", 700)])  # قبض مسجَّل على 11104
    with refused("CORRECTION_DIRECTION"):
        _journal(
            office,
            CORRECTION,
            [row("11104", debit=700), row("11102", credit=700)],
            corrects_voucher=original,
        )
    voucher = _journal(
        office,
        CORRECTION,
        [row("11102", debit=700), row("11104", credit=700)],
        corrects_voucher=original,
    )
    voucher = _confirmed(office, voucher)
    assert entry_lines(voucher) == [
        ("11102", Decimal("700"), Decimal("0"), None),
        ("11104", Decimal("0"), Decimal("700"), None),
    ]
    assert balances.balance(account("11104")) == Decimal("0")
    assert balances.balance(account("11102")) == Decimal("700")
    assert balances.balance(account("41101")) == Decimal("700")


# ---------- الإدخال المتأخر (القسم 8.5) ----------


def test_late_entry_follows_the_college_policy_and_keeps_its_paper_reference(office):
    """سند صُرف ورقياً ثم أُدخل: تسمح به سياسة `PAPER_THEN_ENTER` وحدها، بسببه ومرجعه وصوره."""
    late = {
        "late_entry": True,
        "late_entry_reason": "انقطع الاتصال يوم الصرف",
        "paper_ref": "ورقي-17",
    }
    with refused("LATE_ENTRY_NOT_ALLOWED"):
        services.create_voucher(office.clerk, payment_body(**late))
    policy = FinancialPolicy.load()
    policy.offline_payment_policy = OfflinePaymentPolicy.PAPER_THEN_ENTER
    policy.save()
    with refused("LATE_ENTRY_NOT_ALLOWED"):
        services.create_voucher(office.revenue, receipt_body(**late))

    paid_on = time.today()
    office.clock.days(4)
    voucher = services.create_voucher(office.clerk, payment_body(late_entry=True))
    with refused("LATE_ENTRY_REASON_REQUIRED"):
        services.submit(office.clerk, voucher.pk)
    services.update_voucher(office.clerk, voucher.pk, payment_body(**late))
    with refused("ATTACHMENT_REQUIRED"):
        services.submit(office.clerk, voucher.pk)
    attach(office.clerk, voucher)
    voucher = advance(office, services.submit(office.clerk, voucher.pk), paper_signed_on=paid_on)
    # يُرحَّل بتاريخ الصرف الفعلي ولو سبق اعتماده في النظام، ورقمه من السلسلة لا من الورق.
    voucher = services.pay(office.treasurer, voucher.pk, version=1, effective_date=paid_on)
    assert (voucher.effective_date, voucher.journal_entry.date) == (paid_on, paid_on)
    assert (voucher.number, voucher.paper_ref, voucher.late_entry) == (1, "ورقي-17", True)
