"""تصحيح القيد الافتتاحي المرحَّل (QUESTIONS 291): يُعكس كله ويُرحَّل الصحيح معه، ويبقى موثَّقاً."""

from decimal import Decimal

import pytest
from django.db import IntegrityError, transaction

from accounts import fiscal_service
from accounts.models import Period
from core import time
from core.errors import AppError
from core.invariants import check_all
from core.models import AuditLog
from custody import services as custody
from ledger import balances
from ledger.models import JournalEntry
from payroll.models import StaffAdvance
from registers import assets
from registers.models import AssetStatus, FixedAsset
from reports import figures
from tests.custody.helpers import custodian, new_account, update
from tests.factories import account, client_for, entry, line
from tests.payroll.helpers import hire, repay
from tests.vouchers.flow import attach, paid_payment, payee, receipt, refused, row
from vouchers import extensions, opening, services
from vouchers.models import Voucher, VoucherStatus
from workflow.paths import Station

REASON = "أُدخل رصيد حساب واحد وبقيت أرصدة لم تُدخل"
D = Decimal


def _rows(*pairs):
    return [{"account": account(code).pk, "amount": D(str(amount))} for code, amount in pairs]


def _posted(people, rows) -> Voucher:
    """قيد افتتاحي مرحَّل: يرسله المدير المالي ويؤكده المراجع الداخلي."""
    voucher = opening.save(people.fm, rows)
    if any(item.get("assets") for item in rows):
        attach(people.fm, voucher)
    voucher = services.submit(people.fm, voucher.pk)
    return services.confirm(people.auditor, voucher.pk, version=voucher.version)


def _sent(people, rows, reason: str = REASON) -> Voucher:
    voucher = opening.correct(people.fm, rows, reason=reason)
    attach(people.fm, voucher)
    return services.submit(people.fm, voucher.pk)


def _corrected(people, rows, reason: str = REASON) -> Voucher:
    """تصحيح مرحَّل: المدير المالي، ثم المراجع الداخلي، ثم العميد."""
    voucher = _sent(people, rows, reason)
    voucher = services.approve(people.auditor, voucher.pk, version=voucher.version)
    return services.confirm(people.dean, voucher.pk, version=voucher.version)


def _lines(found) -> set[tuple]:
    return {
        (item.account.code, item.debit, item.credit, item.payee_id)
        for item in found.lines.select_related("account")
    }


# ---------- القاعدة 3 و4: القيدان معاً، والمعكوس يبقى موثَّقاً ----------


def test_q291_correction_reverses_the_posted_opening_and_posts_the_right_one_with_it(office):
    wrong = _posted(office, _rows(("11104", 50000)))
    first = wrong.journal_entry
    go_live = wrong.effective_date

    right = _corrected(office, _rows(("11104", 40000), ("11101", 2000), ("21105", 500)))

    wrong.refresh_from_db()
    assert (wrong.status, right.status) == (VoucherStatus.REVERSED, VoucherStatus.PAID)
    assert (right.corrects_voucher, right.description) == (wrong, REASON)
    # القيد الخاطئ باقٍ كما رُحّل، وقيد عكسه مربوط به، والصحيح بعده. الثلاثة بتاريخ بدء التشغيل.
    counter = first.reversed_by.get()
    correct = right.journal_entry
    assert wrong.journal_entry == first
    assert [item.number for item in (first, counter, correct)] == [1, 2, 3]
    assert {item.date for item in (first, counter, correct)} == {go_live}
    assert {item.source for item in (first, counter, correct)} == {"OPENING"}
    assert (counter.voucher, correct.voucher, correct.reverses) == (wrong, right, None)
    assert _lines(first) == {
        ("11104", D("50000"), D("0"), None),
        ("31101", D("0"), D("50000"), None),
    }
    assert _lines(counter) == {
        ("11104", D("0"), D("50000"), None),
        ("31101", D("50000"), D("0"), None),
    }
    assert _lines(correct) == {
        ("11104", D("40000"), D("0"), None),
        ("11101", D("2000"), D("0"), None),
        ("21105", D("0"), D("500"), None),
        ("31101", D("0"), D("41500"), None),
    }
    assert str(wrong.number) in counter.description and REASON in counter.description
    # الأرصدة أرصدة الصحيح وحده.
    assert balances.balance(account("11104")) == D("40000")
    assert balances.balance(account("11101")) == D("2000")
    assert balances.balance(account("21105")) == D("500")
    assert balances.balance(account("31101")) == D("41500")
    assert balances.trial_balance().balanced
    assert check_all() == []
    # رصيد أول المدة في التدفق النقدي صافي سطور الافتتاح، ولا قبض ولا صرف من التصحيح.
    cash = figures.cash(go_live, time.today())
    assert (cash.opening, cash.closing, cash.items) == (D("42000"), D("42000"), [])
    # الساري هو الصحيح، والمعكوس في سجله بما حل محله.
    assert (opening.effective(), opening.current(), opening.correction()) == (right, right, None)
    assert opening.history() == [wrong]
    logged = AuditLog.objects.get(action="OPENING_REVERSED", object_id=wrong.pk)
    assert logged.after["replaced_by"] == right.pk
    assert (logged.before["status"], logged.after["status"]) == ("PAID", "REVERSED")
    assert logged.after["entry"] == counter.number


