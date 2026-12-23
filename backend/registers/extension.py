"""ما تضيفه السجلات إلى مسار السند (`vouchers.extensions`).

- سطر على حساب أصل ثابت: بطاقاته تُحفظ `PENDING` مع المسودة، ومجموعها مبلغه عند الإرسال (R40)،
  وتسري بالترحيل، وتُحذف بالإلغاء. والافتتاحي كذلك.
- قبض على 41202: العقد والشهر المدفوع عنه، في حدود الباقي من إيجار الشهر.
- سطر على 21102 مربوط بعقد: حد ردّه رصيد تأمين ذلك العقد (R60).
"""

import datetime
from decimal import Decimal

from accounts.models import AccountKind
from registers import leases
from registers.leases import DEPOSITS, RENT, ZERO
from registers.models import AssetStatus, FixedAsset
from vouchers import extensions
from vouchers.models import EDITABLE, JournalPurpose, LineKind, VoucherType
from vouchers.rules import Problem


def _money(value: Decimal) -> str:
    return f"{value:,.2f}"


def _month(month: datetime.date) -> str:
    return f"{month.month:02d}/{month.year}"


# ---------- العقد على السطر ----------


def _lease_problems(draft) -> list[Problem]:
    found = []
    rents: dict[tuple[int, datetime.date], Decimal] = {}
    refunds: dict[int, Decimal] = {}
    for no, line in enumerate(draft.lines, start=1):
        lease, code = line.lease, line.account.code
        rent = draft.type == VoucherType.RECEIPT and code == RENT
        deposit = draft.type in (VoucherType.RECEIPT, VoucherType.PAYMENT) and code == DEPOSITS
        if not rent and line.rent_month is not None:
            message = "الشهر المدفوع عنه لسطر قبض على حساب الإيجارات وحده."
            found.append(Problem("RENT_MONTH_NOT_ALLOWED", message, "rent_month", no))
        if lease is None:
            if rent:
                message = "اختر عقد الإيجار الذي يسدد عنه هذا السطر."
                found.append(Problem("LEASE_REQUIRED", message, "lease", no, incomplete=True))
            continue
        if not rent and not deposit:
            message = "العقد لقبض الإيجار ولتأمين المستأجر وحدهما."
            found.append(Problem("LEASE_NOT_ALLOWED", message, "lease", no))
            continue
        if lease.status not in leases.COLLECTABLE:
            message = f"عقد {lease} في حالة «{lease.get_status_display()}»، فلا يُقبض عنه."
            found.append(Problem("LEASE_NOT_ACTIVE", message, "lease", no))
            continue
        if line.payee is not None and line.root_payee != lease.tenant.root:
            message = f"العقد باسم {lease.tenant.root.name}، لا باسم المستفيد المكتوب في السطر."
            found.append(Problem("LEASE_TENANT_MISMATCH", message, "payee", no))
        if rent:
            found += _rent_month(draft, no, line, rents)
        elif draft.type == VoucherType.PAYMENT:
            found += _refund(no, line, refunds)
    return found


def _rent_month(draft, no: int, line, rents) -> list[Problem]:
    lease, month = line.lease, line.rent_month
    if month is None:
        message = "اختر الشهر المدفوع عنه."
        return [Problem("RENT_MONTH_REQUIRED", message, "rent_month", no, incomplete=True)]
    if month not in {row for row, _ in leases.due_dates(lease)}:
        message = f"الشهر {_month(month)} ليس من شهور العقد."
        return [Problem("RENT_MONTH_INVALID", message, "rent_month", no)]
    key = (lease.pk, month)
    rents[key] = rents.get(key, ZERO) + line.amount
    left = lease.monthly_rent - leases.paid_by_month(lease).get(month, ZERO)
    # عند الإعداد يُطرح ما في سندات أخرى تنتظر التأكيد. عند التأكيد يُحاسَب على المرحَّل وحده.
    if draft.voucher is None or draft.voucher.status in EDITABLE:
        left -= leases.pending_by_month(lease, exclude=draft.voucher).get(month, ZERO)
    if rents[key] <= left:
        return []
    left = max(left, ZERO)
    message = (
        f"المبلغ {_money(rents[key])} أكبر من الباقي من إيجار {_month(month)}: {_money(left)}."
    )
    if not left:
        message = f"إيجار {_month(month)} مدفوع كله، أو في سند ينتظر التأكيد."
    details = {"remaining": f"{left:.2f}", "requested": f"{rents[key]:.2f}"}
    return [Problem("RENT_MONTH_EXCEEDED", message, "amount", no, details)]


