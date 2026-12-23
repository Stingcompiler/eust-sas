"""السجلات والرقابة (القسم 18): الإيجارات، الأصول الثابتة، السندات في المحطات، الإدخال المتأخر،
وسجل التدقيق. فيها أسماء وبيانات، فكل تقرير بصلاحية شاشته (17.4)."""

from decimal import Decimal

from django.db.models import Q

from accounts.models import Account
from core import audit, authority, time
from core.api.oversight import ACTION_LABELS, OBJECT_LABELS
from core.models import AuditLog, User
from core.roles import FULL_AUDIT_ROLES
from registers import assets as asset_service
from registers import leases as lease_service
from registers import present, reading
from registers.models import AssetStatus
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
    voucher_name,
)
from vouchers import present as voucher_present
from vouchers import reading as voucher_reading
from vouchers.models import WAITING, VoucherStatus
from workflow.models import ApprovalStep
from workflow.paths import Action, Station

ZERO = Decimal("0.00")
_CODE = Column("code", "الرمز", Kind.CODE)


# ---------- الإيجارات ----------


@report(
    "leases",
    title="الإيجارات",
    group="records",
    description="لكل مستأجر: المستحق والمدفوع والمتأخر بأعماره، والتأمين المودَع، ونهاية العقد.",
    readers=reading.can_read_leases,
    wide=True,
)
def leases(user: User, p: dict) -> Report:
    body = present.lease_list(user)
    ages = [(key, label) for key, label, _ in lease_service.BUCKETS]
    table = Table(
        "leases",
        "العقود",
        [
            Column("tenant", "المستأجر"),
            Column("premises", "العقار"),
            Column("status", "الحالة"),
            Column("end", "نهاية العقد", Kind.DATE),
            Column("rent", "الإيجار الشهري", Kind.MONEY),
            Column("due", "المستحق", Kind.MONEY),
            Column("paid", "المدفوع", Kind.MONEY),
            Column("overdue", "المتأخر", Kind.MONEY),
            Column("months", "شهور متأخرة", Kind.COUNT),
            *(Column(f"age-{key}", label, Kind.MONEY) for key, label in ages),
            Column("deposit", "التأمين المودَع", Kind.MONEY),
        ],
        empty="لا عقود إيجار بعد.",
    )
    totals = {f"age-{key}": ZERO for key, _ in ages}
    for row in body["rows"]:
        buckets = {f"age-{item['key']}": item["amount"] for item in row["ages"]}
        if row["status"] in lease_service.COLLECTABLE:
            for key, amount in buckets.items():
                totals[key] += amount
        table.add(
            {
                "tenant": row["tenant"]["name"],
                "premises": row["premises"]["name"],
                "status": row["status_label"],
                "end": row["ended_on"] or row["end_date"],
                "rent": row["monthly_rent"],
                "due": row["due"],
                "paid": row["paid"],
                "overdue": row["overdue"],
                "months": row["overdue_months"],
                **buckets,
                "deposit": row["deposit_held"],
            },
            links={"tenant": f"/leases/?id={row['id']}"},
            tones={"overdue": Tone.DANGER} if row["overdue"] else None,
        )
    found = body["totals"]
    if table.rows:
        table.total(
            {
                "tenant": "المجموع",
                "due": found["due"],
                "paid": found["paid"],
                "overdue": found["overdue"],
                **totals,
                "deposit": found["deposit_held"],
            }
        )
    return Report(
        subtitle=f"حتى {shown(body['today'])}",
        tiles=[
            Tile("المستحق", found["due"]),
            Tile("المدفوع", found["paid"]),
            Tile("المتأخر", found["overdue"], tone=Tone.DANGER if found["overdue"] else Tone.NONE),
            Tile("التأمين المودَع", found["deposit_held"]),
        ],
        tables=[table],
        notes=[
            "المجاميع للعقود السارية وما انتهى منها وعليه متأخرات، والتأمين يُجمع مرة لكل عقد وما جدّده."
        ],
    )


# ---------- سجل الأصول ----------


def _asset_accounts(user: User, values: dict) -> list[Option]:
    return [
        Option(
            value=str(row.account.pk), label=f"\u2066{row.account.code}\u2069 {row.account.name}"
        )
        for row in asset_service.match()
    ]


def _statuses(user: User, values: dict) -> list[Option]:
    return [
        Option(value=value, label=label)
        for value, label in AssetStatus.choices
        if value != AssetStatus.PENDING
    ]


