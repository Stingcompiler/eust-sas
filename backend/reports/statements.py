"""القوائم المالية الثلاث وميزان المراجعة (القسم 18). أرقام إجمالية بلا أسماء أفراد."""

import calendar
import datetime
from decimal import Decimal

from accounts.models import Account, AccountKind, AccountType
from budgets.models import BudgetItem
from core import authority, time
from core.models import User
from ledger import balances
from ledger.models import JournalEntry
from registers import leases
from reports import figures
from reports.books import PAYROLL_TEXT, masked_entries
from reports.engine import (
    AS_OF,
    Column,
    Drill,
    Kind,
    Report,
    Style,
    Table,
    Tile,
    Tone,
    choice,
    dates,
    hidden,
    link,
    report,
    shown,
    source_label,
    span,
    voucher_name,
)
from reports.figures import ZERO, Flow

_NAME = Column("name", "البيان")
_CODE = Column("code", "الرمز", Kind.CODE)


def _money(value: Decimal) -> str:
    return f"\u2066{value:,.2f}\u2069"


def tree() -> dict[str, Account]:
    return {account.code: account for account in Account.objects.all()}


# ---------- إيضاحات القوائم الختامية ----------


def notes(as_of: datetime.date) -> list[str]:
    today = time.today()
    late = sum(
        (leases.standing(lease, today).overdue for lease in leases.rows()),
        ZERO,
    )
    found = [
        "أُعدّت القوائم على الأساس النقدي المعدَّل: يُثبت الإيراد يوم قبضه والمصروف يوم صرفه، وتُثبت "
        "الأصول الثابتة والسلف والعهد والأمانات والاستقطاعات في أرصدتها.",
        f"الأصول الثابتة معروضة بتكلفتها، ومجموعها {_money(figures.fixed_assets(as_of))}، "
        "ولم يُحسب عليها إهلاك.",
        f"متأخرات الإيجار غير مدرجة في الإيرادات ولا في الأصول، ومجموعها حتى {shown(today)}: "
        f"{_money(late)}.",
        f"العهد غير المسوّاة مرحَّلة في الأصول، ورصيدها حتى {shown(as_of)}: "
        f"{_money(figures.custody_held(as_of))}.",
    ]
    return found


# ---------- قائمة الإيرادات والمصروفات ----------


def year_back(day: datetime.date) -> datetime.date:
    last = calendar.monthrange(day.year - 1, day.month)[1]
    return day.replace(year=day.year - 1, day=min(day.day, last))


class _Pair:
    """رقم الفترة ورقم مثيلتها."""

    def __init__(self, now: Decimal = ZERO, before: Decimal = ZERO):
        self.now, self.before = now, before

    def __add__(self, other: _Pair) -> _Pair:
        return _Pair(self.now + other.now, self.before + other.before)

    def __bool__(self) -> bool:
        return bool(self.now or self.before)


def _pairs(now: dict, before: dict) -> dict:
    return {key: _Pair(now.get(key, ZERO), before.get(key, ZERO)) for key in {**now, **before}}


def _sum(pairs) -> _Pair:
    return sum(pairs, _Pair())


class _Income:
    """جدول القائمة: يضيف صفاً برقميه وفرقهما حين تُطلب المقارنة."""

    def __init__(self, title: str, compare: bool):
        columns = [_NAME, _CODE, Column("now", "الفترة", Kind.MONEY)]
        if compare:
            columns += [
                Column("before", "مثلها من السنة السابقة", Kind.MONEY),
                Column("change", "الفرق", Kind.MONEY),
            ]
        self.compare = compare
        self.table = Table("income", title, columns)

    def values(self, name: str, pair: _Pair, code: str | None = None) -> dict:
        values = {"name": name, "code": code, "now": pair.now}
        if self.compare:
            values |= {"before": pair.before, "change": pair.now - pair.before}
        return values

    def add(self, name: str, pair: _Pair, *, code=None, href=None, **options) -> None:
        self.table.add(self.values(name, pair, code), links={"now": href}, **options)


def _by_tree(rows: _Income, pairs: dict[int, _Pair], drill: Drill, p: dict, codes: dict) -> None:
    """مجموعات الشجرة فحساباتها. `pairs` بالحساب."""
    accounts = {account.pk: account for account in codes.values()}
    groups: dict[str, list[Account]] = {}
    for pk, pair in pairs.items():
        if pair:
            groups.setdefault(accounts[pk].code[:3], []).append(accounts[pk])
    for code in sorted(groups):
        members = sorted(groups[code], key=lambda account: account.code)
        total = _sum(pairs[account.pk] for account in members)
        rows.add(codes[code].name, total, code=code, style=Style.GROUP)
        for account in members:
            rows.add(
                account.name,
                pairs[account.pk],
                code=account.code,
                href=drill.statement(account, p["date_from"], p["date_to"]),
                indent=1,
            )


