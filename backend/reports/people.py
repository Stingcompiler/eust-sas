"""ما يخص الأفراد (الأقسام 10 و14.2 و14.4 و18): المدفوعات لكل مستفيد، كشف المرتبات والتأمينات،
الاستقطاعات غير المورَّدة، والذمم. كل تقرير بصلاحيته: ما فيه أسماء ومرتبات لمن يقرأ المرتبات وحده."""

import datetime
from decimal import Decimal

from django.db.models import Sum
from django.db.models.functions import Coalesce

from accounts import payee_service
from accounts.models import Account, Payee, PaymentClass
from core import authority
from core.models import User
from core.roles import Role
from ledger.models import EntrySource, JournalLine
from ledger.reading import PAYROLL_LINES
from payroll import present, reading
from payroll.models import (
    ItemKind,
    PayrollItem,
    PayrollRun,
    VarianceKind,
)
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
    month_start,
    report,
    shown,
    span,
)
from vouchers.models import POSTED, LineKind, Recovery

ZERO = Decimal("0.00")
_CODE = Column("code", "الرمز", Kind.CODE)


# ---------- كشف المدفوعات للأفراد ----------


def _root(field: str):
    return Coalesce(f"{field}__merged_into_id", f"{field}_id")


def _received(date_from: datetime.date, date_to: datetime.date) -> dict[int, dict]:
    """لكل مستفيد: ما استلمه موزعاً على الحسابات، وما استُقطع منه.

    من الدفاتر ما صُرف باسمه (المدفوعات للأفراد، استرداد الرسوم، السلف) صافياً من عكسه، ومن كشوف
    المرتبات المصروفة تفصيل كل موظف: قيد الكشف مجمّع. موظف عُكس مرتبه لا يدخل.
    """
    found: dict[int, dict] = {}

    def add(payee: int, account: int, amount: Decimal) -> None:
        row = found.setdefault(payee, {"accounts": {}, "withheld": ZERO})
        row["accounts"][account] = row["accounts"].get(account, ZERO) + amount

    booked = (
        JournalLine.objects.filter(date__gte=date_from, date__lte=date_to)
        .exclude(PAYROLL_LINES)
        .exclude(entry__source__in=(EntrySource.OPENING, EntrySource.CLOSING))
    )
    named = booked.filter(
        payee__isnull=False,
        account__payment_class__in=(PaymentClass.PERSONAL, PaymentClass.FEE_REFUND),
    ) | booked.filter(payee__isnull=False, entry__source=EntrySource.ADVANCE, debit__gt=0)
    totals = named.annotate(root=_root("payee")).values_list("root", "account_id")
    for payee, account, debit, credit in totals.annotate(
        debit=Sum("debit"), credit=Sum("credit")
    ).order_by("root", "account_id"):
        add(payee, account, debit - credit)
    # سطر الاستقطاع يحمل مستفيده، وعكسه يحمل السطر نفسه.
    withheld = booked.filter(
        voucher_line__kind=LineKind.DEDUCTION, voucher_line__payee__isnull=False
    ).annotate(root=_root("voucher_line__payee"))
    for payee, debit, credit in (
        withheld.values_list("root")
        .annotate(debit=Sum("debit"), credit=Sum("credit"))
        .order_by("root")
    ):
        if payee in found:
            found[payee]["withheld"] += credit - debit

    items = PayrollItem.objects.filter(
        line__run__voucher__status__in=POSTED,
        line__run__voucher__effective_date__gte=date_from,
        line__run__voucher__effective_date__lte=date_to,
        line__recovery=Recovery.NONE,
        kind__in=(ItemKind.EARNING, ItemKind.DEDUCTION),
    ).annotate(root=_root("line__employee__payee"))
    for payee, kind, account, amount in (
        items.values_list("root", "kind", "account_id")
        .annotate(total=Sum("amount"))
        .order_by("root", "kind", "account_id")
    ):
        if kind == ItemKind.EARNING:
            add(payee, account, amount)
        else:
            found.setdefault(payee, {"accounts": {}, "withheld": ZERO})["withheld"] += amount
    return found


