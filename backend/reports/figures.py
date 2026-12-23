"""أرقام القوائم المالية من سطور القيود لحظة السؤال (R8، القسم 18). قراءة خالصة بلا عرض.

- الإيرادات والمصروفات: حركة المدى على المجموعتين 4 و5 بلا قيود `CLOSING` (القسم 15.4).
- المركز المالي: أرصدة 1 و2 و3 حتى التاريخ، وفائض ما لم يُقفل بعد من 4 و5.
- المقبوضات والمدفوعات: حركة حسابات `BANK` و`CASH` بالحساب المقابل في القيد نفسه.
"""

import datetime
from dataclasses import dataclass
from decimal import Decimal

from django.db.models import Sum

from accounts.models import Account, AccountKind, AccountType
from ledger import balances
from ledger.models import EntrySource, JournalLine

ZERO = Decimal("0.00")
CASH_KINDS = (AccountKind.BANK, AccountKind.CASH)


def _in_range(date_from: datetime.date | None, date_to: datetime.date | None):
    lines = JournalLine.objects.all()
    if date_from is not None:
        lines = lines.filter(date__gte=date_from)
    if date_to is not None:
        lines = lines.filter(date__lte=date_to)
    return lines


def _net(rows, *keys: str) -> dict:
    """دائن ناقص مدين لكل مفتاح."""
    grouped = rows.values_list(*keys).annotate(credit=Sum("credit"), debit=Sum("debit"))
    return {
        (row[0] if len(keys) == 1 else row[: len(keys)]): row[-2] - row[-1]
        for row in grouped.order_by(*keys)
    }


# ---------- الإيرادات والمصروفات ----------


@dataclass(frozen=True)
class Income:
    # الإيراد لكل حساب، والمصروف لكل (حساب، بند) كما رُحّل.
    revenue: dict[int, Decimal]
    expenses: dict[tuple[int, int | None], Decimal]

    @property
    def revenue_total(self) -> Decimal:
        return sum(self.revenue.values(), ZERO)

    @property
    def expense_total(self) -> Decimal:
        return sum(self.expenses.values(), ZERO)

    @property
    def surplus(self) -> Decimal:
        return self.revenue_total - self.expense_total


def income(date_from: datetime.date, date_to: datetime.date) -> Income:
    lines = _in_range(date_from, date_to).exclude(entry__source=EntrySource.CLOSING)
    return Income(
        revenue=_net(lines.filter(account__type=AccountType.REVENUE), "account_id"),
        expenses={
            key: -net
            for key, net in _net(
                lines.filter(account__type=AccountType.EXPENSE), "account_id", "budget_item_id"
            ).items()
        },
    )


# ---------- المركز المالي ----------


@dataclass(frozen=True)
class Position:
    # رصيد كل حساب بإشارة جانبه من القائمة: الأصل مدين، وغيره دائن.
    accounts: dict[int, Decimal]
    assets: Decimal
    liabilities: Decimal
    equity: Decimal
    # فائض سنة التاريخ حتى يومه، وفائض ما قبلها إن لم تُقفل بعد.
    surplus: Decimal
    unclosed: Decimal

    @property
    def net_assets(self) -> Decimal:
        return self.equity + self.surplus + self.unclosed

    @property
    def difference(self) -> Decimal:
        return self.assets - self.liabilities - self.net_assets


def position(as_of: datetime.date) -> Position:
    start = as_of.replace(month=1, day=1)
    types = dict(Account.objects.values_list("pk", "type"))
    accounts: dict[int, Decimal] = {}
    sides = {AccountType.ASSET: ZERO, AccountType.LIABILITY: ZERO, AccountType.EQUITY: ZERO}
    for account, net in _net(_in_range(None, as_of), "account_id").items():
        kind = types[account]
        if kind not in sides:
            continue
        accounts[account] = -net if kind == AccountType.ASSET else net
        sides[kind] += accounts[account]
    results = (AccountType.REVENUE, AccountType.EXPENSE)

    def surplus(lines) -> Decimal:
        return sum(_net(lines.filter(account__type__in=results), "account__type").values(), ZERO)

    # قيود الإقفال داخلة هنا: بعدها صار الفائض في 31102 فلا يُحسب مرتين.
    return Position(
        accounts=accounts,
        assets=sides[AccountType.ASSET],
        liabilities=sides[AccountType.LIABILITY],
        equity=sides[AccountType.EQUITY],
        surplus=surplus(_in_range(start, as_of)),
        unclosed=surplus(_in_range(None, start - datetime.timedelta(days=1))),
    )


# ---------- المقبوضات والمدفوعات ----------


class Flow:
    IN = "in"
    OUT = "out"


