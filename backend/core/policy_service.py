"""السياسة المالية (القسم 4.1). جدول مالي: لا يكتبه مدير النظام ولا دور القراءة (R31، R10).

تاريخ بدء التشغيل للمدير المالي وحده. بقية الحقول يطلب تغييرها حامل SET_FINANCIAL_POLICY
ولا تسري إلا بتأكيد العميد. مسار تسوية العهدة يتغير بقراره المستقل (القسم 11).
"""

from decimal import Decimal

from django.db import transaction

from core import audit, authority, notify, time
from core.errors import AppError
from core.models import FinancialPolicy, PolicyChange, RequestStatus, User
from core.roles import Permission, Role
from ledger.models import JournalEntry


@transaction.atomic
def set_go_live_date(actor: User, go_live_date, *, ip: str | None = None) -> FinancialPolicy:
    """يحدده المدير المالي، ولا يتغير بعد ترحيل أول قيد (القسم 19.1)."""
    authority.require_financial_actor(actor)
    cap = authority.require_role(actor, Role.FINANCE_MANAGER)
    # قفل الكتابة المالية قبل الفحص: قيد يُرحَّل الآن لا يفوته الفحص ثم تتغير فتراته تحته.
    audit.lock()
    FinancialPolicy.load()
    policy = FinancialPolicy.objects.select_for_update().get(pk=1)
    if JournalEntry.objects.exists():
        raise AppError(
            "GO_LIVE_LOCKED", "تاريخ بدء التشغيل لا يتغير بعد ترحيل أول قيد.", status_code=409
        )
    before = policy.go_live_date
    policy.go_live_date = go_live_date
    policy.save(update_fields=["go_live_date"])
    audit.record(
        action="GO_LIVE_DATE_SET",
        object_type="FinancialPolicy",
        object_id=policy.pk,
        before={"go_live_date": before.isoformat() if before else None},
        after={"go_live_date": go_live_date.isoformat()},
        user=actor,
        acting_for=cap.acting_for,
        ip=ip,
    )
    return policy


# ---------- بقية الحقول: طلب ثم تأكيد العميد ----------

EDITABLE = (
    "budget_warning_threshold",
    "reserve_cash_account",
    "reserve_transfer_member_confirmation",
    "insurance_base_on_absence",
    "advance_stamp",
    "advance_max_months",
    "overtime_mode",
    "offline_payment_policy",
)


LABELS = {
    "budget_warning_threshold": "حد التنبيه عند اقتراب السقف",
    "reserve_cash_account": "حساب مال الاحتياط",
    "reserve_transfer_member_confirmation": "تأكيد أعضاء اللجنة للمناقلة",
    "insurance_base_on_absence": "وعاء التأمين عند الغياب",
    "advance_stamp": "دمغة السلفة",
    "advance_max_months": "أقصى أشهر لسداد السلفة",
    "overtime_mode": "صرف العمل الإضافي",
    "offline_payment_policy": "الصرف عند انقطاع الإنترنت",
}


def _display(name: str, value) -> str:
    if name == "reserve_cash_account":
        from accounts.models import Account

        account = Account.objects.filter(pk=value).first()
        return f"{account.code} {account.name}" if account else "بلا حساب مستقل"
    if value is None:
        return "بلا حد"
    if name == "budget_warning_threshold":
        return f"\u2066{(Decimal(value) * 100).normalize():f}%\u2069"
    if isinstance(value, bool):
        return "مفعَّل" if value else "معطَّل"
    choices = dict(FinancialPolicy._meta.get_field(name).choices or [])
    return str(choices.get(value, value))


def describe(change: PolicyChange) -> list[str]:
    """التغيير بكلمات يقرؤها العميد قبل أن يؤكد. بترتيب الحقول الثابت: JSON لا يحفظ ترتيباً."""
    return [
        f"{LABELS[name]}: من {_display(name, change.changes[name]['before'])}"
        f" إلى {_display(name, change.changes[name]['after'])}"
        for name in EDITABLE
        if name in change.changes
    ]


def _plain(policy: FinancialPolicy, name: str):
    """قيمة الحقل كما تُحفظ في الطلب والتدقيق: الحساب بمعرّفه، والنسبة نصاً."""
    if name == "reserve_cash_account":
        return policy.reserve_cash_account_id
    value = getattr(policy, name)
    return str(value) if isinstance(value, Decimal) else value