def _by_budget(rows: _Income, pairs: dict, drill: Drill, p: dict, codes: dict) -> None:
    """فصول الموازنة فأقسامها فبنودها، ثم ما لا بند له."""
    by_item: dict[int | None, _Pair] = {}
    outside: dict[int, _Pair] = {}
    for (account, item), pair in pairs.items():
        by_item[item] = by_item.get(item, _Pair()) + pair
        if item is None:
            outside[account] = pair
    items = BudgetItem.objects.select_related("section__chapter").in_bulk(
        [pk for pk in by_item if pk is not None]
    )
    chapters: dict = {}
    for item in sorted(items.values(), key=lambda row: row.code):
        if by_item[item.pk]:
            section = item.section
            chapters.setdefault(section.chapter, {}).setdefault(section, []).append(item)
    for chapter in sorted(chapters, key=lambda row: row.no):
        sections = chapters[chapter]
        total = _sum(by_item[item.pk] for group in sections.values() for item in group)
        rows.add(f"الفصل {chapter.no}: {chapter.name}", total, style=Style.SUBTOTAL)
        for section in sorted(sections, key=lambda row: row.order):
            group = sections[section]
            total = _sum(by_item[item.pk] for item in group)
            rows.add(section.name, total, style=Style.GROUP, indent=1)
            for item in group:
                rows.add(
                    item.name,
                    by_item[item.pk],
                    code=item.code,
                    href=drill.movement(
                        item=item.pk,
                        type=AccountType.EXPENSE.value,
                        date_from=p["date_from"],
                        date_to=p["date_to"],
                    ),
                    indent=2,
                )
    if any(outside.values()):
        rows.add("مصروفات خارج بنود الموازنة", _sum(outside.values()), style=Style.SUBTOTAL)
        _by_tree(rows, outside, drill, p, codes)


@report(
    "income",
    title="قائمة الإيرادات والمصروفات",
    group="statements",
    description="ما قُبض من إيراد وما صُرف في فترة، والفائض أو العجز، مقارنةً بالسنة السابقة.",
    readers=authority.can_read_aggregates,
    params=(
        *dates(),
        choice("by", "عرض المصروفات", ("budget", "بفصول الموازنة"), ("chart", "بمجموعات الشجرة")),
        choice("compare", "المقارنة", ("yes", "بالسنة السابقة"), ("no", "بلا مقارنة")),
    ),
)
def income(user: User, p: dict) -> Report:
    compare = p["compare"] == "yes"
    now = figures.income(p["date_from"], p["date_to"])
    before = (
        figures.income(year_back(p["date_from"]), year_back(p["date_to"]))
        if compare
        else figures.Income({}, {})
    )
    drill, codes = Drill(user), tree()
    rows = _Income("الإيرادات والمصروفات", compare)
    revenue = _Pair(now.revenue_total, before.revenue_total)
    expenses = _Pair(now.expense_total, before.expense_total)
    _by_tree(rows, _pairs(now.revenue, before.revenue), drill, p, codes)
    rows.add("مجموع الإيرادات", revenue, style=Style.TOTAL)
    pairs = _pairs(now.expenses, before.expenses)
    if p["by"] == "budget":
        _by_budget(rows, pairs, drill, p, codes)
    else:
        by_account: dict[int, _Pair] = {}
        for (account, _), pair in pairs.items():
            by_account[account] = by_account.get(account, _Pair()) + pair
        _by_tree(rows, by_account, drill, p, codes)
    rows.add("مجموع المصروفات", expenses, style=Style.TOTAL)
    surplus = _Pair(now.surplus, before.surplus)
    name = "العجز" if now.surplus < 0 else "الفائض"
    rows.table.total(rows.values(name, surplus))
    return Report(
        subtitle=span(p),
        tiles=[
            Tile("الإيرادات", now.revenue_total),
            Tile("المصروفات", now.expense_total),
            Tile(name, now.surplus, tone=Tone.DANGER if now.surplus < 0 else Tone.NONE),
        ],
        tables=[rows.table],
        notes=notes(p["date_to"]),
    )


# ---------- قائمة المركز المالي ----------