@report(
    "individuals",
    title="المدفوعات للأفراد",
    group="people",
    description="ما استلمه كل مستفيد في فترة موزعاً على الحسابات، وما استُقطع منه.",
    readers=authority.can_read_payroll,
    params=(*dates(month_start), Param(key="name", label="الاسم", kind=ParamKind.TEXT)),
)
def individuals(user: User, p: dict) -> Report:
    found = _received(p["date_from"], p["date_to"])
    people = Payee.objects.filter(pk__in=found)
    if p["name"]:
        people = payee_service.search(p["name"]).filter(pk__in=found)
    drill = Drill(user)
    accounts = Account.objects.in_bulk({pk for row in found.values() for pk in row["accounts"]})
    table = Table(
        "people",
        "المستفيدون",
        [
            Column("name", "المستفيد والحساب"),
            _CODE,
            Column("gross", "المستحق", Kind.MONEY),
            Column("withheld", "المستقطع", Kind.MONEY),
            Column("net", "الصافي", Kind.MONEY),
        ],
        empty="لا مدفوعات لأفراد في هذا المدى.",
    )
    gross = withheld = ZERO
    count = 0
    for person in people.order_by("name"):
        row = found[person.pk]
        total = sum(row["accounts"].values(), ZERO)
        if not (total or row["withheld"] or any(row["accounts"].values())):
            continue
        count += 1
        gross += total
        withheld += row["withheld"]
        table.add(
            {
                "name": person.name,
                "gross": total,
                "withheld": row["withheld"],
                "net": total - row["withheld"],
            },
            style=Style.GROUP,
        )
        for pk in sorted(row["accounts"], key=lambda pk: accounts[pk].code):
            if row["accounts"][pk]:
                account = accounts[pk]
                href = (
                    drill.statement(account, p["date_from"], p["date_to"], person.pk)
                    if account.requires_payee
                    else None
                )
                table.add(
                    {"name": account.name, "code": account.code, "gross": row["accounts"][pk]},
                    links={"gross": href},
                    indent=1,
                )
    if count:
        table.total(
            {"name": "المجموع", "gross": gross, "withheld": withheld, "net": gross - withheld}
        )
    return Report(
        subtitle=span(p),
        tiles=[
            Tile("عدد المستفيدين", count, kind=Kind.COUNT),
            Tile("المستحق", gross),
            Tile("المستقطع", withheld),
            Tile("الصافي", gross - withheld),
        ],
        tables=[table],
    )


# ---------- كشف المرتبات والتأمينات ----------


def _runs(user: User, values: dict) -> list[Option]:
    return [
        Option(
            value=str(run.pk),
            label=f"\u2066{run.month:02d}/{run.year}\u2069 · {run.voucher.get_status_display()}",
        )
        for run in reading.runs(user)
    ]


def _last_run(user: User, values: dict) -> str | None:
    run = reading.runs(user).first()
    return str(run.pk) if run is not None else None


_RUN = Param(key="run", label="الشهر", kind=ParamKind.CHOICE, options=_runs, default=_last_run)
_NO_RUN = "لا كشف مرتبات في النظام بعد."


def _run_title(run: PayrollRun, label: str) -> str:
    return f"شهر \u2066{label}\u2069 · {run.voucher.get_status_display()}"