def _refund(no: int, line, refunds) -> list[Problem]:
    """R60: ردّ تأمين مربوط بعقد لا يتجاوز تأمين ذلك العقد، ولو كان للمستأجر رصيد من غيره."""
    lease = line.lease
    refunds[lease.pk] = refunds.get(lease.pk, ZERO) + line.amount
    held = leases.deposit_held(lease)
    if refunds[lease.pk] <= held:
        return []
    held = max(held, ZERO)
    return [
        Problem(
            "BALANCE_EXCEEDED",
            f"المبلغ {_money(refunds[lease.pk])} أكبر من تأمين عقد {lease}، وهو {_money(held)}.",
            "amount",
            no,
            {
                "lease": lease.pk,
                "balance": f"{held:.2f}",
                "requested": f"{refunds[lease.pk]:.2f}",
            },
        )
    ]


# ---------- بطاقات سطر الأصل ----------


def _asset_problems(draft) -> list[Problem]:
    found = []
    for no, line in enumerate(draft.lines, start=1):
        if line.account.kind != AccountKind.FIXED_ASSET:
            if line.assets:
                message = "بطاقات الأصول لسطر على حساب أصل ثابت وحده."
                found.append(Problem("ASSET_CARDS_NOT_ALLOWED", message, "assets", no))
            continue
        if draft.is_journal and line.credit:
            message = "حساب الأصل الثابت لا يُخفَّض بقيد يدوي: يُخفَّض ببطاقاته من طلب عكس سند الشراء."
            found.append(Problem("ASSET_CREDIT_NOT_ALLOWED", message, "credit", no))
            continue
        blank = [
            n for n, card in enumerate(line.assets, 1) if not card.description or not card.cost
        ]
        if blank:
            message = f"البطاقة {blank[0]}: اكتب وصف الأصل وتكلفته."
            found.append(Problem("ASSET_CARD_INCOMPLETE", message, "assets", no))
            continue
        total = sum((card.cost for card in line.assets), ZERO)
        if not line.value or total == line.value:
            continue
        message = (
            f"مجموع بطاقات الأصول {_money(total)}، ومبلغ السطر {_money(line.value)}. يتساويان."
        )
        if not line.assets:
            message = f"أضف بطاقات الأصول لسطر {line.account.code} {line.account.name} (R40)."
        found.append(
            Problem(
                "ASSET_CARDS_MISMATCH",
                message,
                "assets",
                no,
                {"cards": f"{total:.2f}", "amount": f"{line.value:.2f}"},
                incomplete=True,
            )
        )
    return found


class RegistersExtension(extensions.Extension):
    def problems(self, draft):
        return _lease_problems(draft) + _asset_problems(draft)

    def written(self, voucher, draft):
        lines = {line.line_no: line for line in voucher.lines.filter(kind=LineKind.NORMAL)}
        FixedAsset.objects.bulk_create(
            FixedAsset(
                voucher_line=lines[no],
                account=line.account,
                description=card.description,
                serial_no=card.serial_no,
                location=card.location,
                keeper=card.keeper,
                cost=card.cost,
                acquired_on=card.acquired_on,
            )
            for no, line in enumerate(draft.lines, start=1)
            for card in line.assets
        )

    def posted(self, voucher):
        """البطاقة تسري بترحيل سندها. بطاقة الافتتاح تبقى بتاريخ اقتنائها."""
        cards = FixedAsset.objects.filter(voucher_line__voucher=voucher, status=AssetStatus.PENDING)
        changes = {"status": AssetStatus.IN_USE}
        if voucher.journal_purpose != JournalPurpose.OPENING:
            changes["acquired_on"] = voucher.effective_date
        cards.update(**changes)

    def cancelled(self, voucher):
        """ما اعتُمد من بطاقات السند الملغى باقٍ في لقطة نسخته (R48)."""
        FixedAsset.objects.filter(
            voucher_line__voucher=voucher, status=AssetStatus.PENDING
        ).delete()

    def snapshot(self, voucher, computed):
        rows = voucher.lines.filter(kind=LineKind.NORMAL)
        rents = rows.filter(lease__isnull=False).select_related(
            "lease__tenant__merged_into", "lease__premises"
        )
        cards = FixedAsset.objects.filter(voucher_line__voucher=voucher).select_related(
            "voucher_line"
        )
        extra = {}
        if rents:
            extra["leases"] = [
                {
                    "line_no": line.line_no,
                    "lease": line.lease_id,
                    "label": str(line.lease),
                    "rent_month": line.rent_month.isoformat() if line.rent_month else None,
                }
                for line in rents
            ]
        if cards:
            extra["assets"] = [
                {
                    "line_no": card.voucher_line.line_no,
                    "description": card.description,
                    "serial_no": card.serial_no,
                    "location": card.location,
                    "keeper": card.keeper,
                    "cost": f"{card.cost:.2f}",
                }
                for card in cards
            ]
        return extra


extensions.register(RegistersExtension())
