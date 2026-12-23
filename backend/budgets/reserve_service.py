"""الاحتياط: المناقلة منه إلى بند (القسم 12.3، R23، R24)، والاعتماد الإضافي له (القسم 12.5، R58).

التغطية من بند الاحتياط وحده: لا عملية هنا تنقل سقفاً بين بندين ليس أحدهما الاحتياط، ولا اعتماد
إضافي لغير الاحتياط. المناقلة ينشئها وينفّذها المراجع الداخلي بمحضر مرفق، ولا تتجاوز متاح الاحتياط.
كل تنفيذ معاملة واحدة: قفل التدقيق، ثم سطرا البندين بترتيب رمزيهما، ثم القيد.
"""

from decimal import Decimal

from django.db import transaction

from accounts.models import Account, YearStatus
from budgets import availability, budget_service, control, hooks
from budgets.models import (
    Budget,
    BudgetItem,
    BudgetStatus,
    ReserveSupplement,
    ReserveTransfer,
    ReserveTransferConfirmation,
    SupplementStatus,
    TransferStatus,
)
from core import attachments, audit, authority, notify, time
from core.errors import AppError
from core.models import FinancialPolicy, User
from core.roles import FINANCIAL_ROLES, Role
from ledger import balances
from ledger.models import EntrySource
from ledger.services import Line

ZERO = Decimal("0.00")
# القسم 12.3: مناصب اللجنة الثلاثة. الرابع ومن بعده يُعلَّمون `reserve_committee_member`.
SEATS = (Role.DEAN, Role.VICE_DEAN, Role.FINANCE_MANAGER)
_CASH_KINDS = ("BANK", "CASH")


def _money(value: Decimal) -> str:
    return f"{value:.2f}"


def _open_budget(year: int, *, lock: bool = True) -> Budget:
    rows = Budget.objects.select_related("fiscal_year")
    if lock:
        rows = rows.select_for_update(of=("self",))
    budget = rows.filter(fiscal_year__year=year).first()
    if budget is None or budget.status != BudgetStatus.APPROVED:
        raise AppError("BUDGET_NOT_APPROVED", f"لا موازنة معتمدة لسنة {year}.", status_code=409)
    if budget.fiscal_year.status != YearStatus.OPEN:
        raise AppError("YEAR_NOT_OPEN", "السنة مقفلة، فلا مناقلة فيها.", status_code=409)
    return budget


def committee_members() -> list[User]:
    """أعضاء اللجنة: شاغلو المناصب الثلاثة اليوم، ومن عُلِّم عضواً باسمه."""
    people: dict[int, User] = {}
    for role in SEATS:
        for user in authority.holders(role):
            people[user.pk] = user
    for user in _named_members():
        people.setdefault(user.pk, user)
    return list(people.values())


def _named_members():
    """المعلَّمون أعضاءً ممن لا يشغلون أحد المناصب الثلاثة: يؤكد كل منهم باسمه.

    التأكيد كتابة على جدول مالي، فلا يُحسب عضواً إلا من يحمل دوراً مالياً (R10، R31).
    """
    return User.objects.filter(
        reserve_committee_member=True, is_active=True, is_deputy=False, role__in=FINANCIAL_ROLES
    ).exclude(role__in=SEATS)


# ---------- المناقلة ----------


def _held_voucher(voucher_id: int):
    """السند الذي كانت المناقلة لأجله: معلَّق على الموازنة الآن."""
    model = ReserveTransfer._meta.get_field("held_voucher").related_model
    voucher = model.objects.filter(pk=voucher_id).first()
    if voucher is None or voucher.status != "ON_HOLD_BUDGET":
        message = "السند المذكور ليس معلَّقاً على الموازنة."
        raise AppError("HELD_VOUCHER_INVALID", message, fields={"held_voucher": [message]})
    return voucher


def _transfer_view(transfer: ReserveTransfer) -> dict:
    return {
        "year": transfer.budget.fiscal_year.year,
        "to_item": transfer.to_item.code,
        "amount": _money(transfer.amount),
        "status": transfer.status,
        "meeting_date": transfer.meeting_date.isoformat(),
        "minutes": transfer.minutes_id,
        "held_voucher": transfer.held_voucher_id,
        "to_cash_account": transfer.to_cash_account.code if transfer.to_cash_account_id else None,
        "entry": transfer.journal_entry_id,
    }


