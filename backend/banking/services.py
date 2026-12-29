"""مطابقة البنك (القسم 14.1): الشهور المطلوبة والمعفاة، الفرق غير المفسَّر، الاعتماد (R41)،
وإعادة الفتح عند ترحيل قيد يمس حساب البنك (R51).

كل رقم هنا تجميع لحظة السؤال من سطور القيود وعلامات الظهور (R8). السطر الذي لم يُعلَّم في كشف
شهر يبقى معلَّقاً في كل شهر بعده حتى يُعلَّم.
"""

import datetime
import hashlib
from dataclasses import dataclass
from decimal import Decimal

from django.db import transaction
from django.db.models import Q

from accounts import fiscal_service
from accounts.models import Account, AccountKind, Period
from banking.models import BankReconciliation, ReconciledLine, ReconciliationStatus
from core import attachments, audit, authority, notify, time
from core.errors import AppError
from core.models import User
from core.roles import Role
from ledger import balances, hooks
from ledger.models import JournalLine

ZERO = Decimal("0.00")


class MonthStatus:
    EXEMPT = "EXEMPT"
    REQUIRED = "REQUIRED"
    DRAFT = "DRAFT"
    APPROVED = "APPROVED"

    choices = [
        (EXEMPT, "معفى"),
        (REQUIRED, "مطلوب ولم تبدأ مطابقته"),
        (DRAFT, "مطابقته مسودة"),
        (APPROVED, "معتمد"),
    ]
    labels = dict(choices)


@dataclass(frozen=True, kw_only=True)
class MonthState:
    """موقف شهر لحساب بنك: رصيداه وحركته ومعلّقاته المنقولة، ومطابقته إن وُجدت."""

    period: Period
    opening: Decimal
    closing: Decimal
    moved: bool
    carried: bool
    reconciliation: BankReconciliation | None

    @property
    def exempt(self) -> bool:
        """القسم 14.1: رصيد أوله وآخره صفر، ولا حركة فيه، ولا بنود معلّقة منقولة إليه."""
        return not (self.opening or self.closing or self.moved or self.carried)

    @property
    def approved(self) -> bool:
        row = self.reconciliation
        return row is not None and row.status == ReconciliationStatus.APPROVED

    @property
    def awaited(self) -> bool:
        """مطلوب لم تُعتمد مطابقته: ما ينتظره R41 والإقفال (R37)."""
        return not self.exempt and not self.approved

    @property
    def status(self) -> str:
        if self.approved:
            return MonthStatus.APPROVED
        if self.exempt:
            return MonthStatus.EXEMPT
        return MonthStatus.DRAFT if self.reconciliation is not None else MonthStatus.REQUIRED


def bank_accounts():
    return Account.objects.filter(kind=AccountKind.BANK, is_postable=True).order_by("code")


def _periods(until: datetime.date) -> list[Period]:
    """شهور التشغيل: من شهر بدء التشغيل إلى الشهر الذي فيه `until`."""
    go_live = fiscal_service.go_live_date()
    if go_live is None:
        return []
    return list(
        Period.objects.select_related("fiscal_year")
        .filter(end_date__gte=go_live, start_date__lte=until)
        .order_by("start_date")
    )


def months(account: Account, *, until: datetime.date | None = None) -> list[MonthState]:
    """موقف كل شهر تشغيل للحساب حتى `until` (اليوم افتراضاً)، الأقدم أولاً."""
    periods = _periods(until or time.today())
    if not periods:
        return []
    facts = list(
        JournalLine.objects.filter(account=account, date__lte=periods[-1].end_date).values_list(
            "date", "debit", "credit", "reconciled__reconciliation__period__end_date"
        )
    )
    held = {
        row.period_id: row
        for row in BankReconciliation.objects.filter(account=account).select_related(
            "prepared_by", "approved_by"
        )
    }
    found = []
    for period in periods:
        start, end = period.start_date, period.end_date
        opening = closing = ZERO
        moved = carried = False
        for date, debit, credit, cleared_end in facts:
            if date > end:
                continue
            closing += debit - credit
            if date >= start:
                moved = True
                continue
            opening += debit - credit
            # ظهر في كشف شهر سابق لهذا الشهر: ليس معلَّقاً فيه.
            if cleared_end is None or cleared_end >= start:
                carried = True
        found.append(
            MonthState(
                period=period,
                opening=opening,
                closing=closing,
                moved=moved,
                carried=carried,
                reconciliation=held.get(period.pk),
            )
        )
    return found


