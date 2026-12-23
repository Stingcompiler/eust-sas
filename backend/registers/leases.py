"""مستحق الإيجار من شروط العقد (القسم 16.1): قراءة خالصة، ولا شيء منه يُرحَّل (الأساس نقدي).

شهر لكل `due_day` يقع بين بداية العقد ونهايته أو تاريخ اليوم. المدفوع من سندات القبض المرحَّلة على
41202 المربوطة بالعقد وشهره، والتأمين من سطور القيود على 21102 المربوطة به.
"""

import calendar
import datetime
from dataclasses import dataclass
from decimal import Decimal

from django.db.models import Sum

from accounts import fiscal_service
from accounts.models import Account
from core import time
from ledger import balances
from ledger.models import JournalLine
from registers.models import Lease, LeaseStatus
from vouchers.models import POSTED, WAITING, Voucher, VoucherLine, VoucherType

ZERO = Decimal("0.00")
RENT = "41202"
DEPOSITS = "21102"
# عقد يُقبض عنه: السارية، والمنتهي الذي بقي عليه متأخر.
COLLECTABLE = (LeaseStatus.ACTIVE, LeaseStatus.ENDED)

# أعمار المتأخر: آخر يوم في كل فئة، والأخيرة بلا حد.
BUCKETS = (
    ("D30", "0 إلى 30 يوماً", 30),
    ("D60", "31 إلى 60 يوماً", 60),
    ("D90", "61 إلى 90 يوماً", 90),
    ("OVER", "أكثر من 90 يوماً", None),
)
AGE_CHOICES = [(key, label) for key, label, _ in BUCKETS]


@dataclass(frozen=True)
class Month:
    """شهر من العقد: موعده، وما دُفع عنه بسندات مرحَّلة."""

    month: datetime.date
    due_on: datetime.date
    rent: Decimal
    paid: Decimal
    # حلّ موعده، وهو من شهور التشغيل. غيره شهر قادم، أو شهر سبق بدء التشغيل.
    is_due: bool

    @property
    def remaining(self) -> Decimal:
        return max(self.rent - self.paid, ZERO)

    @property
    def overdue(self) -> Decimal:
        return self.remaining if self.is_due else ZERO

    def age(self, today: datetime.date) -> int:
        return (today - self.due_on).days


def due_dates(lease: Lease) -> list[tuple[datetime.date, datetime.date]]:
    """(أول الشهر، موعد استحقاقه) لكل شهر في العقد."""
    found = []
    month = lease.start_date.replace(day=1)
    while month <= lease.last_day:
        last = calendar.monthrange(month.year, month.month)[1]
        due = month.replace(day=min(lease.due_day, last))
        if lease.start_date <= due <= lease.last_day:
            found.append((month, due))
        month = month.replace(day=last) + datetime.timedelta(days=1)
    return found


def _rent_lines(lease: Lease):
    return VoucherLine.objects.filter(
        lease=lease, account__code=RENT, voucher__type=VoucherType.RECEIPT
    )


def _by_month(rows) -> dict[datetime.date, Decimal]:
    totals = rows.values_list("rent_month").annotate(total=Sum("amount"))
    return dict(totals.order_by("rent_month"))


def paid_by_month(lease: Lease) -> dict[datetime.date, Decimal]:
    return _by_month(_rent_lines(lease).filter(voucher__status__in=POSTED))


def pending_by_month(
    lease: Lease, *, exclude: Voucher | None = None
) -> dict[datetime.date, Decimal]:
    """ما في سندات قبض أُرسلت ولم يُؤكَّد قبضها: الشهر نفسه لا يُقبض مرتين."""
    rows = _rent_lines(lease).filter(voucher__status__in=WAITING)
    return _by_month(rows.exclude(voucher=exclude) if exclude is not None else rows)


def months(lease: Lease, today: datetime.date | None = None) -> list[Month]:
    today = today or time.today()
    go_live = fiscal_service.go_live_date()
    # عقد لم يُؤكَّد أو رُفض لا يستحق به شيء، وإن حلّ موعد شهر فيه.
    running = lease.status in COLLECTABLE
    paid = paid_by_month(lease)
    return [
        Month(
            month=month,
            due_on=due,
            rent=lease.monthly_rent,
            paid=paid.get(month, ZERO),
            is_due=running and due <= today and (go_live is None or due >= go_live),
        )
        for month, due in due_dates(lease)
    ]


def chain(lease: Lease) -> list[int]:
    """العقد وما سبقه وما جدّده: التأمين المودَع باقٍ عند الكلية ولو جُدّد العقد."""
    ids = {lease.pk}
    parent = lease.supersedes_id
    while parent is not None and parent not in ids:
        ids.add(parent)
        parent = Lease.objects.values_list("supersedes_id", flat=True).get(pk=parent)
    fresh = {lease.pk}
    while fresh:
        rows = Lease.objects.filter(supersedes__in=fresh).exclude(pk__in=ids)
        fresh = set(rows.values_list("pk", flat=True))
        ids |= fresh
    return sorted(ids)


def deposit_held(lease: Lease) -> Decimal:
    """تأمين العقد عند الكلية: ما قُبض على 21102 مربوطاً به، ناقصاً ما رُدّ منه."""
    totals = JournalLine.objects.filter(
        account__code=DEPOSITS, voucher_line__lease__in=chain(lease)
    ).aggregate(credit=Sum("credit"), debit=Sum("debit"))
    return (totals["credit"] or ZERO) - (totals["debit"] or ZERO)


def tenant_deposits() -> dict[int, Decimal]:
    """رصيد كل مستفيد على 21102، بسجله الباقي بعد الدمج. منه ما أُدخل افتتاحياً بلا عقد."""
    return balances.payee_balances(Account.objects.get(code=DEPOSITS))


def buckets(rows: list[Month], today: datetime.date) -> dict[str, Decimal]:
    totals = {key: ZERO for key, _, _ in BUCKETS}
    for row in rows:
        if not row.overdue:
            continue
        age = row.age(today)
        key = next(key for key, _, last in BUCKETS if last is None or age <= last)
        totals[key] += row.overdue
    return totals


@dataclass(frozen=True, kw_only=True)
class Standing:
    """موقف العقد اليوم."""

    lease: Lease
    months: list[Month]
    due: Decimal
    # ما دُفع عن شهور حلّ موعدها، وما دُفع مقدماً عن غيرها.
    paid: Decimal
    prepaid: Decimal
    overdue: Decimal
    overdue_months: int
    ages: dict[str, Decimal]
    deposit: Decimal


def standing(lease: Lease, today: datetime.date | None = None) -> Standing:
    today = today or time.today()
    rows = months(lease, today)
    due = [row for row in rows if row.is_due]
    late = [row for row in due if row.overdue]
    return Standing(
        lease=lease,
        months=rows,
        due=sum((row.rent for row in due), ZERO),
        paid=sum((row.paid for row in due), ZERO),
        prepaid=sum((row.paid for row in rows if not row.is_due), ZERO),
        overdue=sum((row.overdue for row in late), ZERO),
        overdue_months=len(late),
        ages=buckets(due, today),
        deposit=deposit_held(lease) if lease.status in COLLECTABLE else ZERO,
    )


def rows():
    return Lease.objects.select_related(
        "tenant__merged_into", "premises", "attachment", "entered_by", "confirmed_by"
    )
