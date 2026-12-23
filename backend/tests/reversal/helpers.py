"""أدوات اختبارات العكس بعد الصرف: الطلب وموافقتاه واستلام نقده عبر الخدمات، بأصحاب مناصبها."""

from decimal import Decimal

from tests.factories import account
from vouchers import reversal
from vouchers.models import ReversalCase, ReversalRequest, ReversalScope, Voucher

D = Decimal
BANK = "11104"


def line_of(voucher: Voucher, code: str):
    return voucher.lines.get(kind="NORMAL", account__code=code)


def ask(requester, voucher: Voucher, case: str, lines=None, **fields) -> ReversalRequest:
    """طلب عكس. `lines`: [(سطر، مبلغ أو None)]. بلا سطور: السند كله."""
    data = {"case": case, "reason": "صُرف خطأً لغير مستحقه", **fields}
    if lines is None and "employees" not in fields:
        data["scope"] = ReversalScope.WHOLE
    else:
        data["scope"] = ReversalScope.LINES
        data["lines"] = [
            {"line": line.pk, **({"amount": D(str(amount))} if amount is not None else {})}
            for line, amount in (lines or [])
        ]
    for name in ("target_account", "recovered_to_account"):
        if isinstance(data.get(name), str):
            data[name] = account(data[name]).pk
    if case == ReversalCase.RECOVERED:
        data.setdefault("recovered_to_account", account(BANK).pk)
    return reversal.request_reversal(requester, voucher.pk, data)


def approved(people, request: ReversalRequest) -> ReversalRequest:
    """موافقة المدير المالي ثم المراجع الداخلي."""
    request = reversal.approve(people.fm, request.pk, version=request.version)
    return reversal.approve(people.auditor, request.pk, version=request.version)


def finish(people, request: ReversalRequest, **options) -> ReversalRequest:
    """حتى ترحيل القيد العكسي: الموافقتان، ثم استلام أمين الخزينة إن كان استرداداً نقدياً."""
    request = approved(people, request)
    if request.case == ReversalCase.RECOVERED:
        request = reversal.receive(people.treasurer, request.pk, version=request.version, **options)
    request.refresh_from_db()
    return request


def reclassify(people, voucher: Voucher, code: str, to: str) -> ReversalRequest:
    request = ask(
        people.clerk,
        voucher,
        ReversalCase.RECLASSIFY,
        [(line_of(voucher, code), None)],
        target_account=to,
    )
    return finish(people, request)


def recover(people, voucher: Voucher, lines=None, **fields) -> ReversalRequest:
    requester = fields.pop("requester", people.clerk)
    return finish(people, ask(requester, voucher, ReversalCase.RECOVERED, lines, **fields))


def charge_debtor(people, voucher: Voucher, lines=None, **fields) -> ReversalRequest:
    requester = fields.pop("requester", people.clerk)
    return finish(people, ask(requester, voucher, ReversalCase.NOT_RECOVERED, lines, **fields))


def entry_of(request: ReversalRequest) -> list[tuple]:
    """القيد العكسي: (رمز الحساب، مدين، دائن) بترتيب سطوره."""
    request.refresh_from_db()
    return [
        (line.account.code, line.debit, line.credit)
        for line in request.journal_entry.lines.select_related("account").order_by("line_no")
    ]
