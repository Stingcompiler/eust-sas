"""تقارير الموازنة والمصروفات (الأقسام 12.4 و12.5 و18): أداء الموازنة، التجاوزات، الاحتياط،
والمصروفات الشهرية. أرقام إجمالية بلا أسماء أفراد."""

import datetime
from decimal import Decimal

from django.db.models import Sum

from accounts.models import Account, AccountKind, AccountType
from budgets import reporting
from budgets.models import Budget, BudgetStatus, TransferStatus
from core import authority, time
from core.errors import AppError
from core.models import User
from importer import figures as history
from ledger.models import EntrySource, JournalLine
from reports import figures, settlement
from reports.engine import (
    YEAR,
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
    choice,
    dates,
    hidden,
    number,
    report,
    shown,
    span,
)
from reports.statements import tree

ZERO = Decimal("0.00")
_NO_BUDGET = "لا موازنة معتمدة لهذه السنة."
_CODE = Column("code", "الرمز", Kind.CODE)


def _budget(year: str | None) -> Budget | None:
    if not year:
        return None
    rows = Budget.objects.select_related("fiscal_year")
    return rows.filter(fiscal_year__year=year, status=BudgetStatus.APPROVED).first()


def _months(user: User, values: dict) -> list[Option]:
    return [Option(value=str(no), label=f"شهر {no:02d}") for no in range(1, 13)]


def _prior_column(year: int) -> Column:
    return Column("historical", f"{history.LABEL} \u2066{year}\u2069", Kind.MONEY)


# ---------- أداء الموازنة ----------

_FIGURES = (
    ("approved", "المصدَّق"),
    ("supplements", "اعتماد إضافي"),
    ("covered", "من الاحتياط"),
    ("effective", "السقف الفعّال"),
    ("actual", "الفعلي"),
    ("committed", "الملتزم به"),
    ("available", "المتاح"),
)
_BAD = (reporting.ItemStatus.DEFICIT, reporting.ItemStatus.HELD)
_WARN = (reporting.ItemStatus.WARNING, reporting.ItemStatus.EXHAUSTED)


