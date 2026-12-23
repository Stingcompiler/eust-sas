"""البنوك والعهد (الأقسام 11 و13 و14.1 و18): كشف العهدة وأعمارها وسجل الجرد، مذكرة تسوية البنك،
وكشف خزينة العملة الأجنبية. يقرؤها أمين الخزينة مع من يفتح السندات (17.4)."""

from decimal import Decimal

from accounts.models import Account
from banking import present as bank_present
from banking import reading as bank_reading
from banking.models import BankReconciliation
from core import authority
from core.models import User
from core.roles import Role
from custody import present as custody_present
from custody import reading as custody_reading
from custody import services as custody
from custody import standing
from custody.models import CustodyCount
from ledger.models import JournalLine
from reports import settlement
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
    report,
    shown,
    source_label,
    span,
    voucher_name,
)

ZERO = Decimal("0.00")
_CODE = Column("code", "الرمز", Kind.CODE)
_DATE = Column("date", "التاريخ", Kind.DATE)


# ---------- العهد ----------


def _custodians(user: User, values: dict) -> list[Option]:
    return [
        Option(value=str(row.pk), label=f"{row.payee.name}{'' if row.is_active else ' (منتهية)'}")
        for row in custody.custodians()
    ]


def _counts(p: dict, custodian: int | None) -> Table:
    rows = CustodyCount.objects.filter(
        counted_at__date__gte=p["date_from"], counted_at__date__lte=p["date_to"]
    ).select_related("custodian__payee", "counted_by")
    if custodian is not None:
        rows = rows.filter(custodian=custodian)
    table = Table(
        "counts",
        "سجل الجرد",
        [
            Column("at", "الوقت", Kind.DATETIME),
            Column("name", "الأمين"),
            Column("expected", "الرصيد الدفتري", Kind.MONEY),
            Column("cash", "النقد", Kind.MONEY),
            Column("receipts", "فواتير لم تُسوَّ", Kind.MONEY),
            Column("difference", "الفرق", Kind.MONEY),
            Column("note", "ملاحظة"),
            Column("by", "جرده"),
        ],
        empty="لا جرد في هذا المدى.",
    )
    for row in rows:
        table.add(
            {
                "at": row.counted_at,
                "name": row.custodian.payee.name,
                "expected": row.expected,
                "cash": row.cash_counted,
                "receipts": row.receipts_total,
                "difference": row.difference,
                "note": row.note,
                "by": row.counted_by.full_name,
            },
            tones={"difference": Tone.DANGER} if row.difference else None,
        )
    return table


@report(
    "custody",
    title="كشف العهد وأعمارها",
    group="treasury",
    description="المصروف والمسوّى والرصيد بأعماره لكل أمين، وحركة عهدته، وسجل الجرد.",
    readers=authority.can_read_custody,
    params=(
        Param(
            key="custodian",
            label="الأمين",
            kind=ParamKind.CHOICE,
            options=_custodians,
            blank="كل الأمناء",
        ),
        *dates(),
    ),
    wide=True,
)
def custody_statement(user: User, p: dict) -> Report:
    if p["custodian"]:
        return _one_custodian(user, p)
    drill = Drill(user)
    table = Table(
        "custodians",
        "الأمناء",
        [
            Column("name", "الأمين"),
            _CODE,
            Column("ceiling", "السقف", Kind.MONEY),
            Column("issued", "المصروف", Kind.MONEY),
            Column("settled", "المسوّى", Kind.MONEY),
            Column("balance", "غير المسوّى", Kind.MONEY),
            *(Column(key, label, Kind.MONEY) for key, label in standing.AGE_CHOICES),
        ],
        empty="لا أمناء عهد بعد.",
    )
    keys = ("issued", "settled", "balance", *(key for key, _ in standing.AGE_CHOICES))
    totals = dict.fromkeys(keys, ZERO)
    for row in custody.custodians():
        aging = standing.aging(row, as_of=p["date_to"])
        if not (row.is_active or aging.issued):
            continue
        amounts = {
            "issued": aging.issued,
            "settled": aging.settled,
            "balance": aging.balance,
            **aging.buckets,
        }
        for key in keys:
            totals[key] += amounts[key]
        table.add(
            {
                "name": row.payee.name,
                "code": row.account.code,
                "ceiling": row.ceiling,
                **amounts,
            },
            links={
                "balance": drill.statement(
                    row.account, p["date_from"], p["date_to"], row.payee.root.pk
                )
            },
        )
    if table.rows:
        table.total({"name": "المجموع", **totals})
    return Report(
        subtitle=f"حتى {shown(p['date_to'])}",
        tiles=[
            Tile("المصروف", totals["issued"]),
            Tile("المسوّى", totals["settled"]),
            Tile("غير المسوّى", totals["balance"]),
        ],
        tables=[table, _counts(p, None)],
        notes=["التسوية تُطرح من أقدم ما صُرف أولاً، ومنها أعمار الرصيد."],
    )


