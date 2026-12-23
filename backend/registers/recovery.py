"""استرداد سطر الأصل الثابت ببطاقاته (القسم 14.3، D43، R35).

الحق لكل بطاقة لا لكل سطر: تُعاد مرة، أو يُخفَّض ثمنها مرة، في سجل `AssetRecovery` مرحَّل واحد.
`vouchers.reversal` يستدعي هذه الدوال داخل معاملته وأقفاله، والقيد يكتبه هو بـ `post_entry()`.
"""

import datetime
from collections import Counter
from dataclasses import dataclass
from decimal import Decimal

from accounts.models import Account, AccountKind
from core.errors import AppError
from core.invariants import Violation
from core.models import User
from registers import assets
from registers.models import AssetRecovery, AssetStatus, FixedAsset, RecoveryKind
from vouchers.models import (
    REVERSAL_OPEN,
    ReversalCase,
    ReversalLine,
    ReversalRequest,
    ReversalStatus,
    VoucherLine,
)

ZERO = Decimal("0.00")
_CASES = (ReversalCase.RECOVERED, ReversalCase.NOT_RECOVERED)


@dataclass(frozen=True, kw_only=True)
class Share:
    """حصة بطاقة في الطلب."""

    asset: FixedAsset
    kind: str
    amount: Decimal


def is_asset(line: VoucherLine) -> bool:
    bearing = line.bearing_line
    return bearing is not None and bearing.account.kind == AccountKind.FIXED_ASSET


def _refuse(code: str, message: str, asset: FixedAsset, *, status: int = 409) -> AppError:
    return AppError(
        code,
        message,
        status_code=status,
        details={"asset": asset.pk, "line": asset.voucher_line_id},
    )


def whole(line: VoucherLine) -> tuple[Share, ...]:
    """السطر كله: كل بطاقاته تُعاد بتكلفتها."""
    return tuple(
        Share(asset=card, kind=RecoveryKind.RETURN, amount=card.cost) for card in line.assets.all()
    )


def resolve(line: VoucherLine, rows: list[dict]) -> tuple[Share, ...]:
    """حصص الطلب من حقوله. `RETURN` بتكلفة البطاقة، ولا مبلغ يُكتب لها."""
    cards = {card.pk: card for card in line.assets.all()}
    found, seen = [], set()
    for row in rows:
        card = cards.get(row["asset"])
        if card is None or card.pk in seen:
            message = f"في الطلب بطاقة لا تتبع السطر {line.line_no}، أو مكررة."
            raise AppError("ASSET_NOT_OF_LINE", message, fields={"lines": [message]})
        seen.add(card.pk)
        amount = card.cost if row["kind"] == RecoveryKind.RETURN else row.get("amount") or ZERO
        found.append(Share(asset=card, kind=row["kind"], amount=amount))
    return tuple(found)


def shares_of(request: ReversalRequest) -> dict[int, tuple[Share, ...]]:
    """حصص الطلب المحفوظة لكل سطر."""
    found: dict[int, tuple[Share, ...]] = {}
    for row in request.asset_recoveries.select_related("asset__account"):
        share = Share(asset=row.asset, kind=row.kind, amount=row.amount)
        found[row.voucher_line_id] = (*found.get(row.voucher_line_id, ()), share)
    return found


def pending(card_ids, *, exclude: ReversalRequest | None = None) -> dict[int, int]:
    """البطاقات التي عليها طلب لم ينتهِ أمره: بطاقة → طلب."""
    rows = AssetRecovery.objects.filter(asset__in=card_ids, request__status__in=REVERSAL_OPEN)
    if exclude is not None:
        rows = rows.exclude(request=exclude)
    return dict(rows.values_list("asset_id", "request_id"))


def recovered(card_ids) -> set[int]:
    """البطاقات التي استُنفد حقها بسجل مرحَّل."""
    rows = AssetRecovery.objects.filter(asset__in=card_ids, journal_entry__isnull=False)
    return set(rows.values_list("asset_id", flat=True))


