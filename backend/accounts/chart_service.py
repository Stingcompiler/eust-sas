"""شجرة الحسابات (الأقسام 4.2 و5 و7): الإضافة والتعديل والتعطيل والحذف، لحامل MANAGE_CHART."""

from django.db import transaction
from django.db.models import Q

from accounts.chart_seed import CHART, FEE_REFUND
from accounts.models import (
    NATURAL_BALANCE,
    Account,
    AccountKind,
    AccountType,
    FiscalYear,
    PaymentClass,
    YearStatus,
)
from budgets import mapping
from budgets.models import BudgetItem
from core import audit, authority, time
from core.errors import AppError
from core.models import FinancialPolicy, User
from core.roles import Permission
from ledger import balances
from ledger.models import EntrySource, JournalLine

# نوع الحساب الخاص تحدده فئته. ما عداها حساب عام.
KINDS_BY_CATEGORY: dict[str, tuple[str, ...]] = {
    "111": (AccountKind.BANK, AccountKind.CASH),
    "112": (AccountKind.CUSTODY,),
    "121": (AccountKind.FIXED_ASSET,),
}
CASH_KINDS = frozenset({AccountKind.BANK, AccountKind.CASH})
SEEDED_CODES = frozenset(row.code for row in CHART)
# فئات الصرف التي يختارها المستخدم. FEE_REFUND لحساب استرداد الرسوم المزروع وحده.
_SPEND_CLASSES = frozenset({PaymentClass.PURCHASE, PaymentClass.PERSONAL, PaymentClass.SALARY})
_TRACKED = (
    "code",
    "name",
    "is_active",
    "requires_payee",
    "requires_attachment",
    "payment_class",
    "payroll_only",
    "budget_exempt",
)


def _snapshot(account: Account) -> dict:
    data = {name: getattr(account, name) for name in _TRACKED}
    data["budget_item"] = account.budget_item.code if account.budget_item else None
    return data


def _audit(action: str, account: Account, actor: User, cap, ip, *, before=None, after=None) -> None:
    audit.record(
        action=action,
        object_type="Account",
        object_id=account.pk,
        before=before,
        after=after,
        user=actor,
        acting_for=cap.acting_for,
        ip=ip,
    )


def _authorize(actor: User):
    authority.require_financial_actor(actor)
    return authority.require_permission(actor, Permission.MANAGE_CHART)


def _locked(account_id: int) -> Account:
    # قفل الكتابة المالية أولاً: ترحيل قيد على الحساب لا يسبق تعديله ولا يلحقه في منتصفه.
    audit.lock()
    account = (
        Account.objects.select_for_update(of=("self",))
        .select_related("budget_item")
        .filter(pk=account_id)
        .first()
    )
    if account is None:
        raise AppError("NOT_FOUND", "الحساب غير موجود.", status_code=404)
    if not account.is_postable:
        raise AppError("ACCOUNT_IS_GROUP", "الحسابات التجميعية ثابتة: التعديل في المستوى الرابع.")
    return account


def _clean_name(name: str) -> str:
    name = " ".join(name.split())
    if not name:
        raise AppError("NAME_REQUIRED", "اكتب اسم الحساب.", fields={"name": ["اكتب اسم الحساب."]})
    return name


# ---------- الترحيل (R3) ----------


def require_postable(account: Account) -> None:
    """R3: الترحيل على حساب من المستوى الرابع ونشط. يستعملها محرك القيود (المرحلة 3).

    استثناء R59 لقيود النظام (حساب معطَّل) يقرره المستدعي.
    """
    if not account.is_postable:
        raise AppError(
            "ACCOUNT_NOT_POSTABLE",
            f"الحساب {account.code} تجميعي ولا يقبل القيود. اختر حساباً تحته.",
        )
    if not account.is_active:
        raise AppError("ACCOUNT_INACTIVE", f"الحساب {account.code} معطَّل ولا يقبل القيود.")


def has_entries(account: Account) -> bool:
    return JournalLine.objects.filter(account=account).exists()


def has_open_balance(account: Account) -> bool:
    """R59: رصيد في سنة لم تُقفل نهائياً. قيد الإقفال لا يُحسب: المصروف المصفَّر مبدئياً ما زال له رصيد."""
    if account.type not in (AccountType.REVENUE, AccountType.EXPENSE):
        return balances.account_totals(account).net != 0
    return any(
        balances.account_totals(
            account,
            date_from=year.start_date,
            date_to=year.end_date,
            exclude_sources=(EntrySource.CLOSING,),
        ).net
        != 0
        for year in FiscalYear.objects.exclude(status=YearStatus.CLOSED)
    )


