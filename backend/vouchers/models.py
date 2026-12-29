"""السندات (القسم 4.4): السند وسطوره ونسخه ومرفقاته.

السند لا يأخذ رقماً ولا قيداً قبل `PAY` أو `CONFIRM` (R20). كل إرسال يثبّت نسخة لا تتغير (R48)،
وجدول النسخ للإضافة فقط (الترحيل 0002). خطوات الاعتماد في `workflow.ApprovalStep`.
"""

from django.conf import settings
from django.db import models
from django.db.models import F, Q

from core import time
from core.models import Timestamped
from workflow.paths import Path, Station


class VoucherType(models.TextChoices):
    PAYMENT = "PAYMENT", "سند صرف"
    PAYROLL = "PAYROLL", "كشف مرتبات"
    RECEIPT = "RECEIPT", "سند قبض"
    TRANSFER = "TRANSFER", "سند تحويل"
    ADVANCE = "ADVANCE", "سلفة"
    CUSTODY_ISSUE = "CUSTODY_ISSUE", "صرف عهدة"
    CUSTODY_SETTLEMENT = "CUSTODY_SETTLEMENT", "تسوية عهدة"
    BANK_CHARGE = "BANK_CHARGE", "عمولة بنكية"
    FC_CONVERSION = "FC_CONVERSION", "تحويل عملة"
    JOURNAL = "JOURNAL", "قيد يدوي"


class VoucherStatus(models.TextChoices):
    DRAFT = "DRAFT", "مسودة"
    IN_APPROVAL = "IN_APPROVAL", "في الاعتماد"
    ON_HOLD_BUDGET = "ON_HOLD_BUDGET", "معلَّق على الموازنة"
    READY_TO_PAY = "READY_TO_PAY", "جاهز للصرف"
    PAID = "PAID", "مرحَّل"
    RETURNED = "RETURNED", "مُرجَع"
    CANCELLED = "CANCELLED", "ملغى"
    REVERSED = "REVERSED", "معكوس"


# حالات سند رُحّل قيده.
POSTED = (VoucherStatus.PAID, VoucherStatus.REVERSED)
# حالات يعدّل فيها المُعدّ سنده.
EDITABLE = (VoucherStatus.DRAFT, VoucherStatus.RETURNED)
# حالات سند واقف عند محطة.
WAITING = (VoucherStatus.IN_APPROVAL, VoucherStatus.ON_HOLD_BUDGET, VoucherStatus.READY_TO_PAY)


class PaymentMethod(models.TextChoices):
    CASH = "CASH", "نقداً"
    CHEQUE = "CHEQUE", "شيك"
    TRANSFER = "TRANSFER", "تحويل بنكي"


class JournalPurpose(models.TextChoices):
    OPENING = "OPENING", "أرصدة افتتاحية"
    YEAR_END_ADJUSTMENT = "YEAR_END_ADJUSTMENT", "تسوية نهاية السنة"
    WRITE_OFF = "WRITE_OFF", "إعدام ذمة"
    CASH_CORRECTION = "CASH_CORRECTION", "تصحيح حساب نقدي"


class LineKind(models.TextChoices):
    NORMAL = "NORMAL", "عادي"
    DEDUCTION = "DEDUCTION", "استقطاع"
    EMPLOYER_CONTRIB = "EMPLOYER_CONTRIB", "حصة الكلية"
    COLLEGE_STAMP = "COLLEGE_STAMP", "دمغة على الكلية"


class Recovery(models.TextChoices):
    """حق الاسترداد في السطر (R35): مرة واحدة، بأحد وجهيه."""

    NONE = "NONE", "لم يُسترد"
    RECOVERED = "RECOVERED", "استُرد"
    RECEIVABLE = "RECEIVABLE", "حُمّل ذمة"