def awaiting_before(account: Account, period: Period) -> list[MonthState]:
    """R41: الشهور المطلوبة السابقة للحساب نفسه منذ بدء التشغيل التي لم تُعتمد مطابقتها."""
    earlier = period.start_date - datetime.timedelta(days=1)
    return [row for row in months(account, until=earlier) if row.awaited]


def overdue(account: Account, today: datetime.date | None = None) -> list[MonthState]:
    """لوحة التحكم: شهور انتهت، مطلوبة، ولم تُعتمد مطابقتها."""
    today = today or time.today()
    return [
        row for row in months(account, until=today) if row.awaited and row.period.end_date < today
    ]


def month_label(period: Period) -> str:
    return f"{period.month:02d}-{period.fiscal_year.year}"


# ---------- المطابقة وأرقامها ----------


def _candidates(rec: BankReconciliation):
    """سطور الحساب حتى آخر الشهر التي لم تظهر في كشف شهر سابق: ما يُعلَّم هنا وما بقي معلَّقاً."""
    end = rec.period.end_date
    return (
        JournalLine.objects.filter(account=rec.account, date__lte=end)
        .filter(
            Q(reconciled__isnull=True)
            | Q(reconciled__reconciliation=rec)
            | Q(reconciled__reconciliation__period__end_date__gt=end)
        )
        .select_related("entry__voucher", "entry__fiscal_year", "reconciled")
        .order_by("date", "entry__number", "line_no")
    )


@dataclass(frozen=True, kw_only=True)
class Standing:
    """أرقام المطابقة الآن (القسم 14.1)."""

    lines: list
    cleared_ids: frozenset
    book_balance: Decimal
    deposits_outstanding: Decimal
    payments_outstanding: Decimal
    # None حتى يُدخل رصيد الكشف.
    unexplained: Decimal | None


def standing(rec: BankReconciliation) -> Standing:
    lines = list(_candidates(rec))
    cleared = frozenset(
        line.pk
        for line in lines
        if getattr(line, "reconciled", None) is not None
        and line.reconciled.reconciliation_id == rec.pk
    )
    deposits = sum((line.debit for line in lines if line.pk not in cleared), ZERO)
    payments = sum((line.credit for line in lines if line.pk not in cleared), ZERO)
    book = balances.balance(rec.account, as_of=rec.period.end_date)
    unexplained = None
    if rec.statement_balance is not None:
        # الفرق غير المفسَّر = رصيد الكشف + إيداعات لم تظهر − مدفوعات لم تظهر − رصيد الدفاتر.
        unexplained = rec.statement_balance + deposits - payments - book
    return Standing(
        lines=lines,
        cleared_ids=cleared,
        book_balance=book,
        deposits_outstanding=deposits,
        payments_outstanding=payments,
        unexplained=unexplained,
    )


def lines_key(found: Standing) -> str:
    """بصمة ما تعرضه المطابقة: سطورها وأيها عُلّم. يحملها الاعتماد ليُعرف أنه رأى ما يعتمده.

    قيد يُرحَّل على الحساب بتاريخ في الشهر يضيف سطراً معلَّقاً ولا يغيّر نسخة المطابقة ولا فرقها.
    وسطر القيد لا يُعدَّل، فمعرّفه يكفي عن تاريخه ومبلغه.
    """
    text = ",".join(
        f"{line.pk}{'+' if line.pk in found.cleared_ids else '-'}" for line in found.lines
    )
    return hashlib.sha256(text.encode()).hexdigest()[:32]


@dataclass(frozen=True)
class Blocker:
    code: str
    message: str
    details: dict | None = None

    def error(self) -> AppError:
        return AppError(self.code, self.message, status_code=409, details=self.details or {})


