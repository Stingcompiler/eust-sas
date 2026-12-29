"""أمناء العهد وحدودهم، الجرد المفاجئ، وقرار مسار التسوية (القسم 11).

صرف العهدة وتسويتها سندان بمسار السندات (`custody.extension`). السقف لا يُكتب هنا إلا مرة واحدة عند
بدء التشغيل لعهدة قائمة رُحّل رصيدها الافتتاحي (القسم 19.1، الخطوة 6).
"""

from dataclasses import dataclass
from decimal import Decimal

from django.db import transaction
from django.db.models import Sum

from accounts.models import Account, AccountKind, Payee, PayeeKind
from budgets.models import BudgetItem
from core import audit, authority, notify, time
from core.errors import AppError
from core.models import FinancialPolicy, RequestStatus, User
from core.roles import Permission, Role
from custody import standing
from custody.models import Custodian, CustodyCount, PathDecision
from custody.standing import ZERO
from ledger import balances
from ledger.models import EntrySource, JournalLine
from vouchers.models import POSTED, Voucher, VoucherType

HOLDER_KINDS = (PayeeKind.STAFF, PayeeKind.PART_TIME)


def _field(code: str, field: str, message: str, status: int = 400) -> AppError:
    return AppError(code, message, fields={field: [message]}, status_code=status)


# ---------- الأمناء ----------


def _audit_view(custodian: Custodian) -> dict:
    return {
        "payee": custodian.payee_id,
        "name": custodian.payee.name,
        "account": custodian.account.code,
        "ceiling": f"{custodian.ceiling:.2f}",
        "per_txn_limit": f"{custodian.per_txn_limit:.2f}",
        "allowed_items": list(
            custodian.allowed_items.order_by("code").values_list("code", flat=True)
        ),
        "is_active": custodian.is_active,
    }


def _record(action: str, custodian: Custodian, actor, cap, ip, *, before=None) -> None:
    audit.record(
        action=action,
        object_type="Custodian",
        object_id=custodian.pk,
        before=before,
        after=_audit_view(custodian),
        user=actor,
        acting_for=cap.acting_for,
        ip=ip,
    )


def _authorize(actor: User):
    authority.require_financial_actor(actor)
    return authority.require_permission(actor, Permission.MANAGE_CUSTODY_LIMITS)


def accounts():
    """حسابات العهد في الشجرة: تُضاف منها ما يلزم من شاشة الشجرة."""
    return Account.objects.filter(
        kind=AccountKind.CUSTODY, is_postable=True, is_active=True, currency=""
    ).order_by("code")


def _items(ids) -> list[BudgetItem]:
    rows = list(BudgetItem.objects.filter(pk__in=set(ids)))
    if not rows or len(rows) != len(set(ids)):
        raise _field("CUSTODY_ITEMS_REQUIRED", "allowed_items", "اختر بنداً واحداً على الأقل.")
    for item in rows:
        if item.is_reserve or not item.is_active:
            message = f"البند {item.code} {item.name} احتياط أو معطَّل، فلا يُصرف منه من عهدة."
            raise _field("CUSTODY_ITEM_INVALID", "allowed_items", message)
    return rows


def _account(account_id: int, exclude: Custodian | None = None) -> Account:
    account = accounts().filter(pk=account_id).first()
    if account is None:
        raise _field("CUSTODY_ACCOUNT_INVALID", "account", "اختر حساباً نشطاً من حسابات العهد.")
    taken = Custodian.objects.filter(account=account, is_active=True)
    if exclude is not None:
        taken = taken.exclude(pk=exclude.pk)
    holder = taken.select_related("payee").first()
    if holder is not None:
        message = f"الحساب {account.code} لعهدة {holder.payee.name}. لكل أمين حسابه."
        raise _field("CUSTODY_ACCOUNT_TAKEN", "account", message, 409)
    return account


def _limit(value: Decimal) -> Decimal:
    if value <= 0:
        message = "سقف العملية أكبر من صفر."
        raise _field("CUSTODY_LIMIT_INVALID", "per_txn_limit", message)
    return value


