"""الاحتياط: المناقلة منه (R23، R24)، تأكيد أعضاء اللجنة، والاعتماد الإضافي (R58). وثابته I4 بعد كل خطوة."""

import datetime
import inspect
from decimal import Decimal

import pytest

from budgets import reserve_service
from budgets.models import ReserveSupplement, ReserveTransfer
from core import time
from core.errors import AppError
from core.invariants import check_all
from core.models import FinancialPolicy, Notification
from core.roles import Role
from ledger import balances
from tests.budgets.helpers import (
    WIDE,
    approved_budget,
    available,
    document,
    item,
    reserve_available,
    reserve_item,
    transfer,
)
from tests.factories import UserFactory, account, entry
from tests.vouchers.flow import advance, refused, row, submitted_payment
from vouchers import services
from workflow.paths import Station

D = Decimal
PRINTS = "2-17"


def _year() -> int:
    return time.today().year


def _lines(made) -> list[tuple]:
    return [
        (line.account.code, line.debit, line.credit)
        for line in made.lines.select_related("account").order_by("line_no")
    ]


def _reserve_books() -> Decimal:
    """رصيد حساب الاحتياطي 31103: يطابق متاح الاحتياط بعد كل خطوة (I4)."""
    assert check_all() == []
    return balances.balance(account("31103"))


# ---------- R23 و R24 ----------


def test_R23_cover_comes_from_the_reserve_item_only(desk, invariants_hold):
    approved_budget(desk, {PRINTS: 1000}, reserve=5000)
    # لا مناقلة إلى الاحتياط نفسه، ولا مصدر غيره: المناقلة لا تعرف بنداً تأخذ منه.
    with refused("TRANSFER_ITEM_INVALID"):
        transfer(desk, reserve_item().code, 100)
    fields = {field.name for field in ReserveTransfer._meta.get_fields()}
    assert "to_item" in fields and not {"from_item", "source_item"} & fields
    assert "from_item_id" not in inspect.signature(reserve_service.create_transfer).parameters

    done = transfer(desk, PRINTS, 400)
    assert (done.status, done.executed_by) == ("EXECUTED", desk.auditor)
    assert (done.journal_entry.source, done.journal_entry.date) == ("RESERVE_RELEASE", time.today())
    assert _lines(done.journal_entry) == [
        ("31103", D("400"), D("0")),
        ("31102", D("0"), D("400")),
    ]
    # زاد البند ونقص الاحتياط بالمبلغ نفسه، ولم يتغير بند غيرهما.
    assert (available(PRINTS), reserve_available()) == (D("1400"), D("4600"))
    assert available("2-16") == WIDE
    assert _reserve_books() == D("4600")


def test_R24_transfer_is_made_by_the_internal_auditor_with_minutes_within_the_reserve(
    desk, invariants_hold
):
    approved_budget(desk, {PRINTS: 1000}, reserve=20000)
    for other in (desk.dean, desk.vice, desk.fm, desk.treasurer, desk.clerk, desk.admin):
        with pytest.raises(AppError) as caught:
            reserve_service.create_transfer(
                other,
                _year(),
                to_item_id=item(PRINTS).pk,
                amount=D("100"),
                meeting_date=time.today(),
                attendees="أعضاء اللجنة",
                minutes_id=None,
            )
        assert caught.value.status_code == 403, other.username
    with refused("ATTACHMENT_REQUIRED"):
        transfer(desk, PRINTS, 100, minutes_id=None)
    with refused("ATTACHMENT_INVALID"):
        transfer(desk, PRINTS, 100, minutes_id=document(desk.vice))
    with refused("RESERVE_INSUFFICIENT", 409) as caught:
        transfer(desk, PRINTS, 20001)
    assert caught.value.details == {"available": "20000.00", "amount": "20001.00"}
    with refused("AMOUNT_INVALID"):
        transfer(desk, PRINTS, 0)
    with refused("DATE_FUTURE"):
        transfer(desk, PRINTS, 100, meeting_date=time.today() + datetime.timedelta(days=1))
    with refused("ATTENDEES_REQUIRED"):
        transfer(desk, PRINTS, 100, attendees=" ")
    assert not ReserveTransfer.objects.exists()

    done = transfer(desk, PRINTS, 20000)
    # المحضر مربوط بالمناقلة، فيُفتح بقواعد اطلاعها.
    assert (done.minutes.content_type.model, done.minutes.object_id) == (
        "reservetransfer",
        done.pk,
    )
    assert (available(PRINTS), reserve_available()) == (D("21000"), D("0"))
    assert _reserve_books() == D("0")
    with refused("RESERVE_INSUFFICIENT", 409):
        transfer(desk, PRINTS, 1)
    # أعضاء اللجنة يُشعَرون بالتنفيذ في كل الأحوال.
    told = Notification.objects.filter(kind="RESERVE_TRANSFER")
    assert sorted(told.values_list("user__username", flat=True)) == ["dean", "fm", "vice"]


