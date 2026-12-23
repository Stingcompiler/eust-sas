"""لوحة التحكم بحسب الدور (القسم 18، DESIGN_SYSTEM قالب د): مربعات ملخص وقوائم قصيرة، كل منها
يفتح شاشته. كل رقم من مصدر تقريره نفسه، ولا يصل المستخدم رقم لا يفتح شاشته.

صندوق الوارد والطلبات وفروق الأصول بطاقات قائمة في شاشتها بمنافذها، فلا تتكرر هنا.
"""

from dataclasses import dataclass, field
from decimal import Decimal

from banking import reading as bank_reading
from banking import services as banking
from budgets import reporting
from budgets.models import Budget, BudgetStatus
from core import authority, backup_service, time
from core.models import InvariantRun, User
from core.roles import OVERSIGHT_ROLES, Role
from custody import services as custody
from custody import standing
from ledger import balances
from registers import lease_jobs, leases
from registers import reading as register_reading
from reports import people, settlement
from reports.engine import Drill, Kind, Tile, Tone, link
from reports.figures import cash_accounts

ZERO = Decimal("0.00")
# القائمة في البطاقة قصيرة: ما زاد في شاشتها.
CARD_ROWS = 6


@dataclass(frozen=True)
class CardRow:
    label: str
    value: object = None
    kind: str = Kind.MONEY
    hint: str = ""
    tone: str = Tone.NONE
    href: str | None = None


@dataclass
class Card:
    key: str
    title: str
    href: str
    rows: list[CardRow] = field(default_factory=list)
    # ما لم يتسع له العرض.
    more: int = 0


@dataclass
class Board:
    tiles: list[Tile] = field(default_factory=list)
    cards: list[Card] = field(default_factory=list)

    def card(self, key: str, title: str, href: str, rows: list[CardRow]) -> None:
        """بطاقة بلا صفوف لا تُعرض: لوحة التحكم لما يلزمه نظر."""
        if rows:
            shown, more = rows[:CARD_ROWS], max(len(rows) - CARD_ROWS, 0)
            self.cards.append(Card(key, title, href, shown, more))


def _month_start(today):
    return today.replace(day=1)


def _cash(user: User, board: Board) -> None:
    if not (authority.can_read_aggregates(user) or authority.reading_role(user) == Role.TREASURER):
        return
    today, drill = time.today(), Drill(user)
    rows, total = [], ZERO
    for account in cash_accounts():
        amount = balances.balance(account)
        if not (amount or account.is_active):
            continue
        total += amount
        hint = ""
        if account.currency:
            hint = f"{balances.fc_balance(account):,.2f} {account.currency}"
        rows.append(
            CardRow(
                label=account.name,
                value=amount,
                hint=hint,
                tone=Tone.DANGER if amount < 0 else Tone.NONE,
                href=drill.statement(account, _month_start(today), today),
            )
        )
    board.tiles.append(Tile("أرصدة البنوك والخزائن", total, hint="بالجنيه"))
    href = link("cash") if authority.can_read_aggregates(user) else link("statement")
    board.card("cash", "البنوك والخزائن", href, rows)


def _custody(user: User, board: Board) -> None:
    if not authority.can_read_custody(user):
        return
    rows, total = [], ZERO
    for custodian in custody.custodians():
        amount = standing.balance(custodian)
        if not amount:
            continue
        total += amount
        rows.append(
            CardRow(
                label=custodian.payee.name,
                value=amount,
                href=f"/custody/statement/?id={custodian.pk}",
            )
        )
    board.tiles.append(Tile("عهد لم تُسوَّ", total, href="/custody/"))
    rows.sort(key=lambda row: row.value, reverse=True)
    board.card("custody", "العهد غير المسوّاة", "/custody/", rows)