@report(
    "budget",
    title="أداء الموازنة",
    group="budget",
    description="لكل بند: المصدَّق وسقفه الفعّال والمنصرف والملتزم به والمتاح، والإيراد مقابل تقديره.",
    readers=authority.can_read_aggregates,
    params=(
        YEAR,
        Param(
            key="month",
            label="الشهر",
            kind=ParamKind.CHOICE,
            options=_months,
            blank="من أول السنة",
        ),
    ),
    wide=True,
)
def budget(user: User, p: dict) -> Report:
    row = _budget(p["year"])
    if row is None:
        return Report(prompt=_NO_BUDGET)
    found = reporting.performance(row, month=int(p["month"]) if p["month"] else None)
    start, end = found["date_from"], found["date_to"]
    drill = Drill(user)
    prior = found["historical"]
    table = Table(
        "items",
        "المصروفات",
        [
            _CODE,
            Column("name", "البند"),
            *(Column(key, label, Kind.MONEY) for key, label in _FIGURES),
            Column("ratio", "النسبة", Kind.PERCENT),
            Column("status", "الحالة"),
            *([_prior_column(prior["year"])] if prior else []),
        ],
    )

    def values(name: str, amounts: dict, code: str | None = None, status: str = "") -> dict:
        return {
            "code": code,
            "name": name,
            **{key: amounts[key] for key, _ in _FIGURES},
            "ratio": amounts["ratio"],
            "status": status,
            **({"historical": amounts["historical"]} if prior else {}),
        }

    for chapter in found["chapters"]:
        name = f"الفصل {chapter['no']}: {chapter['name']}"
        table.add(values(name, chapter["total"]), style=Style.SUBTOTAL)
        for section in chapter["sections"]:
            table.add(values(section["name"], section["total"]), style=Style.GROUP, indent=1)
            for item in section["items"]:
                ref, status = item["item"], item["status"]
                tone = (
                    Tone.DANGER
                    if status in _BAD
                    else Tone.WARNING
                    if status in _WARN
                    else Tone.NONE
                )
                links = {}
                if item["actual"]:
                    links["actual"] = drill.movement(item=ref["id"], date_from=start, date_to=end)
                if prior and item["historical"]:
                    links["historical"] = drill.historical(
                        item=ref["id"], date_from=prior["date_from"], date_to=prior["date_to"]
                    )
                table.add(
                    values(ref["name"], item, ref["code"], item["status_label"]),
                    indent=2,
                    links=links,
                    tones={"status": tone, "available": Tone.DANGER}
                    if item["available"] < 0
                    else {"status": tone},
                )
    footer = values("الإجمالي مع الاحتياط", found["grand_total"])
    if prior:
        footer["historical"] = prior["total"]
        if prior["unclassified"]:
            table.add({"name": history.UNCLASSIFIED, "historical": prior["unclassified"]}, indent=2)
    table.total(footer)

    collected = figures.income(start, end).revenue
    estimates = {line.account_id: line.amount for line in row.revenue_estimates.all()}
    accounts = Account.objects.in_bulk({*collected, *estimates})
    revenue = Table(
        "revenue",
        "الإيرادات: التقدير والمحصَّل",
        [
            _CODE,
            Column("name", "الحساب"),
            Column("estimate", "التقدير للسنة", Kind.MONEY),
            Column("collected", "المحصَّل", Kind.MONEY),
            Column("rest", "الفرق", Kind.MONEY),
            Column("ratio", "النسبة", Kind.PERCENT),
        ],
        empty="لا تقدير ولا تحصيل في هذا المدى.",
    )

    def compared(name: str, wanted: Decimal, got: Decimal, code=None) -> dict:
        return {
            "code": code,
            "name": name,
            "estimate": wanted,
            "collected": got,
            "rest": got - wanted,
            "ratio": reporting.ratio(got, wanted),
        }

    for account in sorted(accounts.values(), key=lambda item: item.code):
        wanted = estimates.get(account.pk, ZERO)
        got = collected.get(account.pk, ZERO)
        if wanted or got:
            revenue.add(
                compared(account.name, wanted, got, account.code),
                links={"collected": drill.statement(account, start, end)},
            )
    if revenue.rows:
        totals = sum(estimates.values(), ZERO), sum(collected.values(), ZERO)
        revenue.total(compared("مجموع الإيرادات", *totals))

    items = found["items_total"]
    notes = ["الملتزم به هو حجوزات السندات القائمة الآن، لا في آخر المدى."]
    if prior:
        notes.append(history.NOTE)
    before = sum((line.pre_golive_actual for line in row.lines.all()), ZERO)
    if before and found["year_to_date"]:
        notes.append(
            f"في الفعلي \u2066{before:,.2f}\u2069 صُرفت قبل بدء التشغيل وأُدخلت مع الموازنة، "
            "ولا قيود لها في النظام."
        )
    return Report(
        subtitle=f"سنة \u2066{found['year']}\u2069 · من {shown(start)} إلى {shown(end)}",
        tiles=[
            Tile("السقف الفعّال للبنود", items["effective"]),
            Tile("الفعلي", items["actual"]),
            Tile("الملتزم به", items["committed"]),
            Tile(
                "المتاح",
                items["available"],
                tone=Tone.DANGER if items["available"] < 0 else Tone.NONE,
            ),
            Tile("رصيد الاحتياط", found["reserve"]["available"] if found["reserve"] else ZERO),
        ],
        tables=[table, revenue],
        notes=notes,
    )


# ---------- تجاوزات بعد الصرف ----------


