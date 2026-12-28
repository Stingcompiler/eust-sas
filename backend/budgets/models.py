"""الموازنة (القسمان 4.5 و12): القالب، والموازنة السنوية بسقوفها وخريطتها، والحجوزات، والاحتياط.

لا رصيد مخزَّن هنا (R8): المتاح يُحسب من السقوف وسطور القيود والحجوزات لحظة السؤال
(`budgets.availability`). السقف لا يُعدَّل بعد الاعتماد، والزيادة بمناقلة من الاحتياط وحدها (R23).
"""

from django.db import models
from django.db.models import Q

from core.models import RequestStatus, Timestamped, User


class BudgetChapter(Timestamped):
    no = models.PositiveSmallIntegerField(unique=True)
    name = models.CharField(max_length=200)


class BudgetSection(Timestamped):
    chapter = models.ForeignKey(BudgetChapter, on_delete=models.PROTECT, related_name="sections")
    name = models.CharField(max_length=200)
    order = models.PositiveSmallIntegerField()

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["chapter", "order"], name="budgetsection_order_unique")
        ]


class BudgetItem(Timestamped):
    code = models.CharField(max_length=8, unique=True)
    name = models.CharField(max_length=200)
    section = models.ForeignKey(BudgetSection, on_delete=models.PROTECT, related_name="items")
    is_reserve = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(code__regex=r"^[0-9]+-[0-9]{2}$"), name="budgetitem_code_format"
            ),
            # الاحتياط بند واحد (D17).
            models.UniqueConstraint(
                fields=["is_reserve"], condition=Q(is_reserve=True), name="budgetitem_one_reserve"
            ),
        ]


class ItemChangeAction(models.TextChoices):
    ADD = "ADD", "إضافة بند"
    DISABLE = "DISABLE", "تعطيل بند"
    ENABLE = "ENABLE", "إعادة تفعيل بند"


class BudgetItemChange(Timestamped):
    """طلب تعديل القالب من حامل MANAGE_CHART. لا يسري إلا بتأكيد العميد (القسم 6)."""

    action = models.CharField(max_length=8, choices=ItemChangeAction.choices)
    item = models.ForeignKey(
        BudgetItem, null=True, blank=True, on_delete=models.PROTECT, related_name="changes"
    )
    section = models.ForeignKey(BudgetSection, on_delete=models.PROTECT, related_name="+")
    name = models.CharField(max_length=200)
    note = models.TextField(blank=True, default="")
    status = models.CharField(
        max_length=16, choices=RequestStatus.choices, default=RequestStatus.PENDING_DEAN
    )
    requested_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    decided_by = models.ForeignKey(
        User, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    decided_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(action="ADD") | Q(item__isnull=False), name="itemchange_has_item"
            ),
            models.UniqueConstraint(
                fields=["item"],
                condition=Q(status="PENDING_DEAN"),
                name="itemchange_one_pending_per_item",
            ),
        ]
        indexes = [models.Index(fields=["status", "id"])]


# ---------- الموازنة السنوية ----------


class BudgetStatus(models.TextChoices):
    DRAFT = "DRAFT", "مسودة"
    PENDING_DEAN = "PENDING_DEAN", "بانتظار تأكيد العميد"
    APPROVED = "APPROVED", "معتمدة"


class Budget(Timestamped):
    """موازنة سنة مالية. يُدخلها الوكيل ويؤكدها العميد (القسم 12.1). واحدة لكل سنة."""

    fiscal_year = models.OneToOneField(
        "accounts.FiscalYear", on_delete=models.PROTECT, related_name="budget"
    )
    status = models.CharField(
        max_length=12, choices=BudgetStatus.choices, default=BudgetStatus.DRAFT
    )
    entered_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    submitted_at = models.DateTimeField(null=True, blank=True)
    confirmed_by = models.ForeignKey(
        User, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    confirmed_at = models.DateTimeField(null=True, blank=True)
    # وثيقة لجنة الموازنة.
    document = models.ForeignKey(
        "core.Attachment", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    # ملاحظة العميد حين يعيدها إلى الوكيل.
    note = models.TextField(blank=True, default="")
    # قيد تخصيص الاحتياط عند الاعتماد. فارغ إن كان المبلغ صفراً (R53).
    earmark_entry = models.ForeignKey(
        "ledger.JournalEntry", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=~Q(status="APPROVED")
                | Q(confirmed_by__isnull=False, confirmed_at__isnull=False),
                name="budget_approved_has_confirmer",
            ),
        ]


class BudgetLine(Timestamped):
    budget = models.ForeignKey(Budget, on_delete=models.CASCADE, related_name="lines")
    item = models.ForeignKey(BudgetItem, on_delete=models.PROTECT, related_name="lines")
    # السقف الأصلي كما في وثيقة اللجنة. لا يتغير بعد الاعتماد (R23).
    ceiling = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    # السنة الأولى إذا بدأ التشغيل وسطها: ما صُرف على البند قبل البدء، وما ورد إليه من الاحتياط
    # قبله. ولبند الاحتياط: ما خرج منه قبل البدء.
    pre_golive_actual = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    pre_golive_transfer = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    # التنبيه المبكر يُرسل مرة واحدة لكل بند (القسم 12.2).
    warned_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["budget", "item"], name="budgetline_item_unique"),
            models.CheckConstraint(
                condition=Q(ceiling__gte=0, pre_golive_actual__gte=0, pre_golive_transfer__gte=0),
                name="budgetline_amounts_not_negative",
            ),
        ]


