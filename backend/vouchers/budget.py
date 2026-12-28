"""أثر السند على الموازنة: توزيعه على البنود، وموقف كل بند يمسه (القسم 12.2).

الأثر يُقرأ من القيد الذي سيُرحَّل، بالقاعدة التي يحمل بها سطر القيد بنده في `post_entry`:
مصدر القيد من مصادر الموازنة، وحساب السطر في خريطة موازنة سنته. فما يُفحص ويُحجز هو ما يدخل
الفعلي عند الترحيل: السطور العادية، ودمغة الكلية، وحصتها في التأمين.
"""

import datetime
from dataclasses import dataclass, field
from decimal import Decimal

from accounts.models import Account, FiscalYear
from budgets import availability, control, mapping
from budgets.models import BudgetItem
from core.errors import AppError
from ledger.models import EntrySource
from ledger.services import BUDGET_SOURCES
from vouchers.drafts import ZERO, Draft
from vouchers.models import EDITABLE, WAITING, JournalPurpose, VoucherType

# تاريخ القيد يكتبه المُعدّ في هذه الأنواع، فسنة موازنتها سنة ذلك التاريخ.
DATED_BY_PREPARER = (VoucherType.RECEIPT, VoucherType.JOURNAL, VoucherType.BANK_CHARGE)
# R57: ما خرج ماله قبل الفحص، فيُحجز كاملاً عند الإرسال.
POST_FACT_TYPES = frozenset({VoucherType.CUSTODY_SETTLEMENT})


@dataclass(frozen=True, kw_only=True)
class Effect:
    """أثر السند على بنود سنة: `amounts` صافي (مدين − دائن) لكل بند يمسه."""

    year: FiscalYear | None
    amounts: dict[int, Decimal] = field(default_factory=dict)
    items: dict[int, BudgetItem] = field(default_factory=dict)

    @property
    def rows(self) -> list[dict]:
        """التوزيع كما يُحفظ مع النسخة ومع خطوة المراجع (R48)."""
        return [
            {
                "item": _item_ref(self.items[item_id]),
                "year": self.year.year if self.year is not None else None,
                "amount": f"{amount:.2f}",
            }
            for item_id, amount in self._ordered()
        ]

    def _ordered(self):
        return sorted(self.amounts.items(), key=lambda pair: self.items[pair[0]].code)


def _item_ref(item: BudgetItem) -> dict:
    return {"id": item.pk, "code": item.code, "name": item.name}


def budget_date(draft: Draft, on_date: datetime.date) -> datetime.date:
    """سنة الفحص: سنة تاريخ اليوم عند المراجع وسنة الصرف عند الصرف، وللقيد اليدوي سنة تاريخه."""
    if draft.type in DATED_BY_PREPARER and draft.effective_date is not None:
        return draft.effective_date
    return on_date


def effect(draft: Draft, entry, on_date: datetime.date) -> Effect:
    year = control.year_of(budget_date(draft, on_date))
    return _effect(draft.type, draft.journal_purpose, entry, year)


def _effect(kind: str, purpose: str, entry, year: FiscalYear | None) -> Effect:
    opening = purpose == JournalPurpose.OPENING
    source = EntrySource.OPENING if opening else kind
    if source not in BUDGET_SOURCES:
        return Effect(year=year)
    accounts = {line.account.pk: line.account for line in entry}
    item_of = mapping.item_ids_for(accounts.values(), year)
    amounts: dict[int, Decimal] = {}
    for line in entry:
        item_id = item_of[line.account.pk]
        if item_id is not None:
            amounts[item_id] = amounts.get(item_id, ZERO) + line.debit - line.credit
    return Effect(year=year, amounts=amounts, items=BudgetItem.objects.in_bulk(amounts))


@dataclass(frozen=True)
class _SentLine:
    account: Account
    debit: Decimal
    credit: Decimal


def sent_effect(voucher, on_date: datetime.date) -> Effect:
    """أثر نسخة السند الحالية كما أُرسلت، على بنود سنة `on_date`: من قيدها المثبَّت في لقطتها.

    حجز ما خرج ماله يتبع ما أُرسل (R57): سند أُرجع وعُدّلت مسودته ولم تُرسل لا يغيّر حجزه. لقطة
    ناقصة ترفض العملية ولا تحل المسودة مكانها.
    """
    shot = voucher.versions.filter(version=voucher.version).first()
    rows = shot.snapshot.get("entry") if shot is not None else None
    accounts = Account.objects.in_bulk({row["account"]["id"] for row in rows or []})
    if not rows or any(row["account"]["id"] not in accounts for row in rows):
        raise AppError(
            "VERSION_SNAPSHOT_INCOMPLETE",
            f"لقطة النسخة {voucher.version} من السند ناقصة، فلا يُنقل حجزه. راجع مدير النظام.",
            status_code=409,
        )
    entry = [
        _SentLine(accounts[row["account"]["id"]], Decimal(row["debit"]), Decimal(row["credit"]))
        for row in rows
    ]
    purpose = shot.snapshot.get("journal_purpose") or ""
    return _effect(shot.snapshot["type"], purpose, entry, control.year_of(on_date))


def amounts_of(rows: list[dict] | None) -> dict[int, Decimal] | None:
    """التوزيع المحفوظ مع خطوة المراجع، كما يُقارن به عند الصرف."""
    if rows is None:
        return None
    return {row["item"]["id"]: Decimal(row["amount"]) for row in rows}


def positions(draft: Draft, entry, on_date: datetime.date) -> list[dict]:
    """موقف كل بند يمسه السند الآن، بالمعادلة التي يفحص بها المراجع. لسند لم يُرحَّل وحده."""
    voucher = draft.voucher
    if voucher is not None and voucher.status not in (*EDITABLE, *WAITING):
        return []
    found = effect(draft, entry, on_date)
    if not found.amounts:
        return []
    budget = mapping.approved_budget(found.year)
    live = availability.positions(budget, found.amounts) if budget is not None else {}
    own = control.own_active(voucher, found.year) if voucher is not None else {}
    rows = []
    for item_id, required in found._ordered():
        position = live.get(item_id)
        held = own.get(item_id, ZERO)
        available = position.available if position is not None else ZERO
        overrun = control.shortfall(required, held, available) if position is not None else ZERO
        rows.append(
            {
                "item": _item_ref(found.items[item_id]),
                "year": found.year.year if found.year is not None else None,
                # R45: بلا موازنة معتمدة لا أرقام تُعرض، والسند ينتظر عند المراجع.
                "approved": position is not None,
                "ceiling": position.effective if position is not None else ZERO,
                "spent": position.spent if position is not None else ZERO,
                "committed": position.committed if position is not None else ZERO,
                "available": available,
                "required": required,
                "own": held,
                "overrun": overrun,
                "exceeds": overrun > 0,
            }
        )
    return rows
