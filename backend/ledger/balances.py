"""الأرصدة ودفتر الأستاذ وميزان المراجعة (القسم 18).

لا رصيد مخزَّن في أي جدول (R8): كل رقم هنا تجميع من سطور القيود لحظة السؤال. كل سطر في الجدول
مرحَّل، فالقيد يُنشأ مرحَّلاً ولا يُعدَّل (R6). الدوال قراءة خالصة، وحدود الاطلاع على المستدعي.
"""

import datetime
from dataclasses import dataclass, field
from decimal import Decimal

from django.db.models import F, Q, Sum, Window
from django.db.models.functions import Coalesce

from accounts.models import Account, NormalBalance
from ledger.models import JournalLine

ZERO = Decimal("0.00")


@dataclass(frozen=True)
class Totals:
    debit: Decimal = ZERO
    credit: Decimal = ZERO

    @property
    def net(self) -> Decimal:
        """مدين ناقص دائن."""
        return self.debit - self.credit


def natural(normal_balance: str, net: Decimal) -> Decimal:
    """الرصيد بإشارة طبيعة الحساب: موجب في طبيعته، وسالب إن خالفها."""
    return net if normal_balance == NormalBalance.DEBIT else -net


def _range(lines, date_from: datetime.date | None = None, date_to: datetime.date | None = None):
    if date_from is not None:
        lines = lines.filter(date__gte=date_from)
    if date_to is not None:
        lines = lines.filter(date__lte=date_to)
    return lines


def of_payee(payee) -> Q:
    """سطور المستفيد وسطور من دُمج فيه: القيد لا يُعدَّل، فالدمج يُقرأ هنا."""
    return Q(payee=payee) | Q(payee__merged_into=payee)


def _sum(lines) -> Totals:
    row = lines.aggregate(debit=Sum("debit"), credit=Sum("credit"))
    return Totals(row["debit"] or ZERO, row["credit"] or ZERO)


def account_totals(
    account: Account,
    *,
    date_from: datetime.date | None = None,
    date_to: datetime.date | None = None,
    payee=None,
    exclude_sources: tuple[str, ...] = (),
) -> Totals:
    lines = _range(JournalLine.objects.filter(account=account), date_from, date_to)
    if payee is not None:
        lines = lines.filter(of_payee(payee))
    if exclude_sources:
        lines = lines.exclude(entry__source__in=exclude_sources)
    return _sum(lines)


def balance(account: Account, *, as_of: datetime.date | None = None, payee=None) -> Decimal:
    """رصيد الحساب حتى نهاية يوم `as_of`، بإشارة طبيعته. بالمستفيد: رصيده على هذا الحساب."""
    totals = account_totals(account, date_to=as_of, payee=payee)
    return natural(account.normal_balance, totals.net)


def lowest_from(account: Account, start: datetime.date, *, payee=None) -> Decimal:
    """أدنى رصيد في نهاية أي يوم من `start` إلى آخر حركة: ما يتحمله سطر ينقصه ويؤرَّخ في `start`.

    رصيد اليوم لا يكفي لقيد يؤرَّخ قبله: قد يكفيه اليوم ويجعل يوماً سابقاً سالباً.
    """
    held = low = balance(account, as_of=start, payee=payee)
    lines = JournalLine.objects.filter(account=account, date__gt=start)
    if payee is not None:
        lines = lines.filter(of_payee(payee))
    days = lines.values("date").annotate(debit=Sum("debit"), credit=Sum("credit")).order_by("date")
    for row in days:
        held += natural(account.normal_balance, row["debit"] - row["credit"])
        low = min(low, held)
    return low


def payee_lows(account: Account, *, using: str = "default") -> dict[int, tuple]:
    """لكل مستفيد خالف رصيده طبيعة الحساب في نهاية يوم: أول يوم وقع فيه ورصيده يومها.

    المدموج يُحسب في أصله.
    """
    rows = (
        JournalLine.objects.using(using)
        .filter(account=account, payee__isnull=False)
        .annotate(root=Coalesce("payee__merged_into_id", "payee_id"))
        .values("root", "date")
        .annotate(debit=Sum("debit"), credit=Sum("credit"))
        .order_by("root", "date")
    )
    held: dict[int, Decimal] = {}
    found: dict[int, tuple] = {}
    for row in rows:
        root = row["root"]
        held[root] = held.get(root, ZERO) + natural(
            account.normal_balance, row["debit"] - row["credit"]
        )
        if held[root] < 0 and root not in found:
            found[root] = (row["date"], held[root])
    return found


