"""الهيكل الراتبي بالدرجات (السؤال 295، R30): مبلغ كل بند لكل درجة، بلا أسماء.

الدرجات تُنشأ أولاً (`grades`) بلا مبلغ. ثم يكتب معدّ الرواتب هنا الراتب الأساسي والعلاوات ويرسلها
بقرار مرفق، ويعتمدها المدير المالي أو يُرجعها. باعتماده تسري على من مرتبه معتمد على الدرجة من شهرها.
والبدلات بقرار المدير المالي (`allowances`)، ويُسجَّل قراره هنا معها ليُقرأ تاريخ الهيكل في موضع واحد.
"""

import datetime
import hashlib
import json
from decimal import Decimal

from django.db import transaction

from core import attachments, audit, authority, notify, time
from core.errors import AppError
from core.models import User
from core.roles import Role
from payroll import entitlement, months, staff
from payroll.entitlement import Effect, Scale
from payroll.models import (
    AdminPosition,
    AmountSource,
    ComponentKind,
    Employee,
    Grade,
    GradeAmount,
    PayRequest,
    PayRequestStatus,
    SalaryComponent,
    ScaleDecision,
    ScaleKind,
    ScaleLine,
    StructureChange,
)
from payroll.sources import ZERO

LINK = "/payroll/structure/"


def _field(code: str, field: str, message: str, status: int = 400) -> AppError:
    return AppError(code, message, fields={field: [message]}, status_code=status)


# ---------- الهيكل المعتمد ----------


def snapshot(scale: Scale, *, allowances: bool) -> dict:
    """مبالغ البدلات وحدها، أو الراتب الأساسي والعلاوات وحدها. نصوص لسجل التدقيق وللبصمة."""
    kinds = dict(SalaryComponent.objects.values_list("pk", "kind"))
    part = {
        "grades": {
            f"{grade}:{component}": f"{amount:.2f}"
            for (grade, component), amount in sorted(scale.amounts.items())
            if (kinds[component] == ComponentKind.ALLOWANCE) == allowances
        }
    }
    if allowances:
        part["positions"] = {str(k): f"{v:.2f}" for k, v in sorted(scale.positions.items())}
        part["cash_substitute"] = scale.cash
    return part


def version(*, allowances: bool) -> str:
    """بصمة ما يُعدَّل: تغيير بُني على مبالغ قديمة يُرفض."""
    part = snapshot(entitlement.current_scale(), allowances=allowances)
    return hashlib.sha256(json.dumps(part, sort_keys=True).encode()).hexdigest()


def read_amounts(rows: list[dict], *, allowances: bool) -> dict[tuple[int, int], Decimal]:
    """مبالغ مكتوبة لدرجات. البدلات من شاشتها، وغيرها من الهيكل: كلٌّ لصاحبه."""
    grades = set(Grade.objects.values_list("pk", flat=True))
    items = SalaryComponent.objects.in_bulk()
    found = {}
    for no, row in enumerate(rows, start=1):
        item = items.get(row["component"])
        if row["grade"] not in grades:
            raise _field("GRADE_INVALID", f"grades.{no}", "الدرجة غير موجودة.")
        if (
            item is None
            or not item.is_active
            or item.amount_source != AmountSource.GRADE
            or (item.kind == ComponentKind.ALLOWANCE) != allowances
        ):
            own = "بدلاً مفعَّلاً" if allowances else "من بنود الراتب الأساسي والعلاوات المفعَّلة"
            raise _field("ITEM_INVALID", f"grades.{no}", f"البند ليس {own}.")
        if row["amount"] < 0:
            raise _field("AMOUNT_INVALID", f"grades.{no}", "المبلغ لا يكون سالباً.")
        found[row["grade"], item.pk] = row["amount"]
    if len(found) != len(rows):
        raise _field("AMOUNT_DUPLICATE", "grades", "المبلغ مكرر.")
    return found


