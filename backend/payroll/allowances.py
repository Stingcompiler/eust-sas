"""بنود المرتب والوظائف الإدارية ومبالغ البدلات (السؤال 294): للمدير المالي وحده.

البدلات مرنة: قراره المرفق يغيّر مبالغها لكل درجة ووظيفة، ويسري من أول شهر لم يُصرف على من بدله كما
في درجته، دون طلب. والراتب الأساسي ليس منها: يعدّه معدّ الرواتب ويعتمده المدير المالي (`pay_requests`).
كل قرار يظهر في تغييرات الهيكل لمن يعتمد الكشف بعده، ويُخطَر به العميد والوكيل والمراجع الداخلي.
"""

import datetime
import hashlib
import json
from dataclasses import dataclass
from decimal import Decimal

from django.db import transaction
from django.db.models import Count, Exists, Max, OuterRef, Q

from accounts.models import Account
from core import attachments, audit, authority, notify
from core.errors import AppError
from core.models import User
from core.roles import Role
from payroll import entitlement, months, staff
from payroll.models import (
    SALARY,
    AdminPosition,
    AmountSource,
    ComponentKind,
    Employee,
    Entitled,
    Grade,
    GradeAmount,
    PayRequest,
    PayRequestStatus,
    PayrollRun,
    SalaryComponent,
    StructureChange,
    StructureLine,
)
from payroll.sources import ZERO
from vouchers.models import EDITABLE, POSTED

LINK = "/payroll/structure/"
# حساب كل نوع. الأساسي على حساب مرتب الموظف (52101 أو 52105)، وهذا أصله.
_ACCOUNTS = {
    ComponentKind.BASIC: SALARY,
    ComponentKind.SOCIAL_ALLOWANCE: "52103",
    ComponentKind.ALLOWANCE: "52102",
}


def _field(code: str, field: str, message: str, status: int = 400) -> AppError:
    return AppError(code, message, fields={field: [message]}, status_code=status)


def _name(value: str) -> str:
    name = " ".join(value.split())
    if not name:
        raise _field("NAME_REQUIRED", "name", "اكتب الاسم.")
    return name


# ---------- البنود ----------


def items():
    amounts = GradeAmount.objects.filter(component=OuterRef("pk"))
    lines = StructureLine.objects.filter(component=OuterRef("pk"))
    return SalaryComponent.objects.annotate(in_use=Exists(amounts) | Exists(lines))


def _item_view(item: SalaryComponent) -> dict:
    return {
        "name": item.name,
        "kind": item.kind,
        "entitled": item.entitled,
        "in_cash_base": item.in_cash_base,
        "in_insurance_base": item.in_insurance_base,
        "in_tax_base": item.in_tax_base,
        "is_active": item.is_active,
    }


def _refuse_while_run_is_approved() -> None:
    """الوعاء يغيّر استقطاع كشف في الطريق: ما وقّعه المعتمدون لا يتغير تحتهم."""
    runs = PayrollRun.objects.filter(is_open=True)
    if runs.exclude(voucher__status__in=[*POSTED, *EDITABLE]).exists():
        raise AppError(
            "PAYROLL_IN_APPROVAL",
            "كشف مرتبات قيد الاعتماد. غيّر وعاء التأمين أو الضريبة بعد صرفه أو إرجاعه.",
            status_code=409,
        )


