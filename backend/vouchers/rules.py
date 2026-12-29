"""ما يُقبل في السند: من يُعدّه ومساره (القسم 8.2)، وأغراض القيد اليدوي (8.6، R46)،
والحسابات المسموحة لكل نوع وحدود الأرصدة (8.7، R55، R60)، و R4 و R19 و R42.

`problems()` تعيد كل ما في المسودة من مخالفات، والمعاينة تعرضها. الحفظ يرفض المخالفة التي لا
تُصلحها تكملة (حساب غير مسموح، تجاوز رصيد)، والإرسال يرفض النقص أيضاً (`complete`).
حد الرصيد يُعاد فحصه داخل معاملة الترحيل والقفل مأخوذ (R60).
"""

import dataclasses
import datetime
from dataclasses import dataclass
from decimal import Decimal

from accounts import fiscal_service
from accounts.models import (
    Account,
    AccountKind,
    AccountType,
    FiscalYear,
    Payee,
    PaymentClass,
    YearStatus,
)
from core import time
from core.errors import AppError
from core.models import FinancialPolicy, OfflinePaymentPolicy
from core.roles import Role
from ledger import balances, dates
from ledger import services as ledger_services
from ledger.models import EntrySource, JournalLine
from vouchers import extensions
from vouchers.drafts import ZERO, Draft, LineInput
from vouchers.models import (
    POSTED,
    JournalPurpose,
    PaymentMethod,
    Voucher,
    VoucherStatus,
    VoucherType,
)
from workflow import paths
from workflow.paths import Path, Station

# القسم 8.2: من يُعدّ كل نوع. الأنواع الباقية تُضاف في مراحلها.
PREPARERS: dict[str, frozenset[str]] = {
    VoucherType.PAYMENT: frozenset({Role.EXPENSE_CLERK}),
    VoucherType.TRANSFER: frozenset({Role.EXPENSE_CLERK}),
    VoucherType.RECEIPT: frozenset({Role.REVENUE_CLERK}),
    VoucherType.JOURNAL: frozenset({Role.FINANCE_MANAGER}),
    VoucherType.ADVANCE: frozenset({Role.EXPENSE_CLERK}),
    VoucherType.PAYROLL: frozenset({Role.PAYROLL_CLERK}),
    VoucherType.CUSTODY_ISSUE: frozenset({Role.EXPENSE_CLERK}),
    VoucherType.CUSTODY_SETTLEMENT: frozenset({Role.EXPENSE_CLERK}),
    VoucherType.BANK_CHARGE: frozenset({Role.EXPENSE_CLERK}),
    VoucherType.FC_CONVERSION: frozenset({Role.EXPENSE_CLERK}),
}
# سندا العهدة. التسوية والاستعاضة مسارهما من قرار الوكيل المؤكَّد (`path_for`).
CUSTODY_TYPES = frozenset({VoucherType.CUSTODY_ISSUE, VoucherType.CUSTODY_SETTLEMENT})
PATH_OF: dict[str, str] = {
    VoucherType.PAYMENT: Path.FULL,
    VoucherType.TRANSFER: Path.MEDIUM,
    VoucherType.RECEIPT: Path.RECEIPT,
    VoucherType.JOURNAL: Path.ADJUSTMENT,
    VoucherType.ADVANCE: Path.FULL,
    VoucherType.PAYROLL: Path.FULL,
    VoucherType.CUSTODY_ISSUE: Path.FULL,
    VoucherType.BANK_CHARGE: Path.BANK_CHARGE,
    VoucherType.FC_CONVERSION: Path.MEDIUM,
}
# ما ينشئه المستخدم من نموذج السند. كشف المرتبات يُولَّد من شاشته.
FORM_TYPES = tuple(kind for kind in PREPARERS if kind != VoucherType.PAYROLL)
# الأغراض التي يدخلها المدير المالي بيده. الافتتاحي يولّده المعالج.
MANUAL_PURPOSES = (
    JournalPurpose.YEAR_END_ADJUSTMENT,
    JournalPurpose.WRITE_OFF,
    JournalPurpose.CASH_CORRECTION,
)

# رموز لها حكم خاص في القسم 8.7.
DEPOSITS = "21102"
DEDUCTION_LIABILITIES = frozenset({"21103", "21104", "21105", "21106"})
ADVANCES = "11301"
RECEIVABLES = frozenset({ADVANCES, "11303"})
OVERTIME = "52204"
OPENING_EQUITY = "31101"
BANK_CHARGES = "54208"
WRITE_OFF_EXPENSE = "54211"
FEE_REFUND = "41901"
# القسم 13: ما يُقبض بالعملة يبقى في 21201، وما يُصرف منها يقابله إيراد مساوٍ في 41203 (R36).
FC_REVENUE = "41203"
RECEIVABLE_ERRORS = "11303"
PRIOR_YEAR_RECOVERY = "41204"

PAYING_KINDS = frozenset({AccountKind.BANK, AccountKind.CASH})
CASH_KINDS = frozenset({AccountKind.BANK, AccountKind.CASH, AccountKind.RESERVE_FUND})
# قيد تسوية يمس واحداً منها يؤكده العميد بعد المراجع (القسم 8.6).
DEAN_KINDS = CASH_KINDS | {AccountKind.CUSTODY, AccountKind.FC_HOLDING}

# لا يُصرف منهما لمستفيد، فلا طريقة دفع.
WITHOUT_METHOD = frozenset(
    {
        VoucherType.TRANSFER,
        VoucherType.CUSTODY_SETTLEMENT,
        VoucherType.BANK_CHARGE,
        VoucherType.FC_CONVERSION,
    }
)
# تاريخ القيد يكتبه المُعدّ كما في مستنده (R5). في غيرها يحدده أمين الخزينة عند الصرف.
DATED_BY_PREPARER = frozenset({VoucherType.RECEIPT, VoucherType.JOURNAL, VoucherType.BANK_CHARGE})
# الأنواع التي تحرّك حساب عملة أجنبية (القسم 13.2).
FC_TYPES = frozenset({VoucherType.RECEIPT, VoucherType.PAYMENT, VoucherType.FC_CONVERSION})

# اتجاه السند الأصلي في تصحيح النقد: دائن حساب النقد (صرف) أو مدينه (قبض).
CASH_CREDITED = frozenset(
    {
        VoucherType.PAYMENT,
        VoucherType.PAYROLL,
        VoucherType.ADVANCE,
        VoucherType.CUSTODY_ISSUE,
        VoucherType.BANK_CHARGE,
    }
)
CASH_DEBITED = frozenset({VoucherType.RECEIPT})