def blockers(rec: BankReconciliation, found: Standing | None = None) -> list[Blocker]:
    """ما يمنع اعتماد المطابقة الآن (R41)."""
    found = found or standing(rec)
    rows = []
    if rec.statement_balance is None:
        rows.append(Blocker("STATEMENT_BALANCE_REQUIRED", "أدخل رصيد كشف البنك في آخر الشهر."))
    if rec.statement_file_id is None:
        rows.append(Blocker("STATEMENT_FILE_REQUIRED", "ارفع كشف البنك لهذا الشهر."))
    if found.unexplained:
        rows.append(
            Blocker(
                "RECONCILIATION_DIFFERENCE",
                f"في المطابقة فرق غير مفسَّر {found.unexplained:,.2f}. سجّل ما في الكشف وليس في "
                "الدفاتر بسنده، وعلّم ما ظهر من سطور.",
                {"unexplained": f"{found.unexplained:.2f}"},
            )
        )
    if time.today() < rec.period.end_date:
        rows.append(
            Blocker("RECONCILIATION_MONTH_NOT_ENDED", "تُعتمد المطابقة من آخر يوم في شهرها.")
        )
    waiting = awaiting_before(rec.account, rec.period)
    if waiting:
        labels = [month_label(row.period) for row in waiting]
        rows.append(
            Blocker(
                "RECONCILIATION_EARLIER_PENDING",
                "قبل هذا الشهر شهر مطلوب لم تُعتمد مطابقته: " + "، ".join(labels) + ". "
                "تُعتمد المطابقات بالترتيب من الأقدم.",
                {"months": labels},
            )
        )
    return rows


# ---------- الكتابة ----------


def _locked(pk: int) -> BankReconciliation:
    row = (
        BankReconciliation.objects.select_for_update(of=("self",))
        .select_related("account", "period__fiscal_year")
        .filter(pk=pk)
        .first()
    )
    if row is None:
        raise AppError("NOT_FOUND", "المطابقة غير موجودة.", status_code=404)
    return row


def _expect(rec: BankReconciliation, version: int | None, status: str) -> None:
    if version is not None and rec.version != version:
        raise AppError(
            "RECONCILIATION_CHANGED",
            "تغيّرت المطابقة منذ فتحتها. أعد قراءتها ثم نفّذ الإجراء.",
            status_code=409,
            details={"version": rec.version},
        )
    if rec.status != status:
        raise AppError(
            "RECONCILIATION_STATE",
            f"المطابقة في حالة «{rec.get_status_display()}»، وهذا الإجراء لا يُنفَّذ فيها.",
            status_code=409,
            details={"status": rec.status},
        )


def _audit_view(rec: BankReconciliation) -> dict:
    return {
        "account": rec.account.code,
        "month": month_label(rec.period),
        "status": rec.status,
        "version": rec.version,
        "statement_balance": f"{rec.statement_balance:.2f}"
        if rec.statement_balance is not None
        else None,
        "statement_file": rec.statement_file_id,
        "cleared": rec.lines.count(),
    }


@transaction.atomic
def open_reconciliation(
    actor: User, *, account_id: int, year: int, month: int, ip: str | None = None
) -> BankReconciliation:
    """يبدأ المحاسب مطابقة شهر مطلوب. الشهر الذي بدأت مطابقته تعود هي نفسها."""
    cap = authority.require_role(actor, Role.EXPENSE_CLERK)
    audit.lock()
    account = bank_accounts().select_for_update().filter(pk=account_id).first()
    if account is None:
        raise AppError("NOT_FOUND", "حساب البنك غير موجود.", status_code=404)
    state = next(
        (
            row
            for row in months(account)
            if (row.period.fiscal_year.year, row.period.month) == (year, month)
        ),
        None,
    )
    if state is None:
        raise AppError(
            "RECONCILIATION_MONTH_INVALID",
            "المطابقة لشهر من شهور التشغيل حتى الشهر الجاري.",
            fields={"month": ["شهر خارج شهور التشغيل."]},
        )
    if state.reconciliation is not None:
        return state.reconciliation
    if state.exempt:
        raise AppError(
            "RECONCILIATION_EXEMPT",
            "هذا الشهر معفى: لا رصيد للحساب فيه ولا حركة ولا بنود معلّقة، فلا مطابقة له.",
            status_code=409,
        )
    rec = BankReconciliation.objects.create(account=account, period=state.period, prepared_by=actor)
    audit.record(
        action="RECONCILIATION_OPENED",
        object_type="BankReconciliation",
        object_id=rec.pk,
        after=_audit_view(rec),
        user=actor,
        acting_for=cap.acting_for,
        ip=ip,
    )
    return rec


