"""سجل المستفيدين (D11)، ودمج المكررين (الشاشة 17: للمدير المالي، ويُسجَّل)."""

from django.db import transaction
from django.db.models import Q

from accounts.models import Payee, PayeeKind
from core import audit, authority
from core.errors import AppError
from core.models import User
from core.roles import FINANCIAL_ROLES, Role
from core.text import normalize_arabic

# القسم 17.1: المستفيدون لموظف المصروفات، والمستأجرون لموظف الإيرادات، والموظفون لمعدّ الرواتب.
WRITERS: dict[str, frozenset[str]] = {
    Role.EXPENSE_CLERK: frozenset(PayeeKind.values),
    Role.REVENUE_CLERK: frozenset({PayeeKind.TENANT}),
    Role.PAYROLL_CLERK: frozenset({PayeeKind.STAFF, PayeeKind.PART_TIME}),
}


def require_reader(user: User) -> None:
    """أسماء أفراد: الأدوار المالية وحدها. لا مدير النظام ولا VIEWER."""
    if authority.reading_role(user) not in FINANCIAL_ROLES:
        raise AppError("PERMISSION_DENIED", "ليست لديك صلاحية لهذه الشاشة.", status_code=403)


def _authorize(actor: User, *kinds: str):
    authority.require_financial_actor(actor)
    cap = authority.require_role(actor, *WRITERS)
    if not set(kinds) <= WRITERS[cap.role]:
        raise AppError(
            "PAYEE_KIND_DENIED", "هذا النوع من المستفيدين لا يسجّله دورك.", status_code=403
        )
    return cap


def search(text: str):
    """كل كلمة في البحث تظهر في الاسم بعد التطبيع، أو يطابق الرقم الوظيفي."""
    words = Q()
    for word in normalize_arabic(text).split():
        words &= Q(search_name__contains=word)
    rows = Payee.objects.all()
    return rows.filter(words | Q(staff_no=text.strip())) if text.strip() else rows


def similar(name: str, *, exclude: int | None = None) -> list[Payee]:
    """الأسماء المتشابهة: يحوي أحدهما كلمات الآخر، أو يشتركان في كلمتين من أولهما."""
    words = normalize_arabic(name).split()
    if not words:
        return []
    found = []
    rows = Payee.objects.filter(search_name__startswith=words[0]).exclude(pk=exclude)
    for payee in rows.order_by("search_name"):
        other = payee.search_name.split()
        contained = set(words) <= set(other) or set(other) <= set(words)
        if contained or words[:2] == other[:2]:
            found.append(payee)
    return found[:10]


def _snapshot(payee: Payee) -> dict:
    return {
        "name": payee.name,
        "kind": payee.kind,
        "staff_no": payee.staff_no,
        "phone": payee.phone,
        "is_active": payee.is_active,
        "merged_into": payee.merged_into_id,
    }


def _fill(payee: Payee, *, name: str, kind: str, staff_no: str, phone: str) -> None:
    name = " ".join(name.split())
    if not name:
        raise AppError("NAME_REQUIRED", "اكتب الاسم.", fields={"name": ["اكتب الاسم."]})
    staff_no = staff_no.strip()
    if staff_no and Payee.objects.filter(staff_no=staff_no).exclude(pk=payee.pk).exists():
        message = "الرقم الوظيفي مسجَّل لمستفيد آخر."
        raise AppError("STAFF_NO_TAKEN", message, fields={"staff_no": [message]})
    payee.name, payee.search_name, payee.kind = name, normalize_arabic(name), kind
    payee.staff_no, payee.phone = staff_no, phone.strip()


@transaction.atomic
def create_payee(
    actor: User,
    *,
    name: str,
    kind: str,
    staff_no: str = "",
    phone: str = "",
    confirm_similar: bool = False,
    ip: str | None = None,
) -> Payee:
    cap = _authorize(actor, kind)
    payee = Payee()
    _fill(payee, name=name, kind=kind, staff_no=staff_no, phone=phone)
    matches = similar(name)
    if matches and not confirm_similar:
        raise AppError(
            "PAYEE_SIMILAR",
            "في السجل أسماء متشابهة. اختر واحداً منها إن كان هو نفسه، أو أكّد أنه شخص آخر.",
            status_code=409,
            details={"similar": [{"id": p.pk, "name": p.name} for p in matches]},
        )
    payee.save()
    audit.record(
        action="PAYEE_CREATED",
        object_type="Payee",
        object_id=payee.pk,
        after=_snapshot(payee),
        user=actor,
        acting_for=cap.acting_for,
        ip=ip,
    )
    return payee


