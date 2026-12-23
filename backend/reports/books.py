"""الدفاتر (القسم 18): اليومية، كشف الحساب، ومكوّنات رقم من تقرير، والقيد الواحد.

تفصيل يحمل بيانات ومستفيدين، فيتبع حدود قراءة السندات (17.4). كشف المرتبات فيه رقم واحد لكل حساب
لمن لا يقرأ المرتبات: بلا بيان ولا مستفيد ولا رابط.
"""

from decimal import Decimal

from django.db.models.functions import Coalesce

from accounts.models import Account, Payee
from budgets.models import BudgetItem
from core import authority
from core.errors import AppError
from core.models import User
from ledger import balances, reading
from ledger.models import EntrySource, JournalEntry, JournalLine
from reports.engine import (
    Column,
    Drill,
    Kind,
    Option,
    Param,
    ParamKind,
    Report,
    Style,
    Table,
    Tile,
    Tone,
    dates,
    hidden,
    month_start,
    number,
    report,
    shown,
    source_label,
    span,
    voucher_name,
)

ZERO = Decimal("0.00")
PAYROLL_TEXT = "كشف مرتبات"

_DATE = Column("date", "التاريخ", Kind.DATE)
_ENTRY = Column("entry", "القيد", Kind.CODE)
_VOUCHER = Column("voucher", "السند")
_TEXT = Column("description", "البيان")
_PAYEE = Column("payee", "المستفيد")
_DEBIT = Column("debit", "مدين", Kind.MONEY)
_CREDIT = Column("credit", "دائن", Kind.MONEY)


def entry_no(entry: JournalEntry) -> str:
    return f"{entry.number}/{entry.fiscal_year.year}"


def _entries(ids) -> dict[int, JournalEntry]:
    return JournalEntry.objects.select_related("fiscal_year", "voucher__fiscal_year").in_bulk(
        set(ids)
    )


def _entry_cells(entry: JournalEntry) -> dict:
    return {
        "date": entry.date,
        "entry": entry_no(entry),
        "voucher": voucher_name(entry.voucher) or source_label(entry.source),
    }


def _links(drill: Drill, entries: dict[int, JournalEntry]) -> dict[int, dict]:
    """رابطا القيد والسند لكل قيد يفتحه القارئ. عكس الكشف يتبع سنده."""
    vouchers = drill.vouchers(entry.voucher_id for entry in entries.values())
    return {
        pk: {"entry": drill.entry(pk), "voucher": vouchers.get(entry.voucher_id)}
        for pk, entry in entries.items()
    }


def masked_entries(drill: Drill, entry_ids) -> set[int]:
    """القسم 17.4: الكشف رقم واحد لمن لا يقرأ المرتبات."""
    return set() if drill.payroll else reading.payroll_entries(entry_ids)


# ---------- دفتر اليومية ----------


