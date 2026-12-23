"""مسودة السند كما تُفحص وتُحسب: من طلب معاينة لم يُحفظ، أو من سند محفوظ.

الفحص (`rules`) والحسبة (`calc`) يقرآن هذا الشكل وحده، فالمعاينة والترحيل يمران بالدالة نفسها
(ARCHITECTURE 3.2، R64).
"""

import datetime
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

from accounts.models import Account, AccountKind, Payee
from banking.models import BankReconciliation
from core.errors import AppError
from custody.models import Custodian
from payroll.models import OvertimeOrder, StaffAdvance
from registers.models import Lease
from vouchers.models import JournalPurpose, LineKind, Voucher, VoucherLine, VoucherType

ZERO = Decimal("0.00")


@dataclass(frozen=True, kw_only=True)
class AssetInput:
    """بطاقة أصل كما كتبها المُعدّ على سطر أصل ثابت (R40)."""

    description: str = ""
    cost: Decimal = ZERO
    serial_no: str = ""
    location: str = ""
    keeper: str = ""
    # لبطاقات الافتتاح. بطاقة الشراء تاريخها يوم الصرف.
    acquired_on: datetime.date | None = None


@dataclass(frozen=True, kw_only=True)
class LineInput:
    account: Account
    amount: Decimal = ZERO
    debit: Decimal = ZERO
    credit: Decimal = ZERO
    description: str = ""
    payee: Payee | None = None
    fc_amount: Decimal | None = None
    fx_rate: Decimal | None = None
    # سداد سلفة بعينها (قبض على 11301)، وصرف أمر عمل إضافي بسند مستقل (52204).
    staff_advance: StaffAdvance | None = None
    overtime_order: OvertimeOrder | None = None
    # قبض إيجار بعقده وشهره (41202)، أو تأمين مستأجر بعقده (21102).
    lease: Lease | None = None
    rent_month: datetime.date | None = None
    # بطاقات سطر الأصل الثابت.
    assets: tuple[AssetInput, ...] = ()
    # سطر السند المحفوظ، ليُربط به سطر القيد عند الترحيل.
    source: VoucherLine | None = None

    @property
    def value(self) -> Decimal:
        """مبلغ السطر أياً كان جانبه."""
        return self.amount or self.debit or self.credit

    @property
    def root_payee(self) -> Payee | None:
        return self.payee.root if self.payee is not None else None


@dataclass(frozen=True, kw_only=True)
class Draft:
    type: str
    description: str = ""
    lines: tuple[LineInput, ...] = ()
    cash_account: Account | None = None
    payment_method: str = ""
    reference_no: str = ""
    party: str = ""
    approval_ref: str = ""
    effective_date: datetime.date | None = None
    journal_purpose: str = ""
    corrects_voucher: Voucher | None = None
    late_entry: bool = False
    late_entry_reason: str = ""
    paper_ref: str = ""
    # في سند السلفة: عدد الأقساط وشهر أولها.
    advance_installments: int | None = None
    advance_first_month: datetime.date | None = None
    # سندا العهدة (القسم 11).
    custodian: Custodian | None = None
    new_custody_ceiling: Decimal | None = None
    replenishes: Voucher | None = None
    cash_returned: Decimal = ZERO
    # سعر صرف اليوم لسند على حساب عملة أجنبية (القسم 13.1)، ومطابقة العمولة البنكية (14.1).
    fx_rate: Decimal | None = None
    reconciliation: BankReconciliation | None = None
    # يولّده النظام (الأرصدة الافتتاحية من المعالج)، فلا تُطبَّق عليه قواعد السطر اليدوي.
    system: bool = False
    # السند المحفوظ إن وُجد: يُستثنى من مجاميع ما سبقه، ومنه عدد مرفقاته.
    voucher: Voucher | None = None

    @property
    def is_journal(self) -> bool:
        return self.type == VoucherType.JOURNAL

    @property
    def is_fc(self) -> bool:
        """سند يحرّك حساب عملة أجنبية: قبض فيه، أو صرف منه، أو تحويل منه إلى الجنيه."""
        return (
            not self.is_journal
            and self.cash_account is not None
            and bool(self.cash_account.currency)
        )

    @property
    def fc_total(self) -> Decimal:
        return sum((line.fc_amount for line in self.lines if line.fc_amount), ZERO)

    @classmethod
    def from_voucher(cls, voucher: Voucher) -> Draft:
        lines = tuple(
            LineInput(
                account=line.account,
                amount=line.amount,
                debit=line.debit,
                credit=line.credit,
                description=line.description,
                payee=line.payee,
                fc_amount=line.fc_amount,
                fx_rate=line.fx_rate,
                staff_advance=line.staff_advance,
                overtime_order=line.overtime_order,
                lease=line.lease,
                rent_month=line.rent_month,
                assets=tuple(_card(card) for card in line.assets.all()),
                source=line,
            )
            for line in voucher.lines.filter(kind=LineKind.NORMAL)
            .select_related(
                "account",
                "payee",
                "payee__merged_into",
                "staff_advance",
                "overtime_order",
                "lease__tenant__merged_into",
                "lease__premises",
            )
            .prefetch_related("assets")
        )
        return cls(
            type=voucher.type,
            description=voucher.description,
            lines=lines,
            cash_account=voucher.cash_account,
            payment_method=voucher.payment_method,
            reference_no=voucher.reference_no,
            party=voucher.party,
            approval_ref=voucher.approval_ref,
            effective_date=voucher.effective_date,
            journal_purpose=voucher.journal_purpose,
            corrects_voucher=voucher.corrects_voucher,
            late_entry=voucher.late_entry,
            late_entry_reason=voucher.late_entry_reason,
            paper_ref=voucher.paper_ref,
            advance_installments=voucher.advance_installments,
            advance_first_month=voucher.advance_first_month,
            custodian=voucher.custodian,
            new_custody_ceiling=voucher.new_custody_ceiling,
            replenishes=voucher.replenishes,
            cash_returned=voucher.cash_returned,
            fx_rate=voucher.fx_rate,
            reconciliation=voucher.reconciliation,
            system=voucher.journal_purpose == JournalPurpose.OPENING,
            voucher=voucher,
        )