@dataclass(frozen=True)
class Problem:
    code: str
    message: str
    field: str = ""
    line: int | None = None
    details: dict = dataclasses.field(default_factory=dict)
    # نقص تُصلحه تكملة المسودة: لا يمنع الحفظ، ويمنع الإرسال.
    incomplete: bool = False

    def error(self) -> AppError:
        details = dict(self.details)
        if self.line is not None:
            details["line"] = self.line
        name = self.field
        if self.line is not None:
            name = f"lines.{self.line}.{self.field}" if self.field else f"lines.{self.line}"
        return AppError(
            self.code,
            self.message,
            fields={name: [self.message]} if name else None,
            details=details,
        )


def check(
    draft: Draft,
    *,
    complete: bool,
    attachments: int = 0,
    on_date: datetime.date | None = None,
) -> None:
    """يرفع أول مخالفة. الحفظ يتجاوز النقص، والإرسال والترحيل لا يتجاوزان شيئاً.

    `on_date`: تاريخ القيد عند الترحيل. قبله تاريخ المسودة إن كتبه مُعدّها، وإلا اليوم.
    """
    for problem in problems(draft, attachments=attachments, on_date=on_date):
        if complete or not problem.incomplete:
            raise problem.error()


def net_problems(draft: Draft, computed) -> list[Problem]:
    """ما يُصرف للمستفيد بعد استقطاعاته يبقى أكبر من صفر. القواعد نفسها قد تتغير حتى الصرف."""
    extended = extensions.net_problems(draft.type, computed)
    if extended is not None:
        return extended
    return [
        Problem(
            "NET_NOT_POSITIVE",
            f"استقطاعات {row.payee.name if row.payee else 'المستفيد'} {_money(row.deductions)} "
            f"لا تقل عن مبلغه {_money(row.gross)}، فلا يبقى ما يُصرف له.",
            "lines",
            details={"gross": _plain(row.gross), "deductions": _plain(row.deductions)},
            incomplete=True,
        )
        for row in computed.payees
        if row.deductions and row.net <= 0
    ]


# ---------- المسار ----------


def dean_confirms(draft: Draft) -> bool:
    """القسم 8.6: إعدام الذمة دائماً، وتسوية نهاية السنة التي تمس النقد أو 21201."""
    if draft.journal_purpose == JournalPurpose.WRITE_OFF:
        return True
    if draft.journal_purpose == JournalPurpose.YEAR_END_ADJUSTMENT:
        return any(line.account.kind in DEAN_KINDS for line in draft.lines)
    # تصحيح الأرصدة الافتتاحية يعكس قيداً مرحَّلاً: المراجع ثم العميد (QUESTIONS 291).
    return is_opening_correction(draft)


def is_opening_correction(draft: Draft) -> bool:
    return draft.journal_purpose == JournalPurpose.OPENING and draft.corrects_voucher is not None


def type_path(kind: str) -> str:
    """مسار النوع. تسوية العهدة بمسارها الساري: قرار الوكيل بعد تأكيد العميد (القسم 11)."""
    if kind == VoucherType.CUSTODY_SETTLEMENT:
        return FinancialPolicy.load().custody_settlement_path
    return PATH_OF[kind]


def path_for(draft: Draft) -> str:
    """مسار السند. إنشاء العهدة ورفع سقفها بالمسار الكامل، والاستعاضة بمسار التسوية."""
    if draft.type == VoucherType.CUSTODY_ISSUE and draft.replenishes is not None:
        return type_path(VoucherType.CUSTODY_SETTLEMENT)
    return type_path(draft.type)


def route_for(draft: Draft) -> tuple:
    path = path_for(draft)
    confirmer = None
    if path == Path.RECEIPT:
        cash = draft.cash_account
        is_cash = cash is not None and cash.kind == AccountKind.CASH
        confirmer = Station.TREASURER if is_cash else Station.FINANCE_MANAGER
    return paths.route(path, confirmer=confirmer, dean_confirms=dean_confirms(draft))


# ---------- الحسابات المسموحة (القسم 8.7) ----------


def payment_account_allowed(account: Account) -> bool:
    if account.code in DEDUCTION_LIABILITIES or account.code in (DEPOSITS, FEE_REFUND):
        return True
    if account.is_system or account.payroll_only:
        return False
    if account.kind == AccountKind.FIXED_ASSET:
        return True
    return account.type == AccountType.EXPENSE and account.code not in (
        BANK_CHARGES,
        WRITE_OFF_EXPENSE,
    )


def receipt_account_allowed(account: Account) -> bool:
    if account.code == DEPOSITS or account.code in RECEIVABLES:
        return True
    return (
        account.type == AccountType.REVENUE and not account.is_system and account.code != FEE_REFUND
    )


def transfer_account_allowed(account: Account) -> bool:
    return account.kind in CASH_KINDS


def advance_account_allowed(account: Account) -> bool:
    return account.code == ADVANCES


def payroll_account_allowed(account: Account) -> bool:
    """سطور الكشف يكتبها النظام: حسابات المرتبات، و52204 للعمل الإضافي داخل الكشف."""
    return account.payroll_only or account.code == OVERTIME


def custody_account_allowed(account: Account) -> bool:
    return account.kind == AccountKind.CUSTODY


def settlement_account_allowed(account: Account) -> bool:
    """مصروف خرج من العهدة. العمل الإضافي بأمره من الكشف أو من سند صرف، فلا يُدفع من عهدة."""
    return (
        account.type == AccountType.EXPENSE
        and not account.is_system
        and not account.payroll_only
        and account.code not in (BANK_CHARGES, WRITE_OFF_EXPENSE, OVERTIME)
    )


def bank_charge_account_allowed(account: Account) -> bool:
    return account.code == BANK_CHARGES


def conversion_account_allowed(account: Account) -> bool:
    """تحويل العملة: الحساب المستلم بنك أو خزينة بالجنيه."""
    return account.kind in PAYING_KINDS and not account.currency


def journal_account_allowed(account: Account, purpose: str) -> bool:
    """ما يُكتب يدوياً في قيد بهذا الغرض. الجانب والمبلغ يُفحصان بعده.

    11301 لا يُكتب عليه بيد إلا إعداماً مربوطاً بسلفته (القسم 14.4): كل حركة عليه تغيّر أقساط
    سلفة بعينها، وإلا انكسر I6.
    """
    if account.code == ADVANCES:
        return purpose == JournalPurpose.WRITE_OFF
    if purpose == JournalPurpose.CASH_CORRECTION:
        return account.kind in CASH_KINDS
    if purpose == JournalPurpose.WRITE_OFF:
        return account.code == WRITE_OFF_EXPENSE or account.code in RECEIVABLES
    if purpose == JournalPurpose.YEAR_END_ADJUSTMENT:
        if account.kind == AccountKind.FC_HOLDING:
            return True
        return not (account.is_system or account.payroll_only or account.code == WRITE_OFF_EXPENSE)
    return False


def opening_account_allowed(account: Account) -> bool:
    """الأرصدة الافتتاحية: الأصول والالتزامات، ومنها 21201 و21103 إلى 21106 (القسم 8.6)."""
    if account.kind == AccountKind.FC_HOLDING:
        return True
    return account.type in (AccountType.ASSET, AccountType.LIABILITY) and not account.is_system