@report(
    "position",
    title="قائمة المركز المالي",
    group="statements",
    description="الأصول والالتزامات وصافي الأصول في تاريخ، ومنه فائض الفترة.",
    readers=authority.can_read_aggregates,
    params=(AS_OF,),
)
def position(user: User, p: dict) -> Report:
    as_of = p["as_of"]
    found = figures.position(as_of)
    drill, codes = Drill(user), tree()
    start = as_of.replace(month=1, day=1)
    table = Table(
        "position", "المركز المالي", [_NAME, _CODE, Column("amount", "الرصيد", Kind.MONEY)]
    )
    # قبل أول قيد لا يظهر حساب، والمجاميع أصفار.
    accounts = {account.pk: account for account in codes.values()}

    def side(kind: str) -> None:
        groups: dict[str, list[Account]] = {}
        for pk, amount in found.accounts.items():
            if amount and accounts[pk].type == kind:
                groups.setdefault(accounts[pk].code[:3], []).append(accounts[pk])
        for code in sorted(groups):
            members = sorted(groups[code], key=lambda account: account.code)
            total = sum((found.accounts[account.pk] for account in members), ZERO)
            table.add({"name": codes[code].name, "code": code, "amount": total}, style=Style.GROUP)
            for account in members:
                table.add(
                    {
                        "name": account.name,
                        "code": account.code,
                        "amount": found.accounts[account.pk],
                    },
                    links={"amount": drill.statement(account, start, as_of)},
                    indent=1,
                )

    side(AccountType.ASSET)
    table.add({"name": "مجموع الأصول", "amount": found.assets}, style=Style.TOTAL)
    side(AccountType.LIABILITY)
    table.add({"name": "مجموع الالتزامات", "amount": found.liabilities}, style=Style.TOTAL)
    side(AccountType.EQUITY)
    if found.unclosed:
        table.add({"name": "فائض سنوات سابقة لم تُقفل", "amount": found.unclosed}, style=Style.GROUP)
    table.add(
        {
            "name": f"{'عجز' if found.surplus < 0 else 'فائض'} الفترة من {shown(start)}",
            "amount": found.surplus,
        },
        style=Style.GROUP,
        links={"amount": link("income", date_from=start, date_to=as_of)},
    )
    table.add({"name": "صافي الأصول", "amount": found.net_assets}, style=Style.TOTAL)
    table.total({"name": "الالتزامات وصافي الأصول", "amount": found.liabilities + found.net_assets})
    tiles = [
        Tile("الأصول", found.assets),
        Tile("الالتزامات", found.liabilities),
        Tile("صافي الأصول", found.net_assets),
    ]
    if found.difference:
        tiles.append(Tile("فرق في القائمة", found.difference, tone=Tone.DANGER))
    return Report(subtitle=f"في {shown(as_of)}", tiles=tiles, tables=[table], notes=notes(as_of))


# ---------- قائمة المقبوضات والمدفوعات ----------

_RECOVERED = "استردادات من مصروفات وأصول"


def _cash_groups(cash: figures.Cash, flow: str, codes: dict[str, Account]) -> tuple[dict, dict]:
    """(مجموعة → حساب → مبلغ) لما مر بالنقد، و(حساب → مبلغ) لما في قيوده ولم يمر به."""
    accounts = {account.pk: account for account in codes.values()}
    groups: dict[tuple[str, str], dict[Account, Decimal]] = {}
    offsets: dict[Account, Decimal] = {}
    for item in cash.items:
        if item.flow != flow:
            continue
        account = accounts[item.account_id]
        if item.offset:
            offsets[account] = offsets.get(account, ZERO) + item.amount
            continue
        spent = account.type == AccountType.EXPENSE or account.kind == AccountKind.FIXED_ASSET
        recovered = flow == Flow.IN and spent
        code = account.code[:3]
        key = ("9", _RECOVERED) if recovered else (code, codes[code].name)
        rows = groups.setdefault(key, {})
        rows[account] = rows.get(account, ZERO) + item.amount
    return groups, offsets