@report(
    "overruns",
    title="تجاوزات بعد الصرف",
    group="budget",
    description="بنود صار متاحها سالباً، وما أوصلها إليه من عمولات بنكية وتسويات عهد.",
    readers=authority.can_read_aggregates,
    params=(YEAR,),
)
def overruns(user: User, p: dict) -> Report:
    year = int(p["year"]) if p["year"] else None
    if _budget(p["year"]) is None:
        return Report(prompt=_NO_BUDGET)
    rows = settlement.overruns(user, year)["years"]
    items = rows[0]["items"] if rows else []
    drill = Drill(user)
    causes = [
        (item, cause) for item in items for cause in item["bank_charges"] + item["held_settlements"]
    ]
    links = drill.vouchers(cause["id"] for _, cause in causes)
    table = Table(
        "items",
        "البنود",
        [
            _CODE,
            Column("name", "البند"),
            Column("effective", "السقف الفعّال", Kind.MONEY),
            Column("actual", "الفعلي", Kind.MONEY),
            Column("committed", "الملتزم به", Kind.MONEY),
            Column("deficit", "العجز", Kind.MONEY),
        ],
        empty="لا بند متاحه سالب.",
    )
    vouchers = Table(
        "vouchers",
        "ما أوصل البنود إلى العجز",
        [
            Column("item", "البند", Kind.CODE),
            Column("voucher", "السند"),
            Column("date", "التاريخ", Kind.DATE),
            Column("status", "الحالة"),
            Column("amount", "المبلغ", Kind.MONEY),
        ],
        empty="لا عمولات ولا تسويات معلّقة على هذه البنود.",
    )
    total = sum((item["deficit"] for item in items), ZERO)
    for item in items:
        table.add(
            {
                "code": item["item"]["code"],
                "name": item["item"]["name"],
                **{key: item[key] for key in ("effective", "actual", "committed", "deficit")},
            },
            tones={"deficit": Tone.DANGER},
            links={
                "actual": drill.movement(
                    item=item["item"]["id"],
                    date_from=datetime.date(year, 1, 1),
                    date_to=datetime.date(year, 12, 31),
                )
            },
        )
    if items:
        table.total({"name": "مجموع العجز", "deficit": total})
    for item, cause in causes:
        name = cause["type_label"]
        if cause["number"] is not None:
            name = f"{name} {cause['number']}/{year}"
        vouchers.add(
            {
                "item": item["item"]["code"],
                "voucher": name,
                "date": cause["date"],
                "status": cause["status_label"],
                "amount": cause["amount"],
            },
            links={"voucher": links.get(cause["id"])},
        )
    return Report(
        subtitle=f"سنة \u2066{year}\u2069",
        tiles=[
            Tile("بنود في عجز", len(items), kind=Kind.COUNT),
            Tile("مجموع العجز", total, tone=Tone.DANGER if total else Tone.NONE),
        ],
        tables=[table, vouchers],
    )


# ---------- مناقلات الاحتياط ----------


@report(
    "reserve",
    title="مناقلات الاحتياط",
    group="budget",
    description="كل مناقلة بمحضرها، وكل اعتماد إضافي بقراره، ورصيد الاحتياط.",
    readers=authority.can_read_aggregates,
    params=(YEAR,),
)
def reserve(user: User, p: dict) -> Report:
    row = _budget(p["year"])
    if row is None:
        return Report(prompt=_NO_BUDGET)
    found = reporting.reserve(user, row)
    drill = Drill(user)
    transfers = Table(
        "transfers",
        "المناقلات",
        [
            Column("no", "الرقم", Kind.CODE),
            Column("meeting", "تاريخ الاجتماع", Kind.DATE),
            Column("item", "إلى البند"),
            Column("amount", "المبلغ", Kind.MONEY),
            Column("attendees", "الحاضرون"),
            Column("minutes", "المحضر"),
            Column("status", "الحالة"),
            Column("entry", "القيد", Kind.CODE),
        ],
        empty="لا مناقلات من الاحتياط في هذه السنة.",
    )
    executed = ZERO
    for line in found["transfers"]:
        done = line["status"] == TransferStatus.EXECUTED
        executed += line["amount"] if done else ZERO
        transfers.add(
            {
                "no": str(line["id"]),
                "meeting": line["meeting_date"],
                "item": f"\u2066{line['to_item']['code']}\u2069 {line['to_item']['name']}",
                "amount": line["amount"],
                "attendees": line["attendees"],
                "minutes": line["minutes"].original_name if line["minutes"] else "",
                "status": line["status_label"],
                "entry": f"{line['entry']}/{line['year']}" if line["entry"] else None,
            },
            links={"minutes": drill.file(line["minutes"])},
        )
    if transfers.rows:
        transfers.total({"item": "مجموع المنفَّذ", "amount": executed})
    supplements = Table(
        "supplements",
        "الاعتمادات الإضافية",
        [
            Column("no", "الرقم", Kind.CODE),
            Column("at", "أُدخل في", Kind.DATETIME),
            Column("amount", "المبلغ", Kind.MONEY),
            Column("decision", "القرار"),
            Column("by", "أدخله"),
            Column("confirmed", "أكّده"),
            Column("status", "الحالة"),
            Column("entry", "القيد", Kind.CODE),
        ],
        empty="لا اعتمادات إضافية في هذه السنة.",
    )
    for line in found["supplement_requests"]:
        supplements.add(
            {
                "no": str(line["id"]),
                "at": line["created_at"],
                "amount": line["amount"],
                "decision": line["decision"].original_name if line["decision"] else "",
                "by": line["entered_by"],
                "confirmed": line["confirmed_by"] or "",
                "status": line["status_label"],
                "entry": f"{line['entry']}/{line['year']}" if line["entry"] else None,
            },
            links={"decision": drill.file(line["decision"])},
        )
    return Report(
        subtitle=f"سنة \u2066{found['year']}\u2069",
        tiles=[
            Tile("الاحتياط المصدَّق", found["ceiling"]),
            Tile("اعتمادات إضافية", found["supplements"]),
            Tile("المناقل منه", found["transferred"]),
            Tile("رصيد الاحتياط", found["available"]),
        ],
        tables=[transfers, supplements],
    )