def _one_custodian(user: User, p: dict) -> Report:
    row = custody_reading.custodian_for(user, int(p["custodian"]))
    body = custody_present.statement(row, p["date_from"], p["date_to"])
    links = Drill(user).vouchers(line["voucher"] for line in body["lines"])
    table = Table(
        "movement",
        "حركة العهدة",
        [
            _DATE,
            Column("entry", "القيد", Kind.CODE),
            Column("source", "النوع"),
            Column("description", "البيان"),
            Column("issued", "صُرف", Kind.MONEY),
            Column("settled", "سُوّي", Kind.MONEY),
            Column("balance", "الرصيد", Kind.MONEY),
        ],
    )
    table.add({"description": "الرصيد الافتتاحي", "balance": body["opening"]}, style=Style.GROUP)
    for line in body["lines"]:
        table.add(
            {
                "date": line["date"],
                "entry": f"{line['entry_number']}/{line['entry_year']}",
                "source": line["source_label"],
                "description": line["description"],
                "issued": line["issued"] or None,
                "settled": line["settled"] or None,
                "balance": line["balance"],
            },
            links={"source": links.get(line["voucher"])},
        )
    table.total(
        {
            "description": "الرصيد الختامي",
            "issued": body["movement_debit"],
            "settled": body["movement_credit"],
            "balance": body["closing"],
        }
    )
    ages = Table(
        "ages",
        "أعمار الرصيد غير المسوّى",
        [Column(bucket["key"], bucket["label"], Kind.MONEY) for bucket in body["buckets"]],
    )
    ages.add({bucket["key"]: bucket["amount"] for bucket in body["buckets"]})
    return Report(
        subtitle=f"{row.payee.name} · {span(p)}",
        tiles=[
            Tile("السقف", row.ceiling),
            Tile("المصروف", body["issued"]),
            Tile("المسوّى", body["settled"]),
            Tile("غير المسوّى", body["unsettled"]),
            Tile("في تسويات لم تُرحَّل", body["pending_settlements"]),
        ],
        tables=[ages, table, _counts(p, row.pk)],
    )


# ---------- مذكرة تسوية البنك ----------


def _reconciliations(user: User, values: dict) -> list[Option]:
    rows = BankReconciliation.objects.select_related("account", "period__fiscal_year").order_by(
        "-period__start_date", "account__code"
    )
    return [
        Option(
            value=str(row.pk),
            label=f"{row.account.name} · \u2066{row.period.month:02d}/"
            f"{row.period.fiscal_year.year}\u2069 · {row.get_status_display()}",
        )
        for row in rows
    ]


def _last_reconciliation(user: User, values: dict) -> str | None:
    found = _reconciliations(user, values)
    return found[0].value if found else None


