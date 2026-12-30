"""بنود المرتب والوظائف الإدارية ومبالغ البدلات (السؤال 294): للمدير المالي وحده.

البدلات مرنة: قراره المرفق يغيّر مبالغها لكل درجة ووظيفة، ويسري من أول شهر لم يُصرف على من بدله كما
في درجته، دون طلب. والراتب الأساسي ليس منها: يعدّه معدّ الرواتب ويعتمده المدير المالي (`scale`).
كل قرار يظهر في تغييرات الهيكل لمن يعتمد الكشف بعده، ويُخطَر به العميد والوكيل والمراجع الداخلي.
"""

import datetime

from django.db import transaction
from django.db.models import Count, Exists, Max, OuterRef, Q

from accounts.models import Account
from core import attachments, audit, authority, notify, time
from core.errors import AppError
from core.models import User
from core.roles import Role
from payroll import entitlement, months, scale, staff
from payroll.entitlement import Effect, Scale
from payroll.models import (
    SALARY,
    AdminPosition,
    AmountSource,
    ComponentKind,
    Entitled,
    GradeAmount,
    PayRequest,
    PayRequestStatus,
    PayrollRun,
    SalaryComponent,
    ScaleDecision,
    ScaleKind,
    StructureChange,
    StructureLine,
)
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


def version() -> str:
    return scale.version(allowances=True)


def _edited(grades: list[dict], wanted_positions: list[dict], cash: bool) -> tuple[Scale, Scale]:
    """الهيكل قبل القرار وبعده. المذكور وحده يتغير، والصفر يرفع البدل."""
    old = entitlement.current_scale()
    held = {}
    for no, row in enumerate(wanted_positions, start=1):
        if row["position"] not in old.positions:
            raise _field("POSITION_INVALID", f"positions.{no}", "الوظيفة غير موجودة.")
        if row["amount"] < 0:
            raise _field("AMOUNT_INVALID", f"positions.{no}", "المبلغ لا يكون سالباً.")
        held[row["position"]] = row["amount"]
    if len(held) != len(wanted_positions):
        raise _field("AMOUNT_DUPLICATE", "positions", "الوظيفة مكررة في القرار.")
    return old, old.changed(scale.read_amounts(grades, allowances=True), held, cash)


def preview(
    actor: User, *, grades: list[dict], wanted_positions: list[dict], cash_substitute: bool
) -> Effect:
    """أثر القرار قبل تسجيله. لا يُحفظ شيء."""
    authority.require_role(actor, Role.FINANCE_MANAGER)
    return entitlement.effect(*_edited(grades, wanted_positions, cash_substitute))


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
    scale.refuse_while_names_wait()
    old, new = _edited(grades, wanted_positions, cash_substitute)
    if new == old:
        raise AppError("ALLOWANCES_UNCHANGED", "لم يتغير مبلغ. لا قرار يُسجَّل.")
    effect = entitlement.effect(old, new)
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
    scale.store(old, new)
    recorded = ScaleDecision.objects.create(
        kind=ScaleKind.ALLOWANCES,
        decision_ref=decision_ref,
        attachment=attachment,
        effective_from=effective_from,
        note=decision.note,
        created_by=actor,
        status=PayRequestStatus.APPROVED,
        decided_by=actor,
        decided_at=time.now(),
        cash_substitute=new.cash if new.cash != old.cash else None,
        change=decision,
    )
    scale.add_lines(recorded, old, new)
    before, after = (scale.snapshot(part, allowances=True) for part in (old, new))
    audit.record(
        action="ALLOWANCES_CHANGED",
        object_type="StructureChange",
        object_id=decision.pk,
        before=_changed(before, after),
        after={
            **_changed(after, before),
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
