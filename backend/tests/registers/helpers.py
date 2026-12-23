"""أدوات اختبارات العقود والأصول: كل شيء عبر الخدمات بأصحاب مناصبها."""

import calendar
import datetime
import itertools
from decimal import Decimal

from core import attachments, authority, time
from core.models import User
from core.roles import Permission
from registers import lease_services
from registers.models import FixedAsset, Lease, RecoveryKind
from tests.factories import PDF_BYTES, account, grant, pdf
from tests.reversal import helpers as reversals
from tests.vouchers import flow
from vouchers import reversal
from vouchers.models import ReversalCase, ReversalRequest, ReversalScope, Voucher

D = Decimal
EQUIPMENT = "12101"
RENT, DEPOSIT = "41202", "21102"
RETURN, REDUCE = RecoveryKind.RETURN, RecoveryKind.PRICE_REDUCTION
_serial = itertools.count(1)


def document(user: User) -> int:
    content = PDF_BYTES + f"register-{next(_serial)}\n".encode()
    return attachments.store(user, pdf(content=content)).pk


# ---------- العقود ----------


def month(offset: int = 0) -> datetime.date:
    """أول شهر يبعد `offset` شهراً عن الشهر الجاري."""
    today = time.today()
    index = today.year * 12 + today.month - 1 + offset
    return datetime.date(index // 12, index % 12 + 1, 1)


def month_end(day: datetime.date) -> datetime.date:
    return day.replace(day=calendar.monthrange(day.year, day.month)[1])


def allow_leases(people) -> None:
    if Permission.MANAGE_LEASES not in authority.effective_permissions(people.revenue):
        grant(people.revenue, Permission.MANAGE_LEASES)


def tenant(people, name: str = "بوفيه الساحة"):
    return flow.payee(people.revenue, name, "TENANT")


def lease_body(people, renter, **fields) -> dict:
    """عقد ستة أشهر آخرها الشهر الجاري، يستحق أول كل شهر."""
    if "premises" not in fields:
        name = f"محل {next(_serial)}"
        fields["premises"] = lease_services.save_premises(people.revenue, name=name).pk
    return {
        "tenant": renter.pk,
        "monthly_rent": D("50000"),
        "start_date": month(-5),
        "end_date": month_end(month()),
        "due_day": 1,
        "deposit_amount": D("100000"),
        "attachment": document(people.revenue),
        **fields,
    }


def pending_lease(people, renter=None, **fields) -> Lease:
    allow_leases(people)
    renter = renter or tenant(people)
    return lease_services.create_lease(people.revenue, **lease_body(people, renter, **fields))


def active_lease(people, renter=None, **fields) -> Lease:
    lease = pending_lease(people, renter, **fields)
    return lease_services.confirm_lease(people.fm, lease.pk)


def rent_row(lease: Lease, paid_for: datetime.date, amount=None) -> dict:
    amount = lease.monthly_rent if amount is None else amount
    return flow.row(RENT, amount, lease=lease.pk, rent_month=paid_for)


def pay_rent(people, lease: Lease, *months, amount=None) -> Voucher:
    return flow.receipt(people, [rent_row(lease, m, amount) for m in months])


def pay_deposit(people, lease: Lease, amount=None) -> Voucher:
    amount = lease.deposit_amount if amount is None else amount
    return flow.receipt(
        people, [flow.row(DEPOSIT, amount, payee=lease.tenant.root, lease=lease.pk)]
    )


# ---------- الأصول ----------


def card(cost, description: str = "حاسوب", **extra) -> dict:
    return {"description": description, "cost": D(str(cost)), **extra}


def asset_row(*cards, code: str = EQUIPMENT, amount=None, **extra) -> dict:
    total = sum((one["cost"] for one in cards), D(0)) if amount is None else amount
    return flow.row(code, total, assets=list(cards), **extra)


def purchase(people, *cards, code: str = EQUIPMENT, extra_rows=()) -> Voucher:
    """شراء أصول مرّ محطاته وصُرف."""
    return flow.paid_payment(people, [asset_row(*cards, code=code), *extra_rows])


def cards_of(voucher: Voucher) -> list[FixedAsset]:
    return list(FixedAsset.objects.filter(voucher_line__voucher=voucher).order_by("pk"))


def ask_assets(
    requester, voucher: Voucher, shares, *, case=ReversalCase.RECOVERED, code=EQUIPMENT, **fields
) -> ReversalRequest:
    """طلب استرداد ببطاقات: [(بطاقة، نوع، مبلغ أو None)]."""
    rows = [
        {"asset": card.pk, "kind": kind, **({"amount": D(str(amount))} if amount else {})}
        for card, kind, amount in shares
    ]
    data = {
        "case": case,
        "scope": ReversalScope.LINES,
        "reason": "جهاز معيب ردّه المورّد",
        "lines": [{"line": reversals.line_of(voucher, code).pk, "assets": rows}],
        **fields,
    }
    if case == ReversalCase.RECOVERED:
        data.setdefault("recovered_to_account", account(reversals.BANK).pk)
    return reversal.request_reversal(requester, voucher.pk, data)


def recover_assets(people, voucher: Voucher, shares, **fields) -> ReversalRequest:
    return reversals.finish(people, ask_assets(people.clerk, voucher, shares, **fields))