def store(old: Scale, new: Scale) -> None:
    """يكتب ما اختلف وحده."""
    for key in old.amounts.keys() | new.amounts.keys():
        before, after = old.amounts.get(key), new.amounts.get(key)
        if before == after:
            continue
        rows = GradeAmount.objects.filter(grade_id=key[0], component_id=key[1])
        if after is None:
            rows.delete()
        elif before is None:
            GradeAmount.objects.create(grade_id=key[0], component_id=key[1], amount=after)
        else:
            rows.update(amount=after)
    for pk, amount in new.positions.items():
        if old.positions.get(pk) != amount:
            AdminPosition.objects.filter(pk=pk).update(amount=amount)
    if old.cash != new.cash:
        SalaryComponent.objects.filter(amount_source=AmountSource.CASH).update(is_active=new.cash)


def add_lines(decision: ScaleDecision, old: Scale, new: Scale) -> None:
    """ما كان وما صار لكل درجة ووظيفة في القرار."""
    lines = [
        ScaleLine(
            decision=decision,
            grade_id=grade,
            component_id=component,
            before=old.amounts.get((grade, component), ZERO),
            after=new.amounts.get((grade, component), ZERO),
        )
        for grade, component in sorted(old.amounts.keys() | new.amounts.keys())
        if old.amounts.get((grade, component)) != new.amounts.get((grade, component))
    ]
    if old.positions != new.positions:
        burden = SalaryComponent.objects.get(amount_source=AmountSource.POSITION)
        lines += [
            ScaleLine(
                decision=decision,
                admin_position_id=pk,
                component=burden,
                before=old.positions.get(pk, ZERO),
                after=amount,
            )
            for pk, amount in sorted(new.positions.items())
            if old.positions.get(pk, ZERO) != amount
        ]
    ScaleLine.objects.bulk_create(lines)


def refuse_while_names_wait() -> None:
    """مرتبات أسماء أُرسلت بالمبالغ الحالية: يُبت فيها قبل أن تتغير تحتها."""
    if PayRequest.objects.filter(status=PayRequestStatus.PENDING).exists():
        raise AppError(
            "PAY_REQUEST_WAITING",
            "طلب مرتبات أسماء ينتظر اعتمادك بالمبالغ الحالية. اعتمده أو أرجعه من شاشة العاملين أولاً.",
            status_code=409,
        )


# ---------- الطلب واعتماده ----------


def _edited(rows: list[dict]) -> tuple[Scale, Scale]:
    old = entitlement.current_scale()
    new = old.changed(read_amounts(rows, allowances=False))
    if new == old:
        raise AppError("SCALE_UNCHANGED", "لم يتغير مبلغ عن المعتمد. لا شيء يُرسل.")
    basics = set(
        SalaryComponent.objects.filter(kind=ComponentKind.BASIC).values_list("pk", flat=True)
    )
    paid = {grade for grade, component in new.amounts if component in basics}
    held = set(
        Employee.objects.filter(is_active=True, grade__isnull=False).values_list(
            "grade_id", flat=True
        )
    )
    touched = {row["grade"] for row in rows}
    # علاوة بلا راتب أساسي لا تُصرف، ودرجة عليها أسماء لا تُفرَّغ.
    used = held | {grade for grade, _ in new.amounts}
    empty = Grade.objects.filter(pk__in=(touched & used) - paid).first()
    if empty is not None:
        raise _field("BASIC_REQUIRED", "grades", f"اكتب الراتب الأساسي للدرجة «{empty.name}».")
    return old, new


def preview(actor: User, *, grades: list[dict]) -> Effect:
    """أثر المبالغ قبل إرسالها. لا يُحفظ شيء."""
    authority.require_role(actor, Role.PAYROLL_CLERK)
    return entitlement.effect(*_edited(grades))