def test_reserve_transfer_needs_an_approved_budget_of_an_open_year(desk):
    with refused("BUDGET_NOT_APPROVED", 409):
        transfer(desk, PRINTS, 10)


# ---------- تأكيد أعضاء اللجنة ----------


def test_transfer_waits_for_every_committee_member_when_the_policy_requires_it(
    desk, invariants_hold
):
    policy = FinancialPolicy.load()
    policy.reserve_transfer_member_confirmation = True
    policy.save()
    member = UserFactory(username="member", role=Role.EXPENSE_CLERK, reserve_committee_member=True)
    approved_budget(desk, {PRINTS: 1000}, reserve=5000)
    held = advance(
        desk, submitted_payment(desk.clerk, [row("54201", 1500)]), until=Station.INTERNAL_AUDITOR
    )
    with pytest.raises(AppError):
        services.approve(desk.auditor, held.pk, version=held.version)

    pending = transfer(desk, PRINTS, 500, held_voucher_id=held.pk)
    assert (pending.status, pending.journal_entry) == ("PENDING_MEMBERS", None)
    # لا أثر قبل التنفيذ: لا على البند ولا على الاحتياط ولا على السند المعلَّق.
    assert (available(PRINTS), reserve_available()) == (D("1000"), D("5000"))
    waiting = [seat["label"] for seat in reserve_service.pending_seats(pending)]
    assert waiting == ["العميد", "الوكيل", "المدير المالي", member.full_name]
    with refused("TRANSFER_AWAITING_MEMBERS", 409):
        reserve_service.execute_transfer(desk.auditor, pending.pk)

    # غير الأعضاء لا يؤكدون، والعضو يؤكد مرة واحدة.
    for other in (desk.auditor, desk.treasurer, desk.clerk, desk.admin, desk.viewer):
        with refused("PERMISSION_DENIED", 403):
            reserve_service.confirm_transfer(other, pending.pk)
    for who in (desk.dean, desk.vice, desk.fm):
        reserve_service.confirm_transfer(who, pending.pk)
    with refused("ALREADY_CONFIRMED", 409):
        reserve_service.confirm_transfer(desk.dean, pending.pk)
    with refused("TRANSFER_AWAITING_MEMBERS", 409):
        reserve_service.execute_transfer(desk.auditor, pending.pk)
    reserve_service.confirm_transfer(member, pending.pk)
    assert reserve_service.pending_seats(pending) == []

    # التنفيذ للمراجع الداخلي وحده (R24).
    with refused("PERMISSION_DENIED", 403):
        reserve_service.execute_transfer(desk.fm, pending.pk)
    done = reserve_service.execute_transfer(desk.auditor, pending.pk)
    assert (done.status, done.executed_by) == ("EXECUTED", desk.auditor)
    assert (available(PRINTS), reserve_available()) == (D("1500"), D("4500"))
    held.refresh_from_db()
    assert held.status == "IN_APPROVAL"
    with refused("TRANSFER_NOT_PENDING", 409):
        reserve_service.execute_transfer(desk.auditor, pending.pk)
    told = Notification.objects.filter(kind="RESERVE_TRANSFER", title__startswith="نُفّذت")
    assert sorted(told.values_list("user__username", flat=True)) == [
        "dean",
        "fm",
        "member",
        "vice",
    ]


