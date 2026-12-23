"""موقف العهدة من دفتر الأستاذ: الرصيد، ما ينتظر من تسويات واستعاضات، والأعمار (القسم 11).

قراءة خالصة. كل رقم من سطور القيود أو من سندات لم تُرحَّل (R8).
"""

import datetime
from dataclasses import dataclass, field
from decimal import Decimal

from django.db.models import Sum

from budgets import control, mapping
from core import time
from custody.models import Custodian
from ledger import balances
from ledger.models import JournalLine
from vouchers.models import (
    WAITING,
    Voucher,
    VoucherStatus,
    VoucherType,
)

ZERO = Decimal("0.00")
# سندات قُدّمت ولم تُرحَّل: الواقفة عند محطة، والمُرجعة لاستكمالها.
PENDING = (*WAITING, VoucherStatus.RETURNED)

# أعمار الرصيد (القسم 11): آخر يوم في كل فئة، والأخيرة بلا حد.
BUCKETS = (
    ("D30", "0 إلى 30 يوماً", 30),
    ("D60", "31 إلى 60 يوماً", 60),
    ("D90", "61 إلى 90 يوماً", 90),
    ("OVER", "أكثر من 90 يوماً", None),
)

AGE_CHOICES = [(key, label) for key, label, _ in BUCKETS]


def balance(custodian: Custodian, *, as_of: datetime.date | None = None) -> Decimal:
    return balances.balance(custodian.account, as_of=as_of, payee=custodian.payee)


def _pending(custodian: Custodian, kind: str, exclude: Voucher | None):
    rows = Voucher.objects.filter(custodian=custodian, type=kind, status__in=PENDING)
    return rows.exclude(pk=exclude.pk) if exclude is not None else rows


def _total(rows) -> Decimal:
    return rows.aggregate(total=Sum("gross_total"))["total"] or ZERO


def pending_settlements(custodian: Custodian, *, exclude: Voucher | None = None) -> Decimal:
    """ما قُدّمت به تسويات لم تُرحَّل: صُرف من العهدة فعلاً وما زال في رصيدها."""
    return _total(_pending(custodian, VoucherType.CUSTODY_SETTLEMENT, exclude))


def pending_issues(
    custodian: Custodian, *, exclude: Voucher | None = None, replenishments_only: bool = False
) -> Decimal:
    """ما ينتظر الصرف للأمين. المُرجَع لا يُحسب: لم يخرج ماله، ويُفحص من جديد عند إرساله."""
    rows = _pending(custodian, VoucherType.CUSTODY_ISSUE, exclude).filter(status__in=WAITING)
    if replenishments_only:
        rows = rows.filter(new_custody_ceiling__isnull=True)
    return _total(rows)


def open_settlements(custodian: Custodian | None = None, *, exclude: Voucher | None = None):
    """تسويات مرحَّلة لم تُستعَض: لكل تسوية استعاضة حية واحدة."""
    live = Voucher.objects.filter(replenishes__isnull=False).exclude(
        status__in=(VoucherStatus.DRAFT, VoucherStatus.CANCELLED, VoucherStatus.REVERSED)
    )
    if exclude is not None:
        live = live.exclude(pk=exclude.pk)
    rows = Voucher.objects.filter(
        type=VoucherType.CUSTODY_SETTLEMENT, status=VoucherStatus.PAID
    ).exclude(pk__in=live.values("replenishes"))
    if custodian is not None:
        rows = rows.filter(custodian=custodian)
    return rows.select_related("fiscal_year").order_by("effective_date", "id")


def items_of(accounts) -> dict[int, int | None]:
    """بند كل حساب بخريطة موازنة السنة الجارية، كما سيُحجز ويُرحَّل."""
    return mapping.item_ids_for(accounts, control.year_of(time.today()))


@dataclass
class Aging:
    issued: Decimal = ZERO
    settled: Decimal = ZERO
    buckets: dict[str, Decimal] = field(
        default_factory=lambda: {key: ZERO for key, _, _ in BUCKETS}
    )

    @property
    def balance(self) -> Decimal:
        return self.issued - self.settled


def _bucket(days: int) -> str:
    for key, _, last in BUCKETS:
        if last is None or days <= last:
            return key
    raise AssertionError("الفئة الأخيرة بلا حد.")


def aging(custodian: Custodian, *, as_of: datetime.date | None = None) -> Aging:
    """المصروف والمسوّى والرصيد بأعماره: ما سُوّي يُطرح من أقدم ما صُرف أولاً."""
    as_of = as_of or time.today()
    lines = JournalLine.objects.filter(
        balances.of_payee(custodian.payee), account=custodian.account, date__lte=as_of
    ).order_by("date", "id")
    found = Aging()
    issues: list[tuple[datetime.date, Decimal]] = []
    for date, debit, credit in lines.values_list("date", "debit", "credit"):
        found.issued += debit
        found.settled += credit
        if debit:
            issues.append((date, debit))
    left = found.settled
    for date, amount in issues:
        taken = min(left, amount)
        left -= taken
        if amount > taken:
            found.buckets[_bucket((as_of - date).days)] += amount - taken
    return found