@transaction.atomic
def save_item(
    actor: User,
    item_id: int | None = None,
    *,
    name: str,
    in_insurance_base: bool,
    in_tax_base: bool,
    kind: str = "",
    entitled: str = Entitled.ALL,
    in_cash_base: bool = False,
    is_active: bool = True,
    ip: str | None = None,
) -> SalaryComponent:
    """بند جديد، أو تعديله. ما استُعمل في مرتب لا يتغير اسمه ولا نوعه ولا من يستحقه."""
    cap = authority.require_role(actor, Role.FINANCE_MANAGER)
    audit.lock()
    name = _name(name)
    before = None
    if item_id is None:
        if kind not in ComponentKind.values:
            raise _field("KIND_REQUIRED", "kind", "اختر النوع: راتب أساسي أو بدل أو علاوة.")
        rows = SalaryComponent.objects.all()
        # رقم لا يتكرر: البنود لا تُحذف.
        code = f"ITEM_{(rows.aggregate(last=Max('pk'))['last'] or 0) + 1}"
        last = rows.filter(kind=kind).aggregate(last=Max("position"))["last"] or 0
        account = Account.objects.get(code=_ACCOUNTS[kind])
        item = SalaryComponent(code=code, kind=kind, position=last + 1, account=account)
    else:
        item = SalaryComponent.objects.select_for_update().filter(pk=item_id).first()
        if item is None:
            raise AppError("NOT_FOUND", "البند غير موجود.", status_code=404)
        before = _item_view(item)
        has_amounts = GradeAmount.objects.filter(component=item).exists()
        paid = StructureLine.objects.filter(component=item).exists()
        fixed = (item.entitled, item.in_cash_base) != (entitled, in_cash_base)
        if paid and name != item.name or (paid or has_amounts) and fixed:
            raise AppError(
                "ITEM_IN_USE",
                f"«{item.name}» في مرتبات قائمة، فلا يتغير اسمه ولا من يستحقه ولا دخوله البديل النقدي. عطّله وأضف بنداً غيره.",
                status_code=409,
            )
        if item.amount_source != AmountSource.GRADE and is_active != item.is_active:
            message = "هذا البند محسوب، ويُفتح أو يُوقف بقرار البدلات."
            raise _field("ITEM_BY_DECISION", "is_active", message, 409)
        if item.is_active and not is_active and has_amounts:
            message = "له مبالغ في الدرجات. اجعلها صفراً أولاً، ثم عطّله."
            raise _field("ITEM_HAS_AMOUNTS", "is_active", message, 409)
    if SalaryComponent.objects.filter(name=name).exclude(pk=item.pk).exists():
        raise _field("ITEM_EXISTS", "name", f"«{name}» موجود في البنود.")
    if item.pk and (item.in_insurance_base, item.in_tax_base) != (in_insurance_base, in_tax_base):
        _refuse_while_run_is_approved()
    item.name, item.entitled, item.is_active = name, entitled, is_active
    item.in_cash_base = in_cash_base
    item.in_insurance_base, item.in_tax_base = in_insurance_base, in_tax_base
    item.save()
    after = _item_view(item)
    if after != before:
        audit.record(
            action="SALARY_ITEM_CREATED" if before is None else "SALARY_ITEM_UPDATED",
            object_type="SalaryComponent",
            object_id=item.pk,
            before=before,
            after=after,
            user=actor,
            acting_for=cap.acting_for,
            ip=ip,
        )
    return item


# ---------- الوظائف الإدارية ----------


def positions():
    holders = Count("employees", filter=Q(employees__is_active=True))
    return AdminPosition.objects.annotate(holders=holders)


@transaction.atomic
def save_position(
    actor: User,
    position_id: int | None = None,
    *,
    name: str,
    is_active: bool = True,
    ip: str | None = None,
) -> AdminPosition:
    """اسم الوظيفة وتفعيلها. مبلغ أعبائها بقرار البدلات وحده."""
    cap = authority.require_role(actor, Role.FINANCE_MANAGER)
    audit.lock()
    name = _name(name)
    before = None
    if position_id is None:
        last = AdminPosition.objects.aggregate(last=Max("position"))["last"] or 0
        position = AdminPosition(position=last + 1)
    else:
        position = AdminPosition.objects.select_for_update().filter(pk=position_id).first()
        if position is None:
            raise AppError("NOT_FOUND", "الوظيفة غير موجودة.", status_code=404)
        before = {"name": position.name, "is_active": position.is_active}
    if AdminPosition.objects.filter(name=name).exclude(pk=position.pk).exists():
        raise _field("POSITION_EXISTS", "name", f"«{name}» موجودة في الوظائف.")
    position.name, position.is_active = name, is_active
    position.save()
    after = {"name": name, "is_active": is_active}
    if after != before:
        audit.record(
            action="ADMIN_POSITION_CREATED" if before is None else "ADMIN_POSITION_UPDATED",
            object_type="AdminPosition",
            object_id=position.pk,
            before=before,
            after=after,
            user=actor,
            acting_for=cap.acting_for,
            ip=ip,
        )
    return position


# ---------- قرار البدلات ----------


def cash_is_open() -> bool:
    """البديل النقدي مفتوح: يُصرف لكل من له مرتب."""
    return SalaryComponent.objects.filter(amount_source=AmountSource.CASH, is_active=True).exists()


def request_waiting() -> bool:
    return PayRequest.objects.filter(status=PayRequestStatus.PENDING).exists()