@report(
    "journal",
    title="دفتر اليومية",
    group="books",
    description="كل قيد في مدى بسطوره، مرتَّباً بتاريخه ورقمه.",
    readers=authority.can_read_documents,
    params=dates(month_start),
)
def journal(user: User, p: dict) -> Report:
    drill = Drill(user)
    entries = list(
        JournalEntry.objects.filter(date__gte=p["date_from"], date__lte=p["date_to"])
        .select_related("fiscal_year", "voucher__fiscal_year")
        .prefetch_related("lines__account", "lines__payee")
        .order_by("date", "fiscal_year__year", "number")
    )
    links = _links(drill, {entry.pk: entry for entry in entries})
    hide = masked_entries(drill, (entry.pk for entry in entries))
    table = Table(
        "journal",
        "القيود",
        [
            _DATE,
            _ENTRY,
            _VOUCHER,
            Column("code", "الرمز", Kind.CODE),
            Column("account", "الحساب"),
            _TEXT,
            _DEBIT,
            _CREDIT,
        ],
        empty="لا قيود في هذا المدى.",
    )
    debit = credit = ZERO
    for entry in entries:
        lines = sorted(entry.lines.all(), key=lambda line: line.line_no)
        total = sum((line.debit for line in lines), ZERO)
        debit += total
        credit += sum((line.credit for line in lines), ZERO)
        table.add(
            {
                **_entry_cells(entry),
                "description": PAYROLL_TEXT if entry.pk in hide else entry.description,
                "debit": total,
                "credit": total,
            },
            style=Style.GROUP,
            links=links[entry.pk],
        )
        if entry.pk in hide:
            continue
        for line in lines:
            text = line.description if line.description != entry.description else ""
            person = line.payee.name if line.payee is not None else ""
            table.add(
                {
                    "code": line.account.code,
                    "account": line.account.name,
                    "description": " · ".join(part for part in (person, text) if part),
                    "debit": line.debit or None,
                    "credit": line.credit or None,
                },
                indent=1,
            )
    table.total({"description": "المجموع", "debit": debit, "credit": credit})
    return Report(
        subtitle=span(p),
        tiles=[
            Tile("عدد القيود", len(entries), kind=Kind.COUNT),
            Tile("مجموع المدين", debit),
            Tile("مجموع الدائن", credit),
        ],
        tables=[table],
    )


# ---------- كشف الحساب ----------


def _account_options(user: User, values: dict) -> list[Option]:
    """ما يفتح القارئ كشفه: من يقرأ السندات كل حسابات الترحيل، وأمين الخزينة حسابات النقد والعهد."""
    rows = Account.objects.filter(is_postable=True).order_by("code")
    if not authority.can_read_documents(user):
        rows = rows.filter(kind__in=reading.TREASURY_KINDS)
    if not authority.can_read_payroll(user):
        rows = rows.filter(payroll_only=False)
    return [Option(value=str(row.pk), code=row.code, label=row.name) for row in rows]


def _payee_options(user: User, values: dict) -> list[Option]:
    """من له حركة على الحساب. المدموج يظهر بأصله."""
    if not values.get("account"):
        return []
    lines = JournalLine.objects.filter(account=values["account"], payee__isnull=False)
    roots = Coalesce("payee__merged_into_id", "payee_id")
    found = set(lines.annotate(root=roots).values_list("root", flat=True))
    if not authority.can_read_payroll(user):
        paid = lines.filter(reading.PAYROLL_LINES)
        found -= set(paid.annotate(root=roots).values_list("root", flat=True))
    rows = Payee.objects.filter(pk__in=found).order_by("name")
    return [Option(value=str(row.pk), label=row.name) for row in rows]


def _statement_reader(user: User) -> bool:
    return reading.can_read_any_statement(user)