# ---------- المصروفات الشهرية ----------

_SPANS = {"year": range(1, 13), "h1": range(1, 7), "h2": range(7, 13)}


def _bounds(year: int, months: list[int]) -> tuple[datetime.date, datetime.date]:
    after = datetime.date(year + months[-1] // 12, months[-1] % 12 + 1, 1)
    return datetime.date(year, months[0], 1), after - datetime.timedelta(days=1)


def _matrix(
    key: str,
    title: str,
    months: list[int],
    lines,
    drill: Drill,
    year: int,
    prior: dict[int | None, Decimal] | None,
) -> Table:
    """`prior`: ما في السجل التاريخي للشهور نفسها من السنة السابقة، عموداً مستقلاً (R50)."""
    rows = lines.values_list("account_id", "date__month").annotate(
        debit=Sum("debit"), credit=Sum("credit")
    )
    amounts: dict[int, dict[int, Decimal]] = {}
    for account, month, debit, credit in rows.order_by("account_id", "date__month"):
        amounts.setdefault(account, {})[month] = debit - credit
    table = Table(
        key,
        title,
        [
            _CODE,
            Column("name", "الحساب"),
            *(Column(f"m{no}", f"{no:02d}/{year}", Kind.MONEY) for no in months),
            Column("total", "المجموع", Kind.MONEY),
            *([_prior_column(year - 1)] if prior is not None else []),
        ],
    )
    codes = tree()
    accounts = {account.pk: account for account in codes.values()}

    def values(found: list[dict[int, Decimal]]) -> dict:
        by_month = {no: sum((row.get(no, ZERO) for row in found), ZERO) for no in months}
        return {
            **{f"m{no}": amount for no, amount in by_month.items()},
            "total": sum(by_month.values(), ZERO),
        }

    def compared(members: list[int | None]) -> dict:
        if prior is None:
            return {}
        return {"historical": sum((prior.get(pk, ZERO) for pk in members), ZERO)}

    first, end = _bounds(year, months)
    before_from, before_to = history.year_before(first, end)
    groups: dict[str, list[Account]] = {}
    # حساب صُرف عليه في السنة السابقة وحدها يظهر أيضاً.
    for pk in {*amounts, *(pk for pk in prior or {} if pk is not None)}:
        groups.setdefault(accounts[pk].code[:3], []).append(accounts[pk])
    for code in sorted(groups):
        members = sorted(groups[code], key=lambda account: account.code)
        table.add(
            {
                "code": code,
                "name": codes[code].name,
                **values([amounts.get(account.pk, {}) for account in members]),
                **compared([account.pk for account in members]),
            },
            style=Style.GROUP,
        )
        for account in members:
            table.add(
                {
                    "code": account.code,
                    "name": account.name,
                    **values([amounts.get(account.pk, {})]),
                    **compared([account.pk]),
                },
                links={
                    **(
                        {"total": drill.statement(account, first, end)}
                        if account.pk in amounts
                        else {}
                    ),
                    **(
                        {
                            "historical": drill.historical(
                                account=account.pk, date_from=before_from, date_to=before_to
                            )
                        }
                        if prior and account.pk in prior
                        else {}
                    ),
                },
                indent=1,
            )
    if prior and None in prior:
        table.add({"name": history.UNCLASSIFIED, **compared([None])}, indent=1)
    if table.rows:
        table.total(
            {"name": "المجموع", **values(list(amounts.values())), **compared(list(prior or {}))}
        )
    return table


@report(
    "monthly",
    title="المصروفات الشهرية",
    group="budget",
    description="ما صُرف على كل حساب في كل شهر من السنة، ومشتريات الأصول الثابتة معه.",
    readers=authority.can_read_aggregates,
    params=(
        YEAR,
        choice(
            "span", "الشهور", ("year", "السنة كلها"), ("h1", "النصف الأول"), ("h2", "النصف الثاني")
        ),
    ),
    wide=True,
)
def monthly(user: User, p: dict) -> Report:
    if not p["year"]:
        return Report(prompt="لا سنة مالية في النظام بعد.")
    year, months = int(p["year"]), list(_SPANS[p["span"]])
    today = time.today()
    if year == today.year:
        # شهور لم تأت بعد لا أعمدة لها.
        months = [no for no in months if no <= today.month] or months[:1]
    lines = JournalLine.objects.filter(
        entry__fiscal_year__year=year, date__month__in=months
    ).exclude(entry__source__in=(EntrySource.CLOSING, EntrySource.OPENING))
    drill = Drill(user)
    bought = prior = None
    if history.available(year - 1):
        prior = history.by_account(*history.year_before(*_bounds(year, months)))
        fixed = Account.objects.filter(pk__in=[pk for pk in prior if pk is not None])
        fixed = set(fixed.filter(kind=AccountKind.FIXED_ASSET).values_list("pk", flat=True))
        bought = {pk: amount for pk, amount in prior.items() if pk in fixed}
        prior = {pk: amount for pk, amount in prior.items() if pk not in fixed}
    expenses = _matrix(
        "expenses",
        "المصروفات",
        months,
        lines.filter(account__type=AccountType.EXPENSE),
        drill,
        year,
        prior,
    )
    assets = _matrix(
        "assets",
        "مشتريات الأصول الثابتة",
        months,
        lines.filter(account__kind=AccountKind.FIXED_ASSET),
        drill,
        year,
        bought,
    )
    name = "" if len(months) == 1 else f" إلى \u2066{months[-1]:02d}/{year}\u2069"
    return Report(
        subtitle=f"\u2066{months[0]:02d}/{year}\u2069{name}",
        tables=[expenses, assets] if assets.rows else [expenses],
        notes=[] if prior is None else [history.NOTE],
    )


# ---------- مكوّنات عمود السنة السابقة ----------


@report(
    "historical",
    title="حركات تاريخية",
    group="budget",
    description="",
    readers=authority.can_read_documents,
    params=(
        *dates(),
        hidden("item", "بند الموازنة"),
        hidden("account", "الحساب"),
    ),
    hidden=True,
)
def historical(user: User, p: dict) -> Report:
    """صفوف الملفات المستوردة التي كوّنت رقماً في عمود السنة السابقة، بورقتها وصفها."""
    item_id, account_id = number(p["item"]), number(p["account"])
    rows = history.published(p["date_from"], p["date_to"]).select_related("account", "batch__file")
    if item_id is not None:
        rows = rows.filter(budget_item=item_id)
    elif account_id is not None:
        rows = rows.filter(account=account_id)
    else:
        raise AppError("VALIDATION_ERROR", "اختر الرقم من تقريره.")
    drill = Drill(user)
    # حساب المرتبات لمن يفتح كشوفها وحده (R52): يبقى مبلغه ويُحجب بيانه.
    table = Table(
        "historical",
        history.LABEL,
        [
            Column("date", "التاريخ", Kind.DATE),
            _CODE,
            Column("account", "الحساب"),
            Column("description", "البيان"),
            Column("source", "الورقة"),
            Column("row", "الصف", Kind.CODE),
            Column("amount", "المبلغ", Kind.MONEY),
        ],
    )
    total = ZERO
    for entry in rows.order_by("date", "id"):
        account = entry.account
        masked = account is not None and account.payroll_only and not drill.payroll
        table.add(
            {
                "date": entry.date,
                "code": account.code if account else None,
                "account": account.name if account else history.UNCLASSIFIED,
                "description": "مرتبات" if masked else entry.description,
                "source": entry.sheet_name,
                "row": str(entry.row_no),
                "amount": entry.amount,
            }
        )
        total += entry.amount
    table.total({"description": "المجموع", "amount": total})
    return Report(subtitle=span(p), tables=[table], notes=[history.NOTE])
