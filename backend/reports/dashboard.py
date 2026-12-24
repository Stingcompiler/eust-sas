"""لوحة التحكم بحسب الدور (القسم 18، DESIGN_SYSTEM قالب د): مربعات ملخص وقوائم قصيرة، كل منها
يفتح شاشته. كل رقم من مصدر تقريره نفسه، ولا يصل المستخدم رقم لا يفتح شاشته.

صندوق الوارد والطلبات وفروق الأصول بطاقات قائمة في شاشتها بمنافذها، فلا تتكرر هنا.
"""

from dataclasses import dataclass, field
from decimal import Decimal

from django.conf import settings
from django.db.models import Q

from accounts.models import FiscalYear
from banking import reading as bank_reading
from banking import services as banking
from budgets import reporting
from budgets.models import Budget, BudgetStatus
from core import authority, backup_service, system_status, time
from core.models import (
    BackupRun,
    InvariantRun,
    PermissionGrant,
    RequestStatus,
    RoleAssignment,
    User,
)
from core.roles import OVERSIGHT_ROLES, TOTP_REQUIRED_ROLES, Role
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

    def status(self, key: str, title: str, href: str, rows: list[CardRow]) -> None:
        """بطاقة حالة لمدير النظام: تظهر دائماً وبكل صفوفها، والسليم فيها سطر هادئ."""
        self.cards.append(Card(key, title, href, rows))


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


def _state(
    label: str, done: bool, yes: str, no: str, *, otherwise: str = Tone.NONE, **extra
) -> CardRow:
    tone = Tone.SUCCESS if done else otherwise
    return CardRow(label, yes if done else no, kind=Kind.STATUS, tone=tone, **extra)


def _setup(board: Board) -> None:
    """القسم 19.1: خطوات مدير النظام الأربع، ثم هل بدأ المدير المالي قسمه. لا تاريخ ولا رقم منه."""
    setup, href = system_status.admin_setup(), "/admin/setup/"
    steps = [
        ("بيانات المؤسسة", setup.org_named, "الاسم والعملة."),
        ("حساب العميد", setup.dean_created, "بقرار مرفق من مجلس الأمناء."),
        (
            "المستخدمون وأدوارهم",
            setup.roles_done,
            "أدوار تنتظر تأكيد العميد."
            if setup.roles_pending
            else "أدوار توقيع بلا صاحب: أنشئ الحسابات ثم اطلب أدوارها.",
        ),
        (
            "صلاحيات الإعداد المالي",
            setup.permissions_done,
            f"اطلب منحها: {'، '.join(setup.permissions_missing)}."
            if setup.permissions_missing
            else "صلاحيات تنتظر تأكيد العميد.",
        ),
    ]
    financial = FiscalYear.objects.exists()
    if financial and all(done for _, done, _ in steps):
        rows = [_state("خطوات الإعداد", True, "اكتملت", "")]
    else:
        following = next((label for label, done, _ in steps if not done), None)
        rows = [
            _state(
                label,
                done,
                "تمت",
                "الخطوة التالية" if label == following else "لم تبدأ",
                otherwise=Tone.WARNING if label == following else Tone.NONE,
                hint="" if done else hint,
                href=None if done else href,
            )
            for label, done, hint in steps
        ]
        rows.append(
            _state(
                "القسم المالي",
                financial,
                "بدأ",
                "لم يبدأ",
                hint="" if financial else "يفتحه المدير المالي من حسابه بعد تأكيد دوره.",
            )
        )
    board.status("setup", "تقدّم الإعداد", href, rows)