def _card(card) -> AssetInput:
    return AssetInput(
        description=card.description,
        cost=card.cost,
        serial_no=card.serial_no,
        location=card.location,
        keeper=card.keeper,
        acquired_on=card.acquired_on,
    )


def assets_from(rows: list[dict] | None) -> tuple[AssetInput, ...]:
    """بطاقات السطر من حقول الطلب، بنصوص بلا فراغات زائدة."""

    def text(row, key):
        return " ".join((row.get(key) or "").split())

    return tuple(
        AssetInput(
            description=text(row, "description"),
            cost=row.get("cost") or ZERO,
            serial_no=text(row, "serial_no"),
            location=text(row, "location"),
            keeper=text(row, "keeper"),
            acquired_on=row.get("acquired_on"),
        )
        for row in rows or []
    )


def _missing(field: str, message: str) -> AppError:
    return AppError("VALIDATION_ERROR", "راجع الحقول المعلَّمة.", fields={field: [message]})


def _linked(model, rows: list[dict], key: str, missing: str, *related: str) -> dict:
    """السجلات التي تشير إليها السطور، بمعرّفاتها."""
    found = model.objects.select_related(*related).in_bulk(
        {row[key] for row in rows if row.get(key)}
    )
    for index, row in enumerate(rows, start=1):
        if row.get(key) and row[key] not in found:
            raise _missing(f"lines.{index}.{key}", missing)
    return found


def _custodians():
    return Custodian.objects.select_related("payee", "account")


def fc_value(fc_amount: Decimal, rate: Decimal) -> Decimal:
    """قيمة مبلغ العملة بالجنيه بسعر اليوم، بخانتين (القسم 13.2)."""
    return (fc_amount * rate).quantize(ZERO, rounding=ROUND_HALF_UP)


