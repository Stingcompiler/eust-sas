"""سجلات الشهر: الغياب والعمل الإضافي والتسويات (القسم 10.2). لكل سجل مرفقه.

السجل يُحذف ويُعاد إدخاله ولا يُعدَّل: المرفق يثبت مبلغاً بعينه. وشهر صُرف كشفه لا يقبل سجلاً ولا
حذفاً. الكشف المولَّد قبل السجل يصير قديماً.
"""

import datetime
from decimal import Decimal

from django.db import transaction

from accounts import fiscal_service
from core import attachments, audit, authority, time
from core.errors import AppError
from core.models import FinancialPolicy, OvertimeMode, User
from core.roles import Role
from payroll import months, sources
from payroll.extension import used_by_other_voucher
from payroll.models import (
    AbsenceRecord,
    Employee,
    MonthRecord,
    OvertimeOrder,
    OvertimeStatus,
    PayrollAdjustment,
)
from vouchers.models import Voucher

_LABELS = {
    AbsenceRecord: ("ABSENCE", "مستند الغياب"),
    OvertimeOrder: ("OVERTIME", "أمر العمل الإضافي"),
    PayrollAdjustment: ("ADJUSTMENT", "مستند التسوية"),
}


def _field(code: str, field: str, message: str, status: int = 400) -> AppError:
    return AppError(code, message, fields={field: [message]}, status_code=status)


def require_open_month(month: months.Month, field: str = "month") -> None:
    if month > months.of(time.today()):
        raise _field("MONTH_FUTURE", field, "الشهر لم يبدأ بعد.")
    go_live = fiscal_service.go_live_date()
    if go_live is not None and month < months.of(go_live):
        raise _field("MONTH_BEFORE_START", field, "الشهر قبل بدء التشغيل.")
    if sources.is_paid(month):
        raise _field(
            "PAYROLL_MONTH_PAID", field, f"صُرف كشف {months.label(month)}، فلا تتغير سجلاته.", 409
        )


def month_closed(month: months.Month) -> bool:
    return sources.is_paid(month)


def default_month() -> months.Month:
    """الشهر الذي يُعمل عليه: ما بعد آخر كشف صُرف، ولا يتجاوز الشهر الجاري."""
    current = months.of(time.today())
    last = sources.last_paid_before()
    return current if last is None else min(months.shift(last, 1), current)


def payable_overtime(voucher: Voucher | None = None) -> list[dict]:
    """أوامر مفتوحة لم تدخل سنداً غير `voucher`، والسياسة تصرفها بسند مستقل."""
    if FinancialPolicy.load().overtime_mode != OvertimeMode.SEPARATE_VOUCHER:
        return []
    rows = OvertimeOrder.objects.filter(status=OvertimeStatus.OPEN).select_related(
        "employee__payee"
    )
    return [
        {
            "id": row.pk,
            "employee": {
                "id": row.employee_id,
                "payee": row.employee.payee_id,
                "staff_no": row.employee.staff_no,
                "name": row.employee.name,
            },
            "month": months.first_day(row.period),
            "amount": row.amount,
            "order_ref": row.order_ref,
        }
        for row in rows
        if not used_by_other_voucher(row, voucher)
    ]


def _audit_view(row: MonthRecord) -> dict:
    view = {
        "employee": row.employee_id,
        "month": months.label(row.period),
        "amount": f"{row.amount:.2f}",
        "attachment": row.attachment_id,
    }
    for name in ("days", "order_ref", "kind", "reason"):
        if hasattr(row, name):
            view[name] = getattr(row, name)
    return view


@transaction.atomic
def _create(
    model,
    actor: User,
    *,
    employee: int,
    month: datetime.date,
    amount: Decimal,
    attachment,
    ip,
    **own,
) -> MonthRecord:
    cap = authority.require_role(actor, Role.PAYROLL_CLERK)
    action, what = _LABELS[model]
    if amount <= 0:
        raise _field("AMOUNT_INVALID", "amount", "اكتب مبلغاً أكبر من صفر.")
    audit.lock()
    period = months.of(month)
    require_open_month(period)
    person = Employee.objects.select_related("payee").filter(pk=employee, is_active=True).first()
    if person is None:
        raise _field("EMPLOYEE_INVALID", "employee", "الموظف غير موجود أو معطَّل.")
    file = attachments.claim(attachment, actor, required=True, what=what)
    row = model.objects.create(
        employee=person,
        year=period[0],
        month=period[1],
        amount=amount,
        attachment=file,
        entered_by=actor,
        **own,
    )
    attachments.link(file, row)
    audit.record(
        action=f"{action}_RECORDED",
        object_type=model.__name__,
        object_id=row.pk,
        after=_audit_view(row),
        user=actor,
        acting_for=cap.acting_for,
        ip=ip,
    )
    return row


def record_absence(actor: User, *, days: int, ip: str | None = None, **data) -> AbsenceRecord:
    authority.require_role(actor, Role.PAYROLL_CLERK)
    if not 1 <= days <= 31:
        raise _field("DAYS_INVALID", "days", "عدد الأيام من 1 إلى 31.")
    return _create(AbsenceRecord, actor, days=days, ip=ip, **data)


def record_overtime(actor: User, *, order_ref: str, ip: str | None = None, **data) -> OvertimeOrder:
    authority.require_role(actor, Role.PAYROLL_CLERK)
    order_ref = " ".join(order_ref.split())
    if not order_ref:
        raise _field("ORDER_REF_REQUIRED", "order_ref", "اكتب مرجع الأمر.")
    return _create(OvertimeOrder, actor, order_ref=order_ref, ip=ip, **data)


def record_adjustment(
    actor: User, *, kind: str, reason: str, ip: str | None = None, **data
) -> PayrollAdjustment:
    authority.require_role(actor, Role.PAYROLL_CLERK)
    reason = " ".join(reason.split())
    if len(reason) < 5:
        raise _field("REASON_REQUIRED", "reason", "اكتب سبباً لا يقل عن خمسة أحرف.")
    return _create(PayrollAdjustment, actor, kind=kind, reason=reason, ip=ip, **data)


@transaction.atomic
def remove(model, actor: User, record_id: int, *, ip: str | None = None) -> None:
    cap = authority.require_role(actor, Role.PAYROLL_CLERK)
    audit.lock()
    row = model.objects.select_for_update().filter(pk=record_id).first()
    if row is None:
        raise AppError("NOT_FOUND", "السجل غير موجود.", status_code=404)
    if model is OvertimeOrder:
        # الأمر المصروف أو الداخل في سند لا يُحذف، ولو كان شهره بلا كشف مصروف.
        if row.status == OvertimeStatus.PAID or used_by_other_voucher(row, None):
            raise AppError(
                "OVERTIME_ORDER_USED", "الأمر صُرف أو هو في سند، فلا يُحذف.", status_code=409
            )
    if sources.is_paid(row.period):
        raise AppError(
            "PAYROLL_MONTH_PAID",
            f"صُرف كشف {months.label(row.period)}، فلا تتغير سجلاته.",
            status_code=409,
        )
    before, file = _audit_view(row), row.attachment
    row.delete()
    # الملف يبقى باسم رافعه وحده، وأثر السجل في سجل التدقيق.
    file.content_type, file.object_id = None, None
    file.save(update_fields=["content_type", "object_id"])
    audit.record(
        action=f"{_LABELS[model][0]}_REMOVED",
        object_type=model.__name__,
        object_id=record_id,
        before=before,
        user=actor,
        acting_for=cap.acting_for,
        ip=ip,
    )