class BudgetAccountMap(models.Model):
    """ربط الحسابات بالبنود لموازنة بعينها (R49). يُثبَّت عند اعتمادها، وبعده يُضاف حساب جديد وحده."""

    budget = models.ForeignKey(Budget, on_delete=models.CASCADE, related_name="account_map")
    account = models.ForeignKey("accounts.Account", on_delete=models.PROTECT, related_name="+")
    item = models.ForeignKey(BudgetItem, on_delete=models.PROTECT, related_name="+")

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["budget", "account"], name="budgetmap_account_unique")
        ]


class BudgetExemptAccount(models.Model):
    """حساب كان معفى من الموازنة لحظة اعتمادها (R49، القسم 12.1).

    الخريطة لا تحمل صفاً للمعفى، فغيابه عنها لا يميّزه من حساب استُحدث بعد الاعتماد. هذا الصف
    يميّزه: المعفى عند الاعتماد يبقى بلا بند في سنتها ولو رُبط بعدها، وربطه يسري على الموازنة التالية.
    """

    budget = models.ForeignKey(Budget, on_delete=models.CASCADE, related_name="exempt_accounts")
    account = models.ForeignKey("accounts.Account", on_delete=models.PROTECT, related_name="+")

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["budget", "account"], name="budgetexempt_account_unique"
            )
        ]


class BudgetRevenueEstimate(models.Model):
    """تقدير إيراد للعرض في تقرير الموازنة. بلا أثر رقابي."""

    budget = models.ForeignKey(Budget, on_delete=models.CASCADE, related_name="revenue_estimates")
    account = models.ForeignKey("accounts.Account", on_delete=models.PROTECT, related_name="+")
    amount = models.DecimalField(max_digits=18, decimal_places=2)
    fc_amount = models.DecimalField(max_digits=18, decimal_places=2, null=True, blank=True)
    fx_rate = models.DecimalField(max_digits=18, decimal_places=6, null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["budget", "account"], name="budgetrevenue_account_unique"
            ),
            models.CheckConstraint(condition=Q(amount__gte=0), name="budgetrevenue_not_negative"),
            models.CheckConstraint(
                condition=Q(fc_amount__isnull=True, fx_rate__isnull=True)
                | Q(fc_amount__gt=0, fx_rate__gt=0),
                name="budgetrevenue_fc_fields_together",
            ),
        ]


# ---------- الحجوزات ----------


class CommitmentKind(models.TextChoices):
    NORMAL = "NORMAL", "حجز عادي"
    POST_FACT = "POST_FACT", "حجز ما صُرف فعلاً"


class CommitmentStatus(models.TextChoices):
    ACTIVE = "ACTIVE", "نشط"
    PENDING_BUDGET = "PENDING_BUDGET", "ينتظر اعتماد الموازنة"
    CONSUMED = "CONSUMED", "مستهلك"
    RELEASED = "RELEASED", "محرَّر"


class Commitment(Timestamped):
    """حجز واحد لمجموع أثر نسخة السند على بند في سنة (القسم 4.5).

    `NORMAL` عند موافقة المراجع، ويتحرر بالإرجاع أو الإلغاء أو إعادة الحسبة. `POST_FACT` لما خرج
    ماله قبل أي فحص، ولو تجاوز المتاح، ولا يتحرر بالإرجاع (القسم 12.5). كلاهما يُستهلك عند الترحيل.
    """

    voucher = models.ForeignKey(
        "vouchers.Voucher", on_delete=models.PROTECT, related_name="commitments"
    )
    version = models.PositiveIntegerField()
    item = models.ForeignKey(BudgetItem, on_delete=models.PROTECT, related_name="commitments")
    fiscal_year = models.ForeignKey(
        "accounts.FiscalYear", on_delete=models.PROTECT, related_name="commitments"
    )
    amount = models.DecimalField(max_digits=18, decimal_places=2)
    kind = models.CharField(max_length=10, choices=CommitmentKind.choices)
    status = models.CharField(
        max_length=14, choices=CommitmentStatus.choices, default=CommitmentStatus.ACTIVE
    )
    release_reason = models.TextField(blank=True, default="")
    release_attachment = models.ForeignKey(
        "core.Attachment", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["voucher", "version", "item", "fiscal_year"], name="commitment_unique"
            ),
            models.CheckConstraint(condition=Q(amount__gt=0), name="commitment_amount_positive"),
        ]
        indexes = [
            models.Index(fields=["fiscal_year", "item", "status"], name="commitment_item_idx")
        ]