# ---------- الربط بالموازنة (R25) ----------


def _resolve_link(
    account: Account, budget_item_id: int | None, budget_exempt: bool
) -> BudgetItem | None:
    if not account.budget_linkable:
        if budget_item_id is not None or (budget_exempt and not account.budget_exempt):
            raise AppError(
                "BUDGET_LINK_NOT_ALLOWED",
                "الربط ببند الموازنة لحسابات المصروفات والأصول الثابتة وحدها.",
            )
        return None
    if budget_exempt:
        if budget_item_id is not None:
            raise AppError(
                "BUDGET_LINK_CONFLICT", "الحساب إما مربوط ببند موازنة وإما معفى، لا الاثنان."
            )
        return None
    if budget_item_id is None:
        message = "اختر بند الموازنة لهذا الحساب، أو علّمه معفى."
        raise AppError("BUDGET_LINK_REQUIRED", message, fields={"budget_item": [message]})
    # قفل البند: لا يُعطَّل بين الفحص والحفظ.
    item = BudgetItem.objects.select_for_update().filter(pk=budget_item_id).first()
    if item is None:
        raise AppError("NOT_FOUND", "بند الموازنة غير موجود.", status_code=404)
    if item.is_reserve:
        raise AppError("BUDGET_ITEM_RESERVE", "بند الاحتياطي لا يُربط به حساب: يُصرف منه بمناقلة.")
    if not item.is_active:
        raise AppError("BUDGET_ITEM_INACTIVE", "بند الموازنة معطَّل. اختر بنداً نشطاً.")
    return item


def unlinked_accounts():
    """R25: ما يمنع اعتماد الموازنة. القائمة الفارغة تعني اكتمال الربط."""
    return Account.objects.filter(
        Q(type=AccountType.EXPENSE) | Q(kind=AccountKind.FIXED_ASSET),
        is_postable=True,
        is_active=True,
        budget_exempt=False,
        budget_item__isnull=True,
    ).order_by("code")


# ---------- الإضافة ----------


def suggest_code(category: Account) -> str:
    """الرمز التالي في الفئة: رمزها ورقمان تسلسليان (القسم 5)."""
    last = (
        Account.objects.filter(parent=category)
        .order_by("-code")
        .values_list("code", flat=True)
        .first()
    )
    serial = int(last[-2:]) + 1 if last else 1
    if serial > 99:
        raise AppError("CATEGORY_FULL", "اكتملت رموز هذه الفئة (99 حساباً). اختر فئة أخرى.")
    return f"{category.code}{serial:02d}"


def allowed_kinds(category: Account) -> tuple[str, ...]:
    return KINDS_BY_CATEGORY.get(category.code, (AccountKind.GENERAL,))


def _normal_balance(category: Account) -> str:
    """طبيعة حسابات الفئة إن اتفقت (مخصومات الإيراد ومجمع الإهلاك)، وإلا طبيعة النوع."""
    siblings = set(Account.objects.filter(parent=category).values_list("normal_balance", flat=True))
    return siblings.pop() if len(siblings) == 1 else NATURAL_BALANCE[category.type]


def _apply_flags(account: Account, *, payment_class, requires_payee, requires_attachment) -> None:
    """قواعد خصائص الصرف. حساب غير مصروف ولا أصل ثابت لا فئة صرف له."""
    if not account.budget_linkable:
        if payment_class not in (None, PaymentClass.NONE):
            raise AppError(
                "PAYMENT_CLASS_NOT_ALLOWED", "فئة الصرف لحسابات المصروفات والأصول الثابتة وحدها."
            )
        account.payment_class = PaymentClass.NONE
        account.requires_payee = requires_payee or account.kind == AccountKind.CUSTODY
        account.requires_attachment = requires_attachment
        return
    if payment_class not in _SPEND_CLASSES:
        message = "اختر فئة الصرف: مشتريات أو مدفوعات للأفراد أو مرتبات."
        raise AppError("PAYMENT_CLASS_REQUIRED", message, fields={"payment_class": [message]})
    if account.kind == AccountKind.FIXED_ASSET and payment_class != PaymentClass.PURCHASE:
        raise AppError("PAYMENT_CLASS_NOT_ALLOWED", "الأصل الثابت فئة صرفه مشتريات.")
    account.payment_class = payment_class
    account.payroll_only = payment_class == PaymentClass.SALARY
    account.requires_payee = requires_payee or payment_class == PaymentClass.PERSONAL
    account.requires_attachment = requires_attachment