@report(
    "payroll",
    title="كشف المرتبات",
    group="people",
    description="كشف شهر بمكوّناته وخصومه لكل موظف، والفروق عن الهيكل الراتبي.",
    readers=authority.can_open_payroll,
    params=(_RUN,),
    wide=True,
)
def payroll(user: User, p: dict) -> Report:
    if not p["run"]:
        return Report(prompt=_NO_RUN)
    run = reading.run_for(user, int(p["run"]))
    body = present.run_detail(user, run)
    earnings, deductions = body["earning_columns"], body["deduction_columns"]
    staff_no, name = Column("staff_no", "الرقم الوظيفي", Kind.CODE), Column("name", "الموظف")
    table = Table(
        "payroll",
        "الكشف",
        [
            staff_no,
            name,
            Column("category", "التصنيف"),
            Column("grade", "الدرجة"),
            *(Column(f"e-{row['key']}", row["label"], Kind.MONEY) for row in earnings),
            Column("gross", "الإجمالي", Kind.MONEY),
            *(Column(f"d-{row['key']}", row["label"], Kind.MONEY) for row in deductions),
            Column("deductions", "مجموع الخصوم", Kind.MONEY),
            Column("net", "الصافي", Kind.MONEY),
        ],
        empty="لا موظف في الكشف.",
    )

    def parts(prefix: str, columns: list[dict], rows: list[dict]) -> dict:
        amounts = {row["key"]: row["amount"] for row in rows}
        return {f"{prefix}-{row['key']}": amounts.get(row["key"], ZERO) for row in columns}

    variances = Table(
        "variances",
        "الفروق عن الهيكل",
        [
            staff_no,
            name,
            Column("structure", "الهيكل", Kind.MONEY),
            Column("gross", "الإجمالي", Kind.MONEY),
            Column("kind", "الفرق"),
            Column("source", "مصدره"),
            Column("amount", "مبلغه", Kind.MONEY),
        ],
        empty="لا فرق بين الكشف والهيكل.",
    )
    for person in body["employees"]:
        who = {"staff_no": person["employee"]["staff_no"], "name": person["employee"]["name"]}
        table.add(
            {
                **who,
                "category": person["category_label"],
                "grade": person["grade_name"],
                **parts("e", earnings, person["earnings_by_component"]),
                "gross": person["gross"],
                **parts("d", deductions, person["deductions_by_kind"]),
                "deductions": person["deductions"],
                "net": person["net"],
            }
        )
        for row in person["variances"]:
            strange = row["kind"] == VarianceKind.UNEXPLAINED
            if row["level"] != "GROSS" and not strange:
                # الاستقطاعات النظامية والأقساط في أعمدة الكشف نفسه.
                continue
            variances.add(
                {
                    **who,
                    "structure": person["structure_total"],
                    "gross": person["gross"],
                    "kind": row["kind_label"],
                    "source": row["source_label"],
                    "amount": row["amount"],
                },
                tones={"kind": Tone.DANGER} if strange else None,
            )
    totals = body["totals"]
    table.total(
        {
            "name": "الإجمالي",
            **{f"e-{row['key']}": row["amount"] for row in earnings},
            "gross": totals["gross"],
            **{f"d-{row['key']}": row["amount"] for row in deductions},
            "deductions": totals["deductions"],
            "net": totals["net"],
        }
    )
    groups = Table(
        "categories",
        "المجاميع بالتصنيف",
        [
            Column("category", "التصنيف"),
            Column("count", "العدد", Kind.COUNT),
            Column("gross", "الإجمالي", Kind.MONEY),
            Column("deductions", "مجموع الخصوم", Kind.MONEY),
            Column("net", "الصافي", Kind.MONEY),
        ],
    )
    for group in body["groups"]:
        part = {key: group["totals"][key] for key in ("gross", "deductions", "net")}
        groups.add({"category": group["label"], "count": group["employees"], **part})
    return Report(
        subtitle=_run_title(run, body["label"]),
        tiles=[
            Tile("الهيكل", totals["structure"]),
            Tile("الإجمالي", totals["gross"]),
            Tile("الخصوم", totals["deductions"]),
            Tile("الصافي", totals["net"]),
        ],
        tables=[table, *([groups] if len(groups.rows) > 1 else []), variances],
    )


@report(
    "insurance",
    title="كشف التأمينات الاجتماعية",
    group="people",
    description="وعاء كل موظف في الشهر، وحصته وحصة الكلية ومجموعهما.",
    readers=authority.can_open_payroll,
    params=(_RUN,),
)
def insurance(user: User, p: dict) -> Report:
    if not p["run"]:
        return Report(prompt=_NO_RUN)
    run = reading.run_for(user, int(p["run"]))
    body = present.insurance(run)
    keys = {
        "base": "وعاء التأمين",
        "employee_share": "حصة الموظف",
        "college_share": "حصة الكلية",
        "total": "المجموع",
    }
    table = Table(
        "insurance",
        "الموظفون",
        [
            Column("staff_no", "الرقم الوظيفي", Kind.CODE),
            Column("name", "الموظف"),
            *(Column(key, label, Kind.MONEY) for key, label in keys.items()),
        ],
        empty="لا موظف عليه تأمين في هذا الكشف.",
    )
    for row in body["rows"]:
        table.add(
            {
                "staff_no": row["employee"]["staff_no"],
                "name": row["employee"]["name"],
                **{key: row[key] for key in keys},
            }
        )
    if body["rows"]:
        table.total({"name": "الإجمالي", **body["totals"]})
    return Report(
        subtitle=_run_title(run, body["label"]),
        tiles=[Tile(label, body["totals"][key]) for key, label in keys.items()],
        tables=[table],
        notes=[] if body["posted"] else ["الكشف لم يُصرف بعد، فأرقامه ليست نهائية."],
    )


# ---------- استقطاعات لم تُورَّد ----------


def reads_dues(user: User) -> bool:
    return authority.can_read_aggregates(user) or authority.reading_role(user) == Role.EXPENSE_CLERK


