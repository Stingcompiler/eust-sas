"""القيود (القسم 4.3): القيد وسطوره وسلاسل الترقيم.

القيد يُنشأ مرحَّلاً برقمه، من `ledger.services.post_entry()` وحدها، ولا يُعدَّل ولا يُحذف بعدها
(R6، R63). ما يحرسه الكود تحرسه قاعدة البيانات أيضاً (الترحيلان 0002 و 0006): التوازن عند تثبيت
المعاملة (R1)، ومنع إضافة سطر إلى قيد ثُبّت، وتاريخ القيد داخل فترته، والسنة المقفلة نهائياً.

`voucher` على القيد و`voucher_line` على السطر يُكتبان عند الترحيل مثل غيرهما، ولا يُعدَّلان.
"""

from django.conf import settings
from django.db import models
from django.db.models import F, Func, Q

from core.models import Timestamped


class EntrySource(models.TextChoices):
    PAYMENT = "PAYMENT"
    PAYROLL = "PAYROLL"
    RECEIPT = "RECEIPT"
    TRANSFER = "TRANSFER"
    ADVANCE = "ADVANCE"
    CUSTODY_ISSUE = "CUSTODY_ISSUE"
    CUSTODY_SETTLEMENT = "CUSTODY_SETTLEMENT"
    BANK_CHARGE = "BANK_CHARGE"
    FC_CONVERSION = "FC_CONVERSION"
    FC_RECOGNITION = "FC_RECOGNITION"
    JOURNAL = "JOURNAL"
    OPENING = "OPENING"
    CLOSING = "CLOSING"
    REVERSAL = "REVERSAL"
    RESERVE_EARMARK = "RESERVE_EARMARK"
    RESERVE_RELEASE = "RESERVE_RELEASE"


class Sequence(models.Model):
    """سلسلة ترقيم بلا فجوات (R7): `JE-<year>` للقيود، وسلاسل السندات في المرحلة 4.

    الرقم يؤخذ من `ledger.numbering.take()` داخل معاملة الترحيل، والصف مقفل حتى تثبيتها.
    """

    key = models.CharField(max_length=32, unique=True)
    last_value = models.PositiveIntegerField(default=0)


class JournalEntry(Timestamped):
    fiscal_year = models.ForeignKey(
        "accounts.FiscalYear", on_delete=models.PROTECT, related_name="entries"
    )
    period = models.ForeignKey("accounts.Period", on_delete=models.PROTECT, related_name="entries")
    # متسلسل داخل السنة المالية، يُعطى لحظة الترحيل (R7).
    number = models.PositiveIntegerField()
    # التاريخ الفعلي للحركة، لا وقت تأكيدها في النظام (R5).
    date = models.DateField()
    description = models.TextField()
    source = models.CharField(max_length=24, choices=EntrySource.choices)
    reverses = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="reversed_by"
    )
    posted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    posted_at = models.DateTimeField()
    # السند الذي ولّد القيد. قيود النظام (الإقفال مثلاً) بلا سند.
    voucher = models.ForeignKey(
        "vouchers.Voucher", null=True, blank=True, on_delete=models.PROTECT, related_name="entries"
    )
    # معاملة قاعدة البيانات التي أنشأت القيد. سطر يُضاف في معاملة أخرى يرفضه المحفّز (R6).
    txid = models.BigIntegerField(db_default=Func(function="txid_current"), editable=False)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["fiscal_year", "number"], name="journalentry_number_unique_in_year"
            ),
            models.CheckConstraint(condition=Q(number__gte=1), name="journalentry_number_positive"),
        ]
        indexes = [models.Index(fields=["date", "number"], name="jentry_date_number_idx")]


class JournalLine(Timestamped):
    entry = models.ForeignKey(JournalEntry, on_delete=models.PROTECT, related_name="lines")
    line_no = models.PositiveIntegerField()
    # نسخة من تاريخ القيد، يطابقها المحفّز. بها فهرس (الحساب، التاريخ) الذي تُحسب منه الأرصدة.
    date = models.DateField()
    account = models.ForeignKey(
        "accounts.Account", on_delete=models.PROTECT, related_name="journal_lines"
    )
    debit = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    credit = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    description = models.TextField(blank=True, default="")
    # إلزامي على الحسابات ذات requires_payee (R18).
    payee = models.ForeignKey(
        "accounts.Payee",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="journal_lines",
    )
    # إلزاميان على حسابات العملة الأجنبية، وفارغان على غيرها (R36).
    fc_amount = models.DecimalField(max_digits=18, decimal_places=2, null=True, blank=True)
    fx_rate = models.DecimalField(max_digits=18, decimal_places=6, null=True, blank=True)
    # يُملأ عند الترحيل ولا يتغير بعده (R49).
    budget_item = models.ForeignKey(
        "budgets.BudgetItem",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="journal_lines",
    )
    # السطر الذي يعكسه هذا السطر (R56).
    reverses_line = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="reversed_by"
    )
    # سطر السند الذي ولّد هذا السطر. سطر النقد وسطور النظام بلا سطر سند.
    voucher_line = models.ForeignKey(
        "vouchers.VoucherLine",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="journal_lines",
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["entry", "line_no"], name="journalline_no_unique"),
            # R2: مدين أو دائن، واحد فقط، وقيمته أكبر من صفر.
            models.CheckConstraint(
                condition=Q(debit__gt=0, credit=0) | Q(debit=0, credit__gt=0),
                name="journalline_one_side_positive",
            ),
            models.CheckConstraint(
                condition=Q(fc_amount__isnull=True, fx_rate__isnull=True)
                | Q(fc_amount__gte=0, fx_rate__gt=0),
                name="journalline_fc_fields_together",
            ),
            models.CheckConstraint(
                condition=Q(reverses_line__isnull=True) | ~Q(reverses_line=F("id")),
                name="journalline_not_reversing_itself",
            ),
        ]
        indexes = [
            models.Index(fields=["account", "date"], name="jline_account_date_idx"),
            models.Index(fields=["payee", "account"], name="jline_payee_account_idx"),
        ]
