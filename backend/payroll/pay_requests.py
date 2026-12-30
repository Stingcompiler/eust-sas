"""من الدرجة إلى المرتب (السؤالان 293 و294، R30): معدّ الرواتب يرسل، والمدير المالي يعتمد أو يُرجع.

المرتب ما تحسبه `entitlement` من الدرجة والوظيفة والحالة الاجتماعية، بلا استثناء لشخص. الطلب يحمل ما
كان وما يصير لكل موظف، والمدير المالي يعتمد ما رآه: إن تغيّرت الدرجة أو مبالغها بعد الإرسال يُرفض الاعتماد حتى يُرسل من جديد. وباعتماده يُكتب
`StructureChange` بمرفقه، فيدخل الكشف من أول شهر سريانه.
"""

import datetime
from dataclasses import dataclass
from decimal import Decimal

from django.db import transaction
from django.db.models import Q, TextChoices

from core import attachments, audit, authority, notify, time
from core.errors import AppError
from core.models import User
from core.roles import Role
from payroll import entitlement, months, staff
from payroll.models import (
    Employee,
    PayRequest,
    PayRequestLine,
    PayRequestStatus,
    SalaryComponent,
    ScaleDecision,
    StructureChange,
)
from payroll.sources import ZERO

LINK = "/payroll/employees/"


class PayState(TextChoices):
    """أين مرتب الموظف من درجته."""

    UNGRADED = "UNGRADED", "غير مصنَّف"
    EMPTY = "EMPTY", "لا راتب معتمد لدرجته"
    PENDING = "PENDING", "بانتظار المدير المالي"
    DIFFERS = "DIFFERS", "لم يُرسل للاعتماد"
    MATCHED = "MATCHED", "كما في درجته"


@dataclass(frozen=True)
class Part:
    """مكوّن له مبلغ عند الموظف أو في درجته، ولو لم يتغير."""

    component: SalaryComponent
    before: Decimal
    after: Decimal


@dataclass(frozen=True)
class Standing:
    employee: Employee
    state: str
    # فارغة لمن لا درجة له أو درجته بلا مبالغ.
    parts: tuple[Part, ...] = ()

    @property
    def changes(self) -> list[Part]:
        return [part for part in self.parts if part.before != part.after]


def _field(code: str, field: str, message: str, status: int = 400) -> AppError:
    return AppError(code, message, fields={field: [message]}, status_code=status)


def standings(employees) -> list[Standing]:
    """موقف كل موظف. السطر المفتوح آخر ما اعتُمد له، ولو لم يحن شهره."""
    employees = list(employees)
    ids = [employee.pk for employee in employees]
    components = list(SalaryComponent.objects.all())
    current = staff.open_amounts(ids)
    target = entitlement.targets(employees)
    waiting = set(
        PayRequestLine.objects.filter(
            request__status=PayRequestStatus.PENDING, employee__in=ids
        ).values_list("employee_id", flat=True)
    )
    found = []
    for employee in employees:
        own, wanted = current.get(employee.pk, {}), target.get(employee.pk, {})
        parts = tuple(
            Part(c, own.get(c.pk, ZERO), wanted.get(c.pk, ZERO))
            for c in components
            if wanted and (c.pk in own or c.pk in wanted)
        )
        differs = any(part.before != part.after for part in parts)
        if employee.pk in waiting:
            state = PayState.PENDING
        elif employee.grade_id is None:
            state = PayState.UNGRADED
        elif not wanted:
            state = PayState.EMPTY
        else:
            state = PayState.DIFFERS if differs else PayState.MATCHED
        found.append(Standing(employee=employee, state=state, parts=parts))
    return found


def _audit(action: str, request: PayRequest, actor, cap, ip, **extra) -> None:
    audit.record(
        action=action,
        object_type="PayRequest",
        object_id=request.pk,
        after={
            "decision_ref": request.decision_ref,
            "effective_from": request.effective_from.isoformat(),
            "status": request.status,
            **extra,
        },
        user=actor,
        acting_for=cap.acting_for,
        ip=ip,
    )


def _recorded(lines) -> list[dict]:
    return [
        {
            "employee": line.employee_id,
            "grade": line.grade_id,
            "component": line.component.code,
            "before": f"{line.before:.2f}",
            "after": f"{line.after:.2f}",
        }
        for line in lines
        if line.before != line.after
    ]


