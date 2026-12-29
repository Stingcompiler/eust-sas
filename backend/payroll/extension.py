"""ما يضيفه الكشف والسلف والعمل الإضافي إلى مسار السند (`vouchers.extensions`).

- `PAYROLL`: الحسبة من بنود الكشف، ولا يُرسل ولا يُوافَق عليه ولا يُصرف كشف قديم، ولا يمر عند المراجع
  بفرق غير مفسَّر (R29)، ولا يُرسل بصافٍ سالب (R54). بعد الصرف: الأقساط خُصمت والأوامر صُرفت.
- `ADVANCE`: موظف وجدول وسقف. بعد الصرف: السلفة وأقساطها.
- `RECEIPT` على 11301: السلفة التي يسددها (D42).
- `PAYMENT` على 52204: أمر العمل الإضافي حين تكون السياسة `SEPARATE_VOUCHER`.
- الافتتاحي: جداول السلف القائمة تطابق أرصدتها.
"""

from decimal import Decimal

from core import time
from core.errors import AppError
from core.models import FinancialPolicy, OvertimeMode
from payroll import advances, compute, matching, months, sources
from payroll.models import (
    Employee,
    OvertimeOrder,
    OvertimeStatus,
    PayrollItem,
    SourceType,
)
from payroll.sources import ZERO
from vouchers import extensions
from vouchers.models import (
    EDITABLE,
    POSTED,
    JournalPurpose,
    Voucher,
    VoucherLine,
    VoucherStatus,
    VoucherType,
)
from vouchers.rules import ADVANCES, OVERTIME, Problem, is_opening_correction
from workflow.paths import Station


def _money(value: Decimal) -> str:
    return f"{value:,.2f}"


def employee_of(payee) -> Employee | None:
    """موظف المستفيد، بسجله الباقي بعد الدمج."""
    if payee is None:
        return None
    return getattr(payee.root, "employee", None)


# ---------- السلفة ----------


def _advance_problems(draft) -> list[Problem]:
    found = []
    if len(draft.lines) > 1:
        found.append(
            Problem("ADVANCE_SINGLE_LINE", "سند السلفة سطر واحد: سلفة واحدة لموظف واحد.", "lines")
        )
    line = draft.lines[0] if draft.lines else None
    employee = employee_of(line.payee) if line is not None else None
    if line is not None and line.payee is not None and (employee is None or not employee.is_active):
        found.append(
            Problem(
                "ADVANCE_NOT_EMPLOYEE",
                f"{line.payee.name} ليس موظفاً نشطاً في سجل الموظفين. السلفة للموظفين وحدهم.",
                "payee",
                1,
            )
        )
    count, first = draft.advance_installments, draft.advance_first_month
    if not count:
        found.append(
            Problem(
                "INSTALLMENTS_REQUIRED",
                "اكتب عدد الأقساط.",
                "advance_installments",
                incomplete=True,
            )
        )
    elif line is not None and 0 < line.amount < count * advances.CENT:
        found.append(
            Problem(
                "INSTALLMENTS_TOO_MANY",
                "عدد الأقساط أكبر من أن يُقسَّم عليه المبلغ.",
                "advance_installments",
            )
        )
    if first is None:
        found.append(
            Problem(
                "FIRST_MONTH_REQUIRED",
                "اختر شهر أول قسط.",
                "advance_first_month",
                incomplete=True,
            )
        )
    else:
        found += _first_month(draft, first)
    if line is not None and employee is not None:
        found += _ceiling(line.amount, employee)
    return found


def _first_month(draft, first) -> list[Problem]:
    if first.day != 1:
        return [
            Problem("FIRST_MONTH_INVALID", "شهر أول قسط يُكتب بأول يوم فيه.", "advance_first_month")
        ]
    # بعد الإرسال يبقى الشهر كما اعتُمد: قسط فات موعده يدخل أول كشف بعد الصرف.
    if draft.voucher is not None and draft.voucher.status not in EDITABLE:
        return []
    month = months.of(first)
    last = sources.last_paid_before()
    if month < months.of(time.today()) or (last is not None and month <= last):
        return [
            Problem(
                "FIRST_MONTH_INVALID",
                "شهر أول قسط لا يسبق الشهر الجاري، ولا يكون شهراً صُرف كشفه.",
                "advance_first_month",
                incomplete=True,
            )
        ]
    return []