def test_q291_both_entries_are_posted_or_neither(office, monkeypatch):
    """القاعدة 3: ما فشل بعد قيد العكس يُرجع القيدين معاً، ويبقى القيد الخاطئ سارياً."""
    wrong = _posted(office, _rows(("11104", 50000)))
    voucher = _sent(office, _rows(("11104", 40000)))
    voucher = services.approve(office.auditor, voucher.pk, version=voucher.version)

    def fails(original, replacement):
        assert JournalEntry.objects.count() == 3
        raise AppError("BROKEN_AFTER_ENTRIES", "تعذر إكمال التصحيح.")

    monkeypatch.setattr(extensions, "replaced", fails)
    with refused("BROKEN_AFTER_ENTRIES"):
        services.confirm(office.dean, voucher.pk, version=voucher.version)
    wrong.refresh_from_db()
    voucher.refresh_from_db()
    assert (wrong.status, voucher.status) == (VoucherStatus.PAID, VoucherStatus.IN_APPROVAL)
    assert balances.balance(account("11104")) == D("50000")
    assert not wrong.journal_entry.reversed_by.exists()


# ---------- القاعدة 1 و2: الطلب بسببه ومستنده، والمراجع ثم العميد ----------


def test_q291_correction_is_the_finance_managers_with_a_reason_and_a_document(office):
    rows = _rows(("11104", 40000))
    # لا قيد مرحَّل: الأرصدة تُعدَّل من المعالج، لا بتصحيح.
    opening.save(office.fm, _rows(("11104", 50000)))
    with refused("OPENING_NOT_POSTED", 409):
        opening.correct(office.fm, rows, reason=REASON)
    Voucher.objects.all().delete()

    wrong = _posted(office, _rows(("11104", 50000)))
    for user in (office.auditor, office.dean, office.clerk, office.admin):
        with refused("PERMISSION_DENIED", 403):
            opening.correct(user, rows, reason=REASON)
    for reason in ("", "   ", "خطأ", "خ ط أ في ا ل"):
        with refused("CORRECTION_REASON_REQUIRED"):
            opening.correct(office.fm, rows, reason=reason)
    with refused("LINES_REQUIRED"):
        opening.correct(office.fm, [], reason=REASON)

    voucher = opening.correct(office.fm, rows, reason=f"  {REASON}  ")
    assert (voucher.status, voucher.description) == (VoucherStatus.DRAFT, REASON)
    assert (voucher.corrects_voucher, voucher.effective_date) == (wrong, wrong.effective_date)
    assert AuditLog.objects.filter(action="OPENING_CORRECTION_SAVED", object_id=voucher.pk).exists()
    # الحفظ من جديد يبدّل أرصدة التصحيح نفسه، ولا ينشئ تصحيحاً ثانياً.
    again = opening.correct(office.fm, _rows(("11104", 45000)), reason=REASON)
    assert again.pk == voucher.pk
    assert Voucher.objects.filter(journal_purpose="OPENING").count() == 2
    # بلا مستند لا يُرسل.
    with refused("ATTACHMENT_REQUIRED"):
        services.submit(office.fm, voucher.pk)
    # والمعالج لا يحفظ فوق القيد المرحَّل، والنموذج اليدوي لا يعدّل التصحيح.
    with refused("OPENING_LOCKED", 409):
        opening.save(office.fm, rows)
    wrong.refresh_from_db()
    assert wrong.status == VoucherStatus.PAID
    assert JournalEntry.objects.count() == 1