@report(
    "bank",
    title="مذكرة تسوية البنك",
    group="treasury",
    description="رصيد كشف البنك ورصيد الدفاتر في آخر الشهر، والبنود المعلّقة بينهما.",
    readers=bank_reading.can_read,
    params=(
        Param(
            key="reconciliation",
            label="المطابقة",
            kind=ParamKind.CHOICE,
            options=_reconciliations,
            default=_last_reconciliation,
        ),
    ),
)
def bank(user: User, p: dict) -> Report:
    if not p["reconciliation"]:
        return Report(prompt="لا مطابقة في النظام بعد. تبدأ من شاشة مطابقة البنك.")
    rec = bank_reading.get_for(user, int(p["reconciliation"]))
    body = bank_present.detail(user, rec)
    statement = body["statement_balance"]
    memo = Table(
        "memo",
        "المذكرة",
        [Column("name", "البيان"), Column("amount", "المبلغ", Kind.MONEY)],
    )
    memo.add({"name": "رصيد كشف البنك", "amount": statement})
    memo.add({"name": "يُضاف: إيداعات لم تظهر في الكشف", "amount": body["deposits_outstanding"]})
    memo.add({"name": "يُطرح: مدفوعات لم تظهر في الكشف", "amount": -body["payments_outstanding"]})
    adjusted = None
    if statement is not None:
        adjusted = statement + body["deposits_outstanding"] - body["payments_outstanding"]
    memo.add({"name": "رصيد الكشف بعد التسوية", "amount": adjusted}, style=Style.TOTAL)
    memo.add({"name": "رصيد الدفاتر", "amount": body["book_balance"]})
    wrong = bool(body["unexplained"])
    memo.total(
        {"name": "الفرق غير المفسَّر", "amount": body["unexplained"]},
        tones={"amount": Tone.DANGER} if wrong else None,
    )
    pending = Table(
        "pending",
        "البنود المعلّقة",
        [
            _DATE,
            Column("entry", "القيد", Kind.CODE),
            Column("voucher", "السند"),
            Column("reference", "رقم المستند", Kind.CODE),
            Column("description", "البيان"),
            Column("deposit", "إيداع", Kind.MONEY),
            Column("payment", "مدفوع", Kind.MONEY),
        ],
        empty="لا بنود معلّقة.",
    )
    rows = [line for line in body["lines"] if not line["cleared"]]
    links = Drill(user).vouchers(line["voucher"]["id"] for line in rows if line["voucher"])
    for line in rows:
        voucher = line["voucher"] or {}
        name = voucher.get("type_label", "")
        if voucher.get("number") is not None:
            name = f"{name} {voucher['number']}/{line['entry_year']}"
        pending.add(
            {
                "date": line["date"],
                "entry": f"{line['entry_number']}/{line['entry_year']}",
                "voucher": name,
                "reference": voucher.get("reference_no") or None,
                "description": line["description"],
                "deposit": line["debit"] or None,
                "payment": line["credit"] or None,
            },
            links={"voucher": links.get(voucher.get("id"))},
        )
    if rows:
        pending.total(
            {
                "description": "المجموع",
                "deposit": body["deposits_outstanding"],
                "payment": body["payments_outstanding"],
            }
        )
    account = body["account"]
    signed = [f"أعدّها {body['prepared_by']}"]
    if body["approved_by"]:
        signed.append(f"واعتمدها {body['approved_by']}")
    return Report(
        subtitle=f"\u2066{account['code']}\u2069 {account['name']} · في {shown(body['end_date'])}"
        f" · {body['status_label']}",
        tables=[memo, pending],
        notes=["، ".join(signed) + "."],
    )


# ---------- خزينة العملة الأجنبية ----------


def _currency_reader(user: User) -> bool:
    role = authority.reading_role(user)
    return authority.can_read_aggregates(user) or role in (Role.TREASURER, Role.EXPENSE_CLERK)


