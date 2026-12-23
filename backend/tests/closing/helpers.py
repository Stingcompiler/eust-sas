"""أدوات اختبارات الإقفال: كل طلب يمر بأصحابه الثلاثة عبر الخدمات، كما في التشغيل."""

import datetime
import itertools
from decimal import Decimal

import pytest

from accounts import fiscal_service
from accounts.models import AccountType, FiscalYear
from banking import services as banking
from closing import services as closing
from closing.models import ClosingEntry, ClosingStage, YearClosing
from core import attachments, time
from core.errors import AppError
from ledger import balances
from ledger.models import JournalLine
from tests.factories import PDF_BYTES, account, pdf
from tests.vouchers import flow
from vouchers import services as vouchers
from vouchers.models import JournalPurpose, VoucherType
from workflow.paths import Station

_serial = itertools.count(1)
D = Decimal


def noon(day: datetime.date) -> datetime.datetime:
    """ظهر اليوم بتوقيت الخادم (UTC): اليوم نفسه في توقيت الكلية."""
    return datetime.datetime.combine(day, datetime.time(9, 0), tzinfo=datetime.UTC)


def year_of(date: datetime.date | None = None) -> FiscalYear:
    date = date or time.today()
    return FiscalYear.objects.get(start_date__lte=date, end_date__gte=date)


def report(user) -> int:
    """تقرير المراجع الخارجي، بمحتوى فريد."""
    content = PDF_BYTES + f"external-audit-{next(_serial)}\n".encode()
    return attachments.store(user, pdf(content=content)).pk


def request(people, year: int, stage: str = ClosingStage.SOFT, **fields) -> YearClosing:
    fields.setdefault("acknowledged", True)
    if stage == ClosingStage.FINAL and "report_id" not in fields:
        fields["report_id"] = report(people.fm)
    return closing.request_closing(people.fm, year, stage=stage, **fields)


def reviewed(people, year: int, stage: str = ClosingStage.SOFT, **fields) -> YearClosing:
    row = request(people, year, stage, **fields)
    return closing.review(people.auditor, row.pk, approve=True)


def close(people, year: int, stage: str = ClosingStage.SOFT, **fields) -> YearClosing:
    """إقفال مؤكَّد: يطلبه المدير المالي، يراجعه المراجع الداخلي، يؤكده العميد."""
    row = reviewed(people, year, stage, **fields)
    return closing.decide(people.dean, row.pk, confirm=True)


def closing_entries(year: int, kind: str | None = None) -> list:
    rows = ClosingEntry.objects.filter(fiscal_year__year=year).select_related("entry")
    if kind is not None:
        rows = rows.filter(kind=kind)
    return [row.entry for row in rows.order_by("id")]


def lines(entry) -> list[tuple]:
    return [
        (line.account.code, line.debit, line.credit)
        for line in entry.lines.select_related("account").order_by("line_no")
    ]


def balance(code: str, **options) -> Decimal:
    return balances.balance(account(code), **options)


def result_nets(year: int) -> dict[str, Decimal]:
    """صافي كل حساب إيراد أو مصروف في السنة بعد قيودها كلها. يُتوقع فارغاً بعد الإقفال."""
    nets: dict[str, Decimal] = {}
    rows = JournalLine.objects.filter(
        entry__fiscal_year__year=year,
        account__type__in=(AccountType.REVENUE, AccountType.EXPENSE),
    ).values_list("account__code", "debit", "credit")
    for code, debit, credit in rows:
        nets[code] = nets.get(code, D("0")) + debit - credit
    return {code: net for code, net in nets.items() if net}


def blocked(*codes: str):
    """يتوقع رفض الإقفال بهذه الموانع بعينها، بترتيبها."""

    def check(error: AppError) -> bool:
        if error.app_code != "CLOSING_BLOCKED":
            return False
        found = [row["code"] for row in error.details["blockers"]]
        assert found == list(codes), found
        return True

    return pytest.raises(AppError, check=check)


def into_next_year(people, *, month: int = 1, day: int = 2) -> datetime.date:
    """تنتقل الساعة إلى السنة التالية وتُنشأ إن لم توجد. تعيد آخر يوم في السنة التي انتهت."""
    ended = time.today().replace(month=12, day=31)
    people.clock.to(ended.replace(year=ended.year + 1, month=month, day=day))
    fiscal_service.ensure_current_year()
    return ended


def cross(people) -> datetime.date:
    """السيناريو المرجعي: تُعتمد مطابقة آخر شهر في آخر يوم منه، ثم تبدأ السنة التالية."""
    people.clock.to(time.today().replace(month=12, day=31))
    banking.approve(people.fm, people.rec.pk, version=people.rec.version)
    return into_next_year(people)


def fund(people, amount=5000000) -> None:
    """نقد في الخزينة الرئيسية يُصرف منه: لا حساب بنك يتحرك، فلا مطابقة تُنتظر."""
    flow.receipt(people, [flow.row("41101", amount)], cash="11101", method="CASH")


def adjustment(people, rows, on: datetime.date):
    """قيد تسوية نهاية السنة مرحَّل: يعدّه المدير المالي، يؤكده المراجع، ثم العميد إن لزم."""
    body = flow.journal_body(JournalPurpose.YEAR_END_ADJUSTMENT, rows, effective_date=on)
    voucher = vouchers.create_voucher(people.fm, body)
    flow.attach(people.fm, voucher)
    voucher = vouchers.submit(people.fm, voucher.pk)
    if vouchers.current_snapshot(voucher)["route"][-1] == Station.DEAN:
        voucher = vouchers.approve(people.auditor, voucher.pk, version=voucher.version)
        return vouchers.confirm(people.dean, voucher.pk, version=voucher.version)
    return vouchers.confirm(people.auditor, voucher.pk, version=voucher.version)


def cash_transfer(people, source: str, target: str, amount):
    """سند تحويل نقدية مرحَّل بتاريخ اليوم."""
    body = flow.body(VoucherType.TRANSFER, [flow.row(target, amount)], cash=source)
    voucher = vouchers.submit(people.clerk, vouchers.create_voucher(people.clerk, body).pk)
    voucher = flow.advance(people, voucher)
    return vouchers.pay(people.treasurer, voucher.pk, version=voucher.version)


def open_month(people, code: str, year: int, month: int):
    return banking.open_reconciliation(
        people.clerk, account_id=account(code).pk, year=year, month=month
    )
