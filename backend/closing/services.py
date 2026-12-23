"""الإقفال السنوي بمرحلتيه (القسم 15، D30): المدير المالي يطلب، المراجع الداخلي يراجع، العميد
يؤكد. المبدئي ثم النهائي بعد تقرير المراجع الخارجي، بالمسار نفسه.

شروط القسم 15.1 تُفحص عند الطلب وعند المراجعة وعند التأكيد، كل مرة على الدفاتر كما هي لحظتها:
قيد تسوية أعاد فتح مطابقة بعد الطلب يمنع التأكيد حتى تُعتمد من جديد.

كل إجراء معاملة واحدة، وقفل الكتابة المالية أولاً: الترحيل يقرأ حالة السنة تحته، فلا يُرحَّل قيد
في سنة وهي تُقفل.
"""

from django.db import transaction

from accounts import fiscal_service
from accounts.models import FiscalYear, Period, PeriodStatus, YearStatus
from budgets.models import Commitment, CommitmentStatus
from closing import conditions, entries
from closing.models import PENDING, ClosingStage, ClosingStatus, YearClosing
from core import attachments, audit, authority, notify, time
from core.errors import AppError
from core.models import User
from core.roles import Role
from vouchers import rollover

_HELD = (CommitmentStatus.ACTIVE, CommitmentStatus.PENDING_BUDGET)


def link(year: int) -> str:
    return f"/closing/?year={year}"


def _year(year: int) -> FiscalYear:
    row = FiscalYear.objects.select_for_update().filter(year=year).first()
    if row is None:
        raise AppError("NOT_FOUND", f"السنة المالية {year} غير موجودة.", status_code=404)
    return row


def _locked(closing_id: int) -> YearClosing:
    row = (
        YearClosing.objects.select_for_update(of=("self",))
        .select_related("requested_by", "reviewed_by")
        .filter(pk=closing_id)
        .first()
    )
    if row is None:
        raise AppError("NOT_FOUND", "طلب الإقفال غير موجود.", status_code=404)
    # صف السنة يُقفل بعد صف الطلب دائماً، وقبل قراءة حالتها.
    row.fiscal_year = FiscalYear.objects.select_for_update().get(pk=row.fiscal_year_id)
    return row


def _expect(closing: YearClosing, status: str) -> None:
    if closing.status != status:
        raise AppError(
            "REQUEST_NOT_PENDING",
            f"طلب الإقفال في حالة «{closing.get_status_display()}»، وهذا الإجراء لا يُنفَّذ فيها.",
            status_code=409,
            details={"status": closing.status},
        )


def _require_clear(year: FiscalYear, stage: str) -> None:
    found = conditions.blockers(year, stage)
    if found:
        raise conditions.blocked(found)


def _view(closing: YearClosing) -> dict:
    return {
        "year": closing.fiscal_year.year,
        "stage": closing.stage,
        "status": closing.status,
        "external_report": closing.external_report_id,
    }


def _record(action: str, closing: YearClosing, actor, cap, ip, *, before=None, extra=None) -> None:
    audit.record(
        action=action,
        object_type="YearClosing",
        object_id=closing.pk,
        before=before,
        after={**_view(closing), **(extra or {})},
        user=actor,
        acting_for=cap.acting_for,
        ip=ip,
    )


def _label(closing: YearClosing) -> str:
    return f"{closing.get_stage_display()} لسنة {closing.fiscal_year.year}"


def _note(text: str, *, what: str) -> str:
    text = " ".join((text or "").split())
    if len(text) < 5:
        raise AppError(
            "NOTE_REQUIRED",
            f"اكتب للمدير المالي {what}.",
            fields={"note": ["اكتب السبب."]},
        )
    return text


# ---------- الطلب ----------