@transaction.atomic
def create_account(
    actor: User,
    *,
    category_id: int,
    name: str,
    kind: str | None = None,
    currency: str = "",
    payment_class: str | None = None,
    requires_payee: bool = False,
    requires_attachment: bool = False,
    budget_item_id: int | None = None,
    budget_exempt: bool = False,
    ip: str | None = None,
) -> Account:
    cap = _authorize(actor)
    # قفل الفئة: إضافتان معاً لا تأخذان الرمز نفسه.
    category = Account.objects.select_for_update().filter(pk=category_id).first()
    if category is None or category.level != 3:
        raise AppError(
            "CATEGORY_INVALID", "اختر فئة من المستوى الثالث: حساب الترحيل يُضاف تحتها وحدها."
        )
    kinds = allowed_kinds(category)
    kind = kind or kinds[0]
    if kind not in kinds:
        raise AppError("ACCOUNT_KIND_INVALID", "نوع الحساب لا يناسب الفئة المختارة.")
    if currency and kind not in CASH_KINDS:
        raise AppError("CURRENCY_NOT_ALLOWED", "العملة الأجنبية لحسابات البنوك والخزائن وحدها.")
    account = Account(
        code=suggest_code(category),
        name=_clean_name(name),
        parent=category,
        level=4,
        type=category.type,
        normal_balance=_normal_balance(category),
        is_postable=True,
        kind=kind,
        currency=currency,
    )
    _apply_flags(
        account,
        payment_class=payment_class,
        requires_payee=requires_payee,
        requires_attachment=requires_attachment,
    )
    account.budget_item = _resolve_link(account, budget_item_id, budget_exempt)
    account.budget_exempt = budget_exempt and account.budget_linkable
    account.save()
    # R49: الموازنات غير المعتمدة تتبع الربط، والمعتمدة تأخذ الحساب إن لم يكن في خريطتها.
    mapping.account_changed(account)
    _audit("ACCOUNT_CREATED", account, actor, cap, ip, after=_snapshot(account))
    return account


# ---------- التعديل ----------


def flags_locked(account: Account) -> bool:
    """خصائص حسابات النظام واسترداد الرسوم وحسابات المركز المالي ثابتة: تُبنى عليها قواعد الترحيل."""
    return account.is_system or account.code in FEE_REFUND or not account.budget_linkable


@transaction.atomic
def update_account(
    actor: User,
    account_id: int,
    *,
    name: str,
    payment_class: str,
    requires_payee: bool,
    requires_attachment: bool,
    budget_item_id: int | None,
    budget_exempt: bool,
    ip: str | None = None,
) -> Account:
    """الاسم والربط لكل حساب، وخصائص الصرف لحسابات المصروفات والأصول الثابتة.

    الرمز والنوع والطبيعة والعملة لا تُعدَّل من هنا أصلاً (R13، R17).
    """
    cap = _authorize(actor)
    account = _locked(account_id)
    before = _snapshot(account)
    current = (account.payment_class, account.requires_payee, account.requires_attachment)
    if (payment_class, requires_payee, requires_attachment) != current:
        if flags_locked(account):
            raise AppError("ACCOUNT_FLAGS_LOCKED", "خصائص هذا الحساب ثابتة. يتغير اسمه وربطه فقط.")
        if requires_payee != account.requires_payee and has_entries(account):
            raise AppError(
                "ACCOUNT_HAS_ENTRIES",
                "الحساب عليه قيود، فلا يتغير إلزام المستفيد: رصيده يُفحص لكل مستفيد.",
                status_code=409,
            )
        _apply_flags(
            account,
            payment_class=payment_class,
            requires_payee=requires_payee,
            requires_attachment=requires_attachment,
        )
    account.name = _clean_name(name)
    # حساب محجوز (معطَّل) بلا ربط يبقى كذلك حتى يُفعَّل.
    if account.is_active or budget_item_id is not None or budget_exempt:
        account.budget_item = _resolve_link(account, budget_item_id, budget_exempt)
    else:
        account.budget_item = None
    if account.budget_linkable:
        account.budget_exempt = budget_exempt
    account.save()
    # R49: الموازنات غير المعتمدة تتبع الربط، والمعتمدة تأخذ الحساب إن لم يكن في خريطتها.
    mapping.account_changed(account)
    after = _snapshot(account)
    if after != before:
        _audit("ACCOUNT_UPDATED", account, actor, cap, ip, before=before, after=after)
    return account


