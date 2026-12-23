"""انتقال السندات إلى السنة الجديدة (القسم 15.5، R39، D41).

مهمة أول يوم تمر على كل سند لم يُرحَّل وله حجز قائم على سنة انتهت، ولا تكتفي بحالة `READY_TO_PAY`.
تُعاد دون ضرر: سند انتقل حجزه لا تراه ثانية.

لا تنطبق على سند أُدخل متأخراً (سنته سنة صرفه الفعلي، القسم 8.5)، ولا على سند تاريخ قيده يكتبه
مُعدّه (قبض، عمولة، قيد يدوي): سنة موازنته سنة ذلك التاريخ ولا تتغير بمرور الأيام.

- سند عادي في `READY_TO_PAY`: يتحرر حجزه. إن تغيّر توزيعه أو صافي مستفيد أو تكلفة الكلية بخريطة
  السنة الجديدة وقواعدها تبدأ له نسخة من المدير المالي، وإلا يعود إلى المراجع على نسخته.
- تسوية عهدة لها حجز `POST_FACT`: ينتقل حجزها بتوزيع السنة الجديدة في المعاملة نفسها. ثم إن كان
  المراجع قد وافق عليها يُحسم مسارها كالسند العادي، وإلا تكمل من محطتها.
- سنة جديدة بلا موازنة معتمدة: حجز التسوية `PENDING_BUDGET`، ومسارها يُحسم عند اعتماد الموازنة.
"""

import logging

from django.db import transaction

from accounts import fiscal_service
from accounts.models import FiscalYear
from budgets import control, hooks, mapping
from budgets.models import Commitment, CommitmentKind, CommitmentStatus
from core import audit, jobs, time
from core.errors import AppError
from vouchers import budget, calc, ports, services
from vouchers.drafts import Draft
from vouchers.models import Voucher, VoucherStatus
from workflow import engine
from workflow.paths import Station

log = logging.getLogger("vouchers.rollover")

_HELD = (CommitmentStatus.ACTIVE, CommitmentStatus.PENDING_BUDGET)


class Outcome:
    NEW_VERSION = "NEW_VERSION"
    RECHECK = "RECHECK"
    STAYS = "STAYS"
    WAITS_BUDGET = "WAITS_BUDGET"
    RELEASED = "RELEASED"


def _stale(today, year: FiscalYear | None = None):
    """حجوزات قائمة على سنة انتهت، لسندات تنطبق عليها R39."""
    rows = Commitment.objects.filter(status__in=_HELD, fiscal_year__end_date__lt=today)
    if year is not None:
        rows = rows.filter(fiscal_year=year)
    return rows.filter(voucher__late_entry=False).exclude(
        voucher__type__in=budget.DATED_BY_PREPARER
    )


def _distribution_changed(voucher: Voucher, found: budget.Effect) -> bool:
    step = services._budget_step(voucher)
    approved = budget.amounts_of(step.budget_distribution) if step is not None else None
    if approved is None:
        return bool(found.amounts)
    return approved != found.amounts


def _resolve(voucher: Voucher, today) -> str:
    """الخطوات 3 إلى 5: ما وافق عليه المراجع يعود إليه، بنسخته أو بنسخة جديدة إن تغيّر أثره."""
    if voucher.status != VoucherStatus.READY_TO_PAY:
        return Outcome.STAYS
    draft = Draft.from_voucher(voucher)
    # بقواعد الاستقطاع السارية وخريطة موازنة السنة الجديدة، كما ستُحسب عند الصرف.
    computed = calc.compute(draft, on_date=today)
    found = budget.effect(draft, computed.entry, today)
    snapshot = services.current_snapshot(voucher)
    if services._differs(computed, snapshot) or _distribution_changed(voucher, found):
        start = services.reopen_version(
            voucher, draft, computed, today, reason="تغيّرت السنة المالية، وفُتحت نسخة جديدة."
        )
        engine.notify_arrival(
            voucher,
            start,
            title=f"تغيّر أثر {services._title(voucher)} بانتقاله إلى السنة الجديدة ويلزم اعتماده",
        )
        return Outcome.NEW_VERSION
    voucher.status = VoucherStatus.IN_APPROVAL
    voucher.current_station = Station.INTERNAL_AUDITOR
    voucher.arrived_at = time.now()
    voucher.save()
    engine.notify_arrival(
        voucher,
        Station.INTERNAL_AUDITOR,
        title=f"انتهت السنة قبل صرف {services._title(voucher)}: أعد فحصه على موازنة السنة الجديدة",
    )
    return Outcome.RECHECK