_LINE_RULE = {
    VoucherType.PAYMENT: payment_account_allowed,
    VoucherType.RECEIPT: receipt_account_allowed,
    VoucherType.TRANSFER: transfer_account_allowed,
    VoucherType.ADVANCE: advance_account_allowed,
    VoucherType.PAYROLL: payroll_account_allowed,
    VoucherType.CUSTODY_ISSUE: custody_account_allowed,
    VoucherType.CUSTODY_SETTLEMENT: settlement_account_allowed,
    VoucherType.BANK_CHARGE: bank_charge_account_allowed,
    VoucherType.FC_CONVERSION: conversion_account_allowed,
}


def line_rule(kind: str):
    """قاعدة حسابات سطور هذا النوع (القسم 8.7). إعادة التصنيف تنقل إلى حساب تقبله القاعدة نفسها."""
    return _LINE_RULE[kind]


def line_accounts(kind: str, purpose: str = ""):
    """حسابات السطور التي يعرضها نموذج هذا النوع."""
    rows = Account.objects.filter(is_postable=True, is_active=True, currency="").order_by("code")
    if kind == VoucherType.JOURNAL:
        # 11301 في الإعدام يُختار من سلفة الموظف، لا من قائمة الحسابات.
        return [a for a in rows if journal_account_allowed(a, purpose) and a.code != ADVANCES]
    rule = _LINE_RULE.get(kind)
    return [a for a in rows if rule is not None and rule(a)]


def cash_accounts(kind: str):
    """حسابات الصرف أو القبض لهذا النوع. حساب العملة الأجنبية لأنواع حركاته وحدها (القسم 13.2)."""
    if kind == VoucherType.JOURNAL:
        return []
    kinds = CASH_KINDS if kind == VoucherType.TRANSFER else PAYING_KINDS
    rows = Account.objects.filter(is_postable=True, is_active=True, kind__in=kinds).order_by("code")
    if kind == VoucherType.BANK_CHARGE:
        return list(rows.filter(kind=AccountKind.BANK, currency=""))
    if kind == VoucherType.FC_CONVERSION:
        return list(rows.exclude(currency=""))
    if kind in FC_TYPES:
        return list(rows)
    return list(rows.filter(currency=""))


# ---------- الفحص ----------


def _money(value: Decimal) -> str:
    return f"{value:,.2f}"


def _plain(value: Decimal) -> str:
    """المبلغ في تفاصيل الخطأ: نص بخانتين، كما في كل رد (ARCHITECTURE 3.1)."""
    return f"{value:.2f}"


def _name(account: Account) -> str:
    return f"{account.code} {account.name}"


def problems(
    draft: Draft, *, attachments: int = 0, on_date: datetime.date | None = None
) -> list[Problem]:
    if draft.type not in PREPARERS:
        return [Problem("VOUCHER_TYPE_UNAVAILABLE", "هذا النوع من السندات غير متاح بعد.", "type")]
    found: list[Problem] = []
    found += _common(draft)
    found += _journal(draft) if draft.is_journal else _typed(draft)
    found += _balance_limits(draft, on_date)
    found += _attachments(draft, attachments)
    found += extensions.problems(draft)
    return found


def _common(draft: Draft) -> list[Problem]:
    found = []
    # R4: بيان لا يقل عن خمسة أحرف بعد حذف الفراغات كلها، لا ما في طرفيه وحده. النص يُحفظ بفواصله.
    if len("".join(draft.description.split())) < 5:
        found.append(
            Problem(
                "DESCRIPTION_TOO_SHORT",
                "اكتب بياناً للسند لا يقل عن خمسة أحرف.",
                "description",
            )
        )
    if not any(line.value for line in draft.lines) and not draft.cash_returned:
        found.append(
            Problem("LINES_REQUIRED", "أضف سطراً واحداً على الأقل بمبلغه.", "lines", incomplete=True)
        )
    for no, line in enumerate(draft.lines, start=1):
        account = line.account
        if not account.is_postable:
            found.append(
                Problem(
                    "ACCOUNT_NOT_POSTABLE",
                    f"الحساب {_name(account)} ليس حساب ترحيل. اختر حساباً من المستوى الرابع.",
                    "account",
                    no,
                )
            )
        elif not account.is_active:
            found.append(
                Problem("ACCOUNT_INACTIVE", f"الحساب {_name(account)} معطَّل.", "account", no)
            )
        if line.payee is not None and not draft.system:
            if line.payee.merged_into_id:
                found.append(
                    Problem(
                        "PAYEE_MERGED",
                        f"المستفيد {line.payee.name} دُمج في {line.payee.root.name}. اختر السجل الباقي.",
                        "payee",
                        no,
                    )
                )
            elif not line.payee.is_active:
                found.append(
                    Problem("PAYEE_INACTIVE", f"المستفيد {line.payee.name} معطَّل.", "payee", no)
                )
        if account.requires_payee and line.payee is None:
            found.append(
                Problem(
                    "PAYEE_REQUIRED",
                    f"الحساب {_name(account)} يلزمه مستفيد.",
                    "payee",
                    no,
                    incomplete=True,
                )
            )
        if account.currency and not draft.system:
            found.append(
                Problem(
                    "FC_NOT_AVAILABLE",
                    f"الحساب {_name(account)} بعملة أجنبية: يُحرَّك بسند قبض فيه أو صرف منه أو "
                    "تحويل عملة، لا بسطر عليه.",
                    "account",
                    no,
                )
            )
    return found


# القسم 8.5 لما صُرف ورقياً. وتحويل العملة معه بقرار المالك (السؤال 226): تحويل وقع قبل نهاية
# السنة ولم يُسجَّل يُدخل بتاريخه، فلا يبقى رصيد آخر يوم مانعاً للإقفال بلا مخرج (R37).
LATE_TYPES = frozenset({VoucherType.PAYMENT, VoucherType.FC_CONVERSION})
_LATE_ONLY = "الإدخال المتأخر لسند الصرف وسند تحويل العملة وحدهما."


def _late_entry(draft: Draft) -> list[Problem]:
    if not draft.late_entry:
        return []
    found = []
    if draft.type not in LATE_TYPES:
        found.append(Problem("LATE_ENTRY_NOT_ALLOWED", _LATE_ONLY, "late_entry"))
    elif FinancialPolicy.load().offline_payment_policy != OfflinePaymentPolicy.PAPER_THEN_ENTER:
        found.append(
            Problem(
                "LATE_ENTRY_NOT_ALLOWED",
                "سياسة الكلية توقف الصرف عند انقطاع الاتصال، فلا إدخال متأخراً.",
                "late_entry",
            )
        )
    if len(draft.late_entry_reason) < 5:
        found.append(
            Problem(
                "LATE_ENTRY_REASON_REQUIRED",
                "اكتب سبب الإدخال المتأخر.",
                "late_entry_reason",
                incomplete=True,
            )
        )
    if not draft.paper_ref:
        found.append(
            Problem("PAPER_REF_REQUIRED", "اكتب مرجع المستند الورقي.", "paper_ref", incomplete=True)
        )
    return found


