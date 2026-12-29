"""كشف الشهر: توليده وإعادة توليده وتعديل بنوده (القسم 10.2). مساره بعد ذلك مسار كل سند.

الكشف مسودة سند `PAYROLL`. الإرسال والاعتماد والصرف والإلغاء من خدمة السندات، والفحوص الخاصة به
يضيفها `payroll.extension` إليها.
"""

from decimal import Decimal

from django.db import transaction

from accounts import fiscal_service
from accounts.models import Account
from core import audit, authority, time
from core.errors import AppError
from core.models import User
from payroll import compute, months, sources
from payroll.extension import save_pay
from payroll.models import ItemKind, PayrollItem, PayrollRun, SourceType
from payroll.sources import ZERO
from vouchers import rules
from vouchers.drafts import Draft
from vouchers.models import EDITABLE, LineKind, Voucher, VoucherLine, VoucherType
from vouchers.services import _expect_revision


def _audit(action: str, run: PayrollRun, actor, cap, ip, *, before=None, **extra) -> None:
    voucher = run.voucher
    audit.record(
        action=action,
        object_type="PayrollRun",
        object_id=run.pk,
        before=before,
        after={
            "month": months.label(run.period),
            "voucher": voucher.pk,
            "employees": run.lines.count(),
            "gross": f"{voucher.gross_total:.2f}",
            "net": f"{voucher.net_total:.2f}",
            **extra,
        },
        user=actor,
        acting_for=cap.acting_for,
        ip=ip,
    )


def _editable(actor: User, run_id: int):
    """الكشف يعدّله مُعدّه وحده وهو مسودة أو مُرجَع، كأي سند."""
    cap = authority.require_role(actor, *rules.PREPARERS[VoucherType.PAYROLL])
    audit.lock()
    run = PayrollRun.objects.filter(pk=run_id).first()
    if run is None:
        raise AppError("NOT_FOUND", "الكشف غير موجود.", status_code=404)
    voucher = (
        Voucher.objects.select_for_update(of=("self",))
        .select_related("cash_account", "created_by")
        .get(pk=run.voucher_id)
    )
    if voucher.created_by_id != actor.pk:
        raise AppError("NOT_PREPARER", "الكشف يعدّله ويرسله مُعدّه وحده.", status_code=403)
    if voucher.status not in EDITABLE:
        raise AppError(
            "VOUCHER_STATE",
            f"الكشف في حالة «{voucher.get_status_display()}»، فلا يُعدَّل. يُعدَّل إن أُرجع.",
            status_code=409,
            details={"status": voucher.status},
        )
    run.voucher = voucher
    return cap, run


def _generate(run: PayrollRun) -> None:
    """يبني سطور الكشف من مصادر الشهر الآن. ما عُدّل بيد يزول."""
    source = sources.load(run.period)
    if not source.paid_people:
        raise AppError(
            "PAYROLL_NO_STRUCTURE",
            f"لا موظف نشط له هيكل راتبي في {months.label(run.period)}. يعدّه معدّ الرواتب من الدرجات ويعتمده المدير المالي أولاً.",
            status_code=409,
        )
    run.lines.all().delete()
    for people in source.paid_people:
        line, items = compute.new_line(run, people)
        line.save()
        for item in items:
            item.line = line
        PayrollItem.objects.bulk_create(items)
    run.sources_sha256 = source.fingerprint()
    run.generated_at = time.now()
    run.save()
    _refresh(run)


def _refresh(run: PayrollRun) -> None:
    """يعيد كتابة سطور السند ومجاميعه من بنود الكشف، بالحسبة التي ستُرحَّل."""
    voucher = run.voucher
    today = time.today()
    pay = compute.pay_of(run, today, stored=False)
    voucher.lines.all().delete()
    VoucherLine.objects.bulk_create(
        VoucherLine(voucher=voucher, line_no=no, kind=LineKind.NORMAL, **row)
        for no, row in enumerate(compute.voucher_lines(pay), start=1)
    )
    save_pay(pay)
    voucher.gross_total = sum((person.gross for person in pay.employees), ZERO)
    voucher.deductions_total = sum((person.deductions for person in pay.employees), ZERO)
    voucher.net_total = voucher.gross_total - voucher.deductions_total
    voucher.revision += 1
    voucher.save()


def default_cash_account(kind: str = VoucherType.PAYROLL) -> Account | None:
    """آخر حساب صُرف منه كشف. أول كشف يختار معدّه حسابه."""
    last = (
        PayrollRun.objects.filter(voucher__cash_account__isnull=False)
        .order_by("-year", "-month", "-id")
        .select_related("voucher__cash_account")
        .first()
    )
    account = last.voucher.cash_account if last is not None else None
    return account if account is not None and account in rules.cash_accounts(kind) else None


def open_months() -> list[months.Month]:
    """شهور من بدء التشغيل حتى الجاري بلا كشف قائم، الأحدث أولاً."""
    go_live = fiscal_service.go_live_date()
    if go_live is None:
        return []
    taken = set(PayrollRun.objects.filter(is_open=True).values_list("year", "month"))
    month, first = months.of(time.today()), months.of(go_live)
    found = []
    while month >= first:
        if month not in taken:
            found.append(month)
        month = months.shift(month, -1)
    return found