@report(
    "assets",
    title="سجل الأصول الثابتة",
    group="records",
    description="البطاقات بحسابها وموقعها وحالتها، ومطابقتها مع دفتر الأستاذ.",
    readers=reading.can_read_assets,
    params=(
        Param(
            key="account",
            label="الحساب",
            kind=ParamKind.CHOICE,
            options=_asset_accounts,
            blank="كل الحسابات",
        ),
        Param(
            key="status",
            label="الحالة",
            kind=ParamKind.CHOICE,
            options=_statuses,
            blank="كل الحالات",
        ),
        Param(key="q", label="الوصف أو الموقع أو المسؤول", kind=ParamKind.TEXT),
    ),
    wide=True,
)
def assets(user: User, p: dict) -> Report:
    rows = list(
        asset_service.search(account=p["account"], status=p["status"], text=p["q"] or "").order_by(
            "account__code", "location", "id"
        )
    )
    table = Table(
        "assets",
        "البطاقات",
        [
            _CODE,
            Column("name", "الأصل"),
            Column("serial", "الرقم التسلسلي", Kind.CODE),
            Column("location", "الموقع"),
            Column("keeper", "المسؤول"),
            Column("acquired", "تاريخ الشراء", Kind.DATE),
            Column("status", "الحالة"),
            Column("cost", "التكلفة", Kind.MONEY),
        ],
        empty="لا بطاقات بهذه الشروط.",
    )
    by_account: dict[int, list] = {}
    for row in rows:
        by_account.setdefault(row.account_id, []).append(row)
    for members in by_account.values():
        account = members[0].account
        table.add(
            {
                "code": account.code,
                "name": account.name,
                "cost": sum((row.cost for row in members), ZERO),
            },
            style=Style.GROUP,
        )
        for row in members:
            table.add(
                {
                    "name": row.description,
                    "serial": row.serial_no or None,
                    "location": row.location,
                    "keeper": row.keeper,
                    "acquired": row.acquired_on,
                    "status": row.get_status_display(),
                    "cost": row.cost,
                },
                indent=1,
                links={"name": f"/assets/?id={row.pk}"},
            )
    total = sum((row.cost for row in rows), ZERO)
    if rows:
        table.total({"name": "المجموع", "cost": total})

    body = present.asset_match()
    accounts = Account.objects.in_bulk([row["account"]["id"] for row in body["accounts"]])
    drill, today = Drill(user), time.today()
    match = Table(
        "match",
        "المطابقة مع دفتر الأستاذ",
        [
            _CODE,
            Column("name", "الحساب"),
            Column("count", "البطاقات القائمة", Kind.COUNT),
            Column("cards", "تكلفتها", Kind.MONEY),
            Column("ledger", "رصيد الحساب", Kind.MONEY),
            Column("difference", "الفرق", Kind.MONEY),
        ],
        empty="لا أصول في الدفاتر ولا بطاقات.",
    )
    for row in body["accounts"]:
        match.add(
            {
                "code": row["account"]["code"],
                "name": row["account"]["name"],
                "count": row["count"],
                "cards": row["cards"],
                "ledger": row["ledger"],
                "difference": row["ledger"] - row["cards"],
            },
            links={
                "ledger": drill.statement(
                    accounts[row["account"]["id"]], today.replace(month=1, day=1), today
                )
            },
            tones={"difference": Tone.DANGER} if row["difference"] else None,
        )
    difference = body["ledger_total"] - body["cards_total"]
    if match.rows:
        match.total(
            {
                "name": "المجموع",
                "cards": body["cards_total"],
                "ledger": body["ledger_total"],
                "difference": difference,
            }
        )
    return Report(
        subtitle=f"في {shown(today)}",
        tiles=[
            Tile("البطاقات المعروضة", len(rows), kind=Kind.COUNT),
            Tile("تكلفتها", total),
            Tile(
                "المطابقة",
                "مطابق" if body["matched"] else "غير مطابق",
                kind=Kind.TEXT,
                tone=Tone.NONE if body["matched"] else Tone.DANGER,
            ),
        ],
        tables=[table, match],
        notes=["التكلفة بلا إهلاك. ما أُعيد إلى المورّد يظهر في السجل ولا يدخل في المطابقة."],
    )


# ---------- السندات في المحطات ----------