def _typed(draft: Draft) -> list[Problem]:
    """كل سند غير القيد اليدوي: حساب النقد، وطريقة الدفع، وحسابات السطور."""
    found = _late_entry(draft)
    kind = draft.type
    if draft.journal_purpose or draft.corrects_voucher is not None:
        found.append(
            Problem(
                "PURPOSE_NOT_ALLOWED", "الغرض والسند الأصلي للقيد اليدوي وحده.", "journal_purpose"
            )
        )
    cash = draft.cash_account
    allowed_kinds = CASH_KINDS if kind == VoucherType.TRANSFER else PAYING_KINDS
    if kind == VoucherType.BANK_CHARGE:
        allowed_kinds = frozenset({AccountKind.BANK})
    settling = kind == VoucherType.CUSTODY_SETTLEMENT
    if settling and not draft.cash_returned:
        # التسوية لا تحرّك نقداً إلا ما أعاده الأمين.
        if cash is not None:
            found.append(
                Problem(
                    "CASH_ACCOUNT_NOT_ALLOWED",
                    "حساب النقد في التسوية لما أعاده الأمين. اكتب المبلغ المُعاد أو احذف الحساب.",
                    "cash_account",
                )
            )
    elif cash is None:
        label = "حساب الصرف"
        if kind == VoucherType.RECEIPT:
            label = "حساب القبض"
        elif kind == VoucherType.BANK_CHARGE:
            label = "حساب البنك الذي خصم العمولة"
        elif kind == VoucherType.FC_CONVERSION:
            label = "حساب العملة الأجنبية المحوَّل منه"
        elif settling:
            label = "الحساب الذي أُعيد إليه النقد"
        found.append(
            Problem("CASH_ACCOUNT_REQUIRED", f"اختر {label}.", "cash_account", incomplete=True)
        )
    elif cash.kind not in allowed_kinds or not cash.is_postable:
        wanted = "حساب بنك" if kind == VoucherType.BANK_CHARGE else "حساب بنك ولا خزينة"
        found.append(
            Problem("CASH_ACCOUNT_INVALID", f"الحساب {_name(cash)} ليس {wanted}.", "cash_account")
        )
    elif not cash.is_active:
        found.append(Problem("ACCOUNT_INACTIVE", f"الحساب {_name(cash)} معطَّل.", "cash_account"))
    elif cash.currency and kind not in FC_TYPES:
        found.append(
            Problem(
                "FC_NOT_AVAILABLE",
                f"الحساب {_name(cash)} بعملة أجنبية: يُحرَّك بسند قبض أو صرف أو تحويل عملة وحدها.",
                "cash_account",
            )
        )
    elif kind == VoucherType.FC_CONVERSION and not cash.currency:
        found.append(
            Problem(
                "FC_ACCOUNT_REQUIRED",
                "تحويل العملة من حساب عملة أجنبية إلى حساب بالجنيه.",
                "cash_account",
            )
        )
    if draft.is_fc:
        found += _foreign(draft)

    if kind in WITHOUT_METHOD:
        if draft.payment_method:
            found.append(
                Problem(
                    "PAYMENT_METHOD_NOT_ALLOWED",
                    f"{VoucherType(kind).label} بلا طريقة دفع.",
                    "payment_method",
                )
            )
        if kind in (VoucherType.TRANSFER, VoucherType.FC_CONVERSION) and len(draft.lines) > 1:
            found.append(
                Problem("TRANSFER_SINGLE_LINE", "سند التحويل سطر واحد: الحساب المستلم.", "lines")
            )
    elif not draft.payment_method:
        found.append(
            Problem(
                "PAYMENT_METHOD_REQUIRED", "اختر طريقة الدفع.", "payment_method", incomplete=True
            )
        )
    elif cash is not None and (cash.kind == AccountKind.CASH) != (
        draft.payment_method == PaymentMethod.CASH
    ):
        found.append(
            Problem(
                "PAYMENT_METHOD_MISMATCH",
                "طريقة الدفع لا تطابق الحساب: النقد من الخزينة، والشيك والتحويل من البنك.",
                "payment_method",
            )
        )

    # تاريخ القيد: القبض بتاريخ مستنده، والصرف والتحويل يحدده أمين الخزينة عند الصرف.
    if kind == VoucherType.RECEIPT:
        found += _effective_date(draft, "تاريخ القبض كما في المستند")
    elif kind == VoucherType.BANK_CHARGE:
        found += _effective_date(draft, "تاريخ العمولة كما في كشف البنك")
    rule = _LINE_RULE[kind]
    if draft.is_fc and kind == VoucherType.RECEIPT:
        # القسم 13.2: دائن القبض بالعملة 21201، يكتبه النظام.
        rule = _fc_holding
    label = VoucherType(kind).label
    classes = set()
    for no, line in enumerate(draft.lines, start=1):
        if line.debit or line.credit:
            found.append(
                Problem("LINE_SIDES_NOT_ALLOWED", "المدين والدائن للقيد اليدوي وحده.", "amount", no)
            )
        if not rule(line.account):
            found.append(
                Problem(
                    "ACCOUNT_NOT_ALLOWED",
                    f"الحساب {_name(line.account)} لا يُكتب عليه في {label}.",
                    "account",
                    no,
                    {"account": line.account.code},
                )
            )
        elif kind == VoucherType.TRANSFER and cash is not None and line.account.pk == cash.pk:
            found.append(
                Problem(
                    "TRANSFER_SAME_ACCOUNT",
                    "الحساب المستلم هو الحساب المحوَّل منه. اختر حساباً آخر.",
                    "account",
                    no,
                )
            )
        classes.add(line.account.payment_class)
    # R42: المدفوعات للأفراد والمشتريات لا تجتمع في سند.
    if kind == VoucherType.PAYMENT and {PaymentClass.PERSONAL, PaymentClass.PURCHASE} <= classes:
        found.append(
            Problem(
                "PAYMENT_CLASSES_MIXED",
                "لا يجتمع في سند واحد مدفوعات لأفراد ومشتريات. افصل كل منهما في سند.",
                "lines",
            )
        )
    return found


def _fc_holding(account: Account) -> bool:
    return account.kind == AccountKind.FC_HOLDING