def _audit(action: str, decision: ScaleDecision, actor, cap, ip, **extra) -> None:
    audit.record(
        action=action,
        object_type="ScaleDecision",
        object_id=decision.pk,
        after={
            "decision_ref": decision.decision_ref,
            "effective_from": decision.effective_from.isoformat(),
            "status": decision.status,
            **extra,
        },
        user=actor,
        acting_for=cap.acting_for,
        ip=ip,
    )


def _recorded(decision: ScaleDecision) -> list[dict]:
    return [
        {
            "grade": line.grade_id,
            "component": line.component.code,
            "before": f"{line.before:.2f}",
            "after": f"{line.after:.2f}",
        }
        for line in decision.lines.select_related("component")
    ]


@transaction.atomic
def submit(
    actor: User,
    *,
    grades: list[dict],
    effective_from: datetime.date,
    decision_ref: str,
    attachment_id: int | None,
    seen: str,
    note: str = "",
    ip: str | None = None,
) -> ScaleDecision:
    cap = authority.require_role(actor, Role.PAYROLL_CLERK)
    decision_ref = " ".join(decision_ref.split())
    if not decision_ref:
        raise _field("DECISION_REQUIRED", "decision_ref", "اكتب رقم القرار.")
    staff.require_first_of_open_month(effective_from)
    audit.lock()
    if seen != version(allowances=False):
        raise AppError(
            "SCALE_CHANGED_SINCE",
            "تغيّر الهيكل بعد فتح الشاشة. راجع مبالغه الأخيرة ثم أعد التعديل.",
            status_code=409,
        )
    if ScaleDecision.objects.filter(status=PayRequestStatus.PENDING).exists():
        raise AppError(
            "SCALE_REQUEST_WAITING",
            "طلب هيكل ينتظر المدير المالي. اسحبه أو انتظر البت فيه.",
            status_code=409,
        )
    old, new = _edited(grades)
    staff.refuse_later_change(entitlement.effect(old, new).lines, effective_from)
    attachment = attachments.claim(attachment_id, actor, required=True, what="القرار")
    decision = ScaleDecision.objects.create(
        kind=ScaleKind.PAY,
        decision_ref=decision_ref,
        attachment=attachment,
        effective_from=effective_from,
        note=" ".join(note.split()),
        created_by=actor,
    )
    attachments.link(attachment, decision)
    add_lines(decision, old, new)
    _audit("SCALE_REQUESTED", decision, actor, cap, ip, lines=_recorded(decision))
    notify.send_to_roles(
        [Role.FINANCE_MANAGER],
        kind="SCALE_REQUESTED",
        title="هيكل راتبي ينتظر اعتمادك",
        body=f"قرار {decision_ref}، من {months.label(months.of(effective_from))}",
        link=LINK,
    )
    return decision


def proposed(decision: ScaleDecision, old: Scale) -> Scale:
    return old.changed({(x.grade_id, x.component_id): x.after for x in decision.lines.all()})


def is_current(decision: ScaleDecision, old: Scale) -> bool:
    """المعتمد الآن هو ما بُني عليه الطلب، وبنوده ما زالت مفعَّلة."""
    return all(
        line.component.is_active
        and old.amounts.get((line.grade_id, line.component_id), ZERO) == line.before
        for line in decision.lines.all()
    )


def _pending(decision_id: int) -> ScaleDecision:
    decision = (
        ScaleDecision.objects.select_for_update(of=("self",))
        .select_related("attachment", "created_by")
        .filter(pk=decision_id)
        .first()
    )
    if decision is None:
        raise AppError("NOT_FOUND", "الطلب غير موجود.", status_code=404)
    if decision.status != PayRequestStatus.PENDING:
        raise AppError(
            "SCALE_REQUEST_DECIDED",
            f"الطلب «{decision.get_status_display()}» من قبل.",
            status_code=409,
        )
    return decision


def _close(decision: ScaleDecision, status: str, actor: User, *, reason: str = "") -> None:
    decision.status, decision.reason = status, reason
    decision.decided_by, decision.decided_at = actor, time.now()
    decision.save(update_fields=["status", "reason", "decided_by", "decided_at", "change"])