def _ceiling(amount: Decimal, employee: Employee) -> list[Problem]:
    """السقف بعدد شهور من إجمالي الهيكل. الرسالة لا تذكر المرتب: موظف المصروفات لا يراه (17.4)."""
    limit = FinancialPolicy.load().advance_max_months
    if limit is None:
        return []
    rows = sources.structure_in(months.of(time.today())).filter(employee=employee)
    monthly = sum((row.amount for row in rows), ZERO)
    if amount <= monthly * limit:
        return []
    return [
        Problem(
            "ADVANCE_CEILING",
            f"المبلغ أكبر من سقف السلفة في السياسة المالية: مرتب الموظف في {limit} شهر.",
            "amount",
            1,
            {"months": limit},
        )
    ]


# ---------- السداد المباشر ----------


def _repayment_problems(draft) -> list[Problem]:
    found = []
    totals: dict[int, Decimal] = {}
    for no, line in enumerate(draft.lines, start=1):
        advance = line.staff_advance
        if line.account.code != ADVANCES:
            if advance is not None:
                found.append(
                    Problem(
                        "STAFF_ADVANCE_NOT_ALLOWED",
                        "ربط السلفة لسطر على حساب السلف وحده.",
                        "staff_advance",
                        no,
                    )
                )
            continue
        if advance is None:
            found.append(
                Problem(
                    "STAFF_ADVANCE_REQUIRED",
                    "اختر السلفة التي يسددها هذا السطر.",
                    "staff_advance",
                    no,
                    incomplete=True,
                )
            )
            continue
        employee = employee_of(line.payee)
        if employee is None or advance.employee_id != employee.pk:
            found.append(
                Problem(
                    "STAFF_ADVANCE_MISMATCH",
                    "السلفة ليست للمستفيد المكتوب في السطر.",
                    "staff_advance",
                    no,
                )
            )
            continue
        totals[advance.pk] = totals.get(advance.pk, ZERO) + line.amount
        balance = advances.outstanding(advance)
        if totals[advance.pk] > balance:
            found.append(
                Problem(
                    "BALANCE_EXCEEDED",
                    f"المبلغ {_money(totals[advance.pk])} أكبر من رصيد السلفة، "
                    f"وهو {_money(balance)}.",
                    "amount",
                    no,
                    {
                        "staff_advance": advance.pk,
                        "balance": f"{balance:.2f}",
                        "requested": f"{totals[advance.pk]:.2f}",
                    },
                )
            )
    return found


def _write_off_problems(draft) -> list[Problem]:
    """القسم 14.4: إعدام سلفة بعينها، لصاحبها، في حدود رصيدها غير المخصوم."""
    found = []
    totals: dict[int, Decimal] = {}
    for no, line in enumerate(draft.lines, start=1):
        advance = line.staff_advance
        if advance is None or line.account.code != ADVANCES:
            continue
        employee = employee_of(line.payee)
        if employee is None or advance.employee_id != employee.pk:
            found.append(
                Problem(
                    "STAFF_ADVANCE_MISMATCH",
                    "السلفة ليست للمستفيد المكتوب في السطر.",
                    "staff_advance",
                    no,
                )
            )
            continue
        totals[advance.pk] = totals.get(advance.pk, ZERO) + line.credit
        balance = advances.outstanding(advance)
        if totals[advance.pk] > balance:
            found.append(
                Problem(
                    "BALANCE_EXCEEDED",
                    f"المبلغ {_money(totals[advance.pk])} أكبر من رصيد السلفة، "
                    f"وهو {_money(balance)}.",
                    "credit",
                    no,
                    {
                        "staff_advance": advance.pk,
                        "balance": f"{balance:.2f}",
                        "requested": f"{totals[advance.pk]:.2f}",
                    },
                )
            )
    return found


# ---------- العمل الإضافي ----------


def used_by_other_voucher(order: OvertimeOrder, voucher: Voucher | None) -> bool:
    rows = VoucherLine.objects.filter(overtime_order=order).exclude(
        voucher__status__in=(VoucherStatus.CANCELLED, VoucherStatus.REVERSED)
    )
    if voucher is not None:
        rows = rows.exclude(voucher=voucher)
    return rows.exists()


