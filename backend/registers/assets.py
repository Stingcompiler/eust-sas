"""سجل الأصول الثابتة (القسم 16.2، D32): المطابقة مع الدفاتر، وتغيير الموقع والمسؤول والحالة.

البطاقة تُنشأ وتسري وتُحذف مع سندها (`registers.extension`)، وتُعاد أو تُخفَّض تكلفتها بطلب استرداد
(`registers.recovery`). هنا ما لا أثر محاسبياً له.
"""

import datetime
from dataclasses import dataclass
from decimal import Decimal

from django.db import transaction
from django.db.models import Count, Q, Sum

from accounts.models import Account, AccountKind
from core import attachments, audit, authority, time
from core.errors import AppError
from core.models import User
from core.roles import Role
from ledger.models import JournalLine
from registers.models import OUT_OF_BOOKS, AssetChange, AssetStatus, FixedAsset

ZERO = Decimal("0.00")
# من يسجّل موقع الأصل ومسؤوله وتلفه. الاستبعاد للمدير المالي بقراره.
KEEPERS = (Role.EXPENSE_CLERK, Role.FINANCE_MANAGER)
# حالة تتغير بيد. غيرها أثر لسند أو لاسترداد أو نهائي.
OPEN = (AssetStatus.IN_USE, AssetStatus.DAMAGED)


# ---------- المطابقة (I7) ----------


@dataclass(frozen=True, kw_only=True)
class Match:
    account: Account
    count: int
    cards: Decimal
    ledger: Decimal

    @property
    def difference(self) -> Decimal:
        """موجب: الدفاتر أكبر من البطاقات."""
        return self.ledger - self.cards


def match(using: str = "default") -> list[Match]:
    """لكل حساب أصل ثابت: مجموع بطاقاته السارية غير المُعادة مقابل رصيده في دفتر الأستاذ."""
    cards = {
        row["account"]: row
        for row in FixedAsset.objects.using(using)
        .exclude(status__in=OUT_OF_BOOKS)
        .order_by()
        .values("account")
        .annotate(total=Sum("cost"), count=Count("pk"))
    }
    booked = {
        row["account"]: (row["debit"] or ZERO) - (row["credit"] or ZERO)
        for row in JournalLine.objects.using(using)
        .filter(account__kind=AccountKind.FIXED_ASSET)
        .order_by()
        .values("account")
        .annotate(debit=Sum("debit"), credit=Sum("credit"))
    }
    accounts = Account.objects.using(using).filter(kind=AccountKind.FIXED_ASSET, is_postable=True)
    return [
        Match(
            account=account,
            count=cards[account.pk]["count"] if account.pk in cards else 0,
            cards=cards[account.pk]["total"] if account.pk in cards else ZERO,
            ledger=booked.get(account.pk, ZERO),
        )
        for account in accounts.order_by("code")
    ]


# ---------- القراءة ----------


def rows():
    return FixedAsset.objects.select_related(
        "account", "voucher_line__voucher__fiscal_year", "disposal_decision"
    )


def search(*, account=None, status=None, text: str = ""):
    """البطاقات السارية وما خرج منها. المعلَّقة تتبع مسودة سندها وتُطلب بحالتها."""
    found = rows()
    if account:
        found = found.filter(account=account)
    found = found.filter(status=status) if status else found.exclude(status=AssetStatus.PENDING)
    for word in text.split():
        found = found.filter(
            Q(description__icontains=word)
            | Q(serial_no__icontains=word)
            | Q(location__icontains=word)
            | Q(keeper__icontains=word)
        )
    return found


# ---------- التغيير ----------


def _field(code: str, field: str, message: str, status: int = 400) -> AppError:
    return AppError(code, message, fields={field: [message]}, status_code=status)


def _audit_view(asset: FixedAsset) -> dict:
    return {
        "account": asset.account.code,
        "description": asset.description,
        "serial_no": asset.serial_no,
        "cost": f"{asset.cost:.2f}",
        "location": asset.location,
        "keeper": asset.keeper,
        "status": asset.status,
        "disposal_decision": asset.disposal_decision_id,
    }