def check(line: VoucherLine, shares: tuple[Share, ...], amount: Decimal) -> None:
    """يُفحص عند الطلب، ويُعاد عند الترحيل والبطاقات مقفلة."""
    if not shares:
        raise AppError(
            "ASSET_CARDS_REQUIRED",
            f"السطر {line.line_no} على أصل ثابت: اختر البطاقات التي أُعيدت أو خُفِّض ثمنها.",
            fields={"lines": ["اختر بطاقات السطر."]},
        )
    spent = recovered([share.asset.pk for share in shares])
    for share in shares:
        card = share.asset
        if card.voucher_line_id != line.pk:
            raise _refuse("ASSET_NOT_OF_LINE", "البطاقة لا تتبع السطر الذي يُعكس.", card, status=400)
        if card.pk in spent:
            raise _refuse(
                "ASSET_ALREADY_RECOVERED",
                f"سبق استرداد «{card.description}» مرة، ولا تُسترد ثانية (R35).",
                card,
            )
        if card.status in (AssetStatus.PENDING, AssetStatus.RETURNED) or (
            card.status == AssetStatus.DISPOSED and share.kind == RecoveryKind.RETURN
        ):
            raise _refuse(
                "ASSET_STATE",
                f"«{card.description}» في حالة «{card.get_status_display()}»، فلا يُعاد للمورّد.",
                card,
            )
        if share.kind == RecoveryKind.RETURN:
            valid = share.amount == card.cost
            message = f"إعادة «{card.description}» بتكلفتها كاملة {card.cost:,.2f}."
        else:
            valid = ZERO < share.amount < card.cost
            message = (
                f"ما يُسترد من ثمن «{card.description}» أكبر من صفر وأقل من تكلفته "
                f"{card.cost:,.2f}. إن أُعيد كله فاختر إعادته للمورّد."
            )
        if not valid:
            raise _refuse("RECOVERY_AMOUNT_INVALID", message, card, status=400)
    if sum((share.amount for share in shares), ZERO) != amount:
        raise AppError("ASSET_SHARES_MISMATCH", "مجموع حصص البطاقات لا يساوي مبلغ الطلب على السطر.")


def lock(shares) -> None:
    ids = sorted(share.asset.pk for share in shares)
    list(FixedAsset.objects.select_for_update(of=("self",)).filter(pk__in=ids).order_by("pk"))


def credits(
    shares: tuple[Share, ...], account: Account, prior: Account, *, same_year: bool
) -> list[tuple[Account, Decimal]]:
    """جدول القسم 14.3: ما أُعيد يخرج من حساب الأصل في أي سنة. وما خُفِّض ثمنه يخرج منه في سنة
    الشراء، ومن سنة سابقة يقع على 41204 ويبقى الأصل بتكلفته."""
    returned = sum((s.amount for s in shares if s.kind == RecoveryKind.RETURN), ZERO)
    reduced = sum((s.amount for s in shares if s.kind == RecoveryKind.PRICE_REDUCTION), ZERO)
    if same_year:
        returned, reduced = returned + reduced, ZERO
    return [
        (target, amount) for target, amount in ((account, returned), (prior, reduced)) if amount
    ]


def store(request: ReversalRequest, line: VoucherLine, shares: tuple[Share, ...]) -> None:
    AssetRecovery.objects.bulk_create(
        AssetRecovery(
            request=request,
            voucher_line=line,
            asset=share.asset,
            kind=share.kind,
            amount=share.amount,
        )
        for share in shares
    )


def apply(
    request: ReversalRequest,
    shares: tuple[Share, ...],
    entry,
    *,
    same_year: bool,
    actor: User,
    acting_for: int | None,
    date: datetime.date,
    ip: str | None,
) -> None:
    """أثر الاسترداد على البطاقات في معاملة القيد نفسها."""
    cards = [share.asset.pk for share in shares]
    AssetRecovery.objects.filter(request=request, asset__in=cards).update(journal_entry=entry)
    for share in shares:
        if share.kind == RecoveryKind.RETURN:
            assets.record_change(
                share.asset,
                actor,
                acting_for,
                on=date,
                status=AssetStatus.RETURNED,
                note=request.reason[:500],
                action="ASSET_RETURNED",
                ip=ip,
            )
        elif same_year:
            assets.record_change(
                share.asset,
                actor,
                acting_for,
                on=date,
                note=f"استُرد من ثمنه {share.amount:,.2f}.",
                action="ASSET_COST_REDUCED",
                ip=ip,
                cost=share.asset.cost - share.amount,
            )


def move(line: VoucherLine, account: Account) -> None:
    """إعادة تصنيف سطر أصل إلى حساب أصل آخر: بطاقاته تتبعه في معاملة القيد نفسها."""
    for card in line.assets.select_for_update(of=("self",)):
        card.account = account
        card.save(update_fields=["account"])


# ---------- ما يعرضه الطلب ----------