def opening_ceiling_allowed(custodian: Custodian) -> bool:
    """عهدة قائمة عند بدء التشغيل: لها رصيد افتتاحي، ولم يُصرف لها سند عهدة، ولا سقف لها بعد."""
    if custodian.ceiling or not custodian.is_active:
        return False
    # صافي سطور الافتتاح: قيد افتتاحي عُكس بتصحيحه لا يترك رصيداً افتتاحياً (QUESTIONS 291).
    opened = JournalLine.objects.filter(
        balances.of_payee(custodian.payee),
        account=custodian.account,
        entry__source=EntrySource.OPENING,
    ).aggregate(debit=Sum("debit"), credit=Sum("credit"))
    issued = Voucher.objects.filter(
        custodian=custodian, type=VoucherType.CUSTODY_ISSUE, status__in=POSTED
    )
    return (opened["debit"] or 0) > (opened["credit"] or 0) and not issued.exists()


def _set_opening_ceiling(custodian: Custodian, ceiling: Decimal | None) -> None:
    if ceiling is None or ceiling == custodian.ceiling:
        return
    if not opening_ceiling_allowed(custodian):
        message = "سقف العهدة يتغير بصرف سند عهدة يمر محطاته السبع، ولا يُكتب بيد."
        raise _field("CUSTODY_CEILING_BY_VOUCHER", "ceiling", message, 409)
    held = standing.balance(custodian)
    if ceiling < held:
        message = f"السقف لا يقل عن رصيد العهدة القائم {held:,.2f}."
        raise _field("CUSTODY_CEILING_BELOW_BALANCE", "ceiling", message)
    custodian.ceiling = ceiling
    custodian.save(update_fields=["ceiling", "updated_at"])


@transaction.atomic
def create_custodian(
    actor: User,
    *,
    payee: int,
    account: int,
    per_txn_limit: Decimal,
    allowed_items: list[int],
    ceiling: Decimal | None = None,
    ip: str | None = None,
) -> Custodian:
    cap = _authorize(actor)
    audit.lock()
    person = Payee.objects.select_for_update().filter(pk=payee).first()
    if person is None:
        raise _field("NOT_FOUND", "payee", "المستفيد غير موجود.", 404)
    if (
        person.merged_into_id
        or person.is_system
        or not person.is_active
        or person.kind not in HOLDER_KINDS
    ):
        message = f"{person.name} ليس موظفاً ولا متعاوناً نشطاً في سجل المستفيدين."
        raise _field("CUSTODIAN_PAYEE_INVALID", "payee", message)
    if Custodian.objects.filter(payee=person).exists():
        message = f"{person.name} مسجَّل أميناً من قبل. عدّل سجله."
        raise _field("CUSTODIAN_EXISTS", "payee", message, 409)
    items = _items(allowed_items)
    custodian = Custodian.objects.create(
        payee=person, account=_account(account), per_txn_limit=_limit(per_txn_limit)
    )
    custodian.allowed_items.set(items)
    _set_opening_ceiling(custodian, ceiling)
    _record("CUSTODIAN_CREATED", custodian, actor, cap, ip)
    return custodian


def _close(custodian: Custodian) -> None:
    """إنهاء العهدة: لا رصيد ولا سند في الطريق. وسقفها ينتهي معها، فعودتها بمسار كامل."""
    held = standing.balance(custodian)
    if held:
        raise AppError(
            "CUSTODY_HAS_BALANCE",
            f"في عهدة {custodian.name} رصيد {held:,.2f}. سوِّه قبل تعطيلها.",
            status_code=409,
            details={"balance": f"{held:.2f}"},
        )
    if Voucher.objects.filter(custodian=custodian, status__in=standing.PENDING).exists():
        raise AppError(
            "CUSTODY_HAS_VOUCHERS",
            f"لعهدة {custodian.name} سند لم يكتمل. أكمله أو ألغه قبل تعطيلها.",
            status_code=409,
        )
    custodian.ceiling = ZERO