def test_q291_internal_auditor_approves_then_the_dean_confirms(office):
    wrong = _posted(office, _rows(("11104", 50000)))
    voucher = _sent(office, _rows(("11104", 40000)))
    assert services.current_snapshot(voucher)["route"] == [
        Station.PREPARER,
        Station.INTERNAL_AUDITOR,
        Station.DEAN,
    ]
    # في مساره لا تُعدَّل أرصدته.
    with refused("OPENING_LOCKED", 409):
        opening.correct(office.fm, _rows(("11104", 30000)), reason=REASON)
    # المراجع لا يؤكده وحده، والمدير المالي لا يوافق على ما أعدّه.
    with refused("NOT_FINAL_STATION", 409):
        services.confirm(office.auditor, voucher.pk, version=voucher.version)
    with refused("PERMISSION_DENIED", 403):
        services.approve(office.fm, voucher.pk, version=voucher.version)
    voucher = services.approve(office.auditor, voucher.pk, version=voucher.version)
    assert voucher.current_station == Station.DEAN
    assert JournalEntry.objects.count() == 1
    with refused("PERMISSION_DENIED", 403):
        services.confirm(office.auditor, voucher.pk, version=voucher.version)
    voucher = services.confirm(office.dean, voucher.pk, version=voucher.version)
    wrong.refresh_from_db()
    assert (voucher.status, wrong.status) == (VoucherStatus.PAID, VoucherStatus.REVERSED)


def test_q291_a_returned_or_cancelled_correction_leaves_the_opening_as_posted(office):
    rows = _rows(("12101", 9000), ("11104", 1000))
    rows[0]["assets"] = [{"description": "أجهزة قائمة", "cost": D("9000")}]
    wrong = _posted(office, rows)
    fixed = _rows(("12101", 9000), ("11104", 4000))
    fixed[0]["assets"] = rows[0]["assets"]
    voucher = _sent(office, fixed)
    assert FixedAsset.objects.filter(status=AssetStatus.PENDING).count() == 1
    # العميد يُرجعه: يعود للمدير المالي فيعدّله ويرسله نسخة ثانية.
    voucher = services.approve(office.auditor, voucher.pk, version=voucher.version)
    services.return_voucher(office.dean, voucher.pk, reason="المستند لا يكفي", version=1)
    voucher = opening.correct(office.fm, fixed, reason=REASON)
    voucher = services.submit(office.fm, voucher.pk)
    assert voucher.version == 2
    # ثم يلغيه مُعدّه: لا أثر له، والقيد المرحَّل سارٍ ببطاقاته، ويُبدأ تصحيح جديد.
    services.cancel(office.fm, voucher.pk, reason="لا حاجة للتصحيح")
    wrong.refresh_from_db()
    assert wrong.status == VoucherStatus.PAID
    assert (opening.effective(), opening.correction()) == (wrong, None)
    assert [card.status for card in FixedAsset.objects.all()] == [AssetStatus.IN_USE]
    assert JournalEntry.objects.count() == 1
    assert check_all() == []
    assert opening.correct(office.fm, fixed, reason=REASON).pk != voucher.pk


def test_q291_a_corrected_opening_is_corrected_again_and_each_reversal_stays(office):
    first = _posted(office, _rows(("11104", 50000)))
    second = _corrected(office, _rows(("11104", 40000)))
    third = _corrected(office, _rows(("11104", 45000), ("11101", 100)), "الرصيد الثاني خطأ أيضاً")
    for voucher in (first, second):
        voucher.refresh_from_db()
    assert [item.status for item in (first, second, third)] == ["REVERSED", "REVERSED", "PAID"]
    assert (second.corrects_voucher, third.corrects_voucher) == (first, second)
    assert opening.history() == [first, second]
    assert JournalEntry.objects.filter(source="OPENING").count() == 5
    assert balances.balance(account("11104")) == D("45000")
    assert balances.balance(account("31101")) == D("45100")
    assert check_all() == []


# ---------- القاعدة 5: ما يُرفض ----------