class Voucher(Timestamped):
    type = models.CharField(max_length=20, choices=VoucherType.choices)
    path = models.CharField(max_length=12, choices=Path.choices)
    # تبدأ 1 وتزيد مع كل إعادة تقديم (R21) ومع كل إعادة حسبة عند الصرف (D36).
    version = models.PositiveIntegerField(default=1)
    # مراجعة المسودة: تزيد مع كل حفظ لحقولها أو سطورها أو مرفقاتها. بها يُرفض حفظ أو إرسال من
    # نافذة لم ترَ آخر ما حُفظ. غير `version`: تلك نسخة الاعتماد.
    revision = models.PositiveIntegerField(default=1)
    status = models.CharField(
        max_length=16, choices=VoucherStatus.choices, default=VoucherStatus.DRAFT
    )
    current_station = models.CharField(
        max_length=20, choices=Station.choices, blank=True, default=""
    )
    # متى وصل محطته الحالية: منه عمر السند في صندوق الوارد.
    arrived_at = models.DateTimeField(null=True, blank=True)

    # R20: الرقم عند الترحيل، متسلسل لنوع السند داخل سنة قيده.
    number = models.PositiveIntegerField(null=True, blank=True)
    fiscal_year = models.ForeignKey(
        "accounts.FiscalYear", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    # أمر الدفع يصدره المدير المالي في محطته، مرة واحدة للسند ولو أُعيد تقديمه.
    payment_order_no = models.PositiveIntegerField(null=True, blank=True)
    payment_order_year = models.PositiveSmallIntegerField(null=True, blank=True)

    # تاريخ الإعداد، ثم تاريخ القيد: يوم الصرف، أو كما في المستند (R5، R14).
    date = models.DateField(default=time.today)
    effective_date = models.DateField(null=True, blank=True)
    confirmed_at = models.DateTimeField(null=True, blank=True)

    description = models.CharField(max_length=500)
    cash_account = models.ForeignKey(
        "accounts.Account", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    payment_method = models.CharField(
        max_length=8, choices=PaymentMethod.choices, blank=True, default=""
    )
    reference_no = models.CharField(max_length=64, blank=True, default="")
    party = models.CharField(max_length=200, blank=True, default="")
    approval_ref = models.CharField(max_length=200, blank=True, default="")

    gross_total = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    deductions_total = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    net_total = models.DecimalField(max_digits=18, decimal_places=2, default=0)

    # سياسة `PAPER_THEN_ENTER` (القسم 8.5). `paper_ref` مرجع الورق لا رقم الترحيل (R20).
    late_entry = models.BooleanField(default=False)
    late_entry_reason = models.TextField(blank=True, default="")
    paper_ref = models.CharField(max_length=64, blank=True, default="")

    journal_purpose = models.CharField(
        max_length=20, choices=JournalPurpose.choices, blank=True, default=""
    )
    # في `ADVANCE`: عدد الأقساط وشهر أولها. الجدول نفسه يُنشأ عند الصرف (القسم 10.4).
    advance_installments = models.PositiveSmallIntegerField(null=True, blank=True)
    advance_first_month = models.DateField(null=True, blank=True)
    corrects_voucher = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="corrections"
    )
    # سندا العهدة (القسم 11): الأمين، والسقف الذي يسري عند الصرف، والتسوية التي تُستعاض، وما أعاده
    # الأمين نقداً في التسوية إلى `cash_account`.
    custodian = models.ForeignKey(
        "custody.Custodian",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="vouchers",
    )
    new_custody_ceiling = models.DecimalField(
        max_digits=18, decimal_places=2, null=True, blank=True
    )
    replenishes = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="replenishments"
    )
    cash_returned = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    # سند على حساب عملة أجنبية: سعر صرف اليوم كما أدخله المُعدّ (القسم 13.1).
    fx_rate = models.DecimalField(max_digits=18, decimal_places=6, null=True, blank=True)
    # العمولة البنكية تُسجَّل من كشف شهر، فتُربط بمطابقته (القسم 14.1).
    reconciliation = models.ForeignKey(
        "banking.BankReconciliation",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="charges",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    journal_entry = models.ForeignKey(
        "ledger.JournalEntry", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )

    class Meta:
        constraints = [
            models.CheckConstraint(condition=Q(version__gte=1), name="voucher_version_positive"),
            # R20: لا رقم ولا قيد قبل الترحيل، ولا ترحيل بلا رقم وقيد وتاريخ.
            models.CheckConstraint(
                condition=Q(
                    status__in=POSTED,
                    number__isnull=False,
                    fiscal_year__isnull=False,
                    journal_entry__isnull=False,
                    effective_date__isnull=False,
                    confirmed_at__isnull=False,
                )
                | (
                    ~Q(status__in=POSTED)
                    & Q(
                        number__isnull=True,
                        fiscal_year__isnull=True,
                        journal_entry__isnull=True,
                        confirmed_at__isnull=True,
                    )
                ),
                name="voucher_number_only_when_posted",
            ),
            models.UniqueConstraint(
                fields=["type", "fiscal_year", "number"],
                condition=Q(number__isnull=False),
                name="voucher_number_unique",
            ),
            models.UniqueConstraint(
                fields=["payment_order_year", "payment_order_no"],
                condition=Q(payment_order_no__isnull=False),
                name="voucher_payment_order_unique",
            ),
            models.CheckConstraint(
                condition=Q(payment_order_no__isnull=True, payment_order_year__isnull=True)
                | Q(payment_order_no__gte=1, payment_order_year__isnull=False),
                name="voucher_payment_order_with_year",
            ),
            models.CheckConstraint(
                condition=Q(type="JOURNAL") & ~Q(journal_purpose="")
                | ~Q(type="JOURNAL") & Q(journal_purpose=""),
                name="voucher_purpose_for_journal_only",
            ),
            # واقف عند محطة ما دام في الاعتماد، ولا محطة له خارجه.
            models.CheckConstraint(
                condition=Q(status__in=WAITING) & ~Q(current_station="")
                | ~Q(status__in=WAITING) & Q(current_station=""),
                name="voucher_station_while_waiting",
            ),
            # القسم 8.6: قيد افتتاحي واحد سارٍ. المعكوس بتصحيح يبقى بحالته (QUESTIONS 291).
            models.UniqueConstraint(
                fields=["journal_purpose"],
                condition=Q(journal_purpose="OPENING", status="PAID"),
                name="voucher_single_opening",
            ),
            # وواحد قيد الإعداد: الأول قبل ترحيله، أو تصحيح للساري.
            models.UniqueConstraint(
                fields=["journal_purpose"],
                condition=Q(journal_purpose="OPENING")
                & ~Q(status__in=("PAID", "CANCELLED", "REVERSED")),
                name="voucher_single_open_opening",
            ),
            # السند الأصلي لقيد تصحيح الحساب النقدي ولتصحيح الأرصدة الافتتاحية وحدهما.
            models.CheckConstraint(
                condition=Q(corrects_voucher__isnull=True)
                | Q(journal_purpose__in=("CASH_CORRECTION", "OPENING")),
                name="voucher_corrects_by_purpose",
            ),
            models.CheckConstraint(
                condition=Q(gross_total__gte=0)
                & Q(deductions_total__gte=0)
                & Q(net_total=F("gross_total") - F("deductions_total")),
                name="voucher_totals_consistent",
            ),
            models.CheckConstraint(
                condition=Q(type__in=("CUSTODY_ISSUE", "CUSTODY_SETTLEMENT"))
                | Q(custodian__isnull=True),
                name="voucher_custodian_for_custody_only",
            ),
            # السقف والاستعاضة لصرف العهدة، لا يجتمعان. والنقد المُعاد للتسوية وحدها.
            models.CheckConstraint(
                condition=Q(new_custody_ceiling__isnull=True, replenishes__isnull=True)
                | Q(type="CUSTODY_ISSUE", replenishes__isnull=True, new_custody_ceiling__gt=0)
                | Q(type="CUSTODY_ISSUE", new_custody_ceiling__isnull=True),
                name="voucher_custody_issue_purpose",
            ),
            models.CheckConstraint(
                condition=Q(cash_returned=0) | Q(type="CUSTODY_SETTLEMENT", cash_returned__gt=0),
                name="voucher_cash_returned_in_settlement",
            ),
            models.CheckConstraint(
                condition=Q(fx_rate__isnull=True) | Q(fx_rate__gt=0),
                name="voucher_fx_rate_positive",
            ),
            models.CheckConstraint(
                condition=Q(reconciliation__isnull=True) | Q(type="BANK_CHARGE"),
                name="voucher_reconciliation_for_bank_charge",
            ),
            # تسوية واحدة لا يستعيضها سندان قائمان.
            models.UniqueConstraint(
                fields=["replenishes"],
                condition=Q(replenishes__isnull=False)
                & ~Q(status__in=("DRAFT", "CANCELLED", "REVERSED")),
                name="voucher_single_replenishment",
            ),
        ]
        indexes = [
            models.Index(fields=["status", "current_station"], name="voucher_inbox_idx"),
            models.Index(fields=["created_by", "status"], name="voucher_owner_idx"),
            models.Index(fields=["type", "status"], name="voucher_type_status_idx"),
            models.Index(fields=["corrects_voucher"], name="voucher_corrects_idx"),
            models.Index(fields=["custodian", "type", "status"], name="voucher_custody_idx"),
        ]


class VoucherLine(models.Model):
    voucher = models.ForeignKey(Voucher, on_delete=models.CASCADE, related_name="lines")
    line_no = models.PositiveIntegerField()
    account = models.ForeignKey("accounts.Account", on_delete=models.PROTECT, related_name="+")
    # في غير القيد اليدوي: مبلغ السطر. في `JOURNAL`: مدين أو دائن.
    amount = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    debit = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    credit = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    description = models.CharField(max_length=300, blank=True, default="")
    payee = models.ForeignKey(
        "accounts.Payee", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    # على حساب عملة أجنبية: المبلغ بعملته وسعره (القسم 13.1). المبلغ بالجنيه في حقله.
    fc_amount = models.DecimalField(max_digits=18, decimal_places=2, null=True, blank=True)
    fx_rate = models.DecimalField(max_digits=18, decimal_places=6, null=True, blank=True)
    # R26: غير `NORMAL` يكتبه النظام وحده، ومعه نسخة القاعدة التي ولّدته.
    kind = models.CharField(max_length=16, choices=LineKind.choices, default=LineKind.NORMAL)
    rule = models.ForeignKey(
        "deductions.DeductionRule",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
    )
    # سطر قبض على 11301 يسدد سلفة بعينها (D42).
    staff_advance = models.ForeignKey(
        "payroll.StaffAdvance",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="voucher_lines",
    )
    # سطر صرف على 52204 يصرف أمر عمل إضافي بسند مستقل (القسم 10.2).
    overtime_order = models.ForeignKey(
        "payroll.OvertimeOrder",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="voucher_lines",
    )
    # سطر قبض على 41202 يحمل العقد والشهر المدفوع عنه، وسطر على 21102 يحمل عقد التأمين (16.1).
    lease = models.ForeignKey(
        "registers.Lease",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="voucher_lines",
    )
    # أول يوم في الشهر المدفوع عنه.
    rent_month = models.DateField(null=True, blank=True)
    # تتبع السطر (R56): أول سطر قيد حمّل المبلغ، والسطر الذي يحمله الآن. يُملآن عند الترحيل.
    origin_line = models.ForeignKey(
        "ledger.JournalLine", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    bearing_line = models.ForeignKey(
        "ledger.JournalLine", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    # الحقّان المستقلان، كلٌّ مرة واحدة (R35).
    reclassified = models.BooleanField(default=False)
    recovery = models.CharField(max_length=10, choices=Recovery.choices, default=Recovery.NONE)
    recovered_amount = models.DecimalField(max_digits=18, decimal_places=2, default=0)

    class Meta:
        ordering = ["line_no"]
        constraints = [
            models.UniqueConstraint(fields=["voucher", "line_no"], name="voucherline_no_unique"),
            models.CheckConstraint(
                condition=Q(amount__gte=0, debit__gte=0, credit__gte=0)
                & (Q(debit=0) | Q(credit=0))
                & (Q(amount=0) | Q(debit=0, credit=0)),
                name="voucherline_amounts_valid",
            ),
            models.CheckConstraint(
                condition=Q(fc_amount__isnull=True, fx_rate__isnull=True)
                | Q(fc_amount__gt=0, fx_rate__gt=0),
                name="voucherline_fc_fields_together",
            ),
            models.CheckConstraint(
                condition=Q(kind="NORMAL", rule__isnull=True)
                | ~Q(kind="NORMAL") & Q(rule__isnull=False, amount__gt=0),
                name="voucherline_rule_for_generated",
            ),
            models.CheckConstraint(
                condition=Q(origin_line__isnull=True, bearing_line__isnull=True)
                | Q(origin_line__isnull=False, bearing_line__isnull=False),
                name="voucherline_tracking_together",
            ),
            models.CheckConstraint(
                condition=Q(rent_month__isnull=True) | Q(lease__isnull=False, rent_month__day=1),
                name="voucherline_rent_month_of_lease",
            ),
            # I10: ما استُرد لا يتجاوز مبلغ السطر. سطر الكشف المجمّع يتراكم فيه ما استُرد من موظفيه.
            models.CheckConstraint(
                condition=Q(recovered_amount__gte=0, recovered_amount__lte=F("amount")),
                name="voucherline_recovered_within_amount",
            ),
            models.CheckConstraint(
                condition=Q(recovery="NONE") | Q(recovered_amount__gt=0),
                name="voucherline_recovery_has_amount",
            ),
        ]


class VoucherVersion(models.Model):
    """ما اعتُمد كما اعتُمد (R48): لقطة السند وبصمتها عند كل إرسال. لا تُعدَّل ولا تُحذف."""

    voucher = models.ForeignKey(Voucher, on_delete=models.PROTECT, related_name="versions")
    version = models.PositiveIntegerField()
    submitted_at = models.DateTimeField()
    starts_at_station = models.CharField(max_length=20, choices=Station.choices)
    snapshot = models.JSONField()
    sha256 = models.CharField(max_length=64)

    class Meta:
        ordering = ["version"]
        constraints = [
            models.UniqueConstraint(fields=["voucher", "version"], name="voucherversion_unique")
        ]


class VoucherAttachment(models.Model):
    """مرفق على السند. ما دخل نسخة مثبَّتة لا يُفك ربطه: يُعلَّم محذوفاً ويبقى لنسخته."""

    voucher = models.ForeignKey(Voucher, on_delete=models.CASCADE, related_name="attachment_links")
    attachment = models.OneToOneField(
        "core.Attachment", on_delete=models.PROTECT, related_name="voucher_link"
    )
    added_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    added_version = models.PositiveIntegerField()
    removed_version = models.PositiveIntegerField(null=True, blank=True)

    class Meta:
        ordering = ["id"]


# ---------- العكس بعد الصرف (القسم 14.3) ----------


class ReversalScope(models.TextChoices):
    WHOLE = "WHOLE", "السند كله"
    LINES = "LINES", "سطور منه"


class ReversalCase(models.TextChoices):
    RECLASSIFY = "RECLASSIFY", "إعادة تصنيف"
    RECOVERED = "RECOVERED", "صرف خاطئ واستُرد المال"
    NOT_RECOVERED = "NOT_RECOVERED", "صرف خاطئ ولم يُسترد"


class ReversalStatus(models.TextChoices):
    REQUESTED = "REQUESTED", "بانتظار المدير المالي"
    FM_APPROVED = "FM_APPROVED", "بانتظار المراجع الداخلي"
    AUDITOR_APPROVED = "AUDITOR_APPROVED", "بانتظار استلام النقد"
    POSTED = "POSTED", "مرحَّل"
    REJECTED = "REJECTED", "مرفوض"


# طلب لم ينتهِ أمره: يحجز حق سطوره حتى يُرحَّل أو يُرفض.
REVERSAL_OPEN = (
    ReversalStatus.REQUESTED,
    ReversalStatus.FM_APPROVED,
    ReversalStatus.AUDITOR_APPROVED,
)


class ReversalRequest(Timestamped):
    voucher = models.ForeignKey(Voucher, on_delete=models.PROTECT, related_name="reversals")
    scope = models.CharField(max_length=8, choices=ReversalScope.choices)
    case = models.CharField(max_length=16, choices=ReversalCase.choices)
    reason = models.TextField()
    # `RECLASSIFY`: الحساب الصحيح. `RECOVERED`: الحساب الذي استُلم فيه النقد.
    target_account = models.ForeignKey(
        "accounts.Account", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    recovered_to_account = models.ForeignKey(
        "accounts.Account", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    # `NOT_RECOVERED` على سطر بلا مستفيد: من يُحمَّل الذمة.
    debtor = models.ForeignKey(
        "accounts.Payee", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    # تاريخ القيد العكسي: يوم استلام النقد، أو يوم الترحيل.
    entry_date = models.DateField(null=True, blank=True)
    status = models.CharField(
        max_length=20, choices=ReversalStatus.choices, default=ReversalStatus.REQUESTED
    )
    version = models.PositiveIntegerField(default=1)
    requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    fm_approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    fm_approved_at = models.DateTimeField(null=True, blank=True)
    auditor_approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    auditor_approved_at = models.DateTimeField(null=True, blank=True)
    # أمين الخزينة الذي أكد استلام النقد المسترد.
    received_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    rejected_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    rejection_reason = models.TextField(blank=True, default="")
    posted_at = models.DateTimeField(null=True, blank=True)
    # ما دخل النقد أو حُمّل ذمة، بعد ما عُكس من استقطاعات. يُملأ عند الترحيل.
    net_amount = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    journal_entry = models.OneToOneField(
        "ledger.JournalEntry",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="reversal_request",
    )

    class Meta:
        ordering = ["-id"]
        constraints = [
            models.CheckConstraint(
                condition=Q(status="POSTED", journal_entry__isnull=False, entry_date__isnull=False)
                | ~Q(status="POSTED") & Q(journal_entry__isnull=True),
                name="reversal_entry_only_when_posted",
            ),
            models.CheckConstraint(
                condition=Q(case="RECLASSIFY", target_account__isnull=False)
                | ~Q(case="RECLASSIFY") & Q(target_account__isnull=True),
                name="reversal_target_for_reclassify",
            ),
            models.CheckConstraint(
                condition=Q(case="RECOVERED", recovered_to_account__isnull=False)
                | ~Q(case="RECOVERED") & Q(recovered_to_account__isnull=True),
                name="reversal_cash_account_for_recovered",
            ),
            # R35: من قدّم الطلب لا يوافق عليه.
            models.CheckConstraint(
                condition=(Q(fm_approved_by__isnull=True) | ~Q(fm_approved_by=F("requested_by")))
                & (Q(auditor_approved_by__isnull=True) | ~Q(auditor_approved_by=F("requested_by"))),
                name="reversal_requester_does_not_approve",
            ),
        ]
        indexes = [
            models.Index(fields=["status"], name="reversal_status_idx"),
            models.Index(fields=["voucher", "status"], name="reversal_voucher_idx"),
        ]


class ReversalLine(models.Model):
    """سطر في طلب العكس: سطر سند بمبلغه، أو موظف في كشف مرتبات (القسم 14.3)."""

    request = models.ForeignKey(ReversalRequest, on_delete=models.CASCADE, related_name="lines")
    voucher_line = models.ForeignKey(
        VoucherLine, null=True, blank=True, on_delete=models.PROTECT, related_name="reversal_lines"
    )
    payroll_line = models.ForeignKey(
        "payroll.PayrollLine",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="reversal_lines",
    )
    # كامل السطر افتراضياً، أو أقل منه في استرداد جزئي. صافي الموظف في الكشف.
    amount = models.DecimalField(max_digits=18, decimal_places=2)

    class Meta:
        ordering = ["id"]
        constraints = [
            models.CheckConstraint(
                condition=Q(voucher_line__isnull=False, payroll_line__isnull=True)
                | Q(voucher_line__isnull=True, payroll_line__isnull=False),
                name="reversalline_one_subject",
            ),
            models.CheckConstraint(condition=Q(amount__gt=0), name="reversalline_amount_positive"),
            models.UniqueConstraint(
                fields=["request", "voucher_line"],
                condition=Q(voucher_line__isnull=False),
                name="reversalline_line_once",
            ),
            models.UniqueConstraint(
                fields=["request", "payroll_line"],
                condition=Q(payroll_line__isnull=False),
                name="reversalline_employee_once",
            ),
        ]