@transaction.atomic
def update_payee(
    actor: User,
    payee_id: int,
    *,
    name: str,
    kind: str,
    staff_no: str,
    phone: str,
    is_active: bool,
    ip: str | None = None,
) -> Payee:
    payee = Payee.objects.select_for_update().filter(pk=payee_id).first()
    if payee is None:
        raise AppError("NOT_FOUND", "المستفيد غير موجود.", status_code=404)
    cap = _authorize(actor, kind, payee.kind)
    if payee.is_system:
        raise AppError("PAYEE_SYSTEM", "مستفيد يستعمله النظام، فلا يُعدَّل.")
    if payee.merged_into_id:
        raise AppError(
            "PAYEE_MERGED", "مستفيد دُمج في غيره، فلا يُعدَّل. عدّل السجل الباقي.", status_code=409
        )
    before = _snapshot(payee)
    if hasattr(payee, "employee"):
        # رقمه ونوعه وحالته من سجل الموظفين: يعدّلها معدّ الرواتب هناك.
        if (kind, staff_no.strip(), is_active) != (payee.kind, payee.staff_no, payee.is_active):
            raise AppError(
                "PAYEE_IS_EMPLOYEE",
                "المستفيد في سجل الموظفين: رقمه ونوعه وحالته تتغير من هناك.",
                status_code=409,
            )
    _fill(payee, name=name, kind=kind, staff_no=staff_no, phone=phone)
    payee.is_active = is_active
    payee.save()
    after = _snapshot(payee)
    if after != before:
        audit.record(
            action="PAYEE_UPDATED",
            object_type="Payee",
            object_id=payee.pk,
            before=before,
            after=after,
            user=actor,
            acting_for=cap.acting_for,
            ip=ip,
        )
    return payee


def _move_employee(duplicate: Payee, target: Payee) -> None:
    """المكرر موظف: سجله ورقمه وسلفه ينتقل إلى السجل الذي يبقى."""
    if hasattr(target, "employee"):
        raise AppError(
            "PAYEE_MERGE_EMPLOYEES",
            "السجلان موظفان برقمين، فلا يُدمجان. عطّل المكرر من سجل الموظفين.",
            status_code=409,
        )
    if target.kind not in (PayeeKind.STAFF, PayeeKind.PART_TIME):
        raise AppError(
            "PAYEE_MERGE_EMPLOYEES",
            "المكرر موظف، والسجل الذي يبقى ليس من نوع موظف أو متعاون.",
            status_code=409,
        )
    employee = duplicate.employee
    duplicate.staff_no = ""
    duplicate.save(update_fields=["staff_no"])
    target.staff_no = employee.staff_no
    target.save(update_fields=["staff_no"])
    employee.payee = target
    employee.save(update_fields=["payee", "updated_at"])


def _move_custodian(duplicate: Payee, target: Payee) -> None:
    """المكرر أمين عهدة: عهدته باسم السجل الذي يبقى، ورصيدها يُجمع عليه."""
    if hasattr(target, "custodian"):
        raise AppError(
            "PAYEE_MERGE_CUSTODIANS",
            "السجلان أمينا عهدتين، فلا يُدمجان. سوِّ إحداهما وعطّلها، وأبقِ السجلين.",
            status_code=409,
        )
    custodian = duplicate.custodian
    custodian.payee = target
    custodian.save(update_fields=["payee", "updated_at"])


@transaction.atomic
def merge_payees(actor: User, duplicate_id: int, into_id: int, *, ip: str | None = None) -> Payee:
    """يدمج مكرراً في أصله. القيود المرحَّلة لا تُمس: سطور المكرر تُحسب في رصيد الأصل.

    المكرر يُعطَّل ولا يُحذف، فيبقى اسمه على ما رُحّل به. من دُمج في المكرر قبلُ يتبع الأصل.
    """
    cap = authority.require_role(actor, Role.FINANCE_MANAGER)
    if duplicate_id == into_id:
        raise AppError("PAYEE_MERGE_SAME", "اختر سجلين مختلفين: المكرر، والسجل الذي يبقى.")
    audit.lock()
    rows = {
        p.pk: p
        for p in Payee.objects.select_for_update()
        .filter(pk__in=[duplicate_id, into_id])
        .order_by("pk")
    }
    duplicate, target = rows.get(duplicate_id), rows.get(into_id)
    if duplicate is None or target is None:
        raise AppError("NOT_FOUND", "المستفيد غير موجود.", status_code=404)
    if duplicate.is_system or target.is_system:
        raise AppError("PAYEE_SYSTEM", "مستفيد يستعمله النظام، فلا يُدمج.")
    if duplicate.merged_into_id:
        raise AppError("PAYEE_MERGED", "هذا السجل دُمج من قبل.", status_code=409)
    if target.merged_into_id or not target.is_active:
        raise AppError("PAYEE_MERGE_TARGET", "السجل الذي يبقى يجب أن يكون نشطاً وغير مدموج في غيره.")
    before = _snapshot(duplicate)
    if hasattr(duplicate, "employee"):
        _move_employee(duplicate, target)
    if hasattr(duplicate, "custodian"):
        _move_custodian(duplicate, target)
    followers = list(Payee.objects.filter(merged_into=duplicate).values_list("pk", flat=True))
    Payee.objects.filter(pk__in=followers).update(merged_into=target)
    duplicate.merged_into, duplicate.is_active = target, False
    duplicate.save(update_fields=["merged_into", "is_active"])
    audit.record(
        action="PAYEE_MERGED",
        object_type="Payee",
        object_id=duplicate.pk,
        before=before,
        after={**_snapshot(duplicate), "into": target.pk, "followers": followers},
        user=actor,
        acting_for=cap.acting_for,
        ip=ip,
    )
    return target