def _tell(decision: ScaleDecision, title: str, body: str) -> None:
    notify.send([decision.created_by], kind="SCALE_DECIDED", title=title, body=body, link=LINK)


@transaction.atomic
def approve(actor: User, decision_id: int, *, ip: str | None = None) -> ScaleDecision:
    cap = authority.require_role(actor, Role.FINANCE_MANAGER)
    audit.lock()
    decision = _pending(decision_id)
    if decision.created_by_id == actor.pk:
        raise AppError("SELF_APPROVAL", "لا يعتمد الطلب من أرسله.", status_code=403)
    old = entitlement.current_scale()
    if not is_current(decision, old):
        raise AppError(
            "SCALE_REQUEST_STALE",
            "تغيّر الهيكل بعد الإرسال. أرجع الطلب ليُرسل من جديد.",
            status_code=409,
        )
    staff.require_first_of_open_month(decision.effective_from)
    refuse_while_names_wait()
    new = proposed(decision, old)
    effect = entitlement.effect(old, new)
    store(old, new)
    decision.change = StructureChange.objects.create(
        decision_ref=decision.decision_ref,
        attachment=decision.attachment,
        effective_from=decision.effective_from,
        note=decision.note,
        created_by=actor,
    )
    staff.write_lines(decision.change, effect.lines)
    _close(decision, PayRequestStatus.APPROVED, actor)
    _audit(
        "SCALE_APPROVED",
        decision,
        actor,
        cap,
        ip,
        attachment=decision.attachment_id,
        prepared_by=decision.created_by_id,
        employees=effect.employees,
        difference=f"{effect.difference:.2f}",
        lines=_recorded(decision),
    )
    _tell(decision, "اعتمد المدير المالي الهيكل الراتبي", f"قرار {decision.decision_ref}")
    return decision


@transaction.atomic
def send_back(
    actor: User, decision_id: int, reason: str, *, ip: str | None = None
) -> ScaleDecision:
    cap = authority.require_role(actor, Role.FINANCE_MANAGER)
    reason = " ".join(reason.split())
    if not reason:
        raise _field("RETURN_REASON_REQUIRED", "reason", "اكتب سبب الإرجاع.")
    audit.lock()
    decision = _pending(decision_id)
    _close(decision, PayRequestStatus.RETURNED, actor, reason=reason)
    _audit("SCALE_REQUEST_RETURNED", decision, actor, cap, ip, reason=reason)
    _tell(decision, "أرجع المدير المالي الهيكل الراتبي", reason)
    return decision


@transaction.atomic
def withdraw(actor: User, decision_id: int, *, ip: str | None = None) -> ScaleDecision:
    """يسحبه معدّ الرواتب قبل أن يبت فيه المدير المالي، ليصحح مبلغاً أو يغيّر الشهر."""
    cap = authority.require_role(actor, Role.PAYROLL_CLERK)
    audit.lock()
    decision = _pending(decision_id)
    _close(decision, PayRequestStatus.WITHDRAWN, actor)
    _audit("SCALE_REQUEST_WITHDRAWN", decision, actor, cap, ip)
    return decision


# ---------- القراءة ----------


def _decisions():
    return ScaleDecision.objects.select_related(
        "attachment", "created_by", "decided_by", "change"
    ).prefetch_related("lines__grade", "lines__admin_position", "lines__component")


def shown() -> ScaleDecision | None:
    """الطلب الذي ينتظر، أو الأخير إن أُرجع أو سُحب: منه يبدأ معدّ الرواتب تصحيحه، ولا يكتبه من أوله."""
    last = _decisions().filter(kind=ScaleKind.PAY).first()
    return last if last is not None and last.status != PayRequestStatus.APPROVED else None


def history():
    """ما اعتُمد: الهيكل وقرارات البدلات."""
    return _decisions().filter(status=PayRequestStatus.APPROVED)