def options(line: VoucherLine, *, blocked: bool) -> list[dict]:
    """بطاقات السطر وحق كل منها الآن. `blocked`: على السطر طلب إعادة تصنيف لم ينتهِ."""
    cards = list(line.assets.all())
    ids = [card.pk for card in cards]
    waiting, spent = pending(ids), recovered(ids)
    found = []
    for card in cards:
        free = not blocked and card.pk not in waiting and card.pk not in spent
        found.append(
            {
                "id": card.pk,
                "description": card.description,
                "serial_no": card.serial_no,
                "cost": card.cost,
                "status": card.status,
                "status_label": card.get_status_display(),
                "pending_request": waiting.get(card.pk),
                "recovered": card.pk in spent,
                "can_return": free and card.status in assets.OPEN,
                "can_reduce": free and card.status in (*assets.OPEN, AssetStatus.DISPOSED),
            }
        )
    return found


def share_rows(shares: tuple[Share, ...]) -> list[dict]:
    return [
        {
            "asset": share.asset.pk,
            "description": share.asset.description,
            "serial_no": share.asset.serial_no,
            "kind": share.kind,
            "kind_label": RecoveryKind(share.kind).label,
            "amount": share.amount,
        }
        for share in shares
    ]


# ---------- الثابت I10 لسطور الأصول ----------


def asset_lines(using: str) -> set[int]:
    return set(FixedAsset.objects.using(using).order_by().values_list("voucher_line_id", flat=True))


def violations(using: str) -> list[Violation]:
    """كل بطاقة في استرداد مرحَّل واحد على الأكثر، ومجموع حصص الطلب مبلغه على السطر.

    المرحَّل يُعرف بحالة طلبه لا بحقل `journal_entry` وحده: القيد الفريد يمنع التكرار فيه، وسجل
    أُدخل مباشرة بلا قيده يُكشف هنا. والفحص مستقل عن مقارنة المبالغ: عشرون ألفاً لجهازين متساويين
    صحيحة، ومرتين للجهاز نفسه خطأ، والإجمالي واحد.
    """
    found = []
    posted = (
        AssetRecovery.objects.using(using)
        .filter(request__status=ReversalStatus.POSTED)
        .select_related("asset", "request")
        .order_by("pk")
    )
    times: Counter[int] = Counter()
    sums: dict[tuple[int, int], Decimal] = {}
    for row in posted:
        subject = f"FixedAsset#{row.asset_id}"
        times[row.asset_id] += 1
        key = (row.request_id, row.voucher_line_id)
        sums[key] = sums.get(key, ZERO) + row.amount
        if row.asset.voucher_line_id != row.voucher_line_id:
            found.append(Violation("I10", subject, "استرداد البطاقة على سطر لا تتبعه."))
        if row.journal_entry_id != row.request.journal_entry_id:
            found.append(Violation("I10", subject, "سجل استرداد البطاقة بلا قيد طلبه."))
        if row.kind == RecoveryKind.RETURN and row.asset.status != AssetStatus.RETURNED:
            found.append(Violation("I10", subject, "بطاقة أُعيدت وحالتها ليست «أُعيد للمورّد»."))
    for asset_id, count in sorted(times.items()):
        if count > 1:
            message = "استُردت البطاقة أكثر من مرة."
            found.append(Violation("I10", f"FixedAsset#{asset_id}", message))
    returned = AssetRecovery.objects.using(using).filter(
        request__status=ReversalStatus.POSTED, kind=RecoveryKind.RETURN
    )
    orphans = (
        FixedAsset.objects.using(using)
        .filter(status=AssetStatus.RETURNED)
        .exclude(pk__in=returned.values("asset"))
    )
    for card in orphans:
        message = "بطاقة «أُعيد للمورّد» بلا سجل استرداد مرحَّل."
        found.append(Violation("I10", f"FixedAsset#{card.pk}", message))
    lines = ReversalLine.objects.using(using).filter(
        request__status=ReversalStatus.POSTED,
        request__case__in=_CASES,
        voucher_line__in=asset_lines(using),
    )
    amounts = {(row.request_id, row.voucher_line_id): row.amount for row in lines}
    for key in sorted(amounts.keys() | sums.keys()):
        if amounts.get(key, ZERO) != sums.get(key, ZERO):
            found.append(
                Violation(
                    "I10",
                    f"VoucherLine#{key[1]}",
                    f"مجموع حصص البطاقات {sums.get(key, ZERO)} ومبلغ الطلب على السطر "
                    f"{amounts.get(key, ZERO)}.",
                )
            )
    return found