@transaction.atomic
def set_active(actor: User, account_id: int, *, active: bool, ip: str | None = None) -> Account:
    cap = _authorize(actor)
    account = _locked(account_id)
    if account.is_active == active:
        return account
    if active:
        if account.budget_linkable and not account.budget_exempt and account.budget_item is None:
            raise AppError("BUDGET_LINK_REQUIRED", "اربط الحساب ببند موازنة أو علّمه معفى، ثم فعّله.")
        if account.budget_item is not None and not account.budget_item.is_active:
            raise AppError("BUDGET_ITEM_INACTIVE", "بند الموازنة المربوط معطَّل. اربط بنداً نشطاً.")
    else:
        if account.is_system:
            raise AppError("ACCOUNT_SYSTEM", "حساب نظام: يكتب عليه النظام ولا يُعطَّل.")
        if FinancialPolicy.objects.filter(reserve_cash_account=account).exists():
            raise AppError(
                "ACCOUNT_IN_POLICY",
                "هذا حساب مال الاحتياط في السياسة المالية. غيّر السياسة أولاً.",
                status_code=409,
            )
        if has_open_balance(account):
            raise AppError(
                "ACCOUNT_HAS_BALANCE",
                "للحساب رصيد في سنة لم تُقفل نهائياً، فلا يُعطَّل.",
                status_code=409,
            )
    account.is_active = active
    account.save(update_fields=["is_active"])
    # R49: الموازنات غير المعتمدة تتبع الربط، والمعتمدة تأخذ الحساب إن لم يكن في خريطتها.
    mapping.account_changed(account)
    _audit(
        "ACCOUNT_ACTIVATED" if active else "ACCOUNT_DEACTIVATED",
        account,
        actor,
        cap,
        ip,
        before={"is_active": not active},
        after={"is_active": active},
    )
    return account


@transaction.atomic
def delete_account(actor: User, account_id: int, *, ip: str | None = None) -> None:
    """حساب أُضيف خطأ ولم يُستعمل. ما عليه قيود يُعطَّل فقط (R13)، والمزروع محجوز (القسم 5)."""
    cap = _authorize(actor)
    account = _locked(account_id)
    if has_entries(account):
        raise AppError(
            "ACCOUNT_HAS_ENTRIES", "الحساب عليه قيود، فلا يُحذف. يمكن تعطيله.", status_code=409
        )
    if account.code in SEEDED_CODES:
        raise AppError(
            "ACCOUNT_SEEDED",
            "حسابات الشجرة الأصلية محجوزة برموزها: تُعطَّل ولا تُحذف.",
            status_code=409,
        )
    if FinancialPolicy.objects.filter(reserve_cash_account=account).exists():
        raise AppError(
            "ACCOUNT_IN_POLICY",
            "هذا حساب مال الاحتياط في السياسة المالية. غيّر السياسة أولاً.",
            status_code=409,
        )
    before = _snapshot(account)
    _audit("ACCOUNT_DELETED", account, actor, cap, ip, before=before)
    account.delete()


# ---------- الخطوة 2 من المعالج ----------


@transaction.atomic
def mark_reviewed(actor: User, *, ip: str | None = None) -> FinancialPolicy:
    """إقرار حامل MANAGE_CHART بأنه راجع الشجرة وأسماء البنوك والربط (القسم 19.1)."""
    cap = _authorize(actor)
    missing = list(unlinked_accounts().values_list("code", flat=True))
    if missing:
        raise AppError(
            "BUDGET_LINK_INCOMPLETE",
            "حسابات بلا بند موازنة ولا إعفاء: " + "، ".join(missing),
            details={"accounts": missing},
        )
    FinancialPolicy.load()
    policy = FinancialPolicy.objects.select_for_update().get(pk=1)
    policy.chart_reviewed_at = time.now()
    policy.save(update_fields=["chart_reviewed_at"])
    audit.record(
        action="CHART_REVIEWED",
        object_type="FinancialPolicy",
        object_id=policy.pk,
        user=actor,
        acting_for=cap.acting_for,
        ip=ip,
    )
    return policy
