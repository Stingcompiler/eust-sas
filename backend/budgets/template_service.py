"""تعديل قالب الموازنة: يطلبه حامل MANAGE_CHART ولا يسري إلا بتأكيد العميد (القسم 6)."""

from django.db import transaction

from budgets.models import BudgetItem, BudgetItemChange, BudgetSection, ItemChangeAction
from core import audit, authority, notify, time
from core.errors import AppError
from core.models import RequestStatus, User
from core.roles import Permission, Role


def _snapshot(change: BudgetItemChange) -> dict:
    return {
        "action": change.action,
        "item": change.item.code if change.item else None,
        "section": change.section.name,
        "name": change.name,
        "status": change.status,
    }


def _check(action: str, item: BudgetItem | None) -> None:
    """تُفحص عند الطلب وعند التأكيد: الربط قد يتغير بينهما."""
    if action == ItemChangeAction.ADD:
        return
    if action == ItemChangeAction.ENABLE:
        if item.is_active:
            raise AppError("ITEM_ALREADY_ACTIVE", "البند نشط.", status_code=409)
        return
    if not item.is_active:
        raise AppError("ITEM_ALREADY_INACTIVE", "البند معطَّل.", status_code=409)
    if item.is_reserve:
        raise AppError("ITEM_RESERVE", "بند الاحتياطي لا يُعطَّل.")
    linked = list(
        item.accounts.filter(is_active=True).order_by("code").values_list("code", flat=True)
    )
    if linked:
        raise AppError(
            "ITEM_HAS_ACCOUNTS",
            "حسابات نشطة مربوطة بهذا البند: " + "، ".join(linked) + ". اربطها ببند آخر أولاً.",
            status_code=409,
            details={"accounts": linked},
        )


@transaction.atomic
def request_change(
    actor: User,
    *,
    action: str,
    item_id: int | None = None,
    section_id: int | None = None,
    name: str = "",
    note: str = "",
    ip: str | None = None,
) -> BudgetItemChange:
    authority.require_financial_actor(actor)
    cap = authority.require_permission(actor, Permission.MANAGE_CHART)
    item = None
    if action == ItemChangeAction.ADD:
        section = BudgetSection.objects.filter(pk=section_id).first()
        name = " ".join(name.split())
        if section is None:
            raise AppError("SECTION_REQUIRED", "اختر القسم الذي يُضاف إليه البند.")
        if not name:
            raise AppError("NAME_REQUIRED", "اكتب اسم البند.", fields={"name": ["اكتب اسم البند."]})
    else:
        item = (
            BudgetItem.objects.select_for_update(of=("self",))
            .select_related("section")
            .filter(pk=item_id)
            .first()
        )
        if item is None:
            raise AppError("NOT_FOUND", "بند الموازنة غير موجود.", status_code=404)
        section, name = item.section, item.name
        if item.changes.filter(status=RequestStatus.PENDING_DEAN).exists():
            raise AppError("REQUEST_PENDING", "لهذا البند طلب ينتظر تأكيد العميد.", status_code=409)
    _check(action, item)
    change = BudgetItemChange.objects.create(
        action=action, item=item, section=section, name=name, note=note, requested_by=actor
    )
    audit.record(
        action="BUDGET_ITEM_CHANGE_REQUESTED",
        object_type="BudgetItemChange",
        object_id=change.pk,
        after=_snapshot(change),
        user=actor,
        acting_for=cap.acting_for,
        ip=ip,
    )
    notify.send_to_roles(
        [Role.DEAN],
        kind="BUDGET_ITEM_CHANGE",
        title="تعديل على قالب الموازنة ينتظر تأكيدك",
        body=f"{change.get_action_display()}: {name}",
        link="/confirmations/",
    )
    return change


def _next_code(section: BudgetSection) -> str:
    """الرمز التالي في الفصل. قفل الفصل يمنع رمزاً واحداً لبندين."""
    chapter = type(section.chapter).objects.select_for_update().get(pk=section.chapter_id)
    codes = BudgetItem.objects.filter(section__chapter=chapter).values_list("code", flat=True)
    serial = max((int(code.split("-")[1]) for code in codes), default=0) + 1
    if serial > 99:
        raise AppError("CHAPTER_FULL", "اكتملت رموز بنود هذا الفصل (99 بنداً).")
    return f"{chapter.no}-{serial:02d}"


def _pending(change_id: int) -> BudgetItemChange:
    change = (
        BudgetItemChange.objects.select_for_update(of=("self",))
        .select_related("item", "section__chapter", "requested_by")
        .filter(pk=change_id)
        .first()
    )
    if change is None:
        raise AppError("NOT_FOUND", "الطلب غير موجود.", status_code=404)
    if change.status != RequestStatus.PENDING_DEAN:
        raise AppError("REQUEST_NOT_PENDING", "سبق البت في هذا الطلب.", status_code=409)
    return change


@transaction.atomic
def decide(
    actor: User, change_id: int, *, confirm: bool, note: str = "", ip: str | None = None
) -> BudgetItemChange:
    authority.require_financial_actor(actor)
    cap = authority.require_role(actor, Role.DEAN)
    change = _pending(change_id)
    before = _snapshot(change)
    if confirm:
        if change.action == ItemChangeAction.ADD:
            change.item = BudgetItem.objects.create(
                code=_next_code(change.section), name=change.name, section=change.section
            )
        else:
            item = BudgetItem.objects.select_for_update().get(pk=change.item_id)
            _check(change.action, item)
            item.is_active = change.action == ItemChangeAction.ENABLE
            item.save(update_fields=["is_active"])
    change.status = RequestStatus.ACTIVE if confirm else RequestStatus.REJECTED
    change.decided_by, change.decided_at = actor, time.now()
    if note:
        change.note = f"{change.note}\n{note}".strip()
    change.save()
    audit.record(
        action="BUDGET_ITEM_CHANGE_CONFIRMED" if confirm else "BUDGET_ITEM_CHANGE_REJECTED",
        object_type="BudgetItemChange",
        object_id=change.pk,
        before=before,
        after=_snapshot(change),
        user=actor,
        acting_for=cap.acting_for,
        ip=ip,
    )
    notify.send(
        [change.requested_by],
        kind="BUDGET_ITEM_CHANGE",
        title="سرى تعديل قالب الموازنة" if confirm else "رُفض تعديل قالب الموازنة",
        body=f"{change.get_action_display()}: {change.name}",
        link="/budget-items/",
    )
    return change