def test_q291_reducing_cash_below_what_was_spent_from_it_is_refused(office):
    """القاعدة 5: التخفيض لا يجعل رصيد نقدية أو بنك سالباً في أي يوم منذ بدء التشغيل."""
    _posted(office, _rows(("11104", 1000), ("11101", 300)))
    paid_payment(office, [row("54201", 800)])
    spent = D("1000") - balances.balance(account("11104"))
    assert spent > 0
    with refused("OPENING_CORRECTION_BALANCE") as caught:
        opening.correct(office.fm, _rows(("11104", 500), ("11101", 300)), reason=REASON)
    assert caught.value.details["account"] == "11104"
    assert caught.value.details["lowest"] == f"{D('1000') - spent:.2f}"
    assert caught.value.details["reduction"] == "500.00"
    # حذف الحساب من الأرصدة تخفيض له إلى صفر.
    with refused("OPENING_CORRECTION_BALANCE"):
        opening.correct(office.fm, _rows(("11101", 300)), reason=REASON)
    # ما يبقي الرصيد غير سالب يُقبل، والزيادة تُقبل.
    right = _corrected(office, _rows(("11104", spent), ("11101", 900)))
    assert right.status == VoucherStatus.PAID
    assert balances.balance(account("11104")) == D("0")
    assert check_all() == []


def test_q291_reducing_a_payee_balance_below_what_was_collected_is_refused(office):
    debtor = payee(office.clerk, "مدين قائم عند البدء")
    owed = {"account": account("11303").pk, "amount": D("300"), "payee": debtor.pk}
    _posted(office, [owed, *_rows(("11104", 1000))])
    receipt(office, [row("11303", 200, payee=debtor)])
    with refused("OPENING_CORRECTION_BALANCE") as caught:
        opening.correct(
            office.fm, [{**owed, "amount": D("150")}, *_rows(("11104", 1000))], reason=REASON
        )
    assert caught.value.details == {
        "account": "11303",
        "payee": debtor.pk,
        "lowest": "100.00",
        "reduction": "150.00",
        "line": 1,
    }
    right = _corrected(office, [{**owed, "amount": D("200")}, *_rows(("11104", 1000))])
    assert right.status == VoucherStatus.PAID
    assert balances.balance(account("11303"), payee=debtor) == D("0")
    assert check_all() == []


def test_q291_closed_go_live_period_refuses_the_correction(office):
    """القاعدة 5: القيدان بتاريخ بدء التشغيل، فلا تصحيح وفترته مقفلة."""
    wrong = _posted(office, _rows(("11104", 50000)))
    period = Period.objects.get(
        start_date__lte=wrong.effective_date, end_date__gte=wrong.effective_date
    )
    fiscal_service.set_period_status(office.fm, period.pk, close=True)
    with refused("PERIOD_CLOSED"):
        opening.correct(office.fm, _rows(("11104", 40000)), reason=REASON)
    # فترة أُقفلت والتصحيح في مساره: لا يُؤكَّد حتى تُفتح.
    fiscal_service.set_period_status(office.fm, period.pk, close=False)
    voucher = _sent(office, _rows(("11104", 40000)))
    voucher = services.approve(office.auditor, voucher.pk, version=voucher.version)
    fiscal_service.set_period_status(office.fm, period.pk, close=True)
    with refused("PERIOD_CLOSED"):
        services.confirm(office.dean, voucher.pk, version=voucher.version)
    fiscal_service.set_period_status(office.fm, period.pk, close=False)
    services.confirm(office.dean, voucher.pk, version=voucher.version)
    assert balances.balance(account("11104")) == D("40000")


def test_q291_foreign_currency_balance_with_later_movement_is_not_corrected(office):
    usd = {"account": account("11105").pk, "fc_amount": D("100"), "fx_rate": D("2.5")}
    _posted(office, [usd, *_rows(("11104", 1000))])
    # بلا حركة بعد الافتتاح يُصحَّح مبلغه وسعره.
    right = _corrected(
        office, [{**usd, "fc_amount": D("80"), "fx_rate": D("3")}, *_rows(("11104", 1000))]
    )
    posted = right.journal_entry.lines.get(account__code="11105")
    assert (posted.fc_amount, posted.fx_rate, posted.debit) == (D("80"), D("3"), D("240"))
    assert check_all() == []
    entry(
        office.fm,
        [
            line("11105", 60, 0, fc_amount=D("20"), fx_rate=D("3")),
            line("21201", 0, 60),
        ],
        source="RECEIPT",
    )
    kept = {**usd, "fc_amount": D("80"), "fx_rate": D("3")}
    with refused("OPENING_CORRECTION_FC_MOVED"):
        opening.correct(
            office.fm, [{**kept, "fx_rate": D("4")}, *_rows(("11104", 1000))], reason=REASON
        )
    with refused("OPENING_CORRECTION_FC_MOVED"):
        opening.correct(office.fm, _rows(("11104", 1000)), reason=REASON)
    # رصيده كما رُحّل لا يمنع تصحيح غيره.
    again = _corrected(office, [kept, *_rows(("11104", 2000))])
    assert again.status == VoucherStatus.PAID
    assert balances.balance(account("11104")) == D("2000")