def fc_balance(account: Account, *, as_of: datetime.date | None = None) -> Decimal:
    """رصيد حساب العملة الأجنبية بعملته (القسم 13.1): مبلغ العملة في المدين ناقص ما في الدائن."""
    lines = _range(JournalLine.objects.filter(account=account), date_to=as_of)
    row = lines.aggregate(
        incoming=Sum("fc_amount", filter=Q(debit__gt=0)),
        outgoing=Sum("fc_amount", filter=Q(credit__gt=0)),
    )
    return (row["incoming"] or ZERO) - (row["outgoing"] or ZERO)


def fc_lowest_from(account: Account, start: datetime.date) -> Decimal:
    """أدنى رصيد بالعملة في نهاية أي يوم من `start` إلى آخر حركة: ما يتحمله خروج يؤرَّخ في `start`."""
    held = low = fc_balance(account, as_of=start)
    days = (
        JournalLine.objects.filter(account=account, date__gt=start)
        .values("date")
        .annotate(
            incoming=Sum("fc_amount", filter=Q(debit__gt=0)),
            outgoing=Sum("fc_amount", filter=Q(credit__gt=0)),
        )
        .order_by("date")
    )
    for row in days:
        held += (row["incoming"] or ZERO) - (row["outgoing"] or ZERO)
        low = min(low, held)
    return low


def fc_left_after(account: Account, date: datetime.date) -> bool:
    """هل خرجت عملة من الحساب بتاريخ بعد `date`؟ سعر خروجها حُسب على رصيد ذلك اليوم."""
    return JournalLine.objects.filter(
        account=account, date__gt=date, credit__gt=0, fc_amount__gt=0
    ).exists()


def payee_balances(
    account: Account, *, as_of: datetime.date | None = None, using: str = "default"
) -> dict[int, Decimal]:
    """رصيد كل مستفيد على الحساب، بإشارة طبيعته. المدموج يُحسب في أصله، والصفر لا يظهر."""
    lines = _range(
        JournalLine.objects.using(using).filter(account=account, payee__isnull=False),
        date_to=as_of,
    )
    rows = (
        lines.annotate(root=Coalesce("payee__merged_into_id", "payee_id"))
        .values("root")
        .annotate(debit=Sum("debit"), credit=Sum("credit"))
    )
    result = {}
    for row in rows:
        net = row["debit"] - row["credit"]
        if net:
            result[row["root"]] = natural(account.normal_balance, net)
    return result


# ---------- دفتر الأستاذ ----------


@dataclass(frozen=True)
class StatementLine:
    line_id: int
    entry_id: int
    year: int
    number: int
    date: datetime.date
    source: str
    description: str
    payee_id: int | None
    payee_name: str
    debit: Decimal
    credit: Decimal
    # الرصيد بعد هذا السطر، بإشارة طبيعة الحساب.
    balance: Decimal


@dataclass(frozen=True)
class Statement:
    account: Account
    date_from: datetime.date
    date_to: datetime.date
    opening: Decimal
    movement: Totals
    closing: Decimal
    count: int
    lines: list[StatementLine]


def statement(
    account: Account,
    *,
    date_from: datetime.date,
    date_to: datetime.date,
    payee=None,
    offset: int = 0,
    limit: int | None = None,
) -> Statement:
    """كشف حساب لمدى: رصيد افتتاحي، الحركات برصيدها المتحرك، رصيد ختامي.

    الرصيد المتحرك يُحسب في قاعدة البيانات على المدى كله، ثم تُقرأ منه الصفحة المطلوبة،
    فرصيد أي سطر لا يتغير بتغير الصفحة.
    """
    base = JournalLine.objects.filter(account=account)
    if payee is not None:
        base = base.filter(of_payee(payee))
    opening_net = _sum(base.filter(date__lt=date_from)).net
    in_range = _range(base, date_from, date_to)
    movement = _sum(in_range)
    order = ("date", "entry__fiscal_year__year", "entry__number", "line_no", "id")
    rows = (
        in_range.annotate(
            running=Window(
                expression=Sum(F("debit") - F("credit")),
                order_by=[F(name).asc() for name in order],
            )
        )
        .order_by(*order)
        .values_list(
            "id",
            "entry_id",
            "entry__fiscal_year__year",
            "entry__number",
            "date",
            "entry__source",
            "description",
            "entry__description",
            "payee_id",
            "payee__name",
            "debit",
            "credit",
            "running",
        )
    )
    page = rows[offset : offset + limit] if limit is not None else rows[offset:]
    lines = [
        StatementLine(
            line_id=line_id,
            entry_id=entry_id,
            year=year,
            number=number,
            date=date,
            source=source,
            description=description or entry_description,
            payee_id=payee_id,
            payee_name=payee_name or "",
            debit=debit,
            credit=credit,
            balance=natural(account.normal_balance, opening_net + running),
        )
        for (
            line_id,
            entry_id,
            year,
            number,
            date,
            source,
            description,
            entry_description,
            payee_id,
            payee_name,
            debit,
            credit,
            running,
        ) in page
    ]
    return Statement(
        account=account,
        date_from=date_from,
        date_to=date_to,
        opening=natural(account.normal_balance, opening_net),
        movement=movement,
        closing=natural(account.normal_balance, opening_net + movement.net),
        count=in_range.count(),
        lines=lines,
    )