def test_pending_transfer_can_be_withdrawn_and_is_rechecked_at_execution(desk, invariants_hold):
    policy = FinancialPolicy.load()
    policy.reserve_transfer_member_confirmation = True
    policy.save()
    approved_budget(desk, {PRINTS: 1000}, reserve=500)
    first = transfer(desk, PRINTS, 400)
    second = transfer(desk, PRINTS, 400)
    for pending in (first, second):
        for who in (desk.dean, desk.vice, desk.fm):
            reserve_service.confirm_transfer(who, pending.pk)
    reserve_service.execute_transfer(desk.auditor, first.pk)
    # الثانية أُكّدت والاحتياط يكفيها، ثم نقص: التنفيذ يعيد الفحص.
    with refused("RESERVE_INSUFFICIENT", 409):
        reserve_service.execute_transfer(desk.auditor, second.pk)
    with refused("PERMISSION_DENIED", 403):
        reserve_service.withdraw_transfer(desk.fm, second.pk)
    withdrawn = reserve_service.withdraw_transfer(desk.auditor, second.pk)
    assert withdrawn.status == "CANCELLED"
    assert (available(PRINTS), reserve_available()) == (D("1400"), D("100"))


def test_dean_deputy_confirms_the_deans_seat_during_a_delegation(desk):
    from core.models import Delegation, DelegationStatus

    policy = FinancialPolicy.load()
    policy.reserve_transfer_member_confirmation = True
    policy.save()
    approved_budget(desk, {PRINTS: 1000}, reserve=500)
    pending = transfer(desk, PRINTS, 100)
    Delegation.objects.create(
        principal=desk.dean,
        deputy=desk.dean_deputy,
        role=Role.DEAN,
        start_date=time.today(),
        end_date=time.today(),
        reason="سفر العميد",
        status=DelegationStatus.ACTIVE,
        requested_by=desk.admin,
    )
    with refused("DELEGATION_ACTIVE", 403):
        reserve_service.confirm_transfer(desk.dean, pending.pk)
    reserve_service.confirm_transfer(desk.dean_deputy, pending.pk)
    done = pending.confirmations.get()
    assert (done.seat, done.user, done.acting_for.principal) == (
        Role.DEAN,
        desk.dean_deputy,
        desk.dean,
    )


# ---------- حساب مال الاحتياط ----------


def test_transfer_moves_cash_when_the_reserve_has_its_own_cash_account(desk, invariants_hold):
    """حين يكون `reserve_cash_account` محدداً: مدين الحساب الجاري المستلم، دائن حساب مال الاحتياط."""
    fund = account("11106")
    fund.is_active = True
    fund.save()
    policy = FinancialPolicy.load()
    policy.reserve_cash_account = fund
    policy.save()
    entry(desk.fm, [("11106", 900, 0), ("31101", 0, 900)], source="OPENING")
    approved_budget(desk, {PRINTS: 1000}, reserve=5000)

    with refused("CASH_ACCOUNT_REQUIRED"):
        transfer(desk, PRINTS, 300)
    with refused("CASH_ACCOUNT_REQUIRED"):
        transfer(desk, PRINTS, 300, to_cash_account_id=fund.pk)
    with refused("RESERVE_CASH_INSUFFICIENT", 409):
        transfer(desk, PRINTS, 901, to_cash_account_id=account("11104").pk)
    done = transfer(desk, PRINTS, 300, to_cash_account_id=account("11104").pk)
    assert _lines(done.journal_entry) == [
        ("31103", D("300"), D("0")),
        ("31102", D("0"), D("300")),
        ("11104", D("300"), D("0")),
        ("11106", D("0"), D("300")),
    ]
    assert balances.balance(fund) == D("600")


def test_cash_account_is_refused_when_reserve_money_sits_in_current_accounts(desk):
    approved_budget(desk, {PRINTS: 1000}, reserve=5000)
    with refused("CASH_ACCOUNT_NOT_ALLOWED"):
        transfer(desk, PRINTS, 300, to_cash_account_id=account("11104").pk)


# ---------- R58: الاعتماد الإضافي ----------


def _supplement(people, amount, **fields):
    fields.setdefault("decision_id", document(people.vice))
    return reserve_service.request_supplement(people.vice, _year(), amount=D(str(amount)), **fields)