# ---------- القاعدة 6: السلف وبطاقات الأصول والعهد ----------


def _advance_row(person, amount, *slots):
    month = time.today().replace(day=1)
    return {
        "account": account("11301").pk,
        "amount": D(str(amount)),
        "payee": person.pk,
        "schedule": [
            {"month": month.replace(month=month.month + index), "amount": D(str(value))}
            for index, value in enumerate(slots)
        ],
    }


def _schedule(employee) -> list[D]:
    advance = StaffAdvance.objects.get(employee=employee, opening=True)
    return [item.amount for item in advance.schedule.order_by("number")]


def test_q291_untouched_opening_advance_is_replaced_with_its_corrected_schedule(office):
    ahmed, sara = hire(office, "صاحب سلفة قائمة"), hire(office, "صاحبة سلفة لم تُدخل")
    cash = _rows(("11104", 1000))
    _posted(office, [_advance_row(ahmed.payee, 300, 100, 200), *cash])
    assert _schedule(ahmed) == [D("100"), D("200")]

    _corrected(
        office,
        [_advance_row(ahmed.payee, 450, 150, 150, 150), _advance_row(sara.payee, 80, 80), *cash],
    )
    assert _schedule(ahmed) == [D("150"), D("150"), D("150")]
    assert _schedule(sara) == [D("80")]
    assert StaffAdvance.objects.filter(opening=True).count() == 2
    assert balances.balance(account("11301"), payee=ahmed.payee) == D("450")
    assert check_all() == []
    # وحذف رصيد السلفة من التصحيح يحذف سلفتها.
    _corrected(office, [_advance_row(sara.payee, 80, 80), *cash], "سلفة لم تكن قائمة عند البدء")
    assert not StaffAdvance.objects.filter(employee=ahmed).exists()
    assert balances.balance(account("11301"), payee=ahmed.payee) == D("0")
    assert check_all() == []


def test_q291_opening_advance_with_a_repaid_installment_stays_as_posted(office):
    """القاعدة 6: ما استُعمل بعد الافتتاح لا يتغير بالتصحيح، وما لم يتغير يبقى بسجله."""
    ahmed = hire(office, "صاحب سلفة سدّد منها")
    row_ = _advance_row(ahmed.payee, 300, 100, 200)
    _posted(office, [row_, *_rows(("11104", 1000))])
    advance = StaffAdvance.objects.get(employee=ahmed, opening=True)
    repay(office, advance, 50)

    for changed in (_advance_row(ahmed.payee, 300, 200, 100), _advance_row(ahmed.payee, 400, 400)):
        with refused("OPENING_ADVANCE_IN_USE") as caught:
            opening.correct(office.fm, [changed, *_rows(("11104", 1000))], reason=REASON)
        assert caught.value.details == {"payee": ahmed.payee.pk, "line": 1}
    with refused("OPENING_CORRECTION_BALANCE"):
        opening.correct(office.fm, _rows(("11104", 1000)), reason=REASON)

    # رصيدها وجدولها كما رُحّلا: يُصحَّح غيرها، وتبقى السلفة نفسها بما سُدّد منها.
    _corrected(office, [row_, *_rows(("11104", 7000))])
    assert StaffAdvance.objects.get(employee=ahmed, opening=True).pk == advance.pk
    assert _schedule(ahmed) == [D("100"), D("150")]
    assert balances.balance(account("11301"), payee=ahmed.payee) == D("250")
    assert balances.balance(account("11104")) == D("7050")
    assert check_all() == []


def _cards(*pairs):
    return [{"description": name, "cost": D(str(cost))} for name, cost in pairs]


def _asset_rows(cash, *pairs):
    total = sum(D(str(cost)) for _, cost in pairs)
    rows = _rows(("12101", total), ("11104", cash))
    rows[0]["assets"] = _cards(*pairs)
    return rows