@report(
    "cash",
    title="قائمة المقبوضات والمدفوعات",
    group="statements",
    description="نقد أول المدة، وما دخل البنوك والخزائن وما خرج منها بأنواعه، ونقد آخرها.",
    readers=authority.can_read_aggregates,
    params=dates(),
)
def cash(user: User, p: dict) -> Report:
    start, end = p["date_from"], p["date_to"]
    found = figures.cash(start, end)
    drill, codes = Drill(user), tree()
    table = Table(
        "cash",
        "المقبوضات والمدفوعات",
        [_NAME, _CODE, Column("amount", "المبلغ", Kind.MONEY)],
    )
    table.add({"name": "نقد أول المدة", "amount": found.opening}, style=Style.TOTAL)

    def lines(flow: str, account: Account, part: str) -> str | None:
        if not drill.documents:
            return None
        return link(
            "cash-lines", flow=flow, account=account.pk, part=part, date_from=start, date_to=end
        )

    def rows(flow: str, offset_name: str) -> None:
        groups, offsets = _cash_groups(found, flow, codes)
        for code, name in sorted(groups):
            members = groups[(code, name)]
            table.add({"name": name, "amount": sum(members.values(), ZERO)}, style=Style.GROUP)
            for account in sorted(members, key=lambda row: row.code):
                table.add(
                    {"name": account.name, "code": account.code, "amount": members[account]},
                    links={"amount": lines(flow, account, "cash")},
                    indent=1,
                )
        if offsets:
            table.add(
                {"name": offset_name, "amount": -sum(offsets.values(), ZERO)}, style=Style.GROUP
            )
            for account in sorted(offsets, key=lambda row: row.code):
                table.add(
                    {"name": account.name, "code": account.code, "amount": -offsets[account]},
                    links={"amount": lines(flow, account, "offset")},
                    indent=1,
                )

    rows(Flow.IN, "يُطرح: ما في قيودها ولم يدخل نقداً")
    table.add({"name": "مجموع المقبوضات", "amount": found.receipts}, style=Style.TOTAL)
    rows(Flow.OUT, "يُطرح: ما احتُجز في قيودها ولم يخرج نقداً")
    table.add({"name": "مجموع المدفوعات", "amount": found.payments}, style=Style.TOTAL)
    table.total({"name": "نقد آخر المدة", "amount": found.closing})

    accounts = Table(
        "accounts",
        "حركة كل حساب نقدي",
        [
            Column("name", "الحساب"),
            _CODE,
            Column("opening", "أول المدة", Kind.MONEY),
            Column("incoming", "دخل", Kind.MONEY),
            Column("outgoing", "خرج", Kind.MONEY),
            Column("closing", "آخر المدة", Kind.MONEY),
        ],
    )
    shown_rows = [row for row in found.accounts if row.opening or row.incoming or row.outgoing]
    for row in shown_rows:
        accounts.add(
            {
                "name": row.account.name,
                "code": row.account.code,
                "opening": row.opening,
                "incoming": row.incoming,
                "outgoing": row.outgoing,
                "closing": row.closing,
            },
            links={"closing": drill.statement(row.account, start, end)},
            tones={"closing": Tone.DANGER} if row.closing < 0 else None,
        )
    accounts.total(
        {
            "name": "المجموع",
            "opening": found.opening,
            "incoming": sum((row.incoming for row in shown_rows), ZERO),
            "outgoing": sum((row.outgoing for row in shown_rows), ZERO),
            "closing": found.closing,
        }
    )
    return Report(
        subtitle=span(p),
        tiles=[
            Tile("نقد أول المدة", found.opening),
            Tile("المقبوضات", found.receipts),
            Tile("المدفوعات", found.payments),
            Tile("نقد آخر المدة", found.closing),
        ],
        tables=[table, accounts],
        notes=[
            "التحويل بين البنوك والخزائن يظهر في حركة كل حساب، ولا يدخل في المقبوضات ولا المدفوعات.",
            *notes(end),
        ],
    )


@report(
    "cash-lines",
    title="مكوّنات رقم في المقبوضات والمدفوعات",
    group="statements",
    description="",
    readers=authority.can_read_documents,
    params=(
        *dates(),
        choice("flow", "الجهة", (Flow.IN, "المقبوضات"), (Flow.OUT, "المدفوعات"), hidden=True),
        choice("part", "النوع", ("cash", "مر بالنقد"), ("offset", "لم يمر بالنقد"), hidden=True),
        hidden("account", "الحساب"),
    ),
    hidden=True,
)
def cash_lines(user: User, p: dict) -> Report:
    found = figures.cash(p["date_from"], p["date_to"])
    items = [
        item
        for item in found.items
        if item.flow == p["flow"]
        and item.offset == (p["part"] == "offset")
        and str(item.account_id) == p["account"]
    ]
    account = Account.objects.filter(pk=items[0].account_id).first() if items else None
    drill = Drill(user)
    entries = JournalEntry.objects.select_related("fiscal_year", "voucher__fiscal_year").in_bulk(
        [item.entry_id for item in items]
    )
    links = drill.vouchers(entry.voucher_id for entry in entries.values())
    hide = masked_entries(drill, entries)
    table = Table(
        "lines",
        account.name if account else "القيود",
        [
            Column("date", "التاريخ", Kind.DATE),
            Column("entry", "القيد", Kind.CODE),
            Column("voucher", "السند"),
            Column("source", "النوع"),
            Column("description", "البيان"),
            Column("amount", "المبلغ", Kind.MONEY),
        ],
    )
    for item in sorted(
        items, key=lambda row: (entries[row.entry_id].date, entries[row.entry_id].number)
    ):
        entry = entries[item.entry_id]
        table.add(
            {
                "date": entry.date,
                "entry": f"{entry.number}/{entry.fiscal_year.year}",
                "voucher": voucher_name(entry.voucher),
                "source": source_label(entry.source),
                "description": PAYROLL_TEXT if entry.pk in hide else entry.description,
                "amount": item.amount,
            },
            links={"entry": drill.entry(entry.pk), "voucher": links.get(entry.voucher_id)},
        )
    table.total({"date": None, "amount": sum((item.amount for item in items), ZERO)})
    side = "المقبوضات" if p["flow"] == Flow.IN else "المدفوعات"
    name = f"{account.name} · " if account else ""
    return Report(subtitle=f"{name}{side} · {span(p)}", tables=[table])