@dataclass(frozen=True)
class CashItem:
    """نصيب حساب مقابل من حركة نقد في قيد واحد."""

    flow: str
    account_id: int
    entry_id: int
    amount: Decimal
    # في القيد نفسه ولم يمر بالنقد: استقطاع احتُجز، أو تسوية. يُطرح من جهته.
    offset: bool = False


@dataclass(frozen=True)
class CashAccount:
    account: Account
    opening: Decimal
    incoming: Decimal
    outgoing: Decimal

    @property
    def closing(self) -> Decimal:
        return self.opening + self.incoming - self.outgoing


@dataclass(frozen=True)
class Cash:
    accounts: list[CashAccount]
    items: list[CashItem]

    @property
    def opening(self) -> Decimal:
        return sum((row.opening for row in self.accounts), ZERO)

    @property
    def closing(self) -> Decimal:
        return sum((row.closing for row in self.accounts), ZERO)

    def total(self, flow: str) -> Decimal:
        return sum(
            (-row.amount if row.offset else row.amount for row in self.items if row.flow == flow),
            ZERO,
        )

    @property
    def receipts(self) -> Decimal:
        return self.total(Flow.IN)

    @property
    def payments(self) -> Decimal:
        return self.total(Flow.OUT)


def cash_accounts():
    return Account.objects.filter(kind__in=CASH_KINDS, is_postable=True).order_by("code")


def _counterparts(entry_id: int, source: str, net: Decimal, lines: list[tuple]) -> list[CashItem]:
    """الحسابات المقابلة لصافي نقد القيد. مجموعها ناقصاً ما لم يمر بالنقد هو الصافي نفسه."""
    flow = Flow.IN if net > 0 else Flow.OUT
    if source == EntrySource.CUSTODY_SETTLEMENT:
        # ما أعاده الأمين نقداً من عهدته. ما صرفه منها لم يمر بالبنك ولا بالخزينة.
        held = [row for row in lines if row[1] == AccountKind.CUSTODY]
        if len(held) == 1:
            return [CashItem(flow, held[0][0], entry_id, abs(net))]
    found: dict[int, Decimal] = {}
    for account, _, debit, credit in lines:
        found[account] = found.get(account, ZERO) + credit - debit
    return [
        CashItem(flow, account, entry_id, abs(amount), offset=(amount > 0) != (net > 0))
        for account, amount in found.items()
        if amount
    ]


def cash(date_from: datetime.date, date_to: datetime.date) -> Cash:
    """قيد الافتتاح نقد أول المدة، ولو وقع داخل المدى: ليس قبضاً."""
    accounts = list(cash_accounts())
    ids = [account.pk for account in accounts]
    moved = _in_range(date_from, date_to).filter(account__in=ids)
    opened = _net(moved.filter(entry__source=EntrySource.OPENING), "account_id")
    flows = moved.exclude(entry__source=EntrySource.OPENING)
    sides = {
        row["account_id"]: (row["incoming"], row["outgoing"])
        for row in flows.values("account_id").annotate(
            incoming=Sum("debit"), outgoing=Sum("credit")
        )
    }
    before = _net(
        _in_range(None, date_from - datetime.timedelta(days=1)).filter(account__in=ids),
        "account_id",
    )
    rows = []
    for account in accounts:
        incoming, outgoing = sides.get(account.pk, (ZERO, ZERO))
        opening = -(before.get(account.pk, ZERO) + opened.get(account.pk, ZERO))
        rows.append(CashAccount(account, opening, incoming, outgoing))

    nets = {entry: -net for entry, net in _net(flows, "entry_id").items()}
    lines: dict[int, list[tuple]] = {}
    sources: dict[int, str] = {}
    others = (
        JournalLine.objects.filter(entry__in=flows.values("entry_id"))
        .exclude(account__in=ids)
        .order_by("entry_id", "line_no")
        .values_list("entry_id", "entry__source", "account_id", "account__kind", "debit", "credit")
    )
    for entry, source, account, kind, debit, credit in others:
        sources[entry] = source
        lines.setdefault(entry, []).append((account, kind, debit, credit))
    items = []
    for entry, net in nets.items():
        # تحويل بين حسابين نقديين: صافيه صفر، فليس قبضاً ولا صرفاً.
        if net:
            items.extend(_counterparts(entry, sources[entry], net, lines[entry]))
    return Cash(accounts=rows, items=items)


# ---------- أرقام الإيضاحات ----------


def fixed_assets(as_of: datetime.date) -> Decimal:
    lines = _in_range(None, as_of).filter(account__kind=AccountKind.FIXED_ASSET)
    return -sum(_net(lines, "account_id").values(), ZERO)


def custody_held(as_of: datetime.date) -> Decimal:
    rows = Account.objects.filter(kind=AccountKind.CUSTODY, is_postable=True)
    return sum((balances.balance(account, as_of=as_of) for account in rows), ZERO)