def test_q291_asset_cards_follow_the_correction_and_keep_their_history(office):
    _posted(office, _asset_rows(1000, ("حاسوب", 6000), ("طابعة", 3000)))
    computer = FixedAsset.objects.get(description="حاسوب")
    assets.update_asset(
        office.clerk, computer.pk, location="المعمل", keeper="", status=AssetStatus.IN_USE
    )
    # بطاقة سُجّل عليها تغيير لا تُحذف ولا تتغير تكلفتها بالتصحيح.
    for wrong in (
        _asset_rows(1000, ("طابعة", 3000)),
        _asset_rows(1000, ("حاسوب", 5000), ("طابعة", 3000)),
    ):
        with refused("OPENING_ASSET_IN_USE") as caught:
            opening.correct(office.fm, wrong, reason=REASON)
        assert caught.value.details == {"asset": computer.pk}

    right = _corrected(office, _asset_rows(1000, ("حاسوب", 6000), ("شاشة", 2000)))
    cards = {card.description: card for card in FixedAsset.objects.all()}
    assert set(cards) == {"حاسوب", "شاشة"}
    # البطاقة الباقية هي نفسها بموقعها وسجل تغييرها، على سطر القيد الصحيح.
    kept = cards["حاسوب"]
    assert (kept.pk, kept.location, kept.changes.count()) == (computer.pk, "المعمل", 1)
    assert {card.voucher_line.voucher for card in cards.values()} == {right}
    assert {card.status for card in cards.values()} == {AssetStatus.IN_USE}
    assert balances.balance(account("12101")) == D("8000")
    assert check_all() == []


def test_q291_custody_opening_follows_the_correction_within_its_ceiling(desk):
    person = payee(desk.clerk, "أمين قائم", "STAFF")
    held = {"account": account("11201").pk, "amount": D("700"), "payee": person.pk}
    _posted(desk, [held, *_rows(("11104", 1000))])
    keeper = update(desk, custodian(desk, payee=person), ceiling=D("1000"))
    with refused("CUSTODY_CEILING_EXCEEDED"):
        opening.correct(
            desk.fm, [{**held, "amount": D("1200")}, *_rows(("11104", 1000))], reason=REASON
        )
    _corrected(desk, [{**held, "amount": D("900")}, *_rows(("11104", 1000))])
    assert balances.balance(account("11201"), payee=person) == D("900")
    assert check_all() == []
    # عهدة حُذف رصيدها الافتتاحي بالتصحيح ليست عهدة قائمة عند البدء.
    other = payee(desk.clerk, "أمين لم تكن له عهدة", "STAFF")
    box = new_account(desk)
    extra = {"account": box.pk, "amount": D("50"), "payee": other.pk}
    _corrected(
        desk, [{**held, "amount": D("900")}, extra, *_rows(("11104", 1000))], "عهدة ثانية قائمة"
    )
    second = custodian(desk, payee=other, on=box)
    assert custody.opening_ceiling_allowed(second)
    _corrected(
        desk, [{**held, "amount": D("900")}, *_rows(("11104", 1000))], "العهدة الثانية لم تكن قائمة"
    )
    assert not custody.opening_ceiling_allowed(second)
    assert keeper.ceiling == D("1000")
    assert check_all() == []


# ---------- الواجهة ----------