@transaction.atomic
def update_reconciliation(
    actor: User,
    pk: int,
    *,
    version: int,
    statement_balance: Decimal | None = None,
    statement_file: int | None = None,
    cleared: list[int] | None = None,
    ip: str | None = None,
) -> BankReconciliation:
    """رصيد الكشف وملفه، والسطور التي ظهرت فيه. `cleared` القائمة كلها، لا ما تغيّر منها."""
    cap = authority.require_role(actor, Role.EXPENSE_CLERK)
    audit.lock()
    rec = _locked(pk)
    _expect(rec, version, ReconciliationStatus.DRAFT)
    before = _audit_view(rec)
    rec.statement_balance = statement_balance
    if statement_file is not None and statement_file != rec.statement_file_id:
        attachment = attachments.claim(statement_file, actor, required=True, what="كشف البنك")
        old = rec.statement_file
        rec.statement_file = attachment
        attachments.link(attachment, rec)
        if old is not None:
            old.content_type, old.object_id = None, None
            old.save(update_fields=["content_type", "object_id"])
    if cleared is not None:
        _mark(rec, set(cleared))
    rec.prepared_by = actor
    rec.version += 1
    rec.save()
    audit.record(
        action="RECONCILIATION_UPDATED",
        object_type="BankReconciliation",
        object_id=rec.pk,
        before=before,
        after=_audit_view(rec),
        user=actor,
        acting_for=cap.acting_for,
        ip=ip,
    )
    return rec


def _mark(rec: BankReconciliation, wanted: set[int]) -> None:
    allowed = {}
    for line in _candidates(rec):
        mark = getattr(line, "reconciled", None)
        if mark is None or mark.reconciliation_id == rec.pk:
            allowed[line.pk] = mark
    unknown = wanted - set(allowed)
    if unknown:
        raise AppError(
            "RECONCILED_LINE_INVALID",
            "في القائمة سطر ليس من سطور هذا الحساب حتى آخر الشهر، أو ظهر في كشف شهر آخر.",
            fields={"cleared": ["سطر لا يُعلَّم في هذه المطابقة."]},
            details={"lines": sorted(unknown)},
        )
    current = {pk for pk, mark in allowed.items() if mark is not None}
    # علامة سطر سُجّل من الكشف نفسه لا تُمحى بغيابها عن القائمة: ظهوره فيه معلوم من سنده.
    wanted = wanted | (current & _from_statement(rec))
    ReconciledLine.objects.filter(reconciliation=rec, journal_line_id__in=current - wanted).delete()
    ReconciledLine.objects.bulk_create(
        ReconciledLine(reconciliation=rec, journal_line_id=pk) for pk in sorted(wanted - current)
    )


def _from_statement(rec: BankReconciliation) -> set[int]:
    """سطور البنك في قيود سندات رُبطت بهذه المطابقة: عمولات سُجّلت من كشفها."""
    return set(
        JournalLine.objects.filter(
            account_id=rec.account_id, entry__voucher__reconciliation_id=rec.pk
        ).values_list("pk", flat=True)
    )


def clear_line(rec: BankReconciliation, journal_line: JournalLine) -> None:
    """سطر سُجّل من الكشف نفسه (عمولة بسندها المربوط بالمطابقة): ظهوره فيه معلوم.

    العلامة تغيير في المطابقة كأي حفظ: تُقفل وتزيد نسختها في المعاملة نفسها، فلا تحفظ فوقها
    ولا تعتمدها نافذة فُتحت قبلها.
    """
    rec = _locked(rec.pk)
    _, created = ReconciledLine.objects.get_or_create(
        journal_line=journal_line, defaults={"reconciliation": rec}
    )
    if created:
        rec.version += 1
        rec.save(update_fields=["version", "updated_at"])