def _record(action: str, transfer: ReserveTransfer, actor: User, cap, ip, *, before=None) -> None:
    audit.record(
        action=action,
        object_type="ReserveTransfer",
        object_id=transfer.pk,
        before=before,
        after=_transfer_view(transfer),
        user=actor,
        acting_for=cap.acting_for,
        ip=ip,
    )


def _auditor(actor: User):
    """R24: المناقلة للمراجع الداخلي وحده، أو نائبه ضمن إنابة."""
    authority.require_financial_actor(actor)
    return authority.require_role(actor, Role.INTERNAL_AUDITOR)


def _check_reserve(budget: Budget, to_item: BudgetItem, amount: Decimal) -> None:
    """R24: المبلغ لا يتجاوز متاح الاحتياط. سطرا الاحتياط والبند مقفلان بترتيب رمزيهما."""
    reserve = availability.reserve_item()
    control.ensure_lines(budget, [reserve.pk, to_item.pk])
    position = availability.positions(budget, [reserve.pk, to_item.pk], lock=True)[reserve.pk]
    if amount > position.available:
        raise AppError(
            "RESERVE_INSUFFICIENT",
            f"المبلغ {amount:,.2f} يتجاوز المتاح في الاحتياط {position.available:,.2f}. "
            "إن لم يكفِ الاحتياط فالمخرج اعتماد إضافي له بقرار اللجنة.",
            status_code=409,
            details={"available": _money(position.available), "amount": _money(amount)},
        )


def _cash_target(account_id: int | None) -> Account | None:
    """حساب النقد المستلم: إلزامي حين يكون لمال الاحتياط حساب مستقل، وممنوع حين لا يكون."""
    reserve_cash = FinancialPolicy.load().reserve_cash_account
    if reserve_cash is None:
        if account_id is not None:
            raise AppError(
                "CASH_ACCOUNT_NOT_ALLOWED",
                "مال الاحتياط ضمن الحسابات الجارية، فلا حساب نقدي للمناقلة.",
                fields={"to_cash_account": ["لا يُدخل."]},
            )
        return None
    account = Account.objects.filter(pk=account_id).first() if account_id else None
    valid = (
        account is not None
        and account.is_active
        and account.is_postable
        and account.kind in _CASH_KINDS
        and not account.currency
        and account.pk != reserve_cash.pk
    )
    if not valid:
        message = "اختر الحساب الجاري الذي ينتقل إليه مال الاحتياط: بنك أو خزينة بالعملة الأساسية."
        raise AppError("CASH_ACCOUNT_REQUIRED", message, fields={"to_cash_account": [message]})
    return account


@transaction.atomic
def create_transfer(
    actor: User,
    year: int,
    *,
    to_item_id: int,
    amount: Decimal,
    meeting_date,
    attendees: str,
    minutes_id: int | None,
    held_voucher_id: int | None = None,
    to_cash_account_id: int | None = None,
    ip: str | None = None,
) -> ReserveTransfer:
    """المراجع الداخلي يسجّل قرار التغطية بمحضره. بلا تأكيد الأعضاء تُنفَّذ في المعاملة نفسها."""
    cap = _auditor(actor)
    audit.lock()
    budget = _open_budget(year)
    to_item = BudgetItem.objects.filter(pk=to_item_id).first()
    if to_item is None:
        raise AppError("NOT_FOUND", "بند الموازنة غير موجود.", status_code=404)
    if to_item.is_reserve or not to_item.is_active:
        # R23: من الاحتياط إلى بند، ولا عملية غيرها.
        message = "المناقلة من الاحتياط إلى بند نشط غيره."
        raise AppError("TRANSFER_ITEM_INVALID", message, fields={"to_item": [message]})
    if amount <= 0:
        raise AppError(
            "AMOUNT_INVALID", "اكتب مبلغ المناقلة.", fields={"amount": ["مبلغ أكبر من صفر."]}
        )
    if meeting_date > time.today():
        raise AppError(
            "DATE_FUTURE",
            "تاريخ الاجتماع لا يكون قادماً.",
            fields={"meeting_date": ["تاريخ قادم."]},
        )
    attendees = " ".join(attendees.split())
    if len(attendees) < 5:
        raise AppError(
            "ATTENDEES_REQUIRED",
            "اكتب أسماء حضور الاجتماع.",
            fields={"attendees": ["اكتب الحضور."]},
        )
    held = None
    if held_voucher_id is not None:
        held = _held_voucher(held_voucher_id)
    cash = _cash_target(to_cash_account_id)
    _check_reserve(budget, to_item, amount)
    minutes = attachments.claim(minutes_id, actor, required=True, what="محضر الاجتماع")
    transfer = ReserveTransfer.objects.create(
        budget=budget,
        to_item=to_item,
        amount=amount,
        held_voucher=held,
        meeting_date=meeting_date,
        attendees=attendees,
        minutes=minutes,
        to_cash_account=cash,
        status=TransferStatus.PENDING_MEMBERS,
        created_by=actor,
    )
    attachments.link(minutes, transfer)
    _record("RESERVE_TRANSFER_CREATED", transfer, actor, cap, ip)
    if FinancialPolicy.load().reserve_transfer_member_confirmation:
        notify.send(
            committee_members(),
            kind="RESERVE_TRANSFER",
            title=f"مناقلة من الاحتياط إلى البند {to_item.code} تنتظر تأكيدك",
            body=f"{amount:,.2f} — {to_item.name}",
            link=f"/budget/reserve/?year={year}",
        )
        return transfer
    return _execute(transfer, actor, cap, ip)