@report(
    "statement",
    title="كشف حساب",
    group="books",
    description="حركات حساب برصيده المتحرك، ويُصفّى بمستفيد واحد.",
    readers=_statement_reader,
    params=(
        Param(key="account", label="الحساب", kind=ParamKind.PICK, options=_account_options),
        *dates(),
        Param(
            key="payee",
            label="المستفيد",
            kind=ParamKind.PICK,
            options=_payee_options,
            blank="كل المستفيدين",
        ),
    ),
)
def statement(user: User, p: dict) -> Report:
    if not p["account"]:
        return Report(prompt="اختر الحساب لعرض كشفه.")
    account = Account.objects.get(pk=p["account"])
    payee = Payee.objects.get(pk=p["payee"]) if p["payee"] else None
    reading.require_statement_reader(user, account, payee)
    found = balances.statement(account, date_from=p["date_from"], date_to=p["date_to"], payee=payee)
    entries = _entries(line.entry_id for line in found.lines)
    drill = Drill(user)
    links = _links(drill, entries)
    hide = masked_entries(drill, entries)
    table = Table(
        "statement",
        "الحركات",
        [
            _DATE,
            _ENTRY,
            _VOUCHER,
            _TEXT,
            _PAYEE,
            _DEBIT,
            _CREDIT,
            Column("balance", "الرصيد", Kind.MONEY),
        ],
    )
    table.add(
        {"description": "الرصيد الافتتاحي", "balance": found.opening},
        style=Style.GROUP,
    )
    # سطور الكشف في القيد الواحد تُجمع في صف لمن لا يقرأ المرتبات.
    merged: dict[int, dict] = {}
    rows = []
    for line in found.lines:
        if line.entry_id not in hide:
            rows.append((line.entry_id, line.description, line.payee_name, line))
            continue
        kept = merged.get(line.entry_id)
        if kept is None:
            kept = merged[line.entry_id] = {"debit": ZERO, "credit": ZERO, "balance": ZERO}
            rows.append((line.entry_id, PAYROLL_TEXT, "", kept))
        kept["debit"] += line.debit
        kept["credit"] += line.credit
        kept["balance"] = line.balance
    for entry_id, text, person, line in rows:
        amounts = (
            line
            if isinstance(line, dict)
            else {"debit": line.debit, "credit": line.credit, "balance": line.balance}
        )
        table.add(
            {
                **_entry_cells(entries[entry_id]),
                "description": text,
                "payee": person,
                "debit": amounts["debit"] or None,
                "credit": amounts["credit"] or None,
                "balance": amounts["balance"],
            },
            links=links[entry_id],
            tones={"balance": Tone.DANGER} if amounts["balance"] < 0 else None,
        )
    table.total(
        {
            "description": "الرصيد الختامي",
            "debit": found.movement.debit,
            "credit": found.movement.credit,
            "balance": found.closing,
        }
    )
    tiles = [
        Tile("الرصيد الافتتاحي", found.opening),
        Tile("المدين", found.movement.debit),
        Tile("الدائن", found.movement.credit),
        Tile(
            "الرصيد الختامي",
            found.closing,
            hint="يخالف طبيعة الحساب" if found.closing < 0 else "",
            tone=Tone.DANGER if found.closing < 0 else Tone.NONE,
        ),
    ]
    if account.currency and payee is None:
        tiles.append(
            Tile(
                f"الرصيد بالعملة ({account.currency})",
                balances.fc_balance(account, as_of=p["date_to"]),
            )
        )
    person = f" · {payee.name}" if payee is not None else ""
    return Report(
        subtitle=f"\u2066{account.code}\u2069 {account.name}{person} · {span(p)}",
        tiles=tiles,
        tables=[table],
    )


# ---------- مكوّنات رقم من تقرير إجمالي ----------


