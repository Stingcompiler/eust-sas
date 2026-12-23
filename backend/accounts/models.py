"""الحسابات والسنوات والمستفيدون (القسم 4.2)."""

from django.db import models
from django.db.models import F, Q

from core.models import Timestamped


class YearStatus(models.TextChoices):
    OPEN = "OPEN", "مفتوحة"
    SOFT_CLOSED = "SOFT_CLOSED", "مقفلة مبدئياً"
    CLOSED = "CLOSED", "مقفلة نهائياً"


class PeriodStatus(models.TextChoices):
    OPEN = "OPEN", "مفتوحة"
    CLOSED = "CLOSED", "مقفلة"


class FiscalYear(Timestamped):
    """السنة المالية = السنة الميلادية (القسم 2.1). تأتي من معالج الإعداد لا من الكود (D12)."""

    year = models.PositiveSmallIntegerField(unique=True)
    start_date = models.DateField()
    end_date = models.DateField()
    status = models.CharField(max_length=12, choices=YearStatus.choices, default=YearStatus.OPEN)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(start_date__lt=F("end_date")), name="fiscalyear_dates_valid"
            )
        ]


class Period(Timestamped):
    fiscal_year = models.ForeignKey(FiscalYear, on_delete=models.PROTECT, related_name="periods")
    month = models.PositiveSmallIntegerField()
    start_date = models.DateField()
    end_date = models.DateField()
    status = models.CharField(max_length=8, choices=PeriodStatus.choices, default=PeriodStatus.OPEN)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["fiscal_year", "month"], name="period_month_unique"),
            models.CheckConstraint(
                condition=Q(month__gte=1, month__lte=12), name="period_month_valid"
            ),
            models.CheckConstraint(
                condition=Q(start_date__lte=F("end_date")), name="period_dates_valid"
            ),
        ]


class AccountType(models.TextChoices):
    ASSET = "ASSET", "أصول"
    LIABILITY = "LIABILITY", "التزامات"
    EQUITY = "EQUITY", "صافي الأصول"
    REVENUE = "REVENUE", "إيرادات"
    EXPENSE = "EXPENSE", "مصروفات"


class NormalBalance(models.TextChoices):
    DEBIT = "DEBIT", "مدينة"
    CREDIT = "CREDIT", "دائنة"


class AccountKind(models.TextChoices):
    GENERAL = "GENERAL", "عام"
    BANK = "BANK", "بنك"
    CASH = "CASH", "خزينة"
    CUSTODY = "CUSTODY", "عهدة"
    FIXED_ASSET = "FIXED_ASSET", "أصل ثابت"
    RESERVE_FUND = "RESERVE_FUND", "صندوق الاحتياط"
    FC_HOLDING = "FC_HOLDING", "وسيط العملة الأجنبية"


class PaymentClass(models.TextChoices):
    """من يتحمل الدمغة (القسم 9)."""

    SALARY = "SALARY", "مرتبات"
    PERSONAL = "PERSONAL", "مدفوعات للأفراد"
    PURCHASE = "PURCHASE", "مشتريات"
    FEE_REFUND = "FEE_REFUND", "استرداد رسوم"
    NONE = "NONE", "بلا"


NATURAL_BALANCE = {
    AccountType.ASSET: NormalBalance.DEBIT,
    AccountType.LIABILITY: NormalBalance.CREDIT,
    AccountType.EQUITY: NormalBalance.CREDIT,
    AccountType.REVENUE: NormalBalance.CREDIT,
    AccountType.EXPENSE: NormalBalance.DEBIT,
}


