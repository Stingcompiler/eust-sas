"""السلف وأقساطها (القسم 10.4): الجدول، والتأجيل، والسداد المباشر، وما يخصمه الكشف.

ثابت (I6): لكل موظف، مجموع أقساطه غير المخصومة يساوي رصيده في 11301. فكل تغيير على الأقساط في
معاملة القيد نفسها، والسلفة لا تُنشأ إلا بقيد.
"""

import datetime
from dataclasses import dataclass
from decimal import ROUND_DOWN, Decimal

from django.db import transaction
from django.db.models import Sum

from accounts import fiscal_service
from core import attachments, audit, authority
from core.errors import AppError
from core.models import User
from core.roles import Role
from payroll import months, sources
from payroll.models import (
    OUTSTANDING,
    AdvanceInstallment,
    AdvanceStatus,
    InstallmentStatus,
    OpeningAdvance,
    PayrollItem,
    PayrollRun,
    SourceType,
    StaffAdvance,
)
from payroll.sources import ZERO
from vouchers.models import LineKind, Voucher, VoucherLine

CENT = Decimal("0.01")
MAX_INSTALLMENTS = 120


@dataclass(frozen=True)
class Slot:
    month: months.Month
    amount: Decimal


def split(amount: Decimal, count: int, first: months.Month) -> list[Slot]:
    """المبلغ على العدد مقرَّباً إلى أسفل لخانتين، والقسط الأخير يأخذ الباقي."""
    each = (amount / count).quantize(CENT, rounding=ROUND_DOWN)
    if each <= 0:
        raise AppError("INSTALLMENTS_TOO_MANY", "عدد الأقساط أكبر من أن يُقسَّم عليه المبلغ.")
    slots = [Slot(months.shift(first, index), each) for index in range(count - 1)]
    slots.append(Slot(months.shift(first, count - 1), amount - each * (count - 1)))
    return slots


def outstanding(advance: StaffAdvance) -> Decimal:
    """رصيد السلفة: ما لم يُخصم من أقساطها بعد."""
    rows = advance.schedule.filter(status__in=OUTSTANDING)
    return rows.aggregate(total=Sum("amount"))["total"] or ZERO


def balances_of(advances) -> dict[int, Decimal]:
    rows = (
        AdvanceInstallment.objects.filter(advance__in=advances, status__in=OUTSTANDING)
        .order_by()
        .values("advance")
        .annotate(total=Sum("amount"))
    )
    return {row["advance"]: row["total"] for row in rows}


def _create(employee, slots: list[Slot], *, voucher: Voucher | None) -> StaffAdvance:
    advance = StaffAdvance.objects.create(
        employee=employee,
        amount=sum((slot.amount for slot in slots), ZERO),
        installments=len(slots),
        first_month=months.first_day(slots[0].month),
        voucher=voucher,
        opening=voucher is None,
    )
    AdvanceInstallment.objects.bulk_create(
        AdvanceInstallment(
            advance=advance,
            number=number,
            year=slot.month[0],
            month=slot.month[1],
            amount=slot.amount,
            original_amount=slot.amount,
        )
        for number, slot in enumerate(slots, start=1)
    )
    return advance


def _settle(advance: StaffAdvance) -> None:
    if not advance.schedule.filter(status__in=OUTSTANDING).exists():
        advance.status = AdvanceStatus.SETTLED
        advance.save(update_fields=["status", "updated_at"])


# ---------- بعد الترحيل ----------


def issue(voucher: Voucher) -> StaffAdvance:
    """صُرف سند السلفة: سلفة وجدولها بأصل الدين كاملاً، ولو نقصت الدمغة ما استلمه (القسم 9.2)."""
    line = voucher.lines.select_related("payee__merged_into").get(kind=LineKind.NORMAL)
    slots = split(line.amount, voucher.advance_installments, months.of(voucher.advance_first_month))
    return _create(line.payee.root.employee, slots, voucher=voucher)


def repay(advance: StaffAdvance, amount: Decimal) -> None:
    """D42: السداد المباشر يُخصم من الأقساط غير المخصومة من الأخير إلى الأول."""
    left = amount
    rows = advance.schedule.select_for_update().filter(status__in=OUTSTANDING).order_by("-number")
    for row in rows:
        if not left:
            break
        if left >= row.amount:
            left -= row.amount
            row.status, row.amount = InstallmentStatus.REPAID, ZERO
        else:
            row.amount -= left
            left = ZERO
        row.save(update_fields=["status", "amount", "updated_at"])
    if left:
        raise AppError(
            "BALANCE_EXCEEDED", "مبلغ السداد أكبر من رصيد السلفة.", details={"over": f"{left:.2f}"}
        )
    _settle(advance)