def _budget(user: User, board: Board) -> None:
    if not authority.can_read_aggregates(user):
        return
    budget = Budget.objects.filter(
        fiscal_year__year=time.today().year, status=BudgetStatus.APPROVED
    ).first()
    if budget is None:
        return
    found = reporting.performance(budget)
    href = f"/budget/report/?year={found['year']}"
    items = [
        item
        for chapter in found["chapters"]
        for section in chapter["sections"]
        for item in section["items"]
    ]
    negative = [item for item in items if item["available"] < 0]
    near = [
        item
        for item in items
        if item["available"] >= 0
        and item["status"] in (reporting.ItemStatus.WARNING, reporting.ItemStatus.EXHAUSTED)
    ]

    def rows(chosen: list[dict], tone: str) -> list[CardRow]:
        return [
            CardRow(
                label=f"\u2066{item['item']['code']}\u2069 {item['item']['name']}",
                value=item["available"],
                hint=item["status_label"],
                tone=tone,
            )
            for item in chosen
        ]

    if found["reserve"] is not None:
        board.tiles.append(
            Tile("رصيد الاحتياط", found["reserve"]["available"], href="/budget/reserve/")
        )
    negative.sort(key=lambda item: item["available"])
    near.sort(key=lambda item: item["available"])
    board.card("deficit", "بنود متاحها سالب", "/budget/overruns/", rows(negative, Tone.DANGER))
    board.card("near", "بنود بلغت حد التنبيه", href, rows(near, Tone.WARNING))


def _dues(user: User, board: Board) -> None:
    if people.reads_dues(user):
        total = settlement.deductions_due(user)["total"]
        board.tiles.append(Tile("استقطاعات لم تُورَّد", total, href="/deductions/due/"))


def _banks(user: User, board: Board) -> None:
    if not bank_reading.can_read(user):
        return
    rows = []
    for account in banking.bank_accounts():
        months = banking.overdue(account)
        if months:
            labels = "، ".join(
                f"{row.period.month:02d}/{row.period.fiscal_year.year}" for row in months[:3]
            )
            rows.append(
                CardRow(
                    label=account.name,
                    value=len(months),
                    kind=Kind.COUNT,
                    hint=f"شهور تنتظر المطابقة: \u2066{labels}\u2069",
                    tone=Tone.WARNING,
                    href="/banking/",
                )
            )
    board.card("banks", "بنوك لم تُطابَق", "/banking/", rows)


def _leases(user: User, board: Board) -> None:
    if not register_reading.can_read_leases(user):
        return
    today = time.today()
    ending = []
    for lease in leases.rows().filter(status__in=leases.COLLECTABLE):
        left = (lease.end_date - today).days
        if lease.ended_on is None and 0 <= left <= lease_jobs.ENDING_DAYS:
            ending.append(
                (
                    left,
                    CardRow(
                        label=f"{lease.tenant.root.name} · {lease.premises.name}",
                        value=lease.end_date,
                        kind=Kind.DATE,
                        tone=Tone.WARNING,
                        href=f"/leases/?id={lease.pk}",
                    ),
                )
            )
    ending.sort(key=lambda pair: pair[0])
    board.card("leases", "عقود تنتهي قريباً", "/leases/", [row for _, row in ending])


def _invariants(user: User, board: Board) -> None:
    if authority.reading_role(user) not in OVERSIGHT_ROLES:
        return
    run = InvariantRun.objects.first()
    if run is None:
        return
    board.card(
        "invariants",
        "ثوابت مكسورة في آخر فحص ليلي",
        link("trial"),
        [
            CardRow(
                label=f"\u2066{item['invariant']} {item['subject']}\u2069",
                value=run.checked_at,
                kind=Kind.DATETIME,
                hint=item["message"],
                tone=Tone.DANGER,
            )
            for item in run.broken
        ],
    )


def _backup(user: User, board: Board) -> None:
    """القسم 3.2: النسخ الاحتياطي من عمل مدير النظام. لا رقم مالي فيه (R31)."""
    if authority.reading_role(user) != Role.SYS_ADMIN:
        return
    rows = [
        CardRow(
            label=alert.title,
            value=alert.at,
            kind=Kind.DATETIME,
            hint=alert.hint,
            tone=Tone.DANGER if alert.urgent else Tone.WARNING,
        )
        for alert in backup_service.alerts()
    ]
    board.card("backup", "النسخ الاحتياطي", "/admin/backups/", rows)


def board_for(user: User) -> Board:
    board = Board()
    for part in (_backup, _invariants, _cash, _custody, _budget, _dues, _banks, _leases):
        part(user, board)
    return board