@report(
    "stations",
    title="السندات في المحطات",
    group="records",
    description="كل سند ينتظر إجراءً: محطته الحالية وعمره فيها.",
    readers=authority.can_read_documents,
)
def stations(user: User, p: dict) -> Report:
    order = {station: index for index, station in enumerate(Station.values)}
    rows = list(
        voucher_reading.visible(user)
        .filter(Q(status__in=WAITING) | Q(status=VoucherStatus.RETURNED))
        .select_related("created_by", "fiscal_year", "cash_account")
    )
    rows.sort(
        key=lambda row: (order.get(row.current_station, -1), row.arrived_at or row.created_at)
    )
    table = Table(
        "stations",
        "السندات",
        [
            Column("station", "المحطة"),
            Column("voucher", "السند"),
            Column("description", "البيان"),
            Column("by", "المُعدّ"),
            Column("status", "الحالة"),
            Column("since", "وصل المحطة", Kind.DATETIME),
            Column("age", "أيام الانتظار", Kind.COUNT),
            Column("amount", "الصافي", Kind.MONEY),
        ],
        empty="لا سند ينتظر.",
    )
    oldest = 0
    groups: dict[str, list] = {}
    for row in rows:
        name = row.get_current_station_display() if row.current_station else "عند مُعدّه"
        groups.setdefault(name, []).append(row)
    for name, members in groups.items():
        table.add(
            {
                "station": name,
                "voucher": f"عدد السندات: \u2066{len(members)}\u2069",
                "amount": sum((row.net_total for row in members), ZERO),
            },
            style=Style.GROUP,
        )
        for row in members:
            body = voucher_present.summary(row)
            age = body["age_days"]
            oldest = max(oldest, age or 0)
            table.add(
                {
                    "voucher": voucher_name(row),
                    "description": row.description,
                    "by": body["created_by"],
                    "status": body["status_label"],
                    "since": row.arrived_at,
                    "age": age,
                    "amount": row.net_total,
                },
                links={"voucher": f"/vouchers/view/?id={row.pk}"},
                indent=1,
            )
    total = sum((row.net_total for row in rows), ZERO)
    if rows:
        table.total({"station": "المجموع", "amount": total})
    return Report(
        subtitle=f"في {shown(time.today())}",
        tiles=[
            Tile("سندات تنتظر", len(rows), kind=Kind.COUNT),
            Tile("أطولها انتظاراً بالأيام", oldest, kind=Kind.COUNT),
            Tile("مجموعها", total),
        ],
        tables=[table],
    )


# ---------- سندات الإدخال المتأخر ----------


@report(
    "late",
    title="سندات الإدخال المتأخر",
    group="records",
    description="ما صُرف على الورق عند انقطاع الاتصال ثم أُدخل: مرجعه وسببه وتوقيعات محطاته.",
    readers=authority.can_read_documents,
    params=dates(),
    wide=True,
)
def late(user: User, p: dict) -> Report:
    """المدى على يوم الصرف الفعلي، وما لم يُرحَّل بعد على يوم إدخاله."""
    days = (p["date_from"], p["date_to"])
    rows = list(
        voucher_reading.visible(user)
        .filter(late_entry=True)
        .filter(
            Q(effective_date__range=days)
            | Q(effective_date__isnull=True, created_at__date__range=days)
        )
        .select_related("fiscal_year", "created_by")
        .order_by("effective_date", "id")
    )
    table = Table(
        "late",
        "السندات",
        [
            Column("paid", "الصرف الفعلي", Kind.DATE),
            Column("entered", "أُدخل في", Kind.DATE),
            Column("voucher", "السند"),
            Column("paper", "المرجع الورقي", Kind.CODE),
            Column("description", "البيان"),
            Column("reason", "سبب التأخر"),
            Column("by", "أدخله"),
            Column("status", "الحالة"),
            Column("amount", "الصافي", Kind.MONEY),
        ],
        empty="لا سند أُدخل متأخراً في هذا المدى.",
    )
    for row in rows:
        table.add(
            {
                "paid": row.effective_date,
                "entered": row.created_at.astimezone(time.org_tz()).date(),
                "voucher": voucher_name(row),
                "paper": row.paper_ref,
                "description": row.description,
                "reason": row.late_entry_reason,
                "by": row.created_by.full_name,
                "status": row.get_status_display(),
                "amount": row.net_total,
            },
            links={"voucher": f"/vouchers/view/?id={row.pk}"},
        )
    total = sum((row.net_total for row in rows), ZERO)
    if rows:
        table.total({"description": "المجموع", "amount": total})
    signatures = Table(
        "signatures",
        "التوقيعات الورقية",
        [
            Column("paper", "المرجع الورقي", Kind.CODE),
            Column("station", "المحطة"),
            Column("signer", "أكّده"),
            Column("signed", "التوقيع على الورق", Kind.DATE),
            Column("at", "التأكيد في النظام", Kind.DATETIME),
        ],
        empty="لا توقيعات بعد.",
    )
    versions = {row.pk: row for row in rows}
    steps = (
        ApprovalStep.objects.filter(voucher__in=versions, action__in=(Action.APPROVE, Action.PAY))
        .select_related("actor")
        .order_by("voucher_id", "id")
    )
    for step in steps:
        row = versions[step.voucher_id]
        if step.version == row.version:
            signatures.add(
                {
                    "paper": row.paper_ref,
                    "station": step.get_station_display(),
                    "signer": step.actor.full_name,
                    "signed": step.paper_signed_on,
                    "at": step.at,
                }
            )
    return Report(
        subtitle=span(p),
        tiles=[
            Tile("عدد السندات", len(rows), kind=Kind.COUNT),
            Tile("مجموعها", total),
        ],
        tables=[table, signatures],
    )