# ---------- ميزان المراجعة ----------

_SIDES = [
    ("opening", "أول المدة"),
    ("movement", "الحركة"),
    ("closing", "آخر المدة"),
]


@report(
    "trial",
    title="ميزان المراجعة",
    group="statements",
    description="أرصدة الحسابات على أي مستوى من الشجرة، بأول المدة وحركتها وآخرها.",
    readers=authority.can_read_aggregates,
    params=(
        *dates(),
        choice(
            "level",
            "المستوى",
            ("4", "حسابات الترحيل"),
            ("3", "الفئات"),
            ("2", "المجموعات"),
            ("1", "الرئيسية"),
        ),
        choice("view", "العرض", ("full", "بالمجاميع والأرصدة"), ("balances", "بالأرصدة")),
        hidden("under", "تحت الحساب"),
    ),
    wide=True,
)
def trial(user: User, p: dict) -> Report:
    level, under = int(p["level"]), p["under"] or ""
    found = balances.trial_balance(date_from=p["date_from"], date_to=p["date_to"], level=level)
    drill = Drill(user)
    sides = _SIDES if p["view"] == "full" else _SIDES[-1:]
    columns = [_CODE, Column("name", "الحساب")]
    for key, label in sides:
        columns += [
            Column(f"{key}_debit", f"{label}، مدين", Kind.MONEY),
            Column(f"{key}_credit", f"{label}، دائن", Kind.MONEY),
        ]
    columns.append(Column("remark", "ملاحظة"))
    table = Table("trial", "الحسابات", columns)

    def values(row) -> dict:
        found_values = {}
        for key, _ in sides:
            totals = getattr(row, key)
            found_values |= {f"{key}_debit": totals.debit, f"{key}_credit": totals.credit}
        return found_values

    rows = [row for row in found.rows if row.account.code.startswith(under)]
    for row in rows:
        account = row.account
        if level == 4:
            href = drill.statement(account, p["date_from"], p["date_to"])
        else:
            href = link(
                "trial",
                date_from=p["date_from"],
                date_to=p["date_to"],
                level=level + 1,
                view=p["view"],
                under=account.code,
            )
        side = "closing_debit" if row.closing_net >= 0 else "closing_credit"
        table.add(
            {
                "code": account.code,
                "name": account.name,
                **values(row),
                "remark": "يخالف طبيعته" if row.abnormal else "",
            },
            links={"name": href},
            tones={side: Tone.DANGER, "remark": Tone.DANGER} if row.abnormal else None,
        )
    if under:
        total: dict[str, Decimal] = {}
        for row in rows:
            for key, value in values(row).items():
                total[key] = total.get(key, ZERO) + value
        table.total({"name": "المجموع", **total})
        name = Account.objects.filter(code=under).values_list("name", flat=True).first() or under
        return Report(subtitle=f"تحت {name} · {span(p)}", tables=[table])
    table.total({"name": "المجموع", **values(found)})
    return Report(
        subtitle=span(p),
        tiles=[
            Tile("مجموع الأرصدة المدينة", found.closing.debit),
            Tile("مجموع الأرصدة الدائنة", found.closing.credit),
            Tile(
                "الميزان",
                "متوازن" if found.balanced else "غير متوازن",
                kind=Kind.TEXT,
                tone=Tone.NONE if found.balanced else Tone.DANGER,
            ),
        ],
        tables=[table],
    )