@transaction.atomic
def update_custodian(
    actor: User,
    custodian_id: int,
    *,
    account: int,
    per_txn_limit: Decimal,
    allowed_items: list[int],
    is_active: bool,
    ceiling: Decimal | None = None,
    ip: str | None = None,
) -> Custodian:
    cap = _authorize(actor)
    audit.lock()
    custodian = (
        Custodian.objects.select_for_update(of=("self",))
        .select_related("payee", "account")
        .filter(pk=custodian_id)
        .first()
    )
    if custodian is None:
        raise AppError("NOT_FOUND", "أمين العهدة غير موجود.", status_code=404)
    before = _audit_view(custodian)
    if account != custodian.account_id:
        moved = JournalLine.objects.filter(
            balances.of_payee(custodian.payee), account=custodian.account
        )
        if moved.exists() or custodian.vouchers.exists():
            message = "على العهدة حركة أو سند، فلا يتغير حسابها."
            raise _field("CUSTODY_ACCOUNT_LOCKED", "account", message, 409)
    if is_active:
        custodian.account = _account(account, exclude=custodian)
    elif custodian.is_active:
        _close(custodian)
        ceiling = None
    custodian.per_txn_limit = _limit(per_txn_limit)
    custodian.is_active = is_active
    custodian.save()
    custodian.allowed_items.set(_items(allowed_items))
    if is_active:
        _set_opening_ceiling(custodian, ceiling)
    if _audit_view(custodian) != before:
        _record("CUSTODIAN_UPDATED", custodian, actor, cap, ip, before=before)
    return custodian


# ---------- الجرد المفاجئ ----------


@dataclass(frozen=True, kw_only=True)
class CountResult:
    expected: Decimal
    difference: Decimal
    # تسويات قُدّمت ولم تُرحَّل: فواتيرها خرجت من يد الأمين وما زالت في رصيده.
    pending_settlements: Decimal

    @property
    def note_required(self) -> bool:
        return self.difference != 0


def _count(custodian: Custodian, cash: Decimal, receipts: Decimal) -> CountResult:
    expected = standing.balance(custodian)
    return CountResult(
        expected=expected,
        difference=cash + receipts - expected,
        pending_settlements=standing.pending_settlements(custodian),
    )


def _counted(actor: User, custodian_id: int):
    authority.require_financial_actor(actor)
    cap = authority.require_role(actor, Role.INTERNAL_AUDITOR)
    custodian = Custodian.objects.select_related("payee", "account").filter(pk=custodian_id).first()
    if custodian is None:
        raise _field("NOT_FOUND", "custodian", "أمين العهدة غير موجود.", 404)
    if not custodian.is_active:
        raise _field("CUSTODIAN_INACTIVE", "custodian", f"عهدة {custodian.name} معطَّلة.")
    return cap, custodian


def preview_count(
    actor: User, *, custodian: int, cash_counted: Decimal, receipts_total: Decimal
) -> CountResult:
    _, row = _counted(actor, custodian)
    return _count(row, cash_counted, receipts_total)


@transaction.atomic
def record_count(
    actor: User,
    *,
    custodian: int,
    cash_counted: Decimal,
    receipts_total: Decimal,
    note: str = "",
    ip: str | None = None,
) -> CustodyCount:
    # القفل قبل قراءة الرصيد: لا يُرحَّل سند بين العدّ وحفظه.
    audit.lock()
    cap, row = _counted(actor, custodian)
    found = _count(row, cash_counted, receipts_total)
    note = " ".join(note.split())
    if found.note_required and len(note) < 5:
        message = "بين المعدود والرصيد فرق. اكتب تفسيره."
        raise _field("COUNT_NOTE_REQUIRED", "note", message)
    count = CustodyCount.objects.create(
        custodian=row,
        cash_counted=cash_counted,
        receipts_total=receipts_total,
        expected=found.expected,
        difference=found.difference,
        note=note,
        counted_by=actor,
    )
    audit.record(
        action="CUSTODY_COUNTED",
        object_type="CustodyCount",
        object_id=count.pk,
        after={
            "custodian": row.pk,
            "cash_counted": f"{cash_counted:.2f}",
            "receipts_total": f"{receipts_total:.2f}",
            "expected": f"{found.expected:.2f}",
            "difference": f"{found.difference:.2f}",
        },
        user=actor,
        acting_for=cap.acting_for,
        ip=ip,
    )
    return count