def pending_seats(transfer: ReserveTransfer) -> list[dict]:
    """من لم يؤكد بعد: المناصب الثلاثة، والأعضاء المعلَّمون بأسمائهم."""
    done = list(transfer.confirmations.all())
    seats = {row.seat for row in done}
    users = {row.user_id for row in done}
    waiting = [
        {"seat": role, "label": Role(role).label, "user": None}
        for role in SEATS
        if role not in seats
    ]
    waiting += [
        {"seat": ReserveTransferConfirmation.MEMBER, "label": user.full_name, "user": user.pk}
        for user in _named_members().order_by("id")
        if user.pk not in users
    ]
    return waiting


def _pending(transfer_id: int) -> ReserveTransfer:
    transfer = (
        ReserveTransfer.objects.select_for_update(of=("self",))
        .select_related("budget__fiscal_year", "to_item", "created_by", "to_cash_account")
        .filter(pk=transfer_id)
        .first()
    )
    if transfer is None:
        raise AppError("NOT_FOUND", "المناقلة غير موجودة.", status_code=404)
    if transfer.status != TransferStatus.PENDING_MEMBERS:
        raise AppError(
            "TRANSFER_NOT_PENDING",
            f"المناقلة {transfer.get_status_display()}، فلا يُنفَّذ عليها هذا الإجراء.",
            status_code=409,
        )
    return transfer


def seat_of(user: User) -> tuple[str, object] | None:
    """المقعد الذي يؤكد عنه المستخدم اليوم، وإنابته إن كان نائباً. None: ليس عضواً."""
    cap = authority.capacity(user)
    if cap.role in SEATS:
        return cap.role, cap.delegation
    if cap.role is not None and _named_members().filter(pk=user.pk).exists():
        return ReserveTransferConfirmation.MEMBER, None
    return None


@transaction.atomic
def confirm_transfer(actor: User, transfer_id: int, *, ip: str | None = None) -> ReserveTransfer:
    """عضو اللجنة يؤكد المناقلة (الخطوة 4 من القسم 12.3). التنفيذ بعد اكتمال التأكيد للمراجع."""
    seat = seat_of(actor)
    if seat is None:
        cap = authority.capacity(actor)
        if cap.suspended_by is not None:
            raise AppError(
                "DELEGATION_ACTIVE",
                "توقيعك معطَّل خلال الإنابة المفعَّلة. يؤكد نائبك عن منصبك.",
                status_code=403,
            )
        raise AppError("PERMISSION_DENIED", "تأكيد المناقلة لأعضاء لجنة الاحتياط.", status_code=403)
    name, delegation = seat
    transfer = _pending(transfer_id)
    already = transfer.confirmations.filter(user=actor).exists() or (
        name != ReserveTransferConfirmation.MEMBER
        and transfer.confirmations.filter(seat=name).exists()
    )
    if already:
        raise AppError("ALREADY_CONFIRMED", "سبق تأكيد هذه المناقلة عن مقعدك.", status_code=409)
    ReserveTransferConfirmation.objects.create(
        transfer=transfer, user=actor, seat=name, acting_for=delegation, confirmed_at=time.now()
    )
    audit.record(
        action="RESERVE_TRANSFER_CONFIRMED",
        object_type="ReserveTransfer",
        object_id=transfer.pk,
        after={"seat": name, "remaining": len(pending_seats(transfer))},
        user=actor,
        acting_for=delegation.pk if delegation else None,
        ip=ip,
    )
    if not pending_seats(transfer):
        notify.send_to_roles(
            [Role.INTERNAL_AUDITOR],
            kind="RESERVE_TRANSFER",
            title=f"اكتمل تأكيد أعضاء اللجنة لمناقلة البند {transfer.to_item.code}",
            body="نفّذ المناقلة لتسري.",
            link=f"/budget/reserve/?year={transfer.budget.fiscal_year.year}",
        )
    return transfer