@transaction.atomic
def request_closing(
    actor: User,
    year: int,
    *,
    stage: str,
    acknowledged: bool,
    report_id: int | None = None,
    ip: str | None = None,
) -> YearClosing:
    """المدير المالي يطلب الإقفال بعد اطّلاعه على ما يُعرض ولا يمنع (القسم 15.1).

    ما اطّلع عليه يُحفظ مع الطلب كما كان لحظتها. الإقفال النهائي بتقرير المراجع الخارجي مرفقاً.
    """
    authority.require_financial_actor(actor)
    cap = authority.require_role(actor, Role.FINANCE_MANAGER)
    audit.lock()
    fiscal_year = _year(year)
    if YearClosing.objects.filter(fiscal_year=fiscal_year, status__in=PENDING).exists():
        raise AppError(
            "REQUEST_PENDING", "لهذه السنة طلب إقفال قائم. يُبت فيه أولاً.", status_code=409
        )
    _require_clear(fiscal_year, stage)
    if not acknowledged:
        raise AppError(
            "CLOSING_NOTES_UNACKNOWLEDGED",
            "أكّد اطّلاعك على العهد القائمة والاستقطاعات غير المورَّدة والذمم والسندات التي "
            "ما زالت في المحطات قبل طلب الإقفال.",
            fields={"acknowledged": ["أكّد اطّلاعك."]},
        )
    report = None
    if stage == ClosingStage.FINAL:
        report = attachments.claim(report_id, actor, required=True, what="تقرير المراجع الخارجي")
    closing = YearClosing.objects.create(
        fiscal_year=fiscal_year,
        stage=stage,
        requested_by=actor,
        requested_at=time.now(),
        acknowledged=conditions.notes(fiscal_year),
        external_report=report,
    )
    attachments.link(report, closing)
    _record(
        "YEAR_CLOSE_REQUESTED",
        closing,
        actor,
        cap,
        ip,
        extra={"acknowledged": closing.acknowledged},
    )
    notify.send_to_roles(
        [Role.INTERNAL_AUDITOR],
        kind="YEAR_CLOSING",
        title=f"طلب {_label(closing)} ينتظر مراجعتك",
        link=link(year),
    )
    return closing


@transaction.atomic
def withdraw(actor: User, closing_id: int, *, ip: str | None = None) -> YearClosing:
    """المدير المالي يسحب طلباً لم يؤكَّد."""
    authority.require_financial_actor(actor)
    cap = authority.require_role(actor, Role.FINANCE_MANAGER)
    audit.lock()
    closing = _locked(closing_id)
    if closing.status not in PENDING:
        _expect(closing, ClosingStatus.PENDING_AUDITOR)
    before = _view(closing)
    closing.status = ClosingStatus.WITHDRAWN
    closing.save()
    _record("YEAR_CLOSE_WITHDRAWN", closing, actor, cap, ip, before=before)
    return closing


# ---------- المراجعة ----------


@transaction.atomic
def review(
    actor: User, closing_id: int, *, approve: bool, note: str = "", ip: str | None = None
) -> YearClosing:
    """المراجع الداخلي يراجع الطلب: يمرره إلى العميد، أو يعيده إلى المدير المالي بسببه."""
    authority.require_financial_actor(actor)
    cap = authority.require_role(actor, Role.INTERNAL_AUDITOR)
    audit.lock()
    closing = _locked(closing_id)
    _expect(closing, ClosingStatus.PENDING_AUDITOR)
    if closing.requested_by_id == actor.pk:
        raise AppError("SEGREGATION_VIOLATION", "من طلب الإقفال لا يراجعه.", status_code=403)
    before = _view(closing)
    if not approve:
        return _return(closing, actor, cap, ip, note, before, by="المراجع الداخلي")
    _require_clear(closing.fiscal_year, closing.stage)
    closing.status = ClosingStatus.PENDING_DEAN
    closing.reviewed_by, closing.reviewed_at = actor, time.now()
    closing.save()
    _record("YEAR_CLOSE_REVIEWED", closing, actor, cap, ip, before=before)
    notify.send_to_roles(
        [Role.DEAN],
        kind="YEAR_CLOSING",
        title=f"طلب {_label(closing)} ينتظر تأكيدك",
        link=link(closing.fiscal_year.year),
    )
    return closing


def _return(closing: YearClosing, actor, cap, ip, note: str, before: dict, *, by: str):
    closing.note = _note(note, what="ما يُستكمل قبل الإقفال")
    closing.status = ClosingStatus.RETURNED
    closing.decided_by, closing.decided_at = actor, time.now()
    closing.save()
    _record("YEAR_CLOSE_RETURNED", closing, actor, cap, ip, before=before)
    notify.send(
        [closing.requested_by],
        kind="YEAR_CLOSING",
        title=f"أعاد {by} طلب {_label(closing)}",
        body=closing.note,
        link=link(closing.fiscal_year.year),
    )
    return closing