def test_R58_supplement_for_the_reserve_takes_effect_only_after_the_dean_confirms(
    desk, invariants_hold
):
    """احتياط متاحه 20,000 وعجز 50,000: المناقلة تُرفض. اعتماد 30,000 يؤكده العميد، ثم تمر."""
    from budgets import control

    approved_budget(desk, {PRINTS: 100000}, reserve=20000)
    owner = advance(
        desk, submitted_payment(desk.clerk, [row("54201", 150000)]), until=Station.INTERNAL_AUDITOR
    )
    # الحجز أثر السند كاملاً، بدمغته، كما يحجزه الإرسال (I5).
    sent = {item(PRINTS).pk: D("150000"), item("2-40").pk: D("1")}
    control.replace_post_fact(owner, control.year_of(time.today()), sent)
    assert (available(PRINTS), reserve_available()) == (D("-50000"), D("20000"))
    with refused("RESERVE_INSUFFICIENT", 409):
        transfer(desk, PRINTS, 50000)
    assert _reserve_books() == D("20000")

    # يُدخله الوكيل وحده، بقرار اللجنة مرفقاً.
    for other in (desk.dean, desk.fm, desk.auditor, desk.admin):
        with pytest.raises(AppError) as caught:
            reserve_service.request_supplement(other, _year(), amount=D("30000"), decision_id=None)
        assert caught.value.status_code == 403
    with refused("ATTACHMENT_REQUIRED"):
        _supplement(desk, 30000, decision_id=None)
    with refused("AMOUNT_INVALID"):
        _supplement(desk, 0)
    request = _supplement(desk, 30000)
    assert (request.status, request.journal_entry) == ("PENDING_DEAN", None)
    # لا يسري قبل تأكيد العميد.
    assert reserve_available() == D("20000")
    with refused("RESERVE_INSUFFICIENT", 409):
        transfer(desk, PRINTS, 50000)
    assert _reserve_books() == D("20000")
    for other in (desk.vice, desk.fm, desk.auditor):
        with refused("PERMISSION_DENIED", 403):
            reserve_service.decide_supplement(other, request.pk, confirm=True)

    done = reserve_service.decide_supplement(desk.dean, request.pk, confirm=True)
    assert (done.status, done.confirmed_by) == ("APPROVED", desk.dean)
    assert done.journal_entry.source == "RESERVE_EARMARK"
    assert _lines(done.journal_entry) == [
        ("31102", D("30000"), D("0")),
        ("31103", D("0"), D("30000")),
    ]
    assert reserve_available() == D("50000") == _reserve_books()
    with refused("REQUEST_NOT_PENDING", 409):
        reserve_service.decide_supplement(desk.dean, request.pk, confirm=True)

    # ثم مناقلة عادية منه تغطي العجز.
    transfer(desk, PRINTS, 50000)
    assert (available(PRINTS), reserve_available()) == (D("0"), D("0"))
    assert _reserve_books() == D("0")


def test_R58_supplement_has_no_path_for_a_non_reserve_item(desk, invariants_hold):
    approved_budget(desk, {PRINTS: 1000}, reserve=100)
    # الاعتماد الإضافي لا يحمل بنداً: لا حقل له في السجل ولا في الخدمة.
    fields = {field.name for field in ReserveSupplement._meta.get_fields()}
    assert not {"item", "to_item"} & fields
    parameters = inspect.signature(reserve_service.request_supplement).parameters
    assert not {"item", "item_id", "to_item_id"} & set(parameters)
    request = _supplement(desk, 700)
    reserve_service.decide_supplement(desk.dean, request.pk, confirm=True)
    # زاد الاحتياط وحده، وسقف البند لم يتغير.
    assert (reserve_available(), available(PRINTS)) == (D("800"), D("1000"))


def test_R58_rejected_supplement_changes_nothing(desk, invariants_hold):
    approved_budget(desk, {PRINTS: 1000}, reserve=100)
    request = _supplement(desk, 700)
    done = reserve_service.decide_supplement(
        desk.dean, request.pk, confirm=False, note="القرار غير موقّع"
    )
    assert (done.status, done.journal_entry) == ("REJECTED", None)
    assert reserve_available() == D("100") == _reserve_books()