@transaction.atomic
def execute_transfer(actor: User, transfer_id: int, *, ip: str | None = None) -> ReserveTransfer:
    """المراجع ينفّذ مناقلة اكتمل تأكيد أعضائها."""
    cap = _auditor(actor)
    audit.lock()
    transfer = _pending(transfer_id)
    waiting = pending_seats(transfer)
    if waiting:
        raise AppError(
            "TRANSFER_AWAITING_MEMBERS",
            "لم يكتمل تأكيد أعضاء اللجنة: " + "، ".join(row["label"] for row in waiting) + ".",
            status_code=409,
            details={"waiting": [row["label"] for row in waiting]},
        )
    budget = _open_budget(transfer.budget.fiscal_year.year)
    _check_reserve(budget, transfer.to_item, transfer.amount)
    return _execute(transfer, actor, cap, ip)


@transaction.atomic
def withdraw_transfer(actor: User, transfer_id: int, *, ip: str | None = None) -> ReserveTransfer:
    """المراجع يسحب مناقلة لم تُنفَّذ (خطأ في مبلغها أو بندها). لا أثر لها قبل التنفيذ."""
    cap = _auditor(actor)
    transfer = _pending(transfer_id)
    before = _transfer_view(transfer)
    transfer.status = TransferStatus.CANCELLED
    transfer.save()
    _record("RESERVE_TRANSFER_WITHDRAWN", transfer, actor, cap, ip, before=before)
    return transfer


def _execute(transfer: ReserveTransfer, actor: User, cap, ip) -> ReserveTransfer:
    """الخطوة 5: يزيد متاح البند وينقص متاح الاحتياط، وقيد `RESERVE_RELEASE` في المعاملة نفسها."""
    year = transfer.budget.fiscal_year.year
    extra = []
    if transfer.to_cash_account_id:
        reserve_cash = FinancialPolicy.load().reserve_cash_account
        if reserve_cash is None:
            raise AppError(
                "CASH_ACCOUNT_NOT_ALLOWED",
                "أُلغي حساب مال الاحتياط بعد تسجيل المناقلة. اسحبها وسجّلها من جديد.",
                status_code=409,
            )
        if balances.balance(reserve_cash) < transfer.amount:
            raise AppError(
                "RESERVE_CASH_INSUFFICIENT",
                f"رصيد حساب مال الاحتياط {reserve_cash.code} أقل من مبلغ المناقلة.",
                status_code=409,
            )
        extra = [
            Line(account=transfer.to_cash_account, debit=transfer.amount),
            Line(account=reserve_cash, credit=transfer.amount),
        ]
    elif FinancialPolicy.load().reserve_cash_account_id:
        raise AppError(
            "CASH_ACCOUNT_REQUIRED",
            "صار لمال الاحتياط حساب مستقل بعد تسجيل المناقلة. اسحبها وسجّلها من جديد.",
            status_code=409,
        )
    before = _transfer_view(transfer)
    entry = budget_service.post_reserve_entry(
        actor=actor,
        description=f"مناقلة من احتياط موازنة سنة {year} إلى البند {transfer.to_item.code}",
        source=EntrySource.RESERVE_RELEASE,
        amount=transfer.amount,
        ip=ip,
        extra=extra,
    )
    transfer.status = TransferStatus.EXECUTED
    transfer.executed_by, transfer.executed_at = actor, time.now()
    transfer.journal_entry = entry
    transfer.save()
    _record("RESERVE_TRANSFER_EXECUTED", transfer, actor, cap, ip, before=before)
    # الخطوة 6: إشعار أعضاء اللجنة في كل الأحوال.
    notify.send(
        committee_members(),
        kind="RESERVE_TRANSFER",
        title=f"نُفّذت مناقلة من الاحتياط إلى البند {transfer.to_item.code}",
        body=f"{transfer.amount:,.2f} — {transfer.to_item.name}",
        link=f"/budget/reserve/?year={year}",
    )
    # الخطوة 7: السند المعلَّق يعود قابلاً للموافقة.
    hooks.available_increased(transfer.budget, actor, cap, ip)
    return transfer