@transaction.atomic
def roll(voucher_id: int, year: FiscalYear | None = None) -> str | None:
    """ينقل سنداً واحداً إلى سنة اليوم. يعيد ما جرى له، أو None إن لم يكن له ما يُنقل."""
    audit.lock()
    voucher = services._locked(voucher_id)
    today = time.today()
    current = control.year_of(today)
    stale = list(
        _stale(today, year)
        .select_for_update(of=("self",))
        .select_related("fiscal_year")
        .filter(voucher=voucher)
    )
    if not stale or current is None:
        return None
    before = services._audit_view(voucher)
    moved_from = sorted({row.fiscal_year.year for row in stale})
    carried = any(row.kind == CommitmentKind.POST_FACT for row in stale)
    reason = f"انتهت سنة الحجز، وانتقل السند إلى سنة {current.year}."
    if carried:
        # حجز ما خرج ماله لا يسقط: يُنشأ على السنة الجديدة بتوزيعها قبل أن يتحرر القديم.
        draft = Draft.from_voucher(voucher)
        computed = calc.compute(draft, on_date=today, generated=ports.stored_lines(draft, voucher))
        found = budget.effect(draft, computed.entry, today)
        control.replace_post_fact(voucher, current, found.amounts)
    Commitment.objects.filter(pk__in=[row.pk for row in stale], status__in=_HELD).update(
        status=CommitmentStatus.RELEASED, release_reason=reason, updated_at=time.now()
    )
    if carried and mapping.approved_budget(current) is None:
        # R45: مسارها يُحسم عند اعتماد موازنة السنة الجديدة، في معاملة الاعتماد نفسها.
        outcome = Outcome.WAITS_BUDGET
    elif voucher.status == VoucherStatus.READY_TO_PAY:
        outcome = _resolve(voucher, today)
    else:
        outcome = Outcome.STAYS if carried else Outcome.RELEASED
    audit.record(
        action="VOUCHER_YEAR_ROLLED",
        object_type="Voucher",
        object_id=voucher.pk,
        before=before,
        after={
            **services._audit_view(voucher),
            "from_years": moved_from,
            "to_year": current.year,
            "outcome": outcome,
        },
    )
    return outcome


def roll_year(year: FiscalYear) -> int:
    """كل سند ما زال حجزه على هذه السنة. يستدعيها الإقفال المبدئي قبل فحص شروطه."""
    ids = sorted(set(_stale(time.today(), year).values_list("voucher_id", flat=True)))
    for voucher_id in ids:
        roll(voucher_id, year)
    return len(ids)


@jobs.daily
def roll_over() -> int:
    """مهمة أول يوم في السنة الجديدة. سند تعذّر نقله لا يوقف غيره، ويُعاد في اليوم التالي."""
    # السنة الجديدة أولاً، أياً كان ترتيب المهام اليومية: إليها تنتقل الحجوزات.
    fiscal_service.ensure_current_year()
    ids = sorted(set(_stale(time.today()).values_list("voucher_id", flat=True)))
    done = 0
    for voucher_id in ids:
        try:
            done += roll(voucher_id) is not None
        except AppError as error:
            log.warning(
                "voucher %s not rolled: %s",
                voucher_id,
                error.message,
                extra={"error_code": error.app_code},
            )
    return done


@hooks.on_budget_approved
def _activate_pending(budget_row) -> None:
    """القسم 15.5: حجز انتظر موازنة سنته يُعاد توزيعه بخريطتها المعتمدة ويصير نشطاً، قبل أي سند
    آخر. وعندها يُحسم مسار التسوية التي وافق عليها المراجع على السنة المنتهية."""
    year = budget_row.fiscal_year
    pending = Commitment.objects.select_for_update().filter(
        fiscal_year=year, status=CommitmentStatus.PENDING_BUDGET
    )
    waiting = sorted({row.voucher_id for row in pending})
    pending.update(
        status=CommitmentStatus.RELEASED,
        release_reason="أُعيد توزيعه بخريطة الموازنة المعتمدة.",
        updated_at=time.now(),
    )
    today = time.today()
    current = control.year_of(today)
    for voucher_id in waiting:
        voucher = services._locked(voucher_id)
        draft = Draft.from_voucher(voucher)
        on_date = year.start_date
        computed = calc.compute(
            draft, on_date=on_date, generated=ports.stored_lines(draft, voucher)
        )
        found = budget.effect(draft, computed.entry, on_date)
        control.replace_post_fact(voucher, year, found.amounts)
        if current is None or current.pk != year.pk:
            continue
        before = services._audit_view(voucher)
        outcome = _resolve(voucher, today)
        if outcome != Outcome.STAYS:
            audit.record(
                action="VOUCHER_YEAR_ROLLED",
                object_type="Voucher",
                object_id=voucher.pk,
                before=before,
                after={
                    **services._audit_view(voucher),
                    "from_years": [],
                    "to_year": year.year,
                    "outcome": outcome,
                },
            )