# ---------- مسار التسوية ----------


def current_path() -> str:
    return FinancialPolicy.load().custody_settlement_path


def pending_decision() -> PathDecision | None:
    return PathDecision.objects.filter(status=RequestStatus.PENDING_DEAN).first()


@transaction.atomic
def request_path(
    actor: User, *, chosen_path: str, note: str = "", ip: str | None = None
) -> PathDecision:
    """الوكيل يختار مسار التسوية والاستعاضة. لا يسري شيء قبل تأكيد العميد."""
    authority.require_financial_actor(actor)
    cap = authority.require_role(actor, Role.VICE_DEAN)
    audit.lock()
    if pending_decision() is not None:
        raise AppError(
            "REQUEST_PENDING", "قرار سابق ينتظر تأكيد العميد. يُبت فيه أولاً.", status_code=409
        )
    before = current_path()
    if chosen_path == before:
        raise AppError("NO_CHANGE", "هذا هو المسار الساري الآن.")
    decision = PathDecision.objects.create(
        chosen_path=chosen_path, note=note.strip(), decided_by=actor
    )
    audit.record(
        action="CUSTODY_PATH_REQUESTED",
        object_type="PathDecision",
        object_id=decision.pk,
        before={"path": before},
        after={"path": chosen_path},
        user=actor,
        acting_for=cap.acting_for,
        ip=ip,
    )
    notify.send_to_roles(
        [Role.DEAN],
        kind="CUSTODY_PATH",
        title="تغيير مسار تسوية العهدة ينتظر تأكيدك",
        link="/confirmations/",
    )
    return decision


@transaction.atomic
def decide_path(
    actor: User, decision_id: int, *, confirm: bool, note: str = "", ip: str | None = None
) -> PathDecision:
    """العميد يؤكد فيسري على ما يُرسل بعده، أو يرفض فيبقى المسار كما هو."""
    authority.require_financial_actor(actor)
    cap = authority.require_role(actor, Role.DEAN)
    audit.lock()
    decision = PathDecision.objects.select_for_update().filter(pk=decision_id).first()
    if decision is None:
        raise AppError("NOT_FOUND", "القرار غير موجود.", status_code=404)
    if decision.status != RequestStatus.PENDING_DEAN:
        raise AppError("REQUEST_NOT_PENDING", "سبق البت في هذا القرار.", status_code=409)
    before = current_path()
    if confirm:
        policy = FinancialPolicy.objects.select_for_update().get(pk=1)
        policy.custody_settlement_path = decision.chosen_path
        policy.save(update_fields=["custody_settlement_path"])
    decision.status = RequestStatus.ACTIVE if confirm else RequestStatus.REJECTED
    decision.confirmed_by, decision.confirmed_at = actor, time.now()
    if note.strip():
        decision.note = f"{decision.note}\n{note.strip()}".strip()
    decision.save()
    audit.record(
        action="CUSTODY_PATH_CONFIRMED" if confirm else "CUSTODY_PATH_REJECTED",
        object_type="PathDecision",
        object_id=decision.pk,
        before={"path": before},
        after={"path": decision.chosen_path} if confirm else None,
        user=actor,
        acting_for=cap.acting_for,
        ip=ip,
    )
    notify.send(
        [decision.decided_by],
        kind="CUSTODY_PATH",
        title="سرى مسار تسوية العهدة الجديد" if confirm else "رُفض تغيير مسار تسوية العهدة",
        link="/custody/",
    )
    return decision


# ---------- القراءة ----------


def custodians():
    return (
        Custodian.objects.select_related("payee", "account")
        .prefetch_related("allowed_items")
        .order_by("-is_active", "account__code", "id")
    )


def last_count(custodian: Custodian) -> CustodyCount | None:
    return custodian.counts.first()