def _refuse_before_the_scale(people: list[Employee], start: datetime.date) -> None:
    """مبالغ الدرجة المعتمدة قد تسري من شهر لاحق: لا يأخذها اسم قبل شهرها."""
    later = (
        ScaleDecision.objects.filter(
            Q(lines__grade__in={row.grade_id for row in people})
            | Q(lines__admin_position__in={row.admin_position_id for row in people} - {None})
            | Q(cash_substitute__isnull=False),
            status=PayRequestStatus.APPROVED,
            effective_from__gt=start,
        )
        .order_by("-effective_from")
        .first()
    )
    if later is not None:
        month = months.label(months.of(later.effective_from))
        message = f"مبالغ الدرجات المعتمدة تسري من {month}. اختر هذا الشهر أو ما بعده."
        raise _field("SCALE_STARTS_LATER", "effective_from", message, 409)


@transaction.atomic
def submit(
    actor: User,
    *,
    employees: list[int],
    effective_from: datetime.date,
    decision_ref: str,
    attachment_id: int | None,
    note: str = "",
    ip: str | None = None,
) -> PayRequest:
    cap = authority.require_role(actor, Role.PAYROLL_CLERK)
    decision_ref = " ".join(decision_ref.split())
    if not decision_ref:
        raise _field("DECISION_REQUIRED", "decision_ref", "اكتب مرجع القرار.")
    staff.require_first_of_open_month(effective_from)
    if not employees:
        raise _field("EMPLOYEES_REQUIRED", "employees", "اختر اسماً واحداً على الأقل.")
    audit.lock()
    wanted = set(employees)
    people = list(
        Employee.objects.select_related("payee", "grade", "admin_position").filter(
            pk__in=wanted, is_active=True
        )
    )
    if len(people) != len(wanted):
        raise _field("EMPLOYEE_INVALID", "employees", "في الأسماء من هو غير موجود أو معطَّل.")
    rows = standings(people)
    for row in rows:
        if row.state != PayState.DIFFERS:
            label = PayState(row.state).label
            message = f"{row.employee.name}: {label}، فلا يُرسل للاعتماد."
            raise _field("PAY_NOT_SENDABLE", "employees", message, 409)
    _refuse_before_the_scale(people, effective_from)
    changed = [
        staff.NewLine(row.employee, part.component, part.before, part.after)
        for row in rows
        for part in row.changes
    ]
    staff.refuse_later_change(changed, effective_from)
    attachment = attachments.claim(attachment_id, actor, required=True, what="القرار")
    request = PayRequest.objects.create(
        decision_ref=decision_ref,
        attachment=attachment,
        effective_from=effective_from,
        note=" ".join(note.split()),
        created_by=actor,
    )
    attachments.link(attachment, request)
    lines = PayRequestLine.objects.bulk_create(
        PayRequestLine(
            request=request,
            employee=row.employee,
            grade_id=row.employee.grade_id,
            component=part.component,
            before=part.before,
            after=part.after,
        )
        for row in rows
        for part in row.parts
    )
    _audit("PAY_REQUESTED", request, actor, cap, ip, lines=_recorded(lines))
    notify.send_to_roles(
        [Role.FINANCE_MANAGER],
        kind="PAY_REQUESTED",
        title="مرتبات أسماء تنتظر اعتمادك",
        body=f"قرار {decision_ref}، من {months.label(months.of(effective_from))}",
        link=LINK,
    )
    return request


def is_current(request: PayRequest) -> bool:
    """ما في الطلب هو ما تقوله الدرجات والهيكل الآن، وأصحابه نشطون."""
    lines = list(request.lines.all())
    saved = {(r.employee_id, r.grade_id, r.component_id): (r.before, r.after) for r in lines}
    people = Employee.objects.select_related("payee", "grade", "admin_position").filter(
        pk__in={line.employee_id for line in lines}, is_active=True
    )
    now = {
        (row.employee.pk, row.employee.grade_id, part.component.pk): (part.before, part.after)
        for row in standings(people)
        for part in row.parts
    }
    return saved == now