class Account(Timestamped):
    """أربعة مستويات ثابتة (D10، R17). الترحيل على المستوى الرابع النشط وحده (R3).

    مطابقة الرمز والنوع للأب، وثبات النوع والطبيعة والعملة بعد أول قيد (R13): محفّزان في الترحيلات.
    """

    code = models.CharField(max_length=5, unique=True)
    name = models.CharField(max_length=200)
    parent = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="children"
    )
    level = models.PositiveSmallIntegerField()
    type = models.CharField(max_length=12, choices=AccountType.choices)
    normal_balance = models.CharField(max_length=8, choices=NormalBalance.choices)
    is_postable = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)
    # لا يكتب عليه مستخدم في أي سند (القسم 8.7).
    is_system = models.BooleanField(default=False)
    kind = models.CharField(max_length=16, choices=AccountKind.choices, default=AccountKind.GENERAL)
    # رمز العملة. فارغ = العملة الأساسية.
    currency = models.CharField(max_length=3, blank=True, default="")
    requires_payee = models.BooleanField(default=False)
    requires_attachment = models.BooleanField(default=False)
    payment_class = models.CharField(
        max_length=12, choices=PaymentClass.choices, default=PaymentClass.NONE
    )
    payroll_only = models.BooleanField(default=False)
    # الربط الحالي، يُنسخ إلى خريطة الموازنة التالية عند إنشائها (R49).
    budget_item = models.ForeignKey(
        "budgets.BudgetItem",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="accounts",
    )
    budget_exempt = models.BooleanField(default=False)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(level=1, code__regex=r"^[1-9]$")
                | Q(level=2, code__regex=r"^[1-9]{2}$")
                | Q(level=3, code__regex=r"^[1-9]{3}$")
                | Q(level=4, code__regex=r"^[1-9]{3}[0-9]{2}$"),
                name="account_code_matches_level",
            ),
            models.CheckConstraint(
                condition=Q(level=4, is_postable=True) | Q(level__lt=4, is_postable=False),
                name="account_postable_only_level_4",
            ),
            models.CheckConstraint(
                condition=Q(level=1, parent__isnull=True) | Q(level__gt=1, parent__isnull=False),
                name="account_parent_required",
            ),
            models.CheckConstraint(
                condition=Q(budget_item__isnull=True) | Q(level=4, budget_exempt=False),
                name="account_budget_link_valid",
            ),
            models.CheckConstraint(
                condition=~Q(payment_class="PERSONAL") | Q(requires_payee=True),
                name="account_personal_requires_payee",
            ),
            models.CheckConstraint(
                condition=Q(currency="") | Q(currency__regex=r"^[A-Z]{3}$"),
                name="account_currency_code",
            ),
        ]

    @property
    def budget_linkable(self) -> bool:
        """المصروف والأصل الثابت يُربطان ببند (R25)."""
        return self.is_postable and (
            self.type == AccountType.EXPENSE or self.kind == AccountKind.FIXED_ASSET
        )


class PayeeKind(models.TextChoices):
    STAFF = "STAFF", "موظف"
    PART_TIME = "PART_TIME", "متعاون"
    SUPPLIER = "SUPPLIER", "مورّد"
    TENANT = "TENANT", "مستأجر"
    STUDENT = "STUDENT", "طالب"
    OTHER = "OTHER", "أخرى"


class Payee(Timestamped):
    """سجل المستفيدين (D11)."""

    name = models.CharField(max_length=200)
    # الاسم بعد تطبيع الحروف العربية، للبحث وكشف المتشابه.
    search_name = models.CharField(max_length=200, editable=False)
    kind = models.CharField(max_length=12, choices=PayeeKind.choices)
    staff_no = models.CharField(max_length=32, blank=True, default="")
    phone = models.CharField(max_length=32, blank=True, default="")
    is_active = models.BooleanField(default=True)
    is_system = models.BooleanField(default=False)
    # مكرر دُمج في أصله: القيود لا تُعدَّل، فسطوره تُحسب في رصيد أصله (ledger.balances).
    # الدمج بعمق واحد دائماً: من دُمج فيه غيره لا يُدمج إلا ومعه من دُمج فيه.
    merged_into = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="merged"
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["staff_no"], condition=~Q(staff_no=""), name="payee_staff_no_unique"
            ),
            models.CheckConstraint(
                condition=Q(merged_into__isnull=True) | Q(is_active=False),
                name="payee_merged_is_inactive",
            ),
        ]
        indexes = [models.Index(fields=["search_name"])]

    @property
    def root(self) -> Payee:
        """المستفيد الذي تُحسب عليه الأرصدة ويُرحَّل باسمه: أصله إن دُمج، وإلا هو."""
        return self.merged_into if self.merged_into_id else self
