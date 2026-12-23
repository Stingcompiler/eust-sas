"""ما تعرضه شاشة الإقفال: السنوات بحالتها، وشروط كل سنة، وطلباتها وقيودها. قراءة خالصة."""

from accounts.models import FiscalYear, YearStatus
from closing import conditions
from closing.models import PENDING, ClosingEntry, ClosingStage, ClosingStatus, YearClosing
from core import attachments, authority, time
from core.errors import AppError
from core.models import User
from core.roles import Role
from ledger.models import JournalLine

ACTIONS = ("REQUEST_SOFT", "REQUEST_FINAL", "WITHDRAW", "REVIEW", "DECIDE")


def can_read(user: User) -> bool:
    return authority.can_read_documents(user)


@attachments.policy("closing.yearclosing")
def _report_policy(user: User, attachment) -> bool:
    """تقرير المراجع الخارجي يفتحه من يفتح شاشة الإقفال."""
    return can_read(user)


def require_reader(user: User) -> None:
    if not can_read(user):
        raise AppError("PERMISSION_DENIED", "ليست لديك صلاحية لهذه الشاشة.", status_code=403)


def _name(user) -> str | None:
    return user.full_name if user is not None else None


def _pending(year: FiscalYear) -> YearClosing | None:
    return (
        YearClosing.objects.filter(fiscal_year=year, status__in=PENDING)
        .select_related("requested_by", "reviewed_by", "decided_by", "external_report")
        .first()
    )


def _next_stage(year: FiscalYear) -> str | None:
    if year.status == YearStatus.OPEN:
        return ClosingStage.SOFT if time.today() > year.end_date else None
    return ClosingStage.FINAL if year.status == YearStatus.SOFT_CLOSED else None


def _actions(user: User, year: FiscalYear, pending: YearClosing | None) -> list[str]:
    role = authority.capacity(user).role
    found = []
    if pending is None:
        stage = _next_stage(year)
        if role == Role.FINANCE_MANAGER and stage is not None:
            found.append(f"REQUEST_{stage}")
        return found
    if role == Role.FINANCE_MANAGER:
        found.append("WITHDRAW")
    if (
        role == Role.INTERNAL_AUDITOR
        and pending.status == ClosingStatus.PENDING_AUDITOR
        and pending.requested_by_id != user.pk
    ):
        found.append("REVIEW")
    if (
        role == Role.DEAN
        and pending.status == ClosingStatus.PENDING_DEAN
        and user.pk not in (pending.requested_by_id, pending.reviewed_by_id)
    ):
        found.append("DECIDE")
    return found


def _request(row: YearClosing) -> dict:
    report = row.external_report
    return {
        "id": row.pk,
        "stage": row.stage,
        "stage_label": row.get_stage_display(),
        "status": row.status,
        "status_label": row.get_status_display(),
        "requested_by": _name(row.requested_by),
        "requested_at": row.requested_at,
        "reviewed_by": _name(row.reviewed_by),
        "reviewed_at": row.reviewed_at,
        "decided_by": _name(row.decided_by),
        "decided_at": row.decided_at,
        "note": row.note,
        "acknowledged": row.acknowledged,
        "external_report": {
            "id": report.pk,
            "original_name": report.original_name,
            "mime": report.mime,
            "size": report.size,
        }
        if report is not None
        else None,
    }


def _entries(year: FiscalYear) -> list[dict]:
    rows = (
        ClosingEntry.objects.filter(fiscal_year=year)
        .select_related("entry__fiscal_year", "trigger__fiscal_year")
        .order_by("id")
    )
    totals = {}
    for line in JournalLine.objects.filter(entry__closing_of__fiscal_year=year).values_list(
        "entry_id", "debit"
    ):
        totals[line[0]] = totals.get(line[0], 0) + line[1]
    return [
        {
            "id": row.entry_id,
            "kind": row.kind,
            "kind_label": row.get_kind_display(),
            "number": row.entry.number,
            "year": row.entry.fiscal_year.year,
            "date": row.entry.date,
            "description": row.entry.description,
            "total": totals.get(row.entry_id, 0),
            "supplementary": row.trigger_id is not None,
            "trigger": {
                "id": row.trigger_id,
                "number": row.trigger.number,
                "year": row.trigger.fiscal_year.year,
            }
            if row.trigger_id is not None
            else None,
        }
        for row in rows
    ]


def _summary(user: User, year: FiscalYear) -> dict:
    pending = _pending(year)
    stage = _next_stage(year)
    return {
        "year": year.year,
        "start_date": year.start_date,
        "end_date": year.end_date,
        "status": year.status,
        "status_label": year.get_status_display(),
        "ended": time.today() > year.end_date,
        "next_stage": stage,
        "pending": _request(pending) if pending is not None else None,
        "actions": _actions(user, year, pending),
    }


def overview(user: User) -> dict:
    require_reader(user)
    years = FiscalYear.objects.order_by("-year")
    return {"today": time.today(), "years": [_summary(user, year) for year in years]}


def detail(user: User, year: int) -> dict:
    require_reader(user)
    row = FiscalYear.objects.filter(year=year).first()
    if row is None:
        raise AppError("NOT_FOUND", f"السنة المالية {year} غير موجودة.", status_code=404)
    summary = _summary(user, row)
    stage = summary["pending"]["stage"] if summary["pending"] else summary["next_stage"]
    history = YearClosing.objects.filter(fiscal_year=row).select_related(
        "requested_by", "reviewed_by", "decided_by", "external_report"
    )
    return {
        **summary,
        # شروط المرحلة القادمة كما هي الآن. سنة لا مرحلة قادمة لها لا شروط تُعرض لها.
        "blockers": [item.row() for item in conditions.blockers(row, stage)] if stage else [],
        "notes": conditions.notes(row),
        "requests": [_request(item) for item in history.order_by("-id")],
        "entries": _entries(row),
    }