# ---------- التأكيد ----------


def decide(
    actor: User, closing_id: int, *, confirm: bool, note: str = "", ip: str | None = None
) -> YearClosing:
    """العميد يؤكد فتُقفل السنة بقيودها في معاملة واحدة، أو يعيد الطلب بسببه."""
    # سنة اليوم تُنشأ قبل معاملة التأكيد إن لم ينشئها العامل بعد: إليها تنتقل السندات، وفي أول
    # يوم بعد السنة المقفلة يُرحَّل قيد إيراد العملة. قفلها يؤخذ وحده، فلا يتقاطع مع قفل الكتابة.
    fiscal_service.ensure_current_year()
    return _decide(actor, closing_id, confirm=confirm, note=note, ip=ip)


@transaction.atomic
def _decide(
    actor: User, closing_id: int, *, confirm: bool, note: str, ip: str | None
) -> YearClosing:
    authority.require_financial_actor(actor)
    cap = authority.require_role(actor, Role.DEAN)
    audit.lock()
    closing = _locked(closing_id)
    _expect(closing, ClosingStatus.PENDING_DEAN)
    if actor.pk in (closing.requested_by_id, closing.reviewed_by_id):
        raise AppError(
            "SEGREGATION_VIOLATION", "من طلب الإقفال أو راجعه لا يؤكده.", status_code=403
        )
    before = _view(closing)
    if not confirm:
        return _return(closing, actor, cap, ip, note, before, by="العميد")
    year = closing.fiscal_year
    if closing.stage == ClosingStage.SOFT:
        # سند ما زال حجزه على السنة ينتقل أولاً (القسم 15.5)، فلا يُحسب متاحها بحجز لن يُصرف فيها.
        rollover.roll_year(year)
    _require_clear(year, closing.stage)
    if closing.stage == ClosingStage.SOFT:
        posted = _soft_close(year, actor, ip)
        action = "YEAR_SOFT_CLOSED"
    else:
        posted = {}
        _final_close(year)
        action = "YEAR_CLOSED"
    closing.status = ClosingStatus.CONFIRMED
    closing.decided_by, closing.decided_at = actor, time.now()
    closing.save()
    _record(action, closing, actor, cap, ip, before=before, extra={"entries": posted})
    done = "أُقفلت مبدئياً" if closing.stage == ClosingStage.SOFT else "أُقفلت نهائياً"
    notify.send_to_roles(
        [Role.FINANCE_MANAGER, Role.INTERNAL_AUDITOR],
        kind="YEAR_CLOSING",
        title=f"{done} سنة {year.year}",
        link=link(year.year),
    )
    return closing


def _soft_close(year: FiscalYear, actor: User, ip: str | None) -> dict:
    """القسم 15.2: القيود الثلاثة ثم الحالة، في معاملة التأكيد.

    الحالة آخراً: القيود تُرحَّل والسنة مفتوحة، فلا يحسبها المحرك قيوداً تستدعي إقفالاً تكميلياً.
    """
    made = {
        "closing": entries.close_results(year, actor, ip=ip),
        "reserve": entries.release_reserve(year, actor, ip=ip),
        "fc_recognition": entries.recognize_fc(year, actor, ip=ip),
    }
    year.status = YearStatus.SOFT_CLOSED
    year.save(update_fields=["status", "updated_at"])
    return {name: entry.number if entry is not None else None for name, entry in made.items()}


def _final_close(year: FiscalYear) -> None:
    """القسم 15.3: لا رجعة. فترات السنة تُقفل معها، وما بقي من حجز عليها يتحرر: لن يُرحَّل فيها."""
    year.status = YearStatus.CLOSED
    year.save(update_fields=["status", "updated_at"])
    Period.objects.filter(fiscal_year=year).exclude(status=PeriodStatus.CLOSED).update(
        status=PeriodStatus.CLOSED, updated_at=time.now()
    )
    Commitment.objects.filter(fiscal_year=year, status__in=_HELD).update(
        status=CommitmentStatus.RELEASED,
        release_reason=f"أُقفلت سنة {year.year} نهائياً.",
        updated_at=time.now(),
    )
