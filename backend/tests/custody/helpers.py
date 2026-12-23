"""أدوات اختبارات العهد: كل أمين وسند وجرد عبر الخدمات، بأصحاب مناصبها."""

import itertools
from decimal import Decimal

from accounts import chart_service
from accounts.models import Account
from core import authority
from core.roles import Permission
from custody import services as custody
from custody import standing
from custody.models import Custodian
from tests.factories import account, grant
from tests.vouchers import flow
from vouchers import services
from vouchers.models import Voucher, VoucherStatus, VoucherType

_serial = itertools.count(1)
ELECTRICITY, FUEL, PRINTS = "54101", "54103", "54201"


def _holder(people):
    if Permission.MANAGE_CUSTODY_LIMITS not in authority.effective_permissions(people.fm):
        grant(people.fm, Permission.MANAGE_CUSTODY_LIMITS)
    return people.fm


def new_account(people) -> Account:
    """حساب عهدة لأمين آخر، يضيفه حامل صلاحية الشجرة تحت 112."""
    if Permission.MANAGE_CHART not in authority.effective_permissions(people.fm):
        grant(people.fm, Permission.MANAGE_CHART)
    return chart_service.create_account(
        people.fm,
        category_id=Account.objects.get(code="112").pk,
        name=f"عهدة اختبار {next(_serial)}",
        requires_payee=True,
    )


def items(*codes) -> list[int]:
    return [account(code).budget_item_id for code in codes]


def custodian(
    people, name: str = "أمين العهدة", *, on=None, codes=(ELECTRICITY, FUEL), limit=1500000, **extra
) -> Custodian:
    person = extra.pop("payee", None) or flow.payee(people.clerk, name, "STAFF")
    return custody.create_custodian(
        _holder(people),
        payee=person.pk,
        account=(on or account("11201")).pk,
        per_txn_limit=Decimal(str(limit)),
        allowed_items=items(*codes),
        **extra,
    )


def update(people, row: Custodian, **fields) -> Custodian:
    values = {
        "account": row.account_id,
        "per_txn_limit": row.per_txn_limit,
        "allowed_items": list(row.allowed_items.values_list("pk", flat=True)),
        "is_active": row.is_active,
        **fields,
    }
    return custody.update_custodian(_holder(people), row.pk, **values)


def issue_body(row: Custodian, amount, *, ceiling=None, settlement=None, **fields) -> dict:
    fields.setdefault("cash", "11104")
    fields.setdefault("payment_method", "CHEQUE")
    if ceiling is not None:
        fields["new_custody_ceiling"] = Decimal(str(ceiling))
    if settlement is not None:
        fields["replenishes"] = settlement.pk
    line = {"account": row.account_id, "amount": Decimal(str(amount)), "payee": row.payee_id}
    return flow.body(VoucherType.CUSTODY_ISSUE, [line], custodian=row.pk, **fields)


def submitted_issue(people, row: Custodian, amount, **fields) -> Voucher:
    voucher = services.create_voucher(people.clerk, issue_body(row, amount, **fields))
    return services.submit(people.clerk, voucher.pk)


def finish(people, voucher: Voucher) -> Voucher:
    voucher = flow.advance(people, voucher)
    assert voucher.status == VoucherStatus.READY_TO_PAY
    return services.pay(people.treasurer, voucher.pk, version=voucher.version)


def issue(people, row: Custodian, amount, **fields) -> Voucher:
    return finish(people, submitted_issue(people, row, amount, **fields))


def settlement_body(row: Custodian, lines, *, returned=0, **fields) -> dict:
    if returned:
        fields["cash_returned"] = Decimal(str(returned))
        fields.setdefault("cash", "11101")
    return flow.body(
        VoucherType.CUSTODY_SETTLEMENT,
        [flow.row(code, amount) for code, amount in lines],
        custodian=row.pk,
        **fields,
    )


def draft_settlement(people, row: Custodian, lines, **fields) -> Voucher:
    voucher = services.create_voucher(people.clerk, settlement_body(row, lines, **fields))
    if lines:
        flow.attach(people.clerk, voucher)
    return voucher


def submitted_settlement(people, row: Custodian, lines, **fields) -> Voucher:
    voucher = draft_settlement(people, row, lines, **fields)
    return services.submit(people.clerk, voucher.pk)


def settle(people, row: Custodian, lines, **fields) -> Voucher:
    return finish(people, submitted_settlement(people, row, lines, **fields))


def held(row: Custodian) -> Decimal:
    row = Custodian.objects.select_related("payee", "account").get(pk=row.pk)
    return standing.balance(row)
