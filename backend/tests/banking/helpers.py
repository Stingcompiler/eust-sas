"""أدوات اختبارات مطابقة البنك: كل مطابقة وعمولة عبر الخدمات، بأصحاب مناصبها."""

import datetime
import itertools
from decimal import Decimal

from banking import services as banking
from banking.models import BankReconciliation
from core import attachments, time
from tests.factories import PDF_BYTES, account, pdf
from tests.vouchers import flow
from vouchers import services
from vouchers.models import Voucher, VoucherType

_serial = itertools.count(1)
D = Decimal


def statement_file(user) -> int:
    content = PDF_BYTES + f"statement-{next(_serial)}\n".encode()
    return attachments.store(user, pdf(content=content)).pk


def day(month: int, number: int = 15) -> datetime.date:
    return time.today().replace(month=month, day=number)


def open_month(people, code: str, month: int) -> BankReconciliation:
    return banking.open_reconciliation(
        people.clerk, account_id=account(code).pk, year=time.today().year, month=month
    )


def bank_lines(code: str):
    from ledger.models import JournalLine

    return JournalLine.objects.filter(account=account(code)).order_by("date", "id")


def fill(people, rec: BankReconciliation, balance, cleared=None) -> BankReconciliation:
    """رصيد الكشف وملفه وما ظهر فيه. `cleared` None: كل سطور الحساب حتى آخر الشهر ظهرت."""
    rec.refresh_from_db()
    if cleared is None:
        cleared = [line.pk for line in banking.standing(rec).lines]
    return banking.update_reconciliation(
        people.clerk,
        rec.pk,
        version=rec.version,
        statement_balance=D(str(balance)),
        statement_file=rec.statement_file_id or statement_file(people.clerk),
        cleared=[getattr(line, "pk", line) for line in cleared],
    )


def approve(people, rec: BankReconciliation) -> BankReconciliation:
    rec.refresh_from_db()
    return banking.approve(people.fm, rec.pk, version=rec.version)


def reconciled(people, code: str, month: int, balance, cleared=None) -> BankReconciliation:
    """مطابقة شهر معتمدة. الساعة في آخر الشهر أو بعده."""
    rec = fill(people, open_month(people, code, month), balance, cleared)
    return approve(people, rec)


def status_of(code: str, month: int) -> str:
    year = time.today().year
    states = banking.months(account(code))
    return next(
        row.status
        for row in states
        if (row.period.fiscal_year.year, row.period.month) == (year, month)
    )


def charge_body(rec: BankReconciliation, amount, on: datetime.date, **fields) -> dict:
    return flow.body(
        VoucherType.BANK_CHARGE,
        [flow.row("54208", amount)],
        cash=rec.account.code,
        effective_date=on,
        reconciliation=rec.pk,
        description="عمولة بنكية من الكشف",
        **fields,
    )


def submitted_charge(people, rec: BankReconciliation, amount, on: datetime.date) -> Voucher:
    voucher = services.create_voucher(people.clerk, charge_body(rec, amount, on))
    # 54208 يلزمه مرفق: صفحة الكشف التي ظهرت فيها العمولة.
    flow.attach(people.clerk, voucher)
    return services.submit(people.clerk, voucher.pk)


def charge(people, rec: BankReconciliation, amount, on: datetime.date) -> Voucher:
    """عمولة بنكية مرحَّلة: يُعدّها موظف المصروفات ويؤكدها المدير المالي."""
    voucher = submitted_charge(people, rec, amount, on)
    return services.confirm(people.fm, voucher.pk, version=voucher.version)


def deposit(people, code: str, amount, on: datetime.date) -> Voucher:
    return flow.receipt(people, [flow.row("41101", amount)], cash=code, effective_date=on)