def _foreign(draft: Draft) -> list[Problem]:
    """القسم 13: سعر صرف اليوم، ومبلغ بالعملة لكل سطر، وما يخرج لا يتجاوز رصيد العملة."""
    found = []
    cash = draft.cash_account
    if draft.fx_rate is None or draft.fx_rate <= 0:
        found.append(
            Problem(
                "FX_RATE_REQUIRED",
                f"اكتب سعر صرف اليوم للعملة {cash.currency}: به تُحسب قيمة السند بالجنيه.",
                "fx_rate",
            )
        )
    if draft.type == VoucherType.RECEIPT:
        return found
    if draft.type == VoucherType.PAYMENT:
        for no, line in enumerate(draft.lines, start=1):
            if line.account.payment_class != PaymentClass.PURCHASE:
                found.append(
                    Problem(
                        "FC_PURCHASE_ONLY",
                        "الصرف من حساب العملة الأجنبية للمشتريات وحدها.",
                        "account",
                        no,
                        {"account": line.account.code},
                    )
                )
    leaving = draft.fc_total
    held = balances.fc_balance(cash)
    if leaving > held:
        found.append(
            Problem(
                "FC_BALANCE_EXCEEDED",
                f"المبلغ {_money(leaving)} {cash.currency} أكبر من رصيد {_name(cash)} بالعملة، "
                f"وهو {_money(max(held, ZERO))}.",
                "lines",
                details={"balance": _plain(held), "requested": _plain(leaving)},
            )
        )
    return found


def _effective_date(draft: Draft, label: str) -> list[Problem]:
    if draft.effective_date is None:
        return [
            Problem("EFFECTIVE_DATE_REQUIRED", f"اكتب {label}.", "effective_date", incomplete=True)
        ]
    if draft.effective_date > time.today():
        return [
            Problem(
                "DATE_FUTURE", "التاريخ هو يوم الحركة الفعلي، فلا يكون قادماً.", "effective_date"
            )
        ]
    early = dates.before_go_live(draft.effective_date)
    if early is not None:
        return [Problem(early.app_code, early.message, "effective_date", details=early.details)]
    return []


def _journal(draft: Draft) -> list[Problem]:
    found = []
    purpose = draft.journal_purpose
    if draft.cash_account is not None or draft.payment_method:
        found.append(
            Problem(
                "CASH_ACCOUNT_NOT_ALLOWED",
                "القيد اليدوي بلا حساب صرف ولا طريقة دفع: حساباته في سطوره.",
                "cash_account",
            )
        )
    if draft.late_entry:
        found.append(Problem("LATE_ENTRY_NOT_ALLOWED", _LATE_ONLY, "late_entry"))
    if purpose not in JournalPurpose.values:
        found.append(
            Problem(
                "PURPOSE_REQUIRED",
                "القيد اليدوي يُقبل لأغراضه المحددة وحدها. اختر غرض القيد.",
                "journal_purpose",
            )
        )
        return found
    if purpose == JournalPurpose.OPENING and not draft.system:
        found.append(
            Problem(
                "PURPOSE_NOT_MANUAL",
                "الأرصدة الافتتاحية تُدخل في معالج الإعداد، والنظام يكوّن قيدها.",
                "journal_purpose",
            )
        )
        return found
    if (
        purpose not in (JournalPurpose.CASH_CORRECTION, JournalPurpose.OPENING)
        and draft.corrects_voucher is not None
    ):
        found.append(
            Problem(
                "CORRECTION_ORIGINAL_NOT_ALLOWED",
                "السند الأصلي لقيد تصحيح الحساب النقدي وحده.",
                "corrects_voucher",
            )
        )

    found += _effective_date(draft, "تاريخ القيد")
    debit = credit = ZERO
    for no, line in enumerate(draft.lines, start=1):
        if line.amount:
            found.append(
                Problem("LINE_SIDE_REQUIRED", "سطر القيد اليدوي مدين أو دائن.", "amount", no)
            )
        if line.debit and line.credit:
            found.append(Problem("LINE_TWO_SIDED", "السطر مدين أو دائن، لا الاثنان.", "debit", no))
        debit += line.debit
        credit += line.credit
        found += _journal_line(draft, no, line)
    if debit != credit:
        found.append(
            Problem(
                "JOURNAL_UNBALANCED",
                f"القيد غير متوازن: مدينه {_money(debit)} ودائنه {_money(credit)}.",
                "lines",
                details={"debit": _plain(debit), "credit": _plain(credit)},
                incomplete=True,
            )
        )
    if purpose == JournalPurpose.YEAR_END_ADJUSTMENT:
        found += _year_end(draft)
    elif purpose == JournalPurpose.WRITE_OFF:
        found += _write_off(draft)
    elif purpose == JournalPurpose.CASH_CORRECTION:
        found += _cash_correction(draft)
    elif purpose == JournalPurpose.OPENING:
        found += _opening(draft)
    return found


def _journal_line(draft: Draft, no: int, line: LineInput) -> list[Problem]:
    account, purpose = line.account, draft.journal_purpose
    if purpose == JournalPurpose.OPENING:
        allowed = account.code == OPENING_EQUITY or opening_account_allowed(account)
    else:
        allowed = journal_account_allowed(account, purpose)
    if not allowed:
        if account.is_system:
            message = f"الحساب {_name(account)} يكتب عليه النظام وحده، فلا يُكتب عليه سطر يدوي."
            return [Problem("ACCOUNT_SYSTEM", message, "account", no, {"account": account.code})]
        label = JournalPurpose(purpose).label
        message = f"الحساب {_name(account)} لا يُكتب عليه في قيد غرضه «{label}»."
        return [Problem("ACCOUNT_NOT_ALLOWED", message, "account", no, {"account": account.code})]
    # القسم 8.7: سطر دائن على حسابات الاستقطاع والدمغة يولّده النظام وحده (R26).
    if account.code in DEDUCTION_LIABILITIES and line.credit and not draft.system:
        return [
            Problem(
                "DEDUCTION_LINE_MANUAL",
                f"سطور الاستقطاع والدمغة على {_name(account)} يحسبها النظام، ولا تُكتب بيد.",
                "credit",
                no,
                {"account": account.code},
            )
        ]
    return []


def _year_end(draft: Draft) -> list[Problem]:
    """القسم 8.6: في سنة انتهى آخر يوم فيها ولم تُقفل نهائياً."""
    if draft.effective_date is None:
        return []
    year = FiscalYear.objects.filter(
        start_date__lte=draft.effective_date, end_date__gte=draft.effective_date
    ).first()
    if year is None:
        return [Problem("PERIOD_NOT_FOUND", "لا سنة مالية تحوي هذا التاريخ.", "effective_date")]
    if year.status == YearStatus.CLOSED:
        return [
            Problem(
                "YEAR_CLOSED", f"السنة {year.year} مقفلة نهائياً ولا تقبل تسوية.", "effective_date"
            )
        ]
    if year.end_date >= time.today():
        return [
            Problem(
                "ADJUSTMENT_YEAR_NOT_ENDED",
                f"تسوية نهاية السنة لسنة انتهى آخر يوم فيها. السنة {year.year} ما زالت جارية، "
                "والمصروف والقبض فيها بسنداتهما.",
                "effective_date",
            )
        ]
    return []