# ---------- الاعتماد الإضافي ----------


def _supplement_view(row: ReserveSupplement) -> dict:
    return {
        "year": row.budget.fiscal_year.year,
        "amount": _money(row.amount),
        "status": row.status,
        "decision": row.decision_id,
        "entry": row.journal_entry_id,
    }


@transaction.atomic
def request_supplement(
    actor: User,
    year: int,
    *,
    amount: Decimal,
    decision_id: int | None,
    note: str = "",
    ip: str | None = None,
) -> ReserveSupplement:
    """R58: الوكيل يُدخل اعتماداً إضافياً لبند الاحتياط بقرار اللجنة مرفقاً. لا يسري قبل تأكيد العميد."""
    authority.require_financial_actor(actor)
    cap = authority.require_role(actor, Role.VICE_DEAN)
    budget = _open_budget(year)
    if amount <= 0:
        raise AppError(
            "AMOUNT_INVALID", "اكتب مبلغ الاعتماد الإضافي.", fields={"amount": ["أكبر من صفر."]}
        )
    decision = attachments.claim(decision_id, actor, required=True, what="قرار لجنة الموازنة")
    row = ReserveSupplement.objects.create(
        budget=budget, amount=amount, decision=decision, entered_by=actor, note=note.strip()
    )
    attachments.link(decision, row)
    audit.record(
        action="RESERVE_SUPPLEMENT_REQUESTED",
        object_type="ReserveSupplement",
        object_id=row.pk,
        after=_supplement_view(row),
        user=actor,
        acting_for=cap.acting_for,
        ip=ip,
    )
    notify.send_to_roles(
        [Role.DEAN],
        kind="RESERVE_SUPPLEMENT",
        title=f"اعتماد إضافي لاحتياط سنة {year} ينتظر تأكيدك",
        body=f"{amount:,.2f}",
        link=f"/budget/reserve/?year={year}",
    )
    return row


@transaction.atomic
def decide_supplement(
    actor: User, supplement_id: int, *, confirm: bool, note: str = "", ip: str | None = None
) -> ReserveSupplement:
    """عند التأكيد يزيد سقف الاحتياط الفعّال، ويتولد قيد `RESERVE_EARMARK` بالمبلغ."""
    authority.require_financial_actor(actor)
    cap = authority.require_role(actor, Role.DEAN)
    audit.lock()
    row = (
        ReserveSupplement.objects.select_for_update(of=("self",))
        .select_related("budget__fiscal_year", "entered_by")
        .filter(pk=supplement_id)
        .first()
    )
    if row is None:
        raise AppError("NOT_FOUND", "الطلب غير موجود.", status_code=404)
    if row.status != SupplementStatus.PENDING_DEAN:
        raise AppError("REQUEST_NOT_PENDING", "سبق البت في هذا الطلب.", status_code=409)
    before = _supplement_view(row)
    year = row.budget.fiscal_year.year
    if confirm:
        budget = _open_budget(year)
        reserve = availability.reserve_item()
        control.ensure_lines(budget, [reserve.pk])
        availability.positions(budget, [reserve.pk], lock=True)
        row.journal_entry = budget_service.post_reserve_entry(
            actor=actor,
            description=f"اعتماد إضافي لاحتياط موازنة سنة {year}",
            source=EntrySource.RESERVE_EARMARK,
            amount=row.amount,
            ip=ip,
        )
        row.confirmed_by = actor
    row.status = SupplementStatus.APPROVED if confirm else SupplementStatus.REJECTED
    row.decided_at = time.now()
    if note.strip():
        row.note = f"{row.note}\n{note.strip()}".strip()
    row.save()
    audit.record(
        action="RESERVE_SUPPLEMENT_CONFIRMED" if confirm else "RESERVE_SUPPLEMENT_REJECTED",
        object_type="ReserveSupplement",
        object_id=row.pk,
        before=before,
        after=_supplement_view(row),
        user=actor,
        acting_for=cap.acting_for,
        ip=ip,
    )
    notify.send(
        [row.entered_by],
        kind="RESERVE_SUPPLEMENT",
        title="سرى الاعتماد الإضافي للاحتياط" if confirm else "رُفض الاعتماد الإضافي للاحتياط",
        body=f"{row.amount:,.2f}",
        link=f"/budget/reserve/?year={year}",
    )
    return row