def test_q291_api_shows_before_after_and_the_reversed_entry(office):
    fm, dean = client_for(office.fm), client_for(office.dean)
    url = "/api/financial-setup/opening/"
    wrong = _posted(office, _rows(("11104", 50000), ("11101", 300)))
    shown = fm.get(url).json()
    assert (shown["can_edit"], shown["can_correct"]) == (False, True)
    assert (shown["correction"], shown["reversed"]) == (None, [])
    assert dean.get(url).json()["can_correct"] is False

    body = {
        "reason": REASON,
        "revision": 0,
        "voucher": None,
        "rows": [
            {"account": account("11104").pk, "amount": "40000.00"},
            {"account": account("21105").pk, "amount": "500.00"},
        ],
    }
    for user in (office.auditor, office.dean, office.clerk):
        denied = client_for(user).put(f"{url}correction/", body, content_type="application/json")
        assert denied.status_code == 403
    short = fm.put(f"{url}correction/", {**body, "reason": "خطأ"}, content_type="application/json")
    assert (short.status_code, short.json()["code"]) == (400, "CORRECTION_REASON_REQUIRED")
    saved = fm.put(f"{url}correction/", body, content_type="application/json")
    assert saved.status_code == 200, saved.content
    saved = saved.json()
    # القيد الساري كما هو، والتصحيح بجانبه بأرصدته وفروقه.
    assert (saved["voucher"]["id"], saved["voucher"]["status"]) == (wrong.pk, "PAID")
    assert saved["can_correct"] is False
    correction = saved["correction"]
    assert (correction["reason"], correction["can_edit"]) == (REASON, True)
    assert correction["voucher"]["actions"] == ["EDIT", "SUBMIT", "DELETE"]
    assert (correction["attachments"], correction["total"]) == (0, "40000.00")
    assert [issue["code"] for issue in correction["issues"]] == ["ATTACHMENT_REQUIRED"]
    assert [
        (
            item["account"]["code"],
            item["before"],
            item["after"],
            item["difference"],
            item["changed"],
            item["system"],
        )
        for item in correction["changes"]
    ] == [
        ("11101", "300.00", "0.00", "-300.00", True, False),
        ("11104", "50000.00", "40000.00", "-10000.00", True, False),
        ("21105", "0.00", "500.00", "500.00", True, False),
        ("31101", "50300.00", "39500.00", "-10800.00", True, True),
    ]
    # نافذة تعرض تصحيحاً قديماً لا تحفظ فوق ما حُفظ بعدها.
    stale = fm.put(f"{url}correction/", body, content_type="application/json")
    assert (stale.status_code, stale.json()["code"]) == (409, "VOUCHER_DRAFT_CHANGED")
    # المراجع والعميد يريان الفروق نفسها قبل التوقيع.
    voucher = Voucher.objects.get(pk=correction["voucher"]["id"])
    attach(office.fm, voucher)
    voucher = services.submit(office.fm, voucher.pk)
    seen = client_for(office.auditor).get(url).json()["correction"]
    assert seen["changes"] == correction["changes"]
    assert (seen["can_edit"], seen["voucher"]["actions"]) == (False, ["APPROVE", "RETURN"])
    detail = client_for(office.auditor).get(f"/api/vouchers/{voucher.pk}/").json()
    assert detail["corrects_voucher"]["id"] == wrong.pk

    voucher = services.approve(office.auditor, voucher.pk, version=voucher.version)
    assert dean.get(url).json()["correction"]["voucher"]["actions"] == ["CONFIRM", "RETURN"]
    services.confirm(office.dean, voucher.pk, version=voucher.version)
    done = fm.get(url).json()
    assert (done["voucher"]["id"], done["correction"], done["can_correct"]) == (
        voucher.pk,
        None,
        True,
    )
    assert [(item["account"]["code"], item["amount"]) for item in done["rows"]] == [
        ("11104", "40000.00"),
        ("21105", "500.00"),
    ]
    counter = JournalEntry.objects.get(reverses=wrong.journal_entry)
    assert [
        {key: item[key] for key in item if key != "reversed_at"} for item in done["reversed"]
    ] == [
        {
            "id": wrong.pk,
            "number": wrong.number,
            "year": wrong.fiscal_year.year,
            "status": "REVERSED",
            "status_label": "معكوس",
            "total": "50300.00",
            "entry_number": wrong.journal_entry.number,
            "reversal_entry_number": counter.number,
            "replaced_by": voucher.pk,
            "replaced_by_number": Voucher.objects.get(pk=voucher.pk).number,
            "reason": REASON,
        }
    ]
    assert done["reversed"][0]["reversed_at"] is not None
    assert fm.get("/api/financial-setup/").json()["opening_status"] == "PAID"


@pytest.mark.parametrize("purpose", ["YEAR_END_ADJUSTMENT", "WRITE_OFF"])
def test_q291_only_an_opening_or_a_cash_correction_names_an_original(office, purpose):
    """الأصل لتصحيح الحساب النقدي ولتصحيح الأرصدة الافتتاحية وحدهما، في القاعدة وفي قيد الجدول."""
    wrong = _posted(office, _rows(("11104", 50000)))
    with pytest.raises(IntegrityError) as caught, transaction.atomic():
        Voucher.objects.filter(pk=wrong.pk).update(
            journal_purpose=purpose, corrects_voucher=wrong.pk
        )
    assert "voucher_corrects_by_purpose" in str(caught.value)