def _state() -> dict:
    """المبالغ التي يغيّرها القرار: بدلات كل درجة، وأعباء كل وظيفة، وصرف البديل النقدي."""
    rows = GradeAmount.objects.filter(component__kind=ComponentKind.ALLOWANCE)
    return {
        "grades": {
            f"{grade}:{component}": f"{amount:.2f}"
            for grade, component, amount in rows.order_by("grade_id", "component_id").values_list(
                "grade_id", "component_id", "amount"
            )
        },
        "positions": {
            str(pk): f"{amount:.2f}"
            for pk, amount in AdminPosition.objects.order_by("pk").values_list("pk", "amount")
        },
        "cash_substitute": cash_is_open(),
    }


def version() -> str:
    """بصمة ما يُعدَّل: قرار بُني على مبالغ قديمة يُرفض."""
    return hashlib.sha256(json.dumps(_state(), sort_keys=True).encode()).hexdigest()


def _read(rows: list[dict], key: str, known: dict, message: str) -> dict:
    found = {}
    for no, row in enumerate(rows, start=1):
        if row[key] not in known:
            raise _field("ALLOWANCE_INVALID", f"{key}s.{no}", message)
        if row["amount"] < 0:
            raise _field("AMOUNT_INVALID", f"{key}s.{no}", "المبلغ لا يكون سالباً.")
        found[row[key], row.get("component")] = row["amount"]
    if len(found) != len(rows):
        raise _field("ALLOWANCE_DUPLICATE", f"{key}s", "المبلغ مكرر في القرار.")
    return found


def _write(grades: list[dict], wanted_positions: list[dict], cash: bool) -> None:
    """المذكور وحده يتغير. الصفر يرفع البدل عن الدرجة."""
    allowed = SalaryComponent.objects.filter(
        kind=ComponentKind.ALLOWANCE, amount_source=AmountSource.GRADE, is_active=True
    )
    known_grades = Grade.objects.in_bulk()
    known_items = allowed.in_bulk()
    for (grade, component), amount in _read(
        grades, "grade", known_grades, "الدرجة غير موجودة."
    ).items():
        if component not in known_items:
            message = "البند ليس بدلاً مفعَّلاً له مبلغ لكل درجة."
            raise _field("ALLOWANCE_INVALID", "grades", message)
        rows = GradeAmount.objects.filter(grade_id=grade, component_id=component)
        if amount == 0:
            rows.delete()
        elif not rows.update(amount=amount):
            GradeAmount.objects.create(grade_id=grade, component_id=component, amount=amount)
    known_positions = AdminPosition.objects.in_bulk()
    for (pk, _), amount in _read(
        wanted_positions, "position", known_positions, "الوظيفة غير موجودة."
    ).items():
        AdminPosition.objects.filter(pk=pk).update(amount=amount)
    SalaryComponent.objects.filter(amount_source=AmountSource.CASH).update(is_active=cash)


@dataclass(frozen=True)
class Effect:
    """أثر القرار: المبالغ قبله وبعده، ومن يتغير بدله، ومن لا يمسه."""

    before: dict
    after: dict
    lines: list[staff.NewLine]
    left_out: list[Employee]

    @property
    def employees(self) -> int:
        return len({line.employee.pk for line in self.lines})

    @property
    def difference(self) -> Decimal:
        return sum((line.after - line.before for line in self.lines), ZERO)


def _people() -> list[Employee]:
    rows = Employee.objects.select_related("payee", "grade", "admin_position")
    return list(rows.filter(is_active=True).order_by("staff_no"))


def _apply(grades: list[dict], wanted_positions: list[dict], cash_substitute: bool) -> Effect:
    """يكتب المبالغ، ويعيد أثرها على من له مرتب معتمد.

    من بدله الساري غير بدل درجته (رُقّي ولم يُعتمد مرتبه بعد) لا يمسه القرار، ويدخل مرتبه في طلبه.
    """
    old, before = _state(), entitlement.targets(_people())
    _write(grades, wanted_positions, cash_substitute)
    # يُقرأ العاملون من جديد: مبلغ الوظيفة يأتي معهم.
    people = _people()
    new, after = _state(), entitlement.targets(people)
    allowances = SalaryComponent.objects.filter(kind=ComponentKind.ALLOWANCE).in_bulk()
    cash_base = set(SalaryComponent.objects.filter(in_cash_base=True).values_list("pk", flat=True))
    current = staff.open_amounts(people)
    lines, left_out = [], []
    for employee in people:
        own = current.get(employee.pk)
        if not own:
            continue
        was, will = before.get(employee.pk, {}), after.get(employee.pk, {})
        moved = [pk for pk in allowances if was.get(pk, ZERO) != will.get(pk, ZERO)]
        waits = any(own.get(pk, ZERO) != was.get(pk, ZERO) for pk in moved)
        # البديل النقدي من الراتب الأساسي المعتمد: من تغيّر أساسه ولم يُعتمد ينتظر طلبه.
        if any(allowances[pk].amount_source == AmountSource.CASH for pk in moved):
            waits |= any(own.get(pk, ZERO) != will.get(pk, ZERO) for pk in cash_base)
        if waits:
            left_out.append(employee)
            continue
        lines += [
            staff.NewLine(employee, allowances[pk], was.get(pk, ZERO), will.get(pk, ZERO))
            for pk in moved
        ]
    return Effect(old, new, lines, left_out)