def _overtime_problems(draft) -> list[Problem]:
    """أجر الموظف الإضافي إما في كشفه أو بسند مربوط بأمره، بحسب السياسة: فلا يُصرف مرتين."""
    found = []
    separate = None
    seen: set[int] = set()
    for no, line in enumerate(draft.lines, start=1):
        order = line.overtime_order
        if line.account.code != OVERTIME:
            if order is not None:
                message = "أمر العمل الإضافي لسطر على حساب الأجر الإضافي وحده."
                found.append(Problem("OVERTIME_ORDER_NOT_ALLOWED", message, "overtime_order", no))
            continue
        employee = employee_of(line.payee)
        if employee is None and order is None:
            continue
        if separate is None:
            mode = FinancialPolicy.load().overtime_mode
            separate = mode == OvertimeMode.SEPARATE_VOUCHER
        if not separate:
            found.append(
                Problem(
                    "OVERTIME_IN_PAYROLL",
                    "السياسة المالية تصرف العمل الإضافي للموظفين ضمن كشف المرتبات.",
                    "account",
                    no,
                )
            )
            continue
        if order is None:
            message = "اختر أمر العمل الإضافي الذي يصرفه هذا السطر."
            found.append(
                Problem("OVERTIME_ORDER_REQUIRED", message, "overtime_order", no, incomplete=True)
            )
            continue
        if employee is None or order.employee_id != employee.pk or order.amount != line.amount:
            found.append(
                Problem(
                    "OVERTIME_ORDER_MISMATCH",
                    "أمر العمل الإضافي لموظف آخر أو بمبلغ آخر.",
                    "overtime_order",
                    no,
                )
            )
        elif (
            order.status != OvertimeStatus.OPEN
            or order.pk in seen
            or used_by_other_voucher(order, draft.voucher)
        ):
            found.append(
                Problem(
                    "OVERTIME_ORDER_USED",
                    "أمر العمل الإضافي صُرف، أو هو في سند آخر.",
                    "overtime_order",
                    no,
                )
            )
        seen.add(order.pk)
    return found


# ---------- الافتتاحي ----------


def _opening_problems(draft) -> list[Problem]:
    """لكل موظف: مجموع أقساط سلفه القائمة يساوي رصيده الافتتاحي في 11301 (القسم 10.4)."""
    scheduled: dict[int, Decimal] = {}
    if draft.voucher is not None:
        for row in draft.voucher.opening_advances.select_related("payee__merged_into"):
            total = sum((slot.amount for slot in advances.slots_of(row)), ZERO)
            key = row.payee.root.pk
            scheduled[key] = scheduled.get(key, ZERO) + total
    found = []
    for no, line in enumerate(draft.lines, start=1):
        if line.account.code != ADVANCES or line.payee is None:
            continue
        if employee_of(line.payee) is None:
            found.append(
                Problem(
                    "ADVANCE_NOT_EMPLOYEE",
                    f"{line.payee.name} ليس في سجل الموظفين. سجّله موظفاً ثم أدخل سلفته.",
                    "payee",
                    no,
                )
            )
            continue
        total = scheduled.get(line.root_payee.pk, ZERO)
        if total != line.debit:
            found.append(
                Problem(
                    "OPENING_SCHEDULE_MISMATCH",
                    f"مجموع أقساط {line.payee.name} {_money(total)}، ورصيد سلفته "
                    f"{_money(line.debit)}. يجب أن يتساويا.",
                    "schedule",
                    no,
                    {"schedule": f"{total:.2f}", "balance": f"{line.debit:.2f}"},
                    incomplete=True,
                )
            )
    return found


