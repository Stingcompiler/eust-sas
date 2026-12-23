"""قواعد الاستقطاع وشرائح الضريبة (القسم 4.6، D18).

كل سطر نسخة من قاعدة، لها تاريخ سريان. التغيير نسخة جديدة، والقديمة تُنهى ولا تُعدَّل: محفّز في
الترحيل 0002 يرفض تغيير أي عمود فيها عدا `effective_to`.
"""

from django.conf import settings
from django.db import models
from django.db.models import F, Q

from core.models import Timestamped


class Target(models.TextChoices):
    """ما تنطبق عليه القاعدة: نوع السند، أو `payment_class` لسطور سند الصرف (القسم 9.2)."""

    PAYROLL = "PAYROLL", "كشف المرتبات"
    CUSTODY_SETTLEMENT = "CUSTODY_SETTLEMENT", "سند تسوية عهدة"
    ADVANCE = "ADVANCE", "سند سلفة"
    PERSONAL = "PERSONAL", "المدفوعات للأفراد"
    PURCHASE = "PURCHASE", "المشتريات"
    FEE_REFUND = "FEE_REFUND", "استرداد الرسوم"


class BaseComponent(models.TextChoices):
    """وعاء قواعد المرتبات: المكوّنات المعلَّمة في الهيكل الراتبي (R28، القسم 4.7)."""

    INSURANCE_BASE = "INSURANCE_BASE", "وعاء التأمين"
    TAX_BASE = "TAX_BASE", "وعاء الضريبة"


class Calc(models.TextChoices):
    PERCENT = "PERCENT", "نسبة"
    FIXED = "FIXED", "مبلغ ثابت"
    BRACKETS = "BRACKETS", "شرائح"


class BorneBy(models.TextChoices):
    PAYEE = "PAYEE", "المستفيد"
    COLLEGE = "COLLEGE", "الكلية"


class Per(models.TextChoices):
    VOUCHER = "VOUCHER", "السند"
    PAYEE = "PAYEE", "كل مستفيد في السند"
    EMPLOYEE = "EMPLOYEE", "كل موظف"


class DeductionRule(Timestamped):
    code = models.CharField(max_length=32)
    name = models.CharField(max_length=200)
    is_active = models.BooleanField(default=True)
    # فارغ: سارية منذ البداية. المزروعة وحدها بلا تاريخ، فلا تاريخ مكتوب في الكود (D12).
    effective_from = models.DateField(null=True, blank=True)
    # آخر يوم تسري فيه، قبل بدء النسخة التالية. فارغ: مفتوحة.
    effective_to = models.DateField(null=True, blank=True)
    applies_to = models.JSONField(default=list)
    base_components = models.JSONField(default=list, blank=True)
    calc = models.CharField(max_length=8, choices=Calc.choices)
    # نسبة مئوية: 8 تعني 8%.
    rate = models.DecimalField(max_digits=7, decimal_places=4, null=True, blank=True)
    amount = models.DecimalField(max_digits=18, decimal_places=2, null=True, blank=True)
    borne_by = models.CharField(max_length=8, choices=BorneBy.choices)
    liability_account = models.ForeignKey(
        "accounts.Account", on_delete=models.PROTECT, related_name="+"
    )
    expense_account = models.ForeignKey(
        "accounts.Account", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    per = models.CharField(max_length=8, choices=Per.choices)
    # فارغ للمزروعة.
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )

    class Meta:
        ordering = ["code", F("effective_from").asc(nulls_first=True)]
        constraints = [
            models.UniqueConstraint(
                fields=["code", "effective_from"],
                name="deductionrule_start_unique",
                nulls_distinct=False,
            ),
            # نسخة مفتوحة واحدة لكل قاعدة: كل نسخة جديدة تُنهي سابقتها.
            models.UniqueConstraint(
                fields=["code"],
                condition=Q(effective_to__isnull=True),
                name="deductionrule_single_open",
            ),
            models.CheckConstraint(
                condition=Q(effective_from__isnull=True)
                | Q(effective_to__isnull=True)
                | Q(effective_to__gte=F("effective_from")),
                name="deductionrule_dates_valid",
            ),
            models.CheckConstraint(
                condition=Q(calc="PERCENT", rate__gt=0, rate__lte=100, amount__isnull=True)
                | Q(calc="FIXED", amount__gt=0, rate__isnull=True)
                | Q(calc="BRACKETS", rate__isnull=True, amount__isnull=True),
                name="deductionrule_calc_fields",
            ),
            models.CheckConstraint(
                condition=Q(borne_by="COLLEGE", expense_account__isnull=False)
                | Q(borne_by="PAYEE", expense_account__isnull=True),
                name="deductionrule_expense_for_college",
            ),
        ]

    def __str__(self) -> str:
        return self.code


class TaxBracket(models.Model):
    """شريحة من وعاء الضريبة: ما بين الحدين بنسبته، فوق المبلغ الثابت لما دونه (D21)."""

    rule = models.ForeignKey(DeductionRule, on_delete=models.CASCADE, related_name="brackets")
    from_amount = models.DecimalField(max_digits=18, decimal_places=2)
    # فارغ: الشريحة الأخيرة بلا حد.
    to_amount = models.DecimalField(max_digits=18, decimal_places=2, null=True, blank=True)
    rate = models.DecimalField(max_digits=7, decimal_places=4)
    fixed_amount = models.DecimalField(max_digits=18, decimal_places=2, default=0)

    class Meta:
        ordering = ["from_amount"]
        constraints = [
            models.UniqueConstraint(fields=["rule", "from_amount"], name="taxbracket_start_unique"),
            models.UniqueConstraint(
                fields=["rule"],
                condition=Q(to_amount__isnull=True),
                name="taxbracket_single_open",
            ),
            models.CheckConstraint(
                condition=Q(from_amount__gte=0, fixed_amount__gte=0, rate__gte=0, rate__lte=100)
                & (Q(to_amount__isnull=True) | Q(to_amount__gt=F("from_amount"))),
                name="taxbracket_values_valid",
            ),
        ]