@report(
    "deductions-due",
    title="استقطاعات لم تُورَّد",
    group="people",
    description="رصيد كل حساب استقطاع، وما استُقطع وما وُرِّد منه في كل شهر.",
    readers=reads_dues,
)
def deductions_due(user: User, p: dict) -> Report:
    body = settlement.deductions_due(user)
    accounts = Account.objects.in_bulk([row["account"]["id"] for row in body["sections"]])
    drill = Drill(user)
    summary = Table(
        "balances",
        "الأرصدة",
        [
            _CODE,
            Column("name", "الاستقطاع"),
            Column("balance", "الرصيد غير المورَّد", Kind.MONEY),
            Column("pending", "في سندات لم تُرحَّل", Kind.MONEY),
        ],
    )
    months = Table(
        "months",
        "بالشهر",
        [
            _CODE,
            Column("name", "الاستقطاع"),
            Column("month", "الشهر", Kind.MONTH),
            Column("withheld", "استُقطع", Kind.MONEY),
            Column("remitted", "وُرِّد", Kind.MONEY),
            Column("balance", "الرصيد بعده", Kind.MONEY),
        ],
        empty="لا استقطاع في الدفاتر بعد.",
    )
    for section in body["sections"]:
        account = accounts[section["account"]["id"]]
        ref = {"code": account.code, "name": account.name}
        first = section["months"][0] if section["months"] else None
        summary.add(
            {**ref, "balance": section["balance"], "pending": section["pending"]},
            links={
                "balance": drill.statement(
                    account, datetime.date(first["year"], first["month"], 1), body["as_of"]
                )
                if first
                else None
            },
        )
        for row in section["months"]:
            months.add(
                {
                    **ref,
                    "month": datetime.date(row["year"], row["month"], 1),
                    "withheld": row["withheld"],
                    "remitted": row["remitted"],
                    "balance": row["balance"],
                }
            )
    summary.total(
        {
            "name": "المجموع",
            "balance": body["total"],
            "pending": sum((row["pending"] for row in body["sections"]), ZERO),
        }
    )
    return Report(
        subtitle=f"حتى {shown(body['as_of'])}",
        tiles=[Tile("مجموع ما لم يُورَّد", body["total"])],
        tables=[summary, months],
    )


# ---------- الذمم المدينة والسلف ----------


def _receivables_reader(user: User) -> bool:
    return (
        authority.can_read_documents(user)
        or authority.can_read_payroll(user)
        or authority.reading_role(user) in (Role.EXPENSE_CLERK, Role.REVENUE_CLERK)
    )


@report(
    "receivables",
    title="الذمم المدينة والسلف",
    group="people",
    description="ما على كل فرد للكلية، وعمره من أقدم مبلغ لم يُسدَّد.",
    readers=_receivables_reader,
)
def receivables(user: User, p: dict) -> Report:
    body = settlement.receivables(user)
    accounts = Account.objects.in_bulk([row["account"]["id"] for row in body["sections"]])
    drill = Drill(user)
    tables = []
    for section in body["sections"]:
        account = accounts[section["account"]["id"]]
        table = Table(
            account.code,
            account.name,
            [
                Column("name", "على من"),
                Column("since", "منذ", Kind.DATE),
                Column("age", "العمر بالأيام", Kind.COUNT),
                Column("balance", "الرصيد", Kind.MONEY),
            ],
            empty="لا ذمم قائمة على هذا الحساب.",
        )
        for row in section["rows"]:
            # قسط من كشف المرتبات في حركة السلفة: كشفها لمن يقرأ المرتبات.
            table.add(
                {
                    "name": row["payee"]["name"],
                    "since": row["since"],
                    "age": row["age_days"],
                    "balance": row["balance"],
                },
                links={
                    "balance": drill.statement(
                        account, row["since"], body["as_of"], row["payee"]["id"]
                    )
                    if row["since"]
                    else None
                },
            )
        if section["rows"]:
            table.total({"name": "المجموع", "balance": section["total"]})
        tables.append(table)
    return Report(
        subtitle=f"حتى {shown(body['as_of'])}",
        tiles=[
            *(Tile(row["account"]["name"], row["total"]) for row in body["sections"]),
            Tile("مجموع الذمم", body["total"]),
        ],
        tables=tables,
        notes=["العمر من تاريخ أقدم مبلغ لم يُسدَّد. السداد يُخصم من الأقدم."],
    )