@transaction.atomic
def create_run(actor: User, *, year: int, month: int, ip: str | None = None) -> PayrollRun:
    cap = authority.require_role(actor, *rules.PREPARERS[VoucherType.PAYROLL])
    period = (year, month)
    if period > months.of(time.today()):
        raise AppError("MONTH_FUTURE", "كشف الشهر يُنشأ بعد أن يبدأ شهره.")
    go_live = fiscal_service.go_live_date()
    if go_live is None:
        raise AppError("GO_LIVE_REQUIRED", "حدّد المدير المالي تاريخ بدء التشغيل أولاً.")
    if period < months.of(go_live):
        raise AppError("MONTH_BEFORE_START", "الشهر قبل بدء التشغيل.")
    audit.lock()
    existing = PayrollRun.objects.filter(year=year, month=month, is_open=True).first()
    if existing is not None:
        raise AppError(
            "PAYROLL_RUN_EXISTS",
            f"كشف {months.label(period)} موجود. كشف واحد لكل شهر.",
            status_code=409,
            details={"run": existing.pk},
        )
    cash = default_cash_account()
    voucher = Voucher.objects.create(
        type=VoucherType.PAYROLL,
        path=rules.PATH_OF[VoucherType.PAYROLL],
        created_by=actor,
        date=time.today(),
        description=f"كشف مرتبات {months.label(period)}",
        cash_account=cash,
    )
    run = PayrollRun(
        voucher=voucher,
        year=year,
        month=month,
        generated_at=time.now(),
        computed_on=time.today(),
    )
    run.save()
    _generate(run)
    _audit("PAYROLL_GENERATED", run, actor, cap, ip)
    return run


@transaction.atomic
def regenerate(actor: User, run_id: int, *, ip: str | None = None) -> PayrollRun:
    cap, run = _editable(actor, run_id)
    before = {"gross": f"{run.voucher.gross_total:.2f}", "net": f"{run.voucher.net_total:.2f}"}
    _generate(run)
    _audit("PAYROLL_REGENERATED", run, actor, cap, ip, before=before)
    return run


@transaction.atomic
def edit_item(
    actor: User, run_id: int, item_id: int, amount: Decimal, *, ip: str | None = None
) -> PayrollRun:
    """يعدّل مبلغ مكوّن في الكشف. لا سجل له، فيبقى فرقاً غير مفسَّر يعطّل المراجع (R29)."""
    cap, run = _editable(actor, run_id)
    item = PayrollItem.objects.filter(pk=item_id, line__run=run).select_related("line").first()
    if item is None:
        raise AppError("NOT_FOUND", "البند غير موجود في الكشف.", status_code=404)
    if item.kind != ItemKind.EARNING or item.source_type != SourceType.STRUCTURE:
        raise AppError(
            "PAYROLL_ITEM_LOCKED",
            "هذا البند من سجل أو قاعدة. يتغير بتغيير سجله، ثم يُعاد توليد الكشف.",
            status_code=409,
        )
    before = item.amount
    generated = item.original_amount if item.original_amount is not None else item.amount
    item.amount = amount
    item.original_amount = None if amount == generated else generated
    item.save(update_fields=["amount", "original_amount"])
    _refresh(run)
    _audit(
        "PAYROLL_ITEM_EDITED",
        run,
        actor,
        cap,
        ip,
        before={"employee": item.line.employee_id, "item": item.pk, "amount": f"{before:.2f}"},
        item=item.pk,
        amount=f"{amount:.2f}",
    )
    return run


@transaction.atomic
def update_run(
    actor: User,
    run_id: int,
    *,
    description: str,
    cash_account: int | None,
    payment_method: str,
    reference_no: str = "",
    revision: int | None = None,
    ip: str | None = None,
) -> PayrollRun:
    """بيان الكشف وحساب صرفه وطريقته. الأرقام لا تُكتب هنا.

    `revision`: مراجعة الكشف التي يراها مُعدّه، كما في حفظ السند.
    """
    cap, run = _editable(actor, run_id)
    voucher = run.voucher
    _expect_revision(voucher, revision)
    account = None
    if cash_account is not None:
        account = Account.objects.filter(pk=cash_account).first()
        if account is None:
            message = "الحساب غير موجود."
            raise AppError("NOT_FOUND", message, fields={"cash_account": [message]})
    voucher.description = " ".join(description.split())
    voucher.cash_account, voucher.payment_method = account, payment_method
    voucher.reference_no = reference_no.strip()
    rules.check(Draft.from_voucher(voucher), complete=False)
    voucher.revision += 1
    voucher.save()
    _audit(
        "PAYROLL_RUN_UPDATED",
        run,
        actor,
        cap,
        ip,
        description=voucher.description,
        cash_account=account.code if account else None,
        payment_method=payment_method,
    )
    return run