def _correction_problems(draft) -> list[Problem]:
    """تصحيح القيد الافتتاحي (QUESTIONS 291): سلفة قائمة جرى عليها خصم أو سداد أو تأجيل بعد
    الافتتاح يبقى رصيدها وجدولها كما رُحّلا."""
    # الجداول المحفوظة تخص سطوراً قُرئت من السند. ما لم يُحفظ بعد يُفحص بعد حفظه (`opening`).
    if draft.voucher is None or any(line.source is None for line in draft.lines):
        return []
    before = advances.opening_schedules(draft.corrects_voucher)
    after = advances.opening_schedules(draft.voucher)
    lines = {
        line.root_payee.pk: no
        for no, line in enumerate(draft.lines, start=1)
        if line.account.code == ADVANCES and line.payee is not None
    }
    found = []
    for key in sorted(before.keys() | after.keys()):
        old, new = before.get(key), after.get(key)
        if old is not None and new is not None and old.schedule == new.schedule:
            continue
        payee = (old or new).payee.root
        employee = employee_of(payee)
        if employee is None or not advances.opening_in_use(employee):
            continue
        found.append(
            Problem(
                "OPENING_ADVANCE_IN_USE",
                f"سلفة {payee.name} القائمة جرى عليها خصم أو سداد أو تأجيل بعد الافتتاح، فيبقى "
                "رصيدها وجدول أقساطها في التصحيح كما رُحّلا.",
                "schedule",
                lines.get(key),
                {"payee": payee.pk},
            )
        )
    return found


# ---------- التسجيل في مسار السند ----------


def stale_error(run) -> AppError:
    return AppError(
        "PAYROLL_STALE",
        f"كشف {months.label(run.period)} قديم: تغيّر الهيكل أو سجل أو قسط بعد توليده. "
        "يُعاد توليده قبل أي موافقة أو صرف.",
        status_code=409,
    )


class PayrollExtension(extensions.Extension):
    def compute(self, draft, on_date, stored):
        if draft.type != VoucherType.PAYROLL:
            return None
        return compute.computation(draft, on_date, stored=stored)

    def problems(self, draft):
        if draft.type == VoucherType.ADVANCE:
            return _advance_problems(draft)
        if draft.type == VoucherType.RECEIPT:
            return _repayment_problems(draft)
        if draft.type == VoucherType.PAYMENT:
            return _overtime_problems(draft)
        if draft.journal_purpose == JournalPurpose.OPENING:
            found = _opening_problems(draft)
            posted = draft.voucher is not None and draft.voucher.status in POSTED
            if is_opening_correction(draft) and not posted:
                found += _correction_problems(draft)
            return found
        if draft.journal_purpose == JournalPurpose.WRITE_OFF:
            return _write_off_problems(draft)
        return []

    def net_problems(self, draft_type, computed):
        """R54: صافٍ سالب يمنع الإرسال. وصافٍ صفر مقبول: خصومه استغرقت مرتبه."""
        if draft_type != VoucherType.PAYROLL:
            return None
        return [
            Problem(
                "NET_NEGATIVE",
                f"صافي {row.payee.name} سالب: خصومه {_money(row.deductions)} وإجماليه "
                f"{_money(row.gross)}. أجّل قسطاً أو راجع خصومه.",
                "lines",
                details={
                    "payee": row.payee.pk,
                    "gross": f"{row.gross:.2f}",
                    "deductions": f"{row.deductions:.2f}",
                },
                incomplete=True,
            )
            for row in computed.payees
            if row.net < 0
        ]

    def gate(self, voucher, station):
        if voucher.type != VoucherType.PAYROLL:
            return
        run = voucher.payroll_run
        current = sources.load(run.period)
        if current.fingerprint() != run.sources_sha256:
            raise stale_error(run)
        if station not in (Station.INTERNAL_AUDITOR, Station.TREASURER):
            return
        pay = compute.pay_of(run, run.computed_on, stored=True)
        people = matching.unexplained(pay, current)
        if people:
            names = "، ".join(person.line.employee.name for person in people)
            raise AppError(
                "PAYROLL_UNEXPLAINED",
                f"في الكشف فرق غير مفسَّر عند: {names}. أعده إلى معدّ الرواتب ليسجل سببه.",
                status_code=409,
                details={"employees": [person.line.employee_id for person in people]},
            )

    def store(self, voucher, computed):
        if voucher.type != VoucherType.PAYROLL:
            return
        save_pay(computed.detail)

    def posted(self, voucher):
        if voucher.type == VoucherType.ADVANCE:
            advances.issue(voucher)
        elif voucher.type == VoucherType.RECEIPT:
            for line in voucher.lines.filter(staff_advance__isnull=False):
                advances.repay(line.staff_advance, line.amount)
        elif voucher.type == VoucherType.PAYMENT:
            orders = voucher.lines.filter(overtime_order__isnull=False).values("overtime_order")
            OvertimeOrder.objects.filter(pk__in=orders).update(status=OvertimeStatus.PAID)
        elif voucher.type == VoucherType.PAYROLL:
            run = voucher.payroll_run
            advances.deduct(run)
            orders = PayrollItem.objects.filter(
                line__run=run, source_type=SourceType.OVERTIME
            ).values("source_id")
            OvertimeOrder.objects.filter(pk__in=orders).update(status=OvertimeStatus.PAID)
        elif voucher.journal_purpose == JournalPurpose.OPENING:
            advances.open_opening(voucher)
        elif voucher.journal_purpose == JournalPurpose.WRITE_OFF:
            # إعدام السلفة يلغي أقساطها في معاملة قيده نفسها (I6).
            for line in voucher.lines.filter(staff_advance__isnull=False):
                advances.write_off(line.staff_advance, line.credit)

    def replaced(self, original, voucher):
        advances.replace_opening(original, voucher)

    def cancelled(self, voucher):
        if voucher.type == VoucherType.PAYROLL:
            # الشهر يتحرر لكشف جديد، والملغى يبقى بتفصيله.
            run = voucher.payroll_run
            run.is_open = False
            run.save(update_fields=["is_open", "updated_at"])

    def reversal_handler(self, voucher):
        from payroll import reversal

        return reversal.handler_for(voucher)

    def snapshot(self, voucher, computed):
        if voucher.type != VoucherType.PAYROLL:
            return {}
        return {"payroll": snapshot_of(computed.detail)}