def _write_off(draft: Draft) -> list[Problem]:
    """القسم 8.6: مدين 54211، دائن 11303 أو 11301 بمستفيده. و11301 بسلفته (القسم 14.4)."""
    found = []
    for no, line in enumerate(draft.lines, start=1):
        code = line.account.code
        if (code == ADVANCES) != (line.staff_advance is not None):
            message = (
                "إعدام السلفة يُربط بالسلفة التي يُعدم رصيدها."
                if code == ADVANCES
                else "السلفة تُربط بسطر الإعدام على 11301 وحده."
            )
            found.append(
                Problem("WRITE_OFF_ADVANCE_LINK", message, "staff_advance", no, incomplete=True)
            )
        if code == WRITE_OFF_EXPENSE and line.credit:
            found.append(
                Problem("WRITE_OFF_SIDE", "حساب إعدام الذمم مدين في قيد الإعدام.", "credit", no)
            )
        if code in RECEIVABLES and line.debit:
            found.append(
                Problem("WRITE_OFF_SIDE", "الذمة المعدومة دائنة في قيد الإعدام.", "debit", no)
            )
    return found


def cash_amount(voucher: Voucher) -> Decimal:
    """ما حرّكه السند الأصلي على حسابه النقدي."""
    return voucher.net_total


def recovered_so_far(original: Voucher) -> Decimal:
    """ما عاد من نقد السند الأصلي بعكس مرحَّل: استُرد نقداً أو حُمّل ذمة (القسم 14.3)."""
    return sum((row.net_amount for row in original.reversals.filter(status="POSTED")), ZERO)


def corrected_so_far(original: Voucher, *, exclude: Voucher | None = None) -> Decimal:
    """ما صُحّح من نقد السند الأصلي بقيود مرحَّلة."""
    rows = Voucher.objects.filter(
        corrects_voucher=original,
        journal_purpose=JournalPurpose.CASH_CORRECTION,
        status__in=POSTED,
    )
    if exclude is not None:
        rows = rows.exclude(pk=exclude.pk)
    return sum((row.gross_total for row in rows), ZERO)


def _cash_correction(draft: Draft) -> list[Problem]:
    """القسم 8.6: حسابان نقديان بالعملة نفسها، أحدهما حساب السند الأصلي، وبالاتجاه الذي يصحّحه."""
    original = draft.corrects_voucher
    if original is None:
        return [
            Problem(
                "CORRECTION_ORIGINAL_REQUIRED",
                "تصحيح الحساب النقدي يلزمه السند الأصلي الذي يصحّحه.",
                "corrects_voucher",
            )
        ]
    wrong = original.cash_account
    if (
        original.status != VoucherStatus.PAID
        or wrong is None
        or original.type not in CASH_CREDITED | CASH_DEBITED
    ):
        return [
            Problem(
                "CORRECTION_ORIGINAL_INVALID",
                "السند الأصلي يجب أن يكون سند صرف أو قبض مرحَّلاً وغير معكوس.",
                "corrects_voucher",
            )
        ]
    lines = [line for line in draft.lines if line.debit or line.credit]
    if len(draft.lines) > 2:
        return [Problem("CORRECTION_TWO_LINES", "قيد التصحيح سطران: مدين ودائن.", "lines")]
    if len(lines) < 2:
        return []
    debit = next((line for line in lines if line.debit), None)
    credit = next((line for line in lines if line.credit), None)
    if debit is None or credit is None:
        return []
    found = []
    if debit.account.pk == credit.account.pk or debit.account.currency != credit.account.currency:
        found.append(
            Problem(
                "CORRECTION_ACCOUNTS",
                "قيد التصحيح بين حسابين نقديين مختلفين بالعملة نفسها.",
                "lines",
            )
        )
    # صرف سُجّل دائناً على الحساب الخطأ: يُرد إليه مديناً. والقبض بعكسه.
    restored, charged = (debit, credit) if original.type in CASH_CREDITED else (credit, debit)
    if restored.account.pk != wrong.pk or charged.account.pk == wrong.pk:
        side = "مديناً" if original.type in CASH_CREDITED else "دائناً"
        found.append(
            Problem(
                "CORRECTION_DIRECTION",
                f"السند الأصلي مسجَّل على {_name(wrong)}، فتصحيحه يجعل هذا الحساب {side} "
                "والحساب الصحيح في الجانب الآخر.",
                "lines",
            )
        )
    # القسم 8.6: الباقي = نقد السند − ما صُحّح − ما استُرد.
    remaining = (
        cash_amount(original)
        - corrected_so_far(original, exclude=draft.voucher)
        - recovered_so_far(original)
    )
    if debit.debit > remaining:
        found.append(
            Problem(
                "CORRECTION_EXCEEDS_ORIGINAL",
                f"مبلغ التصحيح {_money(debit.debit)} أكبر مما بقي من نقد السند الأصلي "
                f"{_money(remaining)}.",
                "lines",
                details={"remaining": _plain(remaining), "requested": _plain(debit.debit)},
            )
        )
    return found


def _opening(draft: Draft) -> list[Problem]:
    go_live = fiscal_service.go_live_date()
    if go_live is None or draft.effective_date != go_live:
        return [
            Problem(
                "OPENING_DATE",
                "القيد الافتتاحي بتاريخ بدء التشغيل. احفظ الأرصدة من المعالج من جديد.",
                "effective_date",
            )
        ]
    return _opening_correction(draft)


# ---------- تصحيح الأرصدة الافتتاحية (QUESTIONS 291) ----------


@dataclass(frozen=True, kw_only=True)
class OpeningChange:
    """رصيد حساب (ومستفيده) في القيد الافتتاحي الساري وفي تصحيحه، بطبيعة الحساب."""

    account: Account
    payee: Payee | None
    before: Decimal
    after: Decimal
    fc_before: tuple | None = None
    fc_after: tuple | None = None
    # سطره في التصحيح. None: حُذف منه.
    line_no: int | None = None

    @property
    def difference(self) -> Decimal:
        return self.after - self.before

    @property
    def changed(self) -> bool:
        return self.before != self.after or self.fc_before != self.fc_after


def _fc(line) -> tuple | None:
    return (line.fc_amount, line.fx_rate) if line.fc_amount is not None else None


def opening_changes(original: Voucher, lines) -> list[OpeningChange]:
    """كل حساب في القيد الساري أو في سطور تصحيحه، بترتيب رموز الحسابات. ومنها سطر 31101."""
    found: dict[tuple[int, int | None], dict] = {}

    def slot(account, payee):
        root = payee.root if payee is not None else None
        key = (account.pk, root.pk if root is not None else None)
        return found.setdefault(
            key, {"account": account, "payee": root, "before": ZERO, "after": ZERO}
        )

    for line in original.lines.select_related("account", "payee__merged_into"):
        row = slot(line.account, line.payee)
        row["before"] += balances.natural(line.account.normal_balance, line.debit - line.credit)
        row["fc_before"] = _fc(line)
    for no, line in enumerate(lines, start=1):
        row = slot(line.account, line.payee)
        row["after"] += balances.natural(line.account.normal_balance, line.debit - line.credit)
        row["fc_after"] = _fc(line)
        row["line_no"] = no
    rows = [OpeningChange(**row) for row in found.values()]
    return sorted(rows, key=lambda row: (row.account.code, row.payee.name if row.payee else ""))