# ---------- سجل التدقيق ----------

AUDIT_LIMIT = 2000


def _full_audit(user: User) -> bool:
    return authority.reading_role(user) in FULL_AUDIT_ROLES


def _object_types(user: User, values: dict) -> list[Option]:
    rows = AuditLog.objects.order_by("object_type").values_list("object_type", flat=True).distinct()
    found = [Option(value=name, label=OBJECT_LABELS.get(name, name)) for name in rows if name]
    return sorted(found, key=lambda option: option.label)


def _actions(user: User, values: dict) -> list[Option]:
    rows = AuditLog.objects.order_by("action").values_list("action", flat=True).distinct()
    found = [Option(value=name, label=ACTION_LABELS.get(name, name)) for name in rows]
    return sorted(found, key=lambda option: option.label)


@report(
    "audit",
    title="سجل التدقيق",
    group="records",
    description="كل حدث بفاعله ووقته، وبحث وتصفية، ونتيجة فحص سلسلة البصمات.",
    readers=_full_audit,
    params=(
        *dates(month_start),
        Param(
            key="action",
            label="الحدث",
            kind=ParamKind.CHOICE,
            options=_actions,
            blank="كل الأحداث",
        ),
        Param(
            key="object_type",
            label="نوع السجل",
            kind=ParamKind.CHOICE,
            options=_object_types,
            blank="كل السجلات",
        ),
        Param(key="q", label="المستخدم أو رقم السجل", kind=ParamKind.TEXT),
    ),
)
def audit_log(user: User, p: dict) -> Report:
    rows = AuditLog.objects.filter(at__date__range=(p["date_from"], p["date_to"]))
    if p["action"]:
        rows = rows.filter(action=p["action"])
    if p["object_type"]:
        rows = rows.filter(object_type=p["object_type"])
    for word in (p["q"] or "").split():
        rows = rows.filter(Q(user__full_name__icontains=word) | Q(object_id=word))
    count = rows.count()
    found = list(rows.select_related("user", "acting_for__principal").order_by("-id")[:AUDIT_LIMIT])
    breaks = audit.verify_chain()
    links = Drill(user).vouchers(
        int(row.object_id)
        for row in found
        if row.object_type == "Voucher" and row.object_id.isdecimal()
    )
    table = Table(
        "audit",
        "الأحداث",
        [
            Column("at", "الوقت", Kind.DATETIME),
            Column("user", "المستخدم"),
            Column("acting", "نيابةً عن"),
            Column("action", "الحدث"),
            Column("type", "نوع السجل"),
            Column("object", "رقمه", Kind.CODE),
            Column("ip", "العنوان", Kind.CODE),
        ],
        empty="لا أحداث بهذه الشروط.",
    )
    for row in found:
        voucher = row.object_type == "Voucher" and row.object_id.isdecimal()
        table.add(
            {
                "at": row.at,
                "user": row.user.full_name if row.user is not None else "النظام",
                "acting": row.acting_for.principal.full_name if row.acting_for_id else "",
                "action": ACTION_LABELS.get(row.action, row.action),
                "type": OBJECT_LABELS.get(row.object_type, row.object_type),
                "object": row.object_id or None,
                "ip": row.ip,
            },
            links={"object": links.get(int(row.object_id))} if voucher else None,
        )
    notes = []
    if count > len(found):
        notes.append(
            f"عُرض أحدث \u2066{len(found):,}\u2069 حدث من \u2066{count:,}\u2069. ضيّق المدى أو "
            "الشروط لترى الأقدم."
        )
    if breaks:
        places = "، ".join(str(item.log_id) for item in breaks[:10])
        notes.append(f"انكسرت السلسلة عند السجلات: \u2066{places}\u2069.")
    return Report(
        subtitle=span(p),
        tiles=[
            Tile("عدد الأحداث", count, kind=Kind.COUNT),
            Tile(
                "سلسلة البصمات",
                "مكسورة" if breaks else "سليمة",
                kind=Kind.TEXT,
                tone=Tone.DANGER if breaks else Tone.NONE,
            ),
        ],
        tables=[table],
        notes=notes,
    )