def save_pay(pay: compute.RunPay) -> None:
    """يحفظ الاستقطاعات النظامية كما حُسبت، ومجاميع كل موظف، وفروقه."""
    run = pay.run
    if pay.fresh:
        PayrollItem.objects.filter(line__run=run, source_type=SourceType.RULE).delete()
        PayrollItem.objects.bulk_create(
            PayrollItem(
                line=person.line,
                kind=row.kind,
                rule=row.rule,
                account=row.account,
                amount=row.amount,
                base=row.base,
                reason=row.rule.name,
                source_type=SourceType.RULE,
                source_id=row.rule.pk,
            )
            for person in pay.employees
            for row in person.statutory
        )
        run.computed_on = pay.on_date
        run.save(update_fields=["computed_on", "updated_at"])
    for person in pay.employees:
        line = person.line
        line.gross, line.deductions, line.net = person.gross, person.deductions, person.net
        line.save(update_fields=["gross", "deductions", "net"])
    matching.save(pay, sources.load(run.period))


def item_label(item: PayrollItem) -> str:
    return item.component.name if item.component is not None else item.reason


def snapshot_of(pay: compute.RunPay) -> dict:
    """تفصيل كل موظف كما اعتُمد: بعد الصرف يبقى ما وقّعت عليه كل محطة (R48)."""
    return {
        "year": pay.run.year,
        "month": pay.run.month,
        "employees": [
            {
                "employee": person.line.employee_id,
                "staff_no": person.line.employee.staff_no,
                "name": person.line.employee.name,
                "structure_total": f"{person.line.structure_total:.2f}",
                "gross": f"{person.gross:.2f}",
                "deductions": f"{person.deductions:.2f}",
                "net": f"{person.net:.2f}",
                "employer": f"{person.employer:.2f}",
                "items": [
                    {
                        "kind": item.kind,
                        "label": item_label(item),
                        "amount": f"{item.amount:.2f}",
                        "source_type": item.source_type,
                        "source_id": item.source_id,
                    }
                    for item in person.items
                ]
                + [
                    {
                        "kind": row.kind,
                        "label": row.rule.name,
                        "amount": f"{row.amount:.2f}",
                        "source_type": SourceType.RULE,
                        "source_id": row.rule.pk,
                    }
                    for row in person.statutory
                ],
            }
            for person in pay.employees
        ],
    }


extensions.register(PayrollExtension())