def _guard(account: Account) -> str | None:
    """رصيد لا يخالف طبيعته في نهاية أي يوم: `PAYEE` لكل مستفيد، `ACCOUNT` للحساب. None: بلا حد."""
    scope = _limited(account)
    if scope is not None:
        return scope
    if account.kind in CASH_KINDS or account.kind == AccountKind.FC_HOLDING:
        return "ACCOUNT"
    return None


def _opening_correction(draft: Draft) -> list[Problem]:
    """تصحيح قيد افتتاحي مرحَّل: يُعكس الأصل كله ويُرحَّل الصحيح معه بتاريخ بدء التشغيل.

    - الأصل هو القيد الافتتاحي الساري، وفترة تاريخ البدء وسنتها مفتوحتان.
    - تخفيض رصيد نقدية أو بنك أو عهدة أو ذمة أو تأمين أو استقطاع لا يجعله سالباً في أي يوم منذ
      البدء: ما تلاه من حركات صُرف من هذا الرصيد.
    - حساب بعملة أجنبية عليه حركات بعد الافتتاح قُيّمت بسعره، فلا يتغير رصيده الافتتاحي.
    """
    original = draft.corrects_voucher
    if original is None:
        return []
    # ما رُحّل لا يُعاد فحصه: أصله صار معكوساً بترحيله.
    if draft.voucher is not None and draft.voucher.status in POSTED:
        return []
    if original.type != VoucherType.JOURNAL or original.journal_purpose != JournalPurpose.OPENING:
        return [
            Problem(
                "CORRECTION_ORIGINAL_NOT_ALLOWED",
                "تصحيح الأرصدة الافتتاحية أصله القيد الافتتاحي وحده.",
                "corrects_voucher",
            )
        ]
    if original.status != VoucherStatus.PAID:
        return [
            Problem(
                "OPENING_CORRECTION_STALE",
                "القيد الافتتاحي الذي يصححه هذا التصحيح لم يعد سارياً. ألغِ التصحيح وابدأ "
                "من القيد الساري.",
                "corrects_voucher",
            )
        ]
    found = []
    go_live = draft.effective_date
    try:
        ledger_services.open_period(go_live)
    except AppError as error:
        found.append(Problem(error.app_code, error.message, "effective_date"))
    changes = [
        row
        for row in opening_changes(original, draft.lines)
        if row.changed and row.account.code != OPENING_EQUITY
    ]
    reduced: dict[int, Decimal] = {}
    for row in changes:
        account, scope = row.account, _guard(row.account)
        if account.currency and (
            JournalLine.objects.filter(account=account)
            .exclude(entry__source=EntrySource.OPENING)
            .exists()
        ):
            found.append(
                Problem(
                    "OPENING_CORRECTION_FC_MOVED",
                    f"الحساب {_name(account)} بعملة أجنبية، وعليه حركات بعد الافتتاح قُيّمت "
                    "بسعره. رصيده الافتتاحي لا يُصحَّح: يبقى كما رُحّل.",
                    "fc_amount",
                    row.line_no,
                    {"account": account.code},
                )
            )
            continue
        if scope == "ACCOUNT":
            reduced[account.pk] = reduced.get(account.pk, ZERO) + row.difference
        elif scope == "PAYEE" and row.payee is not None and row.difference < 0:
            low = balances.lowest_from(account, go_live, payee=row.payee)
            if low + row.difference < 0:
                who = f"رصيد {row.payee.name} على {_name(account)}"
                found.append(_correction_balance(row, who, low))
    for row in changes:
        delta = reduced.pop(row.account.pk, ZERO)
        if delta >= 0:
            continue
        low = balances.lowest_from(row.account, go_live)
        if low + delta < 0:
            found.append(_correction_balance(row, f"رصيد {_name(row.account)}", low, delta))
    return found


def _correction_balance(row: OpeningChange, who: str, low: Decimal, delta=None) -> Problem:
    delta = row.difference if delta is None else delta
    return Problem(
        "OPENING_CORRECTION_BALANCE",
        f"تخفيض {who} الافتتاحي بمقدار {_money(-delta)} يجعله سالباً: أدنى رصيد له منذ بدء "
        f"التشغيل {_money(low)}، وما تلاه من حركات صُرف منه.",
        "amount",
        row.line_no,
        {
            "account": row.account.code,
            "payee": row.payee.pk if row.payee else None,
            "lowest": _plain(low),
            "reduction": _plain(-delta),
        },
    )


# ---------- حدود الأرصدة (R60) ----------


def _reduces(draft: Draft, line: LineInput) -> Decimal:
    """ما ينقصه السطر من رصيد حسابه بطبيعته. صفر إن كان يزيده."""
    account = line.account
    if draft.is_journal:
        against = line.debit if account.normal_balance == "CREDIT" else line.credit
        return against
    if draft.type == VoucherType.PAYMENT:
        return line.amount if account.normal_balance == "CREDIT" else ZERO
    if draft.type == VoucherType.RECEIPT:
        return line.amount if account.normal_balance == "DEBIT" else ZERO
    return ZERO


def _limited(account: Account) -> str | None:
    """`PAYEE`: الحد رصيد المستفيد. `ACCOUNT`: رصيد الحساب. None: بلا حد رصيد."""
    if account.code in DEDUCTION_LIABILITIES:
        return "ACCOUNT"
    if account.requires_payee and (
        account.code == DEPOSITS
        or account.code in RECEIVABLES
        or account.kind == AccountKind.CUSTODY
    ):
        return "PAYEE"
    return None


