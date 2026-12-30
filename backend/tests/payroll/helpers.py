"""أدوات اختبارات المرتبات: كل موظف وهيكل وكشف وسلفة عبر الخدمات، بأصحاب مناصبها."""

import datetime
import itertools
from decimal import Decimal

from core import attachments, time
from payroll import allowances, grades, months, pay_requests, runs, scale, staff
from payroll.models import (
    ComponentKind,
    Employee,
    Grade,
    PayRequest,
    PayrollRun,
    SalaryComponent,
    ScaleDecision,
    StaffAdvance,
    StructureChange,
)
from tests.factories import PDF_BYTES, account, pdf
from tests.vouchers import flow
from vouchers import services
from vouchers.models import Voucher, VoucherStatus, VoucherType

_serial = itertools.count(1)


def month(offset: int = 0) -> datetime.date:
    """أول يوم في الشهر الجاري، أو شهر بعده أو قبله."""
    return months.first_day(months.shift(months.of(time.today()), offset))


def document(user) -> int:
    """مستند بمحتوى فريد يرفعه صاحب الإجراء: قرار، كشف غياب، أمر عمل إضافي."""
    content = PDF_BYTES + f"payroll-{next(_serial)}\n".encode()
    return attachments.store(user, pdf(content=content)).pk


def component(code: str) -> SalaryComponent:
    return SalaryComponent.objects.get(code=code)


def decide(
    people,
    grade: Grade | None = None,
    *,
    on: datetime.date | None = None,
    positions: dict | None = None,
    cash: bool | None = None,
    **amounts,
):
    """قرار بدلات من المدير المالي: `decide(people, grade, ALLOWANCE=50000)`. ما لم يُذكر يبقى."""
    return allowances.change(
        people.fm,
        effective_from=on or month(),
        decision_ref=f"قرار بدلات {next(_serial)}",
        attachment_id=document(people.fm),
        seen=allowances.version(),
        grades=[
            {"grade": grade.pk, "component": component(code).pk, "amount": Decimal(amount)}
            for code, amount in amounts.items()
        ],
        wanted_positions=[
            {"position": position.pk, "amount": Decimal(amount)}
            for position, amount in (positions or {}).items()
        ],
        cash_substitute=allowances.cash_is_open() if cash is None else cash,
    )


def set_grade(
    people, grade=None, *, on=None, name="", category="STAFF", position=0, **amounts
) -> Grade:
    """درجة بمبالغها المعتمدة: `BASIC=100000, ALLOWANCE=50000`. ما لم يُذكر يُرفع عنها.

    الأساسي والعلاوات بطلب هيكل يعتمده المدير المالي، والبدلات بقراره.
    """
    kinds = dict(SalaryComponent.objects.values_list("code", "kind"))
    if grade is None:
        grade = grades.save_grade(
            people.payroll,
            name=name or f"الدرجة {next(_serial)}",
            category=category,
            position=position,
        )
    held = {row.component.code: row.amount for row in grade.amounts.all()}
    changed = {
        code: Decimal(amounts.get(code, 0))
        for code in held.keys() | amounts.keys()
        if held.get(code, 0) != Decimal(amounts.get(code, 0))
    }
    pay = {c: a for c, a in changed.items() if kinds[c] != ComponentKind.ALLOWANCE}
    if pay:
        scale.approve(people.fm, propose(people, grade, on=on, **pay).pk)
    if len(changed) > len(pay):
        decide(people, grade, on=on, **{c: a for c, a in changed.items() if c not in pay})
    grade.refresh_from_db()
    return grade


def propose(people, grade: Grade, *, on=None, **amounts) -> ScaleDecision:
    """طلب هيكل من معدّ الرواتب لدرجة، قبل اعتماده."""
    return scale.submit(
        people.payroll,
        grades=[
            {"grade": grade.pk, "component": component(code).pk, "amount": Decimal(amount)}
            for code, amount in amounts.items()
        ],
        effective_from=on or month(),
        decision_ref=f"قرار هيكل {next(_serial)}",
        attachment_id=document(people.payroll),
        seen=scale.version(allowances=False),
    )


def send(people, *employees: Employee, on: datetime.date | None = None, **fields) -> PayRequest:
    """طلب اعتماد مرتبات من معدّ الرواتب."""
    return pay_requests.submit(
        people.payroll,
        employees=[employee.pk for employee in employees],
        effective_from=on or month(),
        decision_ref=fields.get("decision_ref", f"قرار {next(_serial)}"),
        attachment_id=fields.get("attachment", document(people.payroll)),
    )