def _people(board: Board) -> None:
    """الحسابات وأدوارها: عمل مدير النظام (القسم 17.1). ما عدده صفر لا يُذكر."""
    active = User.objects.filter(is_active=True)
    vacant = system_status.vacant_signing_roles()
    pending = RoleAssignment.objects.filter(status=RequestStatus.PENDING_DEAN)
    # استبدال العميد لا يؤكده العميد (D38).
    replacing = pending.filter(replaces_dean=True).count()
    waiting = pending.filter(replaces_dean=False).count()
    waiting += PermissionGrant.objects.filter(status=RequestStatus.PENDING_DEAN).count()
    # من لم يدخل قط يُطلب منه التحقق عند أول دخول، فلا يُعد مرتين.
    unverified = (
        active.filter(Q(is_deputy=True) | Q(role__in=TOTP_REQUIRED_ROLES), last_login__isnull=False)
        .exclude(totpdevice__confirmed=True)
        .count()
    )
    users, access = "/admin/users/", "/admin/access/"
    counted = [
        ("أدوار توقيع شاغرة", len(vacant), "، ".join(r.label for r in vacant), access),
        ("طلبات تنتظر تأكيد العميد", waiting, "إسناد أدوار ومنح صلاحيات.", access),
        (
            "طلب استبدال العميد",
            replacing,
            "يؤكده الوكيل والمدير المالي معاً، لا العميد. إن لم تقصده فاسحبه.",
            access,
        ),
        ("حسابات لم تدخل قط", active.filter(last_login__isnull=True).count(), "", users),
        ("حسابات بلا تحقق بخطوتين", unverified, "وهو إلزامي لأدوارها.", users),
        (
            "حسابات مقفلة الآن",
            active.filter(locked_until__gt=time.now()).count(),
            "بعد محاولات دخول فاشلة.",
            users,
        ),
    ]
    rows = [CardRow("الحسابات الفاعلة", active.count(), kind=Kind.COUNT)]
    found = [
        CardRow(label, count, kind=Kind.COUNT, hint=hint, tone=Tone.WARNING, href=href)
        for label, count, hint, href in counted
        if count
    ]
    rows += found or [_state("الأدوار والدخول", True, "لا شيء يستدعي النظر", "")]
    if acting := authority.effective_delegations().count():
        rows.append(CardRow("إنابات سارية", acting, kind=Kind.COUNT, href="/delegations/"))
    board.status("people", "المستخدمون والأدوار", users, rows)


def _moment(label: str, at, missing: str, **extra) -> CardRow:
    if at is None:
        return CardRow(label, missing, kind=Kind.STATUS, **extra)
    return CardRow(label, at, kind=Kind.DATETIME, **extra)


def _health(board: Board) -> None:
    """هل يعمل النظام وحده. الثابت المكسور يُذكر عدده: رسالته قد تحمل مبلغاً (R31)."""
    beat, run = system_status.worker_beat(), InvariantRun.objects.first()
    backups = "/admin/backups/"
    rows = [_moment("آخر نسخة ناجحة", backup_service.last_success(), "لم تُؤخذ بعد", href=backups)]
    if settings.BACKUP_TARGET:
        sent = BackupRun.objects.filter(external_at__isnull=False).order_by("-external_at").first()
        rows.append(
            _moment("آخر نسخة خارج الخادم", sent and sent.external_at, "لم تصل بعد", href=backups)
        )
    rows += [
        _moment("آخر تجربة استعادة", system_status.last_rehearsal(), "لم تُجرَ بعد"),
        _state(
            "عامل المهام",
            system_status.is_alive(beat),
            "يعمل",
            "متوقف",
            otherwise=Tone.DANGER,
            hint=""
            if system_status.is_alive(beat)
            else "النسخ والفحص الليلي لا يعملان حتى يعود. راجع الخادم.",
        ),
    ]
    if run is None:
        rows.append(_moment("الفحص الليلي", None, "لم يُجرَ بعد"))
    else:
        rows.append(
            _state(
                "الفحص الليلي",
                not run.broken,
                "سليم",
                f"مكسور: {len(run.broken)}",
                otherwise=Tone.DANGER,
                hint="تفصيله عند المدير المالي والمراجع الداخلي." if run.broken else "",
            )
        )
    since = system_status.updated_at()
    rows.append(CardRow("البناء العامل", settings.BUILD_ID, kind=Kind.CODE))
    if since:
        rows.append(CardRow("يعمل منذ", since, kind=Kind.DATETIME))
    board.status("health", "صحة النظام", backups, rows)


def _admin(user: User, board: Board) -> None:
    if authority.reading_role(user) == Role.SYS_ADMIN:
        _setup(board)
        _health(board)
        _people(board)


def board_for(user: User) -> Board:
    board = Board()
    for part in (_backup, _admin, _invariants, _cash, _custody, _budget, _dues, _banks, _leases):
        part(user, board)
    return board