@transaction.atomic
def approve(
    actor: User,
    pk: int,
    *,
    version: int | None = None,
    shown: str | None = None,
    ip: str | None = None,
) -> BankReconciliation:
    """R41: يعتمدها المدير المالي بلا فرق، وبعد اعتماد كل شهر مطلوب سبقها.

    `shown`: بصمة السطور التي عرضتها شاشته (`lines_key`). إن رُحّل بعدها قيد على الحساب فتغيّرت
    السطور، لا يعتمد ما لم يره. الخدمات الداخلية لا نافذة لها فلا تمررها.
    """
    cap = authority.require_role(actor, Role.FINANCE_MANAGER)
    audit.lock()
    rec = _locked(pk)
    _expect(rec, version, ReconciliationStatus.DRAFT)
    if rec.prepared_by_id == actor.pk:
        raise AppError("SEGREGATION_VIOLATION", "من أعدّ المطابقة لا يعتمدها.", status_code=403)
    found = standing(rec)
    if shown is not None and shown != lines_key(found):
        raise AppError(
            "RECONCILIATION_CHANGED",
            "رُحّل قيد على الحساب بعد أن فتحت المطابقة، فتغيّرت سطورها. راجعها ثم اعتمدها.",
            status_code=409,
            details={"version": rec.version},
        )
    for blocker in blockers(rec, found):
        raise blocker.error()
    before = _audit_view(rec)
    rec.status = ReconciliationStatus.APPROVED
    rec.approved_by = actor
    rec.approved_at = time.now()
    rec.version += 1
    rec.save()
    audit.record(
        action="RECONCILIATION_APPROVED",
        object_type="BankReconciliation",
        object_id=rec.pk,
        before=before,
        after=_audit_view(rec),
        user=actor,
        acting_for=cap.acting_for,
        ip=ip,
    )
    notify.send(
        [rec.prepared_by],
        kind="RECONCILIATION_APPROVED",
        title=f"اعتُمدت مطابقة {rec.account.name} لشهر {month_label(rec.period)}",
        link=f"/banking/reconciliation/?id={rec.pk}",
    )
    return rec


# ---------- إعادة الفتح (R51) ----------


@hooks.on_entry_posted
def _reopen_on_entry(entry, lines, actor, ip) -> None:
    """قيد يمس حساب بنك: مطابقة شهر تاريخه وكل مطابقة لاحقة معتمدة للحساب تعود `DRAFT`.

    إعفاء الشهر لا يُخزَّن: شهر كان معفى وصارت فيه حركة يصير مطلوباً من تلقاء حسابه.
    """
    banks = {line.account_id for line in lines if line.account.kind == AccountKind.BANK}
    if not banks:
        return
    reopened = list(
        BankReconciliation.objects.select_for_update(of=("self",))
        .select_related("account", "period__fiscal_year")
        .filter(
            account_id__in=banks,
            status=ReconciliationStatus.APPROVED,
            period__end_date__gte=entry.date,
        )
        .order_by("account__code", "period__start_date")
    )
    for rec in reopened:
        before = _audit_view(rec)
        rec.status = ReconciliationStatus.DRAFT
        rec.approved_by, rec.approved_at = None, None
        rec.version += 1
        rec.save()
        audit.record(
            action="RECONCILIATION_REOPENED",
            object_type="BankReconciliation",
            object_id=rec.pk,
            before=before,
            after={**_audit_view(rec), "entry": entry.pk, "entry_date": entry.date.isoformat()},
            user=actor,
            ip=ip,
        )
    if reopened:
        labels = "، ".join(f"{rec.account.name} {month_label(rec.period)}" for rec in reopened)
        notify.send_to_roles(
            [Role.FINANCE_MANAGER],
            kind="RECONCILIATION_REOPENED",
            title="أُعيد فتح مطابقات بنك بعد ترحيل قيد يمس الحساب",
            body=f"قيد بتاريخ {entry.date.isoformat()} أعاد إلى المسودة: {labels}. "
            "تُراجَع وتُعتمد بالترتيب من الأقدم.",
            link="/banking/",
        )