# ---------- الاحتياط ----------


class TransferStatus(models.TextChoices):
    PENDING_MEMBERS = "PENDING_MEMBERS", "بانتظار تأكيد الأعضاء"
    EXECUTED = "EXECUTED", "منفَّذة"
    CANCELLED = "CANCELLED", "مسحوبة"


class ReserveTransfer(Timestamped):
    """مناقلة من الاحتياط إلى بند (القسم 12.3). ينشئها وينفّذها المراجع الداخلي وحده (R24)."""

    budget = models.ForeignKey(Budget, on_delete=models.PROTECT, related_name="transfers")
    to_item = models.ForeignKey(BudgetItem, on_delete=models.PROTECT, related_name="transfers_in")
    amount = models.DecimalField(max_digits=18, decimal_places=2)
    held_voucher = models.ForeignKey(
        "vouchers.Voucher", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    meeting_date = models.DateField()
    attendees = models.TextField()
    # محضر الاجتماع، إلزامي.
    minutes = models.ForeignKey("core.Attachment", on_delete=models.PROTECT, related_name="+")
    to_cash_account = models.ForeignKey(
        "accounts.Account", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    status = models.CharField(max_length=16, choices=TransferStatus.choices)
    created_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    executed_by = models.ForeignKey(
        User, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    executed_at = models.DateTimeField(null=True, blank=True)
    journal_entry = models.ForeignKey(
        "ledger.JournalEntry", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )

    class Meta:
        constraints = [
            models.CheckConstraint(condition=Q(amount__gt=0), name="reservetransfer_positive"),
            models.CheckConstraint(
                condition=Q(
                    status="EXECUTED",
                    executed_by__isnull=False,
                    executed_at__isnull=False,
                    journal_entry__isnull=False,
                )
                | ~Q(status="EXECUTED")
                & Q(executed_by__isnull=True, executed_at__isnull=True, journal_entry__isnull=True),
                name="reservetransfer_executed_has_entry",
            ),
        ]
        indexes = [models.Index(fields=["budget", "status"], name="reservetransfer_status_idx")]


class ReserveTransferConfirmation(models.Model):
    """تأكيد عضو اللجنة للمناقلة حين يكون `reserve_transfer_member_confirmation` مفعَّلاً.

    `seat` المنصب الذي أُكّد عنه (العميد، الوكيل، المدير المالي)، أو `MEMBER` لعضو معلَّم باسمه.
    """

    MEMBER = "MEMBER"

    transfer = models.ForeignKey(
        ReserveTransfer, on_delete=models.CASCADE, related_name="confirmations"
    )
    user = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    seat = models.CharField(max_length=20)
    acting_for = models.ForeignKey(
        "core.Delegation", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    confirmed_at = models.DateTimeField()

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["transfer", "user"], name="transferconfirmation_user_unique"
            ),
            # المنصب يؤكَّد عنه مرة: الأصيل أو نائبه، لا الاثنان.
            models.UniqueConstraint(
                fields=["transfer", "seat"],
                condition=~Q(seat="MEMBER"),
                name="transferconfirmation_seat_unique",
            ),
        ]


class SupplementStatus(models.TextChoices):
    PENDING_DEAN = "PENDING_DEAN", "بانتظار تأكيد العميد"
    APPROVED = "APPROVED", "مؤكَّد"
    REJECTED = "REJECTED", "مرفوض"


class ReserveSupplement(Timestamped):
    """اعتماد إضافي لبند الاحتياط وحده (R58): يُدخله الوكيل بقرار مرفق ويؤكده العميد."""

    budget = models.ForeignKey(Budget, on_delete=models.PROTECT, related_name="supplements")
    amount = models.DecimalField(max_digits=18, decimal_places=2)
    # قرار لجنة الموازنة، إلزامي.
    decision = models.ForeignKey("core.Attachment", on_delete=models.PROTECT, related_name="+")
    entered_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    confirmed_by = models.ForeignKey(
        User, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    decided_at = models.DateTimeField(null=True, blank=True)
    status = models.CharField(
        max_length=12, choices=SupplementStatus.choices, default=SupplementStatus.PENDING_DEAN
    )
    note = models.TextField(blank=True, default="")
    journal_entry = models.ForeignKey(
        "ledger.JournalEntry", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )

    class Meta:
        constraints = [
            models.CheckConstraint(condition=Q(amount__gt=0), name="reservesupplement_positive"),
            models.CheckConstraint(
                condition=Q(
                    status="APPROVED", confirmed_by__isnull=False, journal_entry__isnull=False
                )
                | ~Q(status="APPROVED") & Q(journal_entry__isnull=True),
                name="reservesupplement_approved_has_entry",
            ),
        ]