@report(
    "movement",
    title="مكوّنات الرقم",
    group="books",
    description="",
    readers=authority.can_read_documents,
    params=(
        *dates(),
        hidden("item", "بند الموازنة"),
        hidden("account", "الحساب"),
        hidden("type", "نوع الحساب"),
    ),
    hidden=True,
)
def movement(user: User, p: dict) -> Report:
    """سطور القيود التي كوّنت رقماً في قائمة أو في تقرير الموازنة، حتى سندها."""
    item_id, account_id = number(p["item"]), number(p["account"])
    lines = JournalLine.objects.filter(date__gte=p["date_from"], date__lte=p["date_to"]).exclude(
        entry__source=EntrySource.CLOSING
    )
    names = []
    if item_id is not None:
        lines = lines.filter(budget_item=item_id)
        item = BudgetItem.objects.filter(pk=item_id).first()
        if item is not None:
            names.append(f"\u2066{item.code}\u2069 {item.name}")
    if account_id is not None:
        lines = lines.filter(account=account_id)
        account = Account.objects.filter(pk=account_id).first()
        if account is not None:
            names.append(f"\u2066{account.code}\u2069 {account.name}")
    if not names:
        raise AppError("VALIDATION_ERROR", "اختر الرقم من تقريره.")
    if p["type"]:
        lines = lines.filter(account__type=p["type"])
    drill = Drill(user)
    rows = list(
        lines.select_related("account", "payee", "entry").order_by(
            "date", "entry__fiscal_year__year", "entry__number", "line_no"
        )
    )
    entries = _entries(line.entry_id for line in rows)
    links = _links(drill, entries)
    hide = masked_entries(drill, entries)
    table = Table(
        "movement",
        "السطور",
        [
            _DATE,
            _ENTRY,
            _VOUCHER,
            Column("code", "الرمز", Kind.CODE),
            Column("account", "الحساب"),
            _TEXT,
            _PAYEE,
            _DEBIT,
            _CREDIT,
        ],
    )
    merged: dict[tuple[int, int], list] = {}
    kept: list[list] = []
    for line in rows:
        masked = line.entry_id in hide
        text = PAYROLL_TEXT if masked else line.description or line.entry.description
        person = "" if masked or line.payee is None else line.payee.name
        key = (line.entry_id, line.account_id)
        if masked and key in merged:
            merged[key][3] += line.debit
            merged[key][4] += line.credit
            continue
        found = [line, text, person, line.debit, line.credit]
        kept.append(found)
        if masked:
            merged[key] = found
    for line, text, person, debit, credit in kept:
        table.add(
            {
                **_entry_cells(entries[line.entry_id]),
                "code": line.account.code,
                "account": line.account.name,
                "description": text,
                "payee": person,
                "debit": debit or None,
                "credit": credit or None,
            },
            links=links[line.entry_id],
        )
    debit = sum((line.debit for line in rows), ZERO)
    credit = sum((line.credit for line in rows), ZERO)
    table.total({"description": "المجموع", "debit": debit, "credit": credit})
    return Report(
        subtitle=f"{' · '.join(names)} · {span(p)}",
        tiles=[Tile("الصافي", debit - credit, hint="مدين ناقص دائن")],
        tables=[table],
    )


# ---------- القيد الواحد ----------


@report(
    "entry",
    title="قيد يومية",
    group="books",
    description="",
    readers=authority.can_read_documents,
    params=(hidden("entry", "القيد"),),
    hidden=True,
)
def entry(user: User, p: dict) -> Report:
    found = _entries([number(p["entry"]) or 0])
    row = next(iter(found.values()), None)
    if row is None:
        raise AppError("NOT_FOUND", "القيد غير موجود.", status_code=404)
    drill = Drill(user)
    link = drill.vouchers([row.voucher_id]).get(row.voucher_id)
    lines = list(row.lines.select_related("account", "payee").order_by("line_no"))
    debit = sum((line.debit for line in lines), ZERO)
    credit = sum((line.credit for line in lines), ZERO)
    table = Table(
        "entry",
        "سطور القيد",
        [Column("code", "الرمز", Kind.CODE), Column("account", "الحساب"), _TEXT, _PAYEE]
        + [_DEBIT, _CREDIT],
        empty="كشف مرتبات: سطوره لمن يقرأ المرتبات.",
    )
    masked = bool(masked_entries(drill, [row.pk]))
    if not masked:
        for line in lines:
            table.add(
                {
                    "code": line.account.code,
                    "account": line.account.name,
                    "description": line.description,
                    "payee": line.payee.name if line.payee is not None else "",
                    "debit": line.debit or None,
                    "credit": line.credit or None,
                },
                links={"account": drill.statement(line.account, row.date, row.date)},
            )
    table.total({"account": "المجموع", "debit": debit, "credit": credit})
    text = PAYROLL_TEXT if masked else row.description
    return Report(
        subtitle=f"القيد \u2066{entry_no(row)}\u2069 بتاريخ {shown(row.date)} · {text}",
        tiles=[
            Tile("المبلغ", debit),
            Tile("النوع", source_label(row.source), kind=Kind.TEXT),
            Tile("السند", voucher_name(row.voucher) or "بلا سند", kind=Kind.TEXT, href=link),
        ],
        tables=[table],
    )
