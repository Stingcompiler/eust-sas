"""أدوات اختبارات السندات: كل سند يُبنى ويُمرَّر عبر الخدمات، كما يفعل المستخدم."""

import itertools
from contextlib import contextmanager
from decimal import Decimal

import pytest

from accounts import payee_service
from accounts.models import Payee, PayeeKind
from core import attachments, authority, time
from core.errors import AppError
from core.models import User
from core.roles import Permission
from deductions import rule_service
from deductions.models import DeductionRule
from ledger.models import JournalEntry, Sequence
from tests.factories import PDF_BYTES, account, grant, pdf
from vouchers import services
from vouchers.models import Voucher, VoucherStatus, VoucherType
from workflow.paths import STATION_ROLE, Station

_serial = itertools.count(1)

# من يوقّع كل محطة من أصحاب المناصب في `staff`.
SIGNERS = {
    Station.VICE_DEAN_1: "vice",
    Station.DEAN: "dean",
    Station.VICE_DEAN_2: "vice",
    Station.FINANCE_MANAGER: "fm",
    Station.INTERNAL_AUDITOR: "auditor",
    Station.TREASURER: "treasurer",
}
assert set(SIGNERS) == set(STATION_ROLE)


@contextmanager
def refused(code: str, status: int | None = None):
    """يتوقع رفضاً برمز الخطأ، ويتأكد أن لا قيد ولا رقم نتج عنه."""
    entries = JournalEntry.objects.count()
    numbers = dict(Sequence.objects.values_list("key", "last_value"))
    with pytest.raises(AppError) as caught:
        yield caught
    assert caught.value.app_code == code, (caught.value.app_code, caught.value.message)
    if status is not None:
        assert caught.value.status_code == status
    assert JournalEntry.objects.count() == entries
    assert dict(Sequence.objects.values_list("key", "last_value")) == numbers


def payee(actor: User, name: str, kind: str = PayeeKind.SUPPLIER) -> Payee:
    return payee_service.create_payee(actor, name=name, kind=kind, confirm_similar=True)


def row(code: str, amount=None, *, debit=None, credit=None, payee: Payee | None = None, **extra):
    """سطر كما يصل الخدمة بعد تحقق الـ serializer: معرّفات ومبالغ Decimal."""
    body = {"account": account(code).pk, **extra}
    for name, value in (("amount", amount), ("debit", debit), ("credit", credit)):
        if value is not None:
            body[name] = Decimal(str(value))
    if payee is not None:
        body["payee"] = payee.pk
    return body


def body(kind: str, lines, *, cash: str | None = None, **fields) -> dict:
    data = {"type": kind, "description": "سند اختبار المسار", "lines": list(lines), **fields}
    if cash is not None:
        data["cash_account"] = account(cash).pk
    if "corrects_voucher" in data and isinstance(data["corrects_voucher"], Voucher):
        data["corrects_voucher"] = data["corrects_voucher"].pk
    return data


def attach(user: User, voucher: Voucher) -> int:
    """مرفق بمحتوى فريد، مرفوع من المُعدّ ومربوط بسنده."""
    content = PDF_BYTES + f"{next(_serial)}\n".encode()
    stored = attachments.store(user, pdf(content=content))
    services.add_attachment(user, voucher.pk, stored.pk)
    return stored.pk


def payment_body(lines=None, *, cash="11104", method="CHEQUE", **fields) -> dict:
    lines = lines if lines is not None else [row("54201", 1000)]
    return body(VoucherType.PAYMENT, lines, cash=cash, payment_method=method, **fields)


def draft_payment(clerk: User, lines=None, *, attached: bool = True, **fields) -> Voucher:
    voucher = services.create_voucher(clerk, payment_body(lines, **fields))
    if attached:
        attach(clerk, voucher)
    return voucher


def submitted_payment(clerk: User, lines=None, **fields) -> Voucher:
    voucher = draft_payment(clerk, lines, **fields)
    return services.submit(clerk, voucher.pk)


def receipt_body(lines=None, *, cash="11104", method="TRANSFER", **fields) -> dict:
    lines = lines if lines is not None else [row("41101", 1000)]
    fields.setdefault("effective_date", time.today())
    return body(VoucherType.RECEIPT, lines, cash=cash, payment_method=method, **fields)


def receipt(people, lines=None, **fields) -> Voucher:
    """سند قبض مرحَّل: يُعدّه محصّل الإيرادات ويؤكده صاحب محطته."""
    voucher = services.create_voucher(people.revenue, receipt_body(lines, **fields))
    voucher = services.submit(people.revenue, voucher.pk)
    signer = getattr(people, SIGNERS[voucher.current_station])
    return services.confirm(signer, voucher.pk, version=voucher.version)


def journal_body(purpose: str, lines, **fields) -> dict:
    return body(VoucherType.JOURNAL, lines, journal_purpose=purpose, **fields)


def advance(people, voucher: Voucher, *, until: str | None = None, paper_signed_on=None) -> Voucher:
    """يوافق أصحاب المحطات بترتيبهم حتى تصل المحطة `until`، أو آخر محطة إن لم تُذكر."""
    voucher.refresh_from_db()
    route = services.current_snapshot(voucher)["route"]
    while voucher.current_station != (until or route[-1]):
        signer = getattr(people, SIGNERS[voucher.current_station])
        voucher = services.approve(
            signer, voucher.pk, version=voucher.version, paper_signed_on=paper_signed_on
        )
    return voucher


def paid_payment(people, lines=None, **fields) -> Voucher:
    """سند صرف مرّ محطاته كلها وصرفه أمين الخزينة."""
    voucher = advance(people, submitted_payment(people.clerk, lines, **fields))
    assert voucher.status == VoucherStatus.READY_TO_PAY
    return services.pay(people.treasurer, voucher.pk, version=voucher.version)


def entry_lines(voucher: Voucher) -> list[tuple]:
    """قيد السند المرحَّل: (رمز الحساب، مدين، دائن، المستفيد) بترتيب سطوره."""
    voucher.refresh_from_db()
    return [
        (line.account.code, line.debit, line.credit, line.payee_id)
        for line in voucher.journal_entry.lines.select_related("account").order_by("line_no")
    ]


def revise(people, code: str, *, on=None, is_active: bool = True, **values):
    """نسخة جديدة من قاعدة استقطاع، من المدير المالي بصلاحيتها. تسري اليوم ما لم يُذكر غيره."""
    if Permission.SET_DEDUCTION_RULES not in authority.effective_permissions(people.fm):
        grant(people.fm, Permission.SET_DEDUCTION_RULES)
    latest = DeductionRule.objects.get(code=code, effective_to__isnull=True)
    return rule_service.revise(
        people.fm,
        code,
        based_on=latest.pk,
        effective_from=on or time.today(),
        is_active=is_active,
        **values,
    )


def swap_roles(first, second):
    """منصبان يتبادلهما شاغلاهما، كما يتركهما تغيير دور مؤكَّد."""
    one, two = first.role, second.role
    first.role = None
    first.save(update_fields=["role"])
    second.role = one
    second.save(update_fields=["role"])
    first.role = two
    first.save(update_fields=["role"])