def preview(
    actor: User, *, grades: list[dict], wanted_positions: list[dict], cash_substitute: bool
) -> Effect:
    """أثر القرار قبل تسجيله. لا يُحفظ شيء."""
    authority.require_role(actor, Role.FINANCE_MANAGER)
    with transaction.atomic():
        effect = _apply(grades, wanted_positions, cash_substitute)
        transaction.set_rollback(True)
    return effect


def _changed(state: dict, other: dict) -> dict:
    """ما يختلف من المبالغ وحده، لسجل التدقيق."""
    return {
        part: {key: value for key, value in state[part].items() if other[part].get(key) != value}
        for part in ("grades", "positions")
    } | {"cash_substitute": state["cash_substitute"]}


@transaction.atomic
def change(
    actor: User,
    *,
    effective_from: datetime.date,
    decision_ref: str,
    attachment_id: int | None,
    seen: str,
    grades: list[dict],
    wanted_positions: list[dict],
    cash_substitute: bool,
    note: str = "",
    ip: str | None = None,
) -> StructureChange:
    """قرار بدلات: يغيّر المبالغ، ومعها بدلات من مرتبه معتمد من أول شهر السريان."""
    cap = authority.require_role(actor, Role.FINANCE_MANAGER)
    decision_ref = " ".join(decision_ref.split())
    if not decision_ref:
        raise _field("DECISION_REQUIRED", "decision_ref", "اكتب رقم القرار.")
    staff.require_first_of_open_month(effective_from)
    audit.lock()
    if seen != version():
        raise AppError(
            "ALLOWANCES_CHANGED_SINCE",
            "تغيّرت البدلات بعد فتح الشاشة. راجع مبالغها الأخيرة ثم أعد التعديل.",
            status_code=409,
        )
    if request_waiting():
        raise AppError(
            "PAY_REQUEST_WAITING",
            "طلب مرتبات ينتظر اعتمادك بالبدلات الحالية. اعتمده أو أرجعه، ثم غيّر البدلات.",
            status_code=409,
        )
    effect = _apply(grades, wanted_positions, cash_substitute)
    if effect.after == effect.before:
        raise AppError("ALLOWANCES_UNCHANGED", "لم يتغير مبلغ. لا قرار يُسجَّل.")
    attachment = attachments.claim(attachment_id, actor, required=True, what="القرار")
    decision = StructureChange.objects.create(
        decision_ref=decision_ref,
        attachment=attachment,
        effective_from=effective_from,
        note=" ".join(note.split()),
        created_by=actor,
        allowances_only=True,
    )
    attachments.link(attachment, decision)
    staff.write_lines(decision, effect.lines)
    audit.record(
        action="ALLOWANCES_CHANGED",
        object_type="StructureChange",
        object_id=decision.pk,
        before=_changed(effect.before, effect.after),
        after={
            **_changed(effect.after, effect.before),
            "decision_ref": decision_ref,
            "effective_from": effective_from.isoformat(),
            "attachment": attachment.pk,
            "employees": effect.employees,
            "difference": f"{effect.difference:.2f}",
        },
        user=actor,
        acting_for=cap.acting_for,
        ip=ip,
    )
    notify.send_to_roles(
        [Role.DEAN, Role.VICE_DEAN, Role.INTERNAL_AUDITOR],
        kind="ALLOWANCES_CHANGED",
        title="غيّر المدير المالي البدلات",
        body=f"قرار {decision_ref}، من {months.label(months.of(effective_from))}",
        link=LINK,
    )
    return decision