def _check_reserve_account(account_id: int | None) -> None:
    from accounts.models import Account, AccountKind

    if account_id is None:
        return
    cash = (AccountKind.BANK, AccountKind.CASH, AccountKind.RESERVE_FUND)
    account = Account.objects.select_for_update().filter(pk=account_id).first()
    if account is None or account.kind not in cash or account.currency or not account.is_active:
        message = "حساب مال الاحتياط حساب نقدي نشط بالعملة الأساسية."
        raise AppError(
            "RESERVE_ACCOUNT_INVALID", message, fields={"reserve_cash_account": [message]}
        )


@transaction.atomic
def request_change(
    actor: User, values: dict, *, note: str = "", ip: str | None = None
) -> PolicyChange:
    authority.require_financial_actor(actor)
    cap = authority.require_permission(actor, Permission.SET_FINANCIAL_POLICY)
    FinancialPolicy.load()
    policy = FinancialPolicy.objects.select_for_update().get(pk=1)
    if PolicyChange.objects.filter(status=RequestStatus.PENDING_DEAN).exists():
        raise AppError(
            "REQUEST_PENDING", "طلب تغيير سابق ينتظر تأكيد العميد. يُبت فيه أولاً.", status_code=409
        )
    changes = {}
    for name in EDITABLE:
        if name not in values:
            continue
        value = str(values[name]) if isinstance(values[name], Decimal) else values[name]
        before = _plain(policy, name)
        if value != before:
            changes[name] = {"before": before, "after": value}
    if not changes:
        raise AppError("NO_CHANGE", "لم يتغير شيء عن السياسة القائمة.")
    if "reserve_cash_account" in changes:
        _check_reserve_account(changes["reserve_cash_account"]["after"])
    change = PolicyChange.objects.create(changes=changes, note=note, requested_by=actor)
    audit.record(
        action="POLICY_CHANGE_REQUESTED",
        object_type="PolicyChange",
        object_id=change.pk,
        after=changes,
        user=actor,
        acting_for=cap.acting_for,
        ip=ip,
    )
    notify.send_to_roles(
        [Role.DEAN],
        kind="POLICY_CHANGE",
        title="تغيير في السياسة المالية ينتظر تأكيدك",
        link="/confirmations/",
    )
    return change


@transaction.atomic
def decide_change(
    actor: User, change_id: int, *, confirm: bool, note: str = "", ip: str | None = None
) -> PolicyChange:
    authority.require_financial_actor(actor)
    cap = authority.require_role(actor, Role.DEAN)
    change = PolicyChange.objects.select_for_update().filter(pk=change_id).first()
    if change is None:
        raise AppError("NOT_FOUND", "الطلب غير موجود.", status_code=404)
    if change.status != RequestStatus.PENDING_DEAN:
        raise AppError("REQUEST_NOT_PENDING", "سبق البت في هذا الطلب.", status_code=409)
    if confirm:
        policy = FinancialPolicy.objects.select_for_update().get(pk=1)
        for name, values in change.changes.items():
            value = values["after"]
            if name == "reserve_cash_account":
                _check_reserve_account(value)
                policy.reserve_cash_account_id = value
            elif name == "budget_warning_threshold":
                policy.budget_warning_threshold = Decimal(value)
            else:
                setattr(policy, name, value)
        policy.save()
    change.status = RequestStatus.ACTIVE if confirm else RequestStatus.REJECTED
    change.decided_by, change.decided_at = actor, time.now()
    if note:
        change.note = f"{change.note}\n{note}".strip()
    change.save()
    audit.record(
        action="POLICY_CHANGE_CONFIRMED" if confirm else "POLICY_CHANGE_REJECTED",
        object_type="PolicyChange",
        object_id=change.pk,
        before={name: v["before"] for name, v in change.changes.items()},
        after={name: v["after"] for name, v in change.changes.items()} if confirm else None,
        user=actor,
        acting_for=cap.acting_for,
        ip=ip,
    )
    notify.send(
        [change.requested_by],
        kind="POLICY_CHANGE",
        title="سرى تغيير السياسة المالية" if confirm else "رُفض تغيير السياسة المالية",
        link="/financial-policy/",
    )
    return change