def from_data(data: dict, *, voucher: Voucher | None = None) -> Draft:
    """يبني المسودة من حقول الطلب بعد تحقق الـ serializer: المعرّفات تصير سجلات."""
    kind = voucher.type if voucher is not None else data["type"]
    line_rows = data.get("lines") or []
    account_ids = {row["account"] for row in line_rows if row.get("account")}
    if data.get("cash_account"):
        account_ids.add(data["cash_account"])
    accounts = Account.objects.in_bulk(account_ids)
    cash = accounts.get(data.get("cash_account"))
    # سند على حساب عملة أجنبية: السطر بمبلغ العملة، وقيمته بالجنيه يحسبها الخادم بسعر اليوم.
    foreign = kind != VoucherType.JOURNAL and cash is not None and bool(cash.currency)
    rate = data.get("fx_rate") if foreign else None
    holding = None
    if foreign and kind == VoucherType.RECEIPT:
        # القسم 13.2: القبض بالعملة دائنه 21201 دائماً، وطبيعة الإيراد في البيان.
        holding = Account.objects.filter(kind=AccountKind.FC_HOLDING, is_postable=True).first()
    payee_ids = {row["payee"] for row in line_rows if row.get("payee")}
    payees = Payee.objects.select_related("merged_into").in_bulk(payee_ids)

    advances = _linked(StaffAdvance, line_rows, "staff_advance", "السلفة غير موجودة.")
    orders = _linked(OvertimeOrder, line_rows, "overtime_order", "أمر العمل الإضافي غير موجود.")
    leases = _linked(
        Lease, line_rows, "lease", "العقد غير موجود.", "tenant__merged_into", "premises"
    )

    lines = []
    for index, row in enumerate(line_rows, start=1):
        account = holding or accounts.get(row.get("account"))
        if account is None:
            message = "الحساب غير موجود." if row.get("account") else "اختر حساب السطر."
            raise _missing(f"lines.{index}.account", message)
        payee = None
        if row.get("payee"):
            payee = payees.get(row["payee"])
            if payee is None:
                raise _missing(f"lines.{index}.payee", "المستفيد غير موجود.")
        amount = row.get("amount") or ZERO
        fc_amount = None
        if foreign:
            fc_amount = row.get("fc_amount") or None
            amount = fc_value(fc_amount, rate) if fc_amount and rate else ZERO
        lines.append(
            LineInput(
                account=account,
                amount=amount,
                debit=row.get("debit") or ZERO,
                credit=row.get("credit") or ZERO,
                description=(row.get("description") or "").strip(),
                payee=payee,
                fc_amount=fc_amount,
                fx_rate=rate if fc_amount else None,
                staff_advance=advances.get(row.get("staff_advance")),
                overtime_order=orders.get(row.get("overtime_order")),
                lease=leases.get(row.get("lease")),
                rent_month=row.get("rent_month"),
                assets=assets_from(row.get("assets")),
            )
        )

    cash_account = None
    if data.get("cash_account"):
        cash_account = accounts.get(data["cash_account"])
        if cash_account is None:
            raise _missing("cash_account", "الحساب غير موجود.")
    corrects = None
    if data.get("corrects_voucher"):
        corrects = (
            Voucher.objects.select_related("cash_account")
            .filter(pk=data["corrects_voucher"])
            .first()
        )
        if corrects is None:
            raise _missing("corrects_voucher", "السند الأصلي غير موجود.")
    custodian = None
    if data.get("custodian"):
        custodian = _custodians().filter(pk=data["custodian"]).first()
        if custodian is None:
            raise _missing("custodian", "أمين العهدة غير موجود.")
    replenishes = None
    if data.get("replenishes"):
        replenishes = Voucher.objects.filter(pk=data["replenishes"]).first()
        if replenishes is None:
            raise _missing("replenishes", "سند التسوية غير موجود.")
    reconciliation = None
    if data.get("reconciliation"):
        reconciliation = (
            BankReconciliation.objects.select_related("account", "period__fiscal_year")
            .filter(pk=data["reconciliation"])
            .first()
        )
        if reconciliation is None:
            raise _missing("reconciliation", "المطابقة غير موجودة.")
    return Draft(
        type=kind,
        description=" ".join((data.get("description") or "").split()),
        lines=tuple(lines),
        cash_account=cash_account,
        payment_method=data.get("payment_method") or "",
        reference_no=(data.get("reference_no") or "").strip(),
        party=(data.get("party") or "").strip(),
        approval_ref=(data.get("approval_ref") or "").strip(),
        effective_date=data.get("effective_date"),
        journal_purpose=data.get("journal_purpose") or "",
        corrects_voucher=corrects,
        late_entry=bool(data.get("late_entry")),
        late_entry_reason=(data.get("late_entry_reason") or "").strip(),
        paper_ref=(data.get("paper_ref") or "").strip(),
        advance_installments=data.get("advance_installments"),
        advance_first_month=data.get("advance_first_month"),
        custodian=custodian,
        new_custody_ceiling=data.get("new_custody_ceiling") or None,
        replenishes=replenishes,
        cash_returned=data.get("cash_returned") or ZERO,
        fx_rate=rate,
        reconciliation=reconciliation,
        voucher=voucher,
    )