def _pending(request_id: int) -> PayRequest:
    request = (
        PayRequest.objects.select_for_update(of=("self",))
        .select_related("attachment", "created_by")
        .filter(pk=request_id)
        .first()
    )
    if request is None:
        raise AppError("NOT_FOUND", "الطلب غير موجود.", status_code=404)
    if request.status != PayRequestStatus.PENDING:
        raise AppError(
            "PAY_REQUEST_DECIDED",
            f"الطلب «{request.get_status_display()}» من قبل.",
            status_code=409,
        )
    return request


def _close(request: PayRequest, status: str, actor: User, *, reason: str = "") -> None:
    request.status, request.reason = status, reason
    request.decided_by, request.decided_at = actor, time.now()
    request.save(update_fields=["status", "reason", "decided_by", "decided_at", "change"])


def _tell(request: PayRequest, title: str, body: str) -> None:
    notify.send([request.created_by], kind="PAY_DECIDED", title=title, body=body, link=LINK)


@transaction.atomic
def approve(actor: User, request_id: int, *, ip: str | None = None) -> StructureChange:
    """R30: لا يتغير مرتب إلا هنا، بيد المدير المالي وبمرفق."""
    cap = authority.require_role(actor, Role.FINANCE_MANAGER)
    audit.lock()
    request = _pending(request_id)
    if request.created_by_id == actor.pk:
        raise AppError("SELF_APPROVAL", "لا يعتمد الطلب من أرسله.", status_code=403)
    if not is_current(request):
        raise AppError(
            "PAY_REQUEST_STALE",
            "تغيّرت درجة أو مبالغها أو مرتب أحد الأسماء بعد الإرسال. أرجع الطلب ليُرسل من جديد.",
            status_code=409,
        )
    staff.require_first_of_open_month(request.effective_from)
    change = StructureChange.objects.create(
        decision_ref=request.decision_ref,
        attachment=request.attachment,
        effective_from=request.effective_from,
        note=request.note,
        created_by=actor,
    )
    lines = list(request.lines.select_related("employee__payee", "component"))
    staff.write_lines(
        change, [staff.NewLine(x.employee, x.component, x.before, x.after) for x in lines]
    )
    request.change = change
    _close(request, PayRequestStatus.APPROVED, actor)
    audit.record(
        action="STRUCTURE_CHANGED",
        object_type="StructureChange",
        object_id=change.pk,
        after={
            "decision_ref": change.decision_ref,
            "effective_from": change.effective_from.isoformat(),
            "attachment": change.attachment_id,
            "request": request.pk,
            "prepared_by": request.created_by_id,
            "lines": _recorded(lines),
        },
        user=actor,
        acting_for=cap.acting_for,
        ip=ip,
    )
    _tell(request, "اعتمد المدير المالي المرتبات", f"قرار {request.decision_ref}")
    return change


@transaction.atomic
def send_back(actor: User, request_id: int, reason: str, *, ip: str | None = None) -> PayRequest:
    cap = authority.require_role(actor, Role.FINANCE_MANAGER)
    reason = " ".join(reason.split())
    if not reason:
        raise _field("RETURN_REASON_REQUIRED", "reason", "اكتب سبب الإرجاع.")
    audit.lock()
    request = _pending(request_id)
    _close(request, PayRequestStatus.RETURNED, actor, reason=reason)
    _audit("PAY_REQUEST_RETURNED", request, actor, cap, ip, reason=reason)
    _tell(request, "أرجع المدير المالي طلب المرتبات", reason)
    return request


@transaction.atomic
def withdraw(actor: User, request_id: int, *, ip: str | None = None) -> PayRequest:
    """يسحبه معدّ الرواتب قبل أن يبت فيه المدير المالي، ليصحح درجة أو يغيّر الشهر."""
    cap = authority.require_role(actor, Role.PAYROLL_CLERK)
    audit.lock()
    request = _pending(request_id)
    _close(request, PayRequestStatus.WITHDRAWN, actor)
    _audit("PAY_REQUEST_WITHDRAWN", request, actor, cap, ip)
    return request


def shown():
    """ما ينتظر المدير المالي، ومعه آخر طلب إن أُرجع: يبقى سببه ظاهراً حتى يُرسل غيره."""
    rows = PayRequest.objects.select_related("attachment", "created_by", "decided_by")
    found = list(rows.filter(status=PayRequestStatus.PENDING))
    last = rows.first()
    if last is not None and last.status == PayRequestStatus.RETURNED:
        found.insert(0, last)
    return found