def record_change(
    asset: FixedAsset,
    actor: User,
    acting_for: int | None,
    *,
    on: datetime.date,
    location: str | None = None,
    keeper: str | None = None,
    status: str | None = None,
    note: str = "",
    action: str = "ASSET_CHANGED",
    ip: str | None = None,
    **fields,
) -> None:
    """يغيّر البطاقة ويكتب سجل تغييرها بتاريخه وأثره في التدقيق. الصف مقفل عند المستدعي."""
    before = _audit_view(asset)
    change = AssetChange(
        asset=asset,
        changed_on=on,
        from_location=asset.location,
        to_location=asset.location if location is None else location,
        from_keeper=asset.keeper,
        to_keeper=asset.keeper if keeper is None else keeper,
        from_status=asset.status,
        to_status=status or asset.status,
        note=note,
        recorded_by=actor,
    )
    asset.location, asset.keeper = change.to_location, change.to_keeper
    asset.status = change.to_status
    for name, value in fields.items():
        setattr(asset, name, value)
    asset.save()
    change.save()
    audit.record(
        action=action,
        object_type="FixedAsset",
        object_id=asset.pk,
        before=before,
        after={**_audit_view(asset), "changed_on": on.isoformat(), "note": note},
        user=actor,
        acting_for=acting_for,
        ip=ip,
    )


def _locked(asset_id: int) -> FixedAsset:
    asset = (
        FixedAsset.objects.select_for_update(of=("self",))
        .select_related("account")
        .filter(pk=asset_id)
        .first()
    )
    if asset is None:
        raise AppError("NOT_FOUND", "بطاقة الأصل غير موجودة.", status_code=404)
    return asset


def _open(asset: FixedAsset, on: datetime.date) -> None:
    if asset.status not in OPEN:
        raise AppError(
            "ASSET_STATE",
            f"البطاقة في حالة «{asset.get_status_display()}»، فلا تتغير بياناتها.",
            status_code=409,
        )
    if on > time.today():
        raise _field("DATE_FUTURE", "changed_on", "تاريخ التغيير لا يكون قادماً.")
    if asset.acquired_on is not None and on < asset.acquired_on:
        raise _field(
            "DATE_BEFORE_ACQUIRED", "changed_on", "تاريخ التغيير لا يسبق الحصول على الأصل."
        )
    # التغييرات بترتيب تواريخها: الأحدث هو ما على البطاقة الآن.
    if asset.changes.filter(changed_on__gt=on).exists():
        message = "على البطاقة تغيير بتاريخ بعد هذا التاريخ."
        raise _field("DATE_BEFORE_LAST_CHANGE", "changed_on", message)


@transaction.atomic
def update_asset(
    actor: User,
    asset_id: int,
    *,
    location: str,
    keeper: str,
    status: str,
    changed_on: datetime.date | None = None,
    note: str = "",
    ip: str | None = None,
) -> FixedAsset:
    """الموقع أو المسؤول أو الحالة (سليم أو تالف)، بتاريخ التغيير."""
    cap = authority.require_role(actor, *KEEPERS)
    audit.lock()
    asset = _locked(asset_id)
    on = changed_on or time.today()
    _open(asset, on)
    if status not in OPEN:
        message = "الاستبعاد بقراره، والإعادة للمورّد بطلب استرداد على سند الشراء."
        raise _field("ASSET_STATUS_NOT_ALLOWED", "status", message)
    location, keeper = " ".join(location.split()), " ".join(keeper.split())
    if (location, keeper, status) == (asset.location, asset.keeper, asset.status):
        raise AppError("ASSET_UNCHANGED", "لم يتغير الموقع ولا المسؤول ولا الحالة.")
    record_change(
        asset,
        actor,
        cap.acting_for,
        on=on,
        location=location,
        keeper=keeper,
        status=status,
        note=" ".join(note.split()),
        ip=ip,
    )
    return asset


@transaction.atomic
def dispose_asset(
    actor: User,
    asset_id: int,
    *,
    attachment: int | None,
    disposed_on: datetime.date | None = None,
    note: str = "",
    ip: str | None = None,
) -> FixedAsset:
    """استبعاد بقرار مرفق. بلا أثر محاسبي: البطاقة تبقى في المطابقة كما يبقى رصيد حسابها."""
    cap = authority.require_role(actor, Role.FINANCE_MANAGER)
    audit.lock()
    asset = _locked(asset_id)
    on = disposed_on or time.today()
    _open(asset, on)
    decision = attachments.claim(attachment, actor, required=True, what="قرار الاستبعاد")
    record_change(
        asset,
        actor,
        cap.acting_for,
        on=on,
        status=AssetStatus.DISPOSED,
        note=" ".join(note.split()),
        action="ASSET_DISPOSED",
        ip=ip,
        disposal_decision=decision,
    )
    attachments.link(decision, asset)
    return asset


def actions_for(user: User, asset: FixedAsset) -> list[str]:
    if asset.status not in OPEN:
        return []
    role = authority.capacity(user).role
    found = ["UPDATE"] if role in KEEPERS else []
    if role == Role.FINANCE_MANAGER:
        found.append("DISPOSE")
    return found