@report(
    "currency",
    title="خزينة العملة الأجنبية",
    group="treasury",
    description="حركة كل حساب عملة ورصيده بعملته وبالجنيه، ورصيد الإيراد المرحَّل للعام القادم.",
    readers=_currency_reader,
    params=dates(),
)
def currency(user: User, p: dict) -> Report:
    body = settlement.fc_treasury(user)
    drill = Drill(user)
    balances = Table(
        "balances",
        f"الأرصدة حتى {shown(body['as_of'])}",
        [
            _CODE,
            Column("name", "الحساب"),
            Column("currency", "العملة", Kind.CODE),
            Column("foreign", "الرصيد بالعملة", Kind.MONEY),
            Column("rate", "سعر الخروج", Kind.RATE),
            Column("book", "الرصيد بالجنيه", Kind.MONEY),
        ],
        empty="لا حساب عملة أجنبية في الشجرة.",
    )
    for row in body["accounts"]:
        balances.add(
            {
                "code": row["account"]["code"],
                "name": row["account"]["name"],
                "currency": row["currency"],
                "foreign": row["fc_balance"],
                "rate": row["exit_rate"],
                "book": row["book_balance"],
            }
        )
    holding = body["holding"]
    if holding is not None:
        balances.add(
            {
                "code": holding["account"]["code"],
                "name": holding["account"]["name"],
                "book": holding["balance"],
            },
            style=Style.GROUP,
        )
    tables = [balances]
    # الحركة تفصيل ببياناته: لمن يفتح السندات ولأمين الخزينة.
    if drill.documents or drill.treasurer:
        accounts = Account.objects.in_bulk([row["account"]["id"] for row in body["accounts"]])
        tables += [
            _fc_movement(accounts[row["account"]["id"]], p, drill) for row in body["accounts"]
        ]
    notes = []
    if body["convert_by"] is not None:
        notes.append(f"يُحوَّل كامل رصيد العملة في موعد أقصاه {shown(body['convert_by'])}.")
    return Report(
        subtitle=span(p),
        tiles=[
            *(
                Tile(f"{row['account']['name']}", row["fc_balance"], hint=row["currency"])
                for row in body["accounts"]
            ),
            *([Tile(holding["account"]["name"], holding["balance"])] if holding else []),
        ],
        tables=tables,
        notes=notes,
    )


def _fc_movement(account: Account, p: dict, drill: Drill) -> Table:
    table = Table(
        f"movement-{account.code}",
        f"حركة {account.name}",
        [
            _DATE,
            Column("voucher", "السند"),
            Column("description", "البيان"),
            Column("fc_in", f"دخل ({account.currency})", Kind.MONEY),
            Column("fc_out", f"خرج ({account.currency})", Kind.MONEY),
            Column("rate", "السعر", Kind.RATE),
            Column("fc_balance", f"الرصيد ({account.currency})", Kind.MONEY),
            Column("debit", "مدين بالجنيه", Kind.MONEY),
            Column("credit", "دائن بالجنيه", Kind.MONEY),
            Column("balance", "الرصيد بالجنيه", Kind.MONEY),
        ],
    )
    lines = list(
        JournalLine.objects.filter(account=account, date__lte=p["date_to"])
        .select_related("entry__voucher__fiscal_year")
        .order_by("date", "entry__fiscal_year__year", "entry__number", "line_no")
    )
    links = drill.vouchers(line.entry.voucher_id for line in lines)
    foreign = book = ZERO
    totals = {"fc_in": ZERO, "fc_out": ZERO, "debit": ZERO, "credit": ZERO}
    opened = False

    def opening() -> None:
        table.add(
            {"description": "الرصيد الافتتاحي", "fc_balance": foreign, "balance": book},
            style=Style.GROUP,
        )

    for line in lines:
        amount = line.fc_amount or ZERO
        if line.date >= p["date_from"] and not opened:
            opening()
            opened = True
        foreign += amount if line.debit else -amount
        book += line.debit - line.credit
        if line.date < p["date_from"]:
            continue
        cells = {
            "fc_in": amount if line.debit else ZERO,
            "fc_out": amount if line.credit else ZERO,
            "debit": line.debit,
            "credit": line.credit,
        }
        for key, value in cells.items():
            totals[key] += value
        table.add(
            {
                "date": line.date,
                "voucher": voucher_name(line.entry.voucher) or source_label(line.entry.source),
                "description": line.description or line.entry.description,
                **{key: value or None for key, value in cells.items()},
                "rate": line.fx_rate,
                "fc_balance": foreign,
                "balance": book,
            },
            links={"voucher": links.get(line.entry.voucher_id)},
        )
    if not opened:
        opening()
    table.total({"description": "الرصيد الختامي", **totals, "fc_balance": foreign, "balance": book})
    return table