# ---------- ميزان المراجعة ----------


def _sides(net: Decimal) -> Totals:
    """الرصيد في عمود واحد: المدين إن كان موجباً، والدائن إن كان سالباً."""
    return Totals(debit=net, credit=ZERO) if net >= 0 else Totals(debit=ZERO, credit=-net)


@dataclass
class TrialRow:
    account: Account
    opening_net: Decimal = ZERO
    movement: Totals = field(default_factory=Totals)

    @property
    def closing_net(self) -> Decimal:
        return self.opening_net + self.movement.net

    @property
    def opening(self) -> Totals:
        return _sides(self.opening_net)

    @property
    def closing(self) -> Totals:
        return _sides(self.closing_net)

    @property
    def abnormal(self) -> bool:
        """رصيد ختامي يخالف طبيعة الحساب."""
        return natural(self.account.normal_balance, self.closing_net) < 0


@dataclass(frozen=True)
class TrialBalance:
    date_from: datetime.date | None
    date_to: datetime.date | None
    level: int
    rows: list[TrialRow]
    opening: Totals
    movement: Totals
    closing: Totals

    @property
    def balanced(self) -> bool:
        return (
            self.opening.debit == self.opening.credit
            and self.movement.debit == self.movement.credit
            and self.closing.debit == self.closing.credit
        )


def trial_balance(
    *,
    date_from: datetime.date | None = None,
    date_to: datetime.date | None = None,
    level: int = 4,
    using: str = "default",
) -> TrialBalance:
    """ميزان المراجعة على مستوى من 1 إلى 4: أول المدة، حركة المدى، آخر المدة.

    بلا `date_from` لا رصيد افتتاحي: الحركة هي كل ما رُحِّل حتى `date_to`. الحساب الذي لا رصيد
    له ولا حركة لا يظهر. رصيد الحساب التجميعي صافي ما تحته.
    """
    if level not in (1, 2, 3, 4):
        raise ValueError("مستوى الميزان من 1 إلى 4.")
    accounts = {account.pk: account for account in Account.objects.using(using).all()}

    def at_level(account: Account) -> Account:
        while account.level > level:
            account = accounts[account.parent_id]
        return account

    lines = _range(JournalLine.objects.using(using), date_to=date_to)
    if date_from is None:
        sums = lines.values("account_id").annotate(debit=Sum("debit"), credit=Sum("credit"))
    else:
        before, during = Q(date__lt=date_from), Q(date__gte=date_from)
        sums = lines.values("account_id").annotate(
            opening_debit=Sum("debit", filter=before),
            opening_credit=Sum("credit", filter=before),
            debit=Sum("debit", filter=during),
            credit=Sum("credit", filter=during),
        )
    rows: dict[int, TrialRow] = {}
    for item in sums:
        target = at_level(accounts[item["account_id"]])
        row = rows.setdefault(target.pk, TrialRow(account=target))
        row.opening_net += (item.get("opening_debit") or ZERO) - (
            item.get("opening_credit") or ZERO
        )
        row.movement = Totals(
            row.movement.debit + (item["debit"] or ZERO),
            row.movement.credit + (item["credit"] or ZERO),
        )
    ordered = sorted(
        (
            row
            for row in rows.values()
            if row.opening_net or row.movement.debit or row.movement.credit
        ),
        key=lambda row: row.account.code,
    )

    def total(parts: list[Totals]) -> Totals:
        return Totals(
            sum((part.debit for part in parts), ZERO), sum((part.credit for part in parts), ZERO)
        )

    return TrialBalance(
        date_from=date_from,
        date_to=date_to,
        level=level,
        rows=ordered,
        opening=total([row.opening for row in ordered]),
        movement=total([row.movement for row in ordered]),
        closing=total([row.closing for row in ordered]),
    )