def change(people, employee: Employee, *, on: datetime.date | None = None, **amounts):
    """مرتب جديد لصاحب الدرجة. ما لم يُذكر يبقى.

    الهيكل والبدلات يسريان على من له مرتب معتمد، ومن لا مرتب له بعد يُرسل ويعتمده المدير المالي.
    """
    employee.refresh_from_db()
    kept = {row.component.code: row.amount for row in employee.grade.amounts.all()}
    set_grade(people, employee.grade, on=on, **{**kept, **amounts})
    if pay_requests.standings([employee])[0].state != pay_requests.PayState.DIFFERS:
        return StructureChange.objects.order_by("-pk").first()
    return pay_requests.approve(people.fm, send(people, employee, on=on).pk)


def hire(
    people,
    name: str,
    *,
    salary_account: str | None = None,
    category: str = "STAFF",
    grade: Grade | None = None,
    **amounts,
) -> Employee:
    """موظف مسجَّل على درجة تخصه، وله هيكل معتمد إن ذُكرت مبالغه."""
    grade = grade or set_grade(people, category=category)
    employee = staff.create_employee(
        people.payroll,
        staff_no=f"E{next(_serial):04d}",
        name=name,
        category=grade.category,
        grade=grade.pk,
        hire_date=time.today().replace(month=1, day=1),
        salary_account=account(salary_account).pk if salary_account else None,
        confirm_similar=True,
    )
    if amounts:
        change(people, employee, **amounts)
    return employee


def ahmed_and_sara(people) -> tuple[Employee, Employee]:
    """موظفا مثال القسم 10.5."""
    ahmed = hire(people, "أحمد عثمان", BASIC=100000, ALLOWANCE=50000)
    sara = hire(people, "سارة الطيب", BASIC=60000, ALLOWANCE=20000)
    return ahmed, sara


def new_run(people, on: datetime.date | None = None, *, cash: str = "11104") -> PayrollRun:
    """كشف شهر مولَّد، وحساب صرفه محدد."""
    on = on or month()
    run = runs.create_run(people.payroll, year=on.year, month=on.month)
    settle_cash(people, run, cash)
    return run


def settle_cash(people, run: PayrollRun, cash: str = "11104") -> None:
    method = "CASH" if cash == "11101" else "TRANSFER"
    runs.update_run(
        people.payroll,
        run.pk,
        description=run.voucher.description,
        cash_account=account(cash).pk,
        payment_method=method,
    )
    run.voucher.refresh_from_db()


def submitted_run(people, on: datetime.date | None = None, **options) -> PayrollRun:
    run = new_run(people, on, **options)
    run.voucher = services.submit(people.payroll, run.voucher_id)
    return run


def ready(people, run: PayrollRun) -> Voucher:
    """يمر الكشف محطاته حتى أمين الخزينة."""
    voucher = flow.advance(people, run.voucher)
    assert voucher.status == VoucherStatus.READY_TO_PAY
    return voucher


def paid_run(people, on: datetime.date | None = None, **options) -> PayrollRun:
    run = submitted_run(people, on, **options)
    voucher = ready(people, run)
    run.voucher = services.pay(people.treasurer, voucher.pk, version=voucher.version)
    return run


def nets(run: PayrollRun) -> dict[str, Decimal]:
    return {line.employee.name: line.net for line in run.lines.select_related("employee__payee")}


def advance_body(employee: Employee, amount, count: int, first: datetime.date | None, **fields):
    fields.setdefault("cash", "11101")
    fields.setdefault("payment_method", "CASH")
    return flow.body(
        VoucherType.ADVANCE,
        [flow.row("11301", amount, payee=employee.payee)],
        advance_installments=count,
        advance_first_month=first,
        **fields,
    )


def advance_voucher(people, employee, amount, count, first=None, **fields) -> Voucher:
    """سند سلفة أُرسل ومر محطاته حتى أمين الخزينة."""
    data = advance_body(employee, amount, count, first or month(), **fields)
    voucher = services.create_voucher(people.clerk, data)
    flow.attach(people.clerk, voucher)
    return flow.advance(people, services.submit(people.clerk, voucher.pk))


def give_advance(people, employee, amount, count, first=None, **fields) -> StaffAdvance:
    """سلفة صُرفت بسندها."""
    voucher = advance_voucher(people, employee, amount, count, first, **fields)
    services.pay(people.treasurer, voucher.pk, version=voucher.version)
    return StaffAdvance.objects.get(voucher=voucher)


def repayment_row(advance: StaffAdvance, amount) -> dict:
    return flow.row("11301", amount, payee=advance.employee.payee, staff_advance=advance.pk)


def repay(people, advance: StaffAdvance, amount) -> Voucher:
    """سداد مباشر بسند قبض مؤكَّد (D42)."""
    return flow.receipt(people, [repayment_row(advance, amount)])


def schedule(advance: StaffAdvance) -> list[tuple]:
    return [(row.number, row.amount, row.status) for row in advance.schedule.order_by("number")]