def write_off(advance: StaffAdvance, amount: Decimal) -> None:
    """القسم 14.4: الأقساط غير المخصومة تُلغى بقدر المبلغ المعدوم، من الأخير إلى الأول.

    فلا تُخصم في كشف لاحق. إعدام الرصيد كله يجعل السلفة `WRITTEN_OFF`.
    """
    left = amount
    rows = advance.schedule.select_for_update().filter(status__in=OUTSTANDING).order_by("-number")
    for row in rows:
        if not left:
            break
        if left >= row.amount:
            left -= row.amount
            row.status, row.amount = InstallmentStatus.CANCELLED, ZERO
        else:
            row.amount -= left
            left = ZERO
        row.save(update_fields=["status", "amount", "updated_at"])
    if left:
        raise AppError(
            "BALANCE_EXCEEDED", "مبلغ الإعدام أكبر من رصيد السلفة.", details={"over": f"{left:.2f}"}
        )
    if not advance.schedule.filter(status__in=OUTSTANDING).exists():
        advance.status = AdvanceStatus.WRITTEN_OFF
        advance.save(update_fields=["status", "updated_at"])


def deduct(run: PayrollRun) -> None:
    """صُرف الكشف: كل قسط فيه خُصم ببنده، والسلفة التي انتهت أقساطها مسدَّدة."""
    touched = {}
    for line in run.lines.prefetch_related("items"):
        for item in line.items.all():
            if item.source_type != SourceType.INSTALLMENT:
                continue
            row = AdvanceInstallment.objects.select_for_update().get(pk=item.source_id)
            row.status, row.payroll_item = InstallmentStatus.DEDUCTED, item
            row.save(update_fields=["status", "payroll_item", "updated_at"])
            touched[row.advance_id] = row.advance
    for advance in touched.values():
        _settle(advance)


def open_opening(voucher: Voucher) -> None:
    """رُحّل القيد الافتتاحي: جداول السلف القائمة تصير سلفاً بلا سند صرف."""
    for row in voucher.opening_advances.select_related("payee__merged_into"):
        _create(row.payee.root.employee, slots_of(row), voucher=None)


def opening_schedules(voucher: Voucher) -> dict[int, OpeningAdvance]:
    """جداول السلف القائمة في قيد افتتاحي، بمستفيدها الباقي بعد الدمج."""
    rows = voucher.opening_advances.select_related("payee__merged_into")
    return {row.payee.root.pk: row for row in rows}


def in_use(advance: StaffAdvance) -> bool:
    """جرى على السلفة شيء بعد نشوئها: قسط خُصم أو أُجّل أو سُدّد أو دخل كشفاً، أو سند يسددها
    أو يعدمها ولو لم يُرحَّل."""
    if advance.status != AdvanceStatus.ACTIVE:
        return True
    rows = list(advance.schedule.all())
    if any(
        row.status != InstallmentStatus.DUE
        or row.amount != row.original_amount
        or row.payroll_item_id is not None
        for row in rows
    ):
        return True
    in_runs = PayrollItem.objects.filter(
        source_type=SourceType.INSTALLMENT, source_id__in=[row.pk for row in rows]
    )
    return in_runs.exists() or VoucherLine.objects.filter(staff_advance=advance).exists()


def opening_in_use(employee) -> bool:
    return any(in_use(row) for row in StaffAdvance.objects.filter(employee=employee, opening=True))


def replace_opening(original: Voucher, voucher: Voucher) -> None:
    """رُحّل تصحيح القيد الافتتاحي (QUESTIONS 291): سلفة لم يتغير جدولها تبقى بأقساطها وما جرى
    عليها، وسلفة تغيّر جدولها أو حُذفت تُستبدل، وما أُضيف يُنشأ. فيبقى مجموع الأقساط غير المخصومة
    رصيد الموظف في 11301 (I6)."""
    before, after = opening_schedules(original), opening_schedules(voucher)
    for key in sorted(before.keys() | after.keys()):
        old, new = before.get(key), after.get(key)
        if old is not None and new is not None and old.schedule == new.schedule:
            continue
        employee = (old or new).payee.root.employee
        standing = StaffAdvance.objects.select_for_update().filter(employee=employee, opening=True)
        for advance in standing:
            if in_use(advance):
                raise AppError(
                    "OPENING_ADVANCE_IN_USE",
                    f"سلفة {employee.payee.name} القائمة جرى عليها خصم أو سداد أو تأجيل بعد "
                    "الافتتاح، فلا تتغير بتصحيحه.",
                    status_code=409,
                )
            advance.schedule.all().delete()
            advance.delete()
        if new is not None:
            _create(employee, slots_of(new), voucher=None)