def _balance_limits(draft: Draft, on_date: datetime.date | None = None) -> list[Problem]:
    """R60: حد الحساب الذي يلزمه مستفيد على رصيد المستفيد، وسطوره تُجمع.

    الحد رصيد تاريخ القيد لا رصيد اليوم، وما بعده من أيام: تحصيل ذمة قبل نشوئها يجعل رصيد يومه
    سالباً ولو كفاه رصيد اليوم، وتحصيل بأثر رجعي قد يجعل يوماً لاحقاً سالباً.
    الافتتاحي يُنشئ الأرصدة ولا يستهلكها، فلا حد عليه.
    """
    if draft.system:
        return []
    today = time.today()
    date = on_date or draft.effective_date or today
    requested: dict[tuple[int, int | None], Decimal] = {}
    subjects: dict[tuple[int, int | None], tuple] = {}
    for no, line in enumerate(draft.lines, start=1):
        amount = _reduces(draft, line)
        scope = _limited(line.account)
        if not amount or scope is None:
            continue
        payee = line.root_payee if scope == "PAYEE" else None
        if scope == "PAYEE" and payee is None:
            continue
        key = (line.account.pk, payee.pk if payee is not None else None)
        requested[key] = requested.get(key, ZERO) + amount
        subjects.setdefault(key, (line.account, payee, no))
    found = []
    for key, amount in requested.items():
        account, payee, no = subjects[key]
        available = balances.lowest_from(account, date, payee=payee)
        if amount <= available:
            continue
        who = f"رصيد {payee.name} على {_name(account)}" if payee else f"رصيد {_name(account)}"
        details = {
            "account": account.code,
            "payee": payee.pk if payee else None,
            "balance": _plain(max(available, ZERO)),
            "requested": _plain(amount),
        }
        when = ""
        if date < today:
            # قيد يؤرَّخ قبل اليوم: حده أدنى رصيد من تاريخه إلى اليوم.
            when = f" من {date.strftime('%d/%m/%Y')} إلى اليوم"
            details["as_of"] = date.isoformat()
        found.append(
            Problem(
                "BALANCE_EXCEEDED",
                f"المبلغ {_money(amount)} أكبر من {who}{when}، وهو {_money(max(available, ZERO))}.",
                "amount",
                no,
                details,
            )
        )
    return found


# ---------- المرفقات (R19) ----------


def _attachments(draft: Draft, count: int) -> list[Problem]:
    if count:
        return []
    # الكشف مستنداته على سجلاته: كل أمر عمل إضافي وغياب وتسوية بمرفقه (القسم 10.2).
    needing = [
        line.account
        for line in draft.lines
        if line.account.requires_attachment and draft.type != VoucherType.PAYROLL
    ]
    if needing:
        return [
            Problem(
                "ATTACHMENT_REQUIRED",
                f"الحساب {_name(needing[0])} يلزمه مرفق. أرفق المستند ثم أرسل السند.",
                "attachments",
                incomplete=True,
            )
        ]
    if is_opening_correction(draft):
        return [
            Problem(
                "ATTACHMENT_REQUIRED",
                "تصحيح الأرصدة الافتتاحية يلزمه مستند يثبته. أرفقه ثم أرسل التصحيح.",
                "attachments",
                incomplete=True,
            )
        ]
    if draft.is_journal and draft.journal_purpose in MANUAL_PURPOSES:
        return [
            Problem(
                "ATTACHMENT_REQUIRED",
                "هذا القيد يلزمه مرفق يثبته. أرفق المستند ثم أرسله.",
                "attachments",
                incomplete=True,
            )
        ]
    if draft.type == VoucherType.CUSTODY_SETTLEMENT and draft.lines:
        return [
            Problem(
                "ATTACHMENT_REQUIRED",
                "التسوية يلزمها فواتير ما صُرف. أرفقها ثم أرسل السند.",
                "attachments",
                incomplete=True,
            )
        ]
    if draft.late_entry:
        return [
            Problem(
                "ATTACHMENT_REQUIRED",
                "الإدخال المتأخر يلزمه صور التوقيعات الورقية.",
                "attachments",
                incomplete=True,
            )
        ]
    return []


def paper_signature(voucher: Voucher, signed_on: datetime.date | None) -> datetime.date | None:
    """القسم 8.5: كل محطة تؤكد ما وقّعته على الورق، بتاريخه. وما لم يُدخل متأخراً لا يحمله."""
    if not voucher.late_entry:
        return None
    if signed_on is None:
        raise AppError(
            "PAPER_SIGNATURE_REQUIRED",
            "السند أُدخل متأخراً. اكتب تاريخ توقيعك على المستند الورقي.",
            fields={"paper_signed_on": ["اكتب تاريخ توقيعك على الورق."]},
        )
    if signed_on > time.today():
        raise AppError(
            "DATE_FUTURE",
            "تاريخ التوقيع على الورق لا يكون قادماً.",
            fields={"paper_signed_on": ["التاريخ قادم."]},
        )
    return signed_on


def dated_fc_exit_problem(draft: Draft, date: datetime.date) -> None:
    """خروج من حساب عملة يُحسب على رصيد يوم قيده `date` (القسم 13.1، السؤالان 226 و232).

    فلا يتجاوز رصيد ذلك اليوم ولا رصيد أي يوم بعده، ولا يسبق خروجاً مرحَّلاً: سعر ذلك الخروج
    حُسب على رصيد فيه هذا المبلغ، والقيد لا يُعدَّل. يستوي فيه الإدخال المتأخر (القسم 8.5) وسند
    عادي يُسجَّل صرفه بتاريخ سابق.
    """
    cash = draft.cash_account
    if not draft.is_fc or draft.type == VoucherType.RECEIPT:
        return
    if balances.fc_left_after(cash, date):
        raise AppError(
            "FC_LATER_EXIT",
            f"خرجت عملة من {_name(cash)} بتاريخ بعد {date:%d/%m/%Y}، وسعر خروجها حُسب على رصيد "
            "فيه هذا المبلغ. لا يُؤرَّخ قبلها خروج آخر.",
            status_code=409,
            fields={"effective_date": ["بعده خروج مرحَّل من الحساب."]},
        )
    low = balances.fc_lowest_from(cash, date)
    if draft.fc_total > low:
        raise AppError(
            "FC_BALANCE_EXCEEDED",
            f"المبلغ {_money(draft.fc_total)} {cash.currency} أكبر من رصيد {_name(cash)} بالعملة "
            f"في {date:%d/%m/%Y} وما بعده، وأدناه {_money(max(low, ZERO))}.",
            status_code=409,
            fields={"effective_date": ["رصيد العملة في هذا التاريخ لا يكفي."]},
            details={"balance": _plain(low), "requested": _plain(draft.fc_total)},
        )


def pay_date_problem(
    voucher: Voucher,
    date: datetime.date,
    approved_on: datetime.date,
    paper_signed: datetime.date | None = None,
) -> None:
    """يوم الصرف لا يسبق آخر موافقة، إلا سنداً صُرف ورقياً ثم أُدخل (القسم 8.5)."""
    if date > time.today():
        raise AppError("DATE_FUTURE", "تاريخ الصرف هو يوم الصرف الفعلي، فلا يكون قادماً.")
    early = dates.before_go_live(date)
    if early is not None:
        raise early
    if not voucher.late_entry and date < approved_on:
        raise AppError(
            "PAY_DATE_BEFORE_APPROVAL",
            "تاريخ الصرف يسبق اعتماد السند. الصرف بعد اكتمال الاعتماد.",
            fields={"effective_date": ["يسبق اعتماد السند."]},
        )
    if voucher.late_entry and paper_signed is not None and date < paper_signed:
        raise AppError(
            "PAY_DATE_BEFORE_APPROVAL",
            f"وُقّع السند على الورق حتى {paper_signed:%d/%m/%Y}، فلا يسبقه تاريخ الصرف الفعلي.",
            fields={"effective_date": ["يسبق آخر توقيع على الورق."]},
        )