def slots_of(row: OpeningAdvance) -> list[Slot]:
    return [
        Slot(months.of(datetime.date.fromisoformat(item["month"])), Decimal(item["amount"]))
        for item in row.schedule
    ]


# ---------- التأجيل ----------


@transaction.atomic
def defer(
    actor: User,
    installment_id: int,
    *,
    to_month: datetime.date,
    reason: str,
    attachment_id: int | None,
    ip: str | None = None,
) -> AdvanceInstallment:
    """يسجله معدّ الرواتب بسبب ومرفق. الكشف المولَّد الذي فيه القسط يصير قديماً (بصمة مصادره)."""
    cap = authority.require_role(actor, Role.PAYROLL_CLERK)
    audit.lock()
    row = (
        AdvanceInstallment.objects.select_for_update(of=("self",))
        .select_related("advance__employee__payee")
        .filter(pk=installment_id)
        .first()
    )
    if row is None:
        raise AppError("NOT_FOUND", "القسط غير موجود.", status_code=404)
    if row.status not in OUTSTANDING:
        raise AppError(
            "INSTALLMENT_CLOSED",
            f"القسط في حالة «{row.get_status_display()}»، فلا يُؤجَّل.",
            status_code=409,
        )
    reason = " ".join(reason.split())
    if len(reason) < 5:
        message = "اكتب سبب التأجيل."
        raise AppError("DEFER_REASON_REQUIRED", message, fields={"reason": [message]})
    target = months.of(to_month)
    if target <= row.period:
        message = f"اختر شهراً بعد {months.label(row.period)}."
        raise AppError("DEFER_MONTH_INVALID", message, fields={"to_month": [message]})
    last = sources.last_paid_before()
    if last is not None and target <= last:
        message = f"صُرف كشف {months.label(last)}، فاختر شهراً بعده."
        raise AppError("DEFER_MONTH_INVALID", message, fields={"to_month": [message]})
    attachment = attachments.claim(attachment_id, actor, required=True, what="مستند التأجيل")
    before = _audit_view(row)
    row.status = InstallmentStatus.DEFERRED
    row.deferred_year, row.deferred_month = target
    row.defer_reason, row.defer_attachment = reason, attachment
    row.save()
    attachments.link(attachment, row)
    audit.record(
        action="INSTALLMENT_DEFERRED",
        object_type="AdvanceInstallment",
        object_id=row.pk,
        before=before,
        after=_audit_view(row),
        user=actor,
        acting_for=cap.acting_for,
        ip=ip,
    )
    return row


def _audit_view(row: AdvanceInstallment) -> dict:
    return {
        "advance": row.advance_id,
        "number": row.number,
        "month": months.label(row.period),
        "amount": f"{row.amount:.2f}",
        "status": row.status,
        "reason": row.defer_reason,
        "attachment": row.defer_attachment_id,
    }


def deferred_past(month: months.Month):
    """أقساط كان موعدها في هذا الشهر أو قبله وأُجّلت إلى ما بعده: تظهر لكل محطات كشفه."""
    year, number = month
    rows = AdvanceInstallment.objects.filter(status=InstallmentStatus.DEFERRED).exclude(
        sources.due_by(month)
    )
    return [
        row
        for row in rows.select_related("advance__employee__payee", "defer_attachment").order_by(
            "advance__employee__staff_no", "number"
        )
        if (row.year, row.month) <= (year, number)
    ]


# ---------- جدول سلفة افتتاحية ----------


def opening_schedule(rows: list[dict] | None) -> list[dict] | None:
    """يتحقق من شكل الجدول ويحفظه نصوصاً. مطابقته للرصيد تُفحص عند الإرسال."""
    if not rows:
        return None
    go_live = fiscal_service.go_live_date()
    slots = [(months.of(row["month"]), row["amount"]) for row in rows]
    if any(amount <= 0 for _, amount in slots):
        raise AppError("SCHEDULE_INVALID", "كل قسط مبلغه أكبر من صفر.")
    ordered = [month for month, _ in slots]
    if ordered != sorted(set(ordered)):
        raise AppError("SCHEDULE_INVALID", "شهور الأقساط متتالية بلا تكرار، والأقدم أولاً.")
    if go_live is not None and ordered[0] < months.of(go_live):
        raise AppError("SCHEDULE_INVALID", "أول قسط متبقٍّ لا يسبق شهر بدء التشغيل.")
    return [
        {"month": months.first_day(month).isoformat(), "amount": f"{amount:.2f}"}
        for month, amount in slots
    ]
