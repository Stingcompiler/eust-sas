"""تقارير التسويات (الأقسام 12.5 و13 و14.2 و14.4): تُحسب من سطور القيود لحظة السؤال (R8).

- الذمم المدينة والسلف بأعمارها: رصيد كل مستفيد على 11303 و11301، وعمره من أقدم مبلغ لم يُسدَّد.
- استقطاعات لم تُورَّد: رصيد 21103 إلى 21106 وتفصيله بالشهر، ومسودة سند توريدها.
- تجاوزات بعد الصرف: بنود صار متاحها سالباً، بعمولاتها البنكية وتسويات العهد المعلّقة عليها.
- خزينة العملة الأجنبية: رصيد كل حساب بعملته وبالجنيه وسعر خروجه، ورصيد 21201.
"""

import datetime
from decimal import Decimal

from django.db.models import Q, Sum
from django.db.models.functions import Coalesce

from accounts.models import Account, AccountKind, FiscalYear, Payee
from budgets import availability
from budgets.models import Budget, BudgetItem, BudgetStatus, Commitment, CommitmentStatus
from core import authority, time
from core.errors import AppError
from core.models import User
from core.roles import Role
from ledger import balances
from ledger.models import JournalLine
from vouchers import calc, rules, services
from vouchers.models import POSTED, Voucher, VoucherStatus, VoucherType

ZERO = Decimal("0.00")
_RECEIVABLE_CLERKS = frozenset({Role.EXPENSE_CLERK, Role.REVENUE_CLERK})


def _denied() -> AppError:
    return AppError("PERMISSION_DENIED", "ليست لديك صلاحية لهذا التقرير.", status_code=403)


def _account_ref(account: Account) -> dict:
    return {"id": account.pk, "code": account.code, "name": account.name}


# ---------- الذمم المدينة والسلف (القسم 14.4) ----------


def _oldest_unpaid(account: Account) -> dict[int, datetime.date]:
    """لكل مستفيد: تاريخ أقدم مبلغ مدين لم يغطّه سداد. السداد يطفئ الأقدم فالأقدم."""
    rows = (
        JournalLine.objects.filter(account=account, payee__isnull=False)
        .annotate(root=Coalesce("payee__merged_into_id", "payee_id"))
        .order_by("date", "entry_id", "line_no")
        .values_list("root", "date", "debit", "credit")
    )
    charges: dict[int, list[list]] = {}
    paid: dict[int, Decimal] = {}
    for root, date, debit, credit in rows:
        if debit:
            charges.setdefault(root, []).append([date, debit])
        if credit:
            paid[root] = paid.get(root, ZERO) + credit
    found = {}
    for root, queue in charges.items():
        left = paid.get(root, ZERO)
        for date, amount in queue:
            if left >= amount:
                left -= amount
                continue
            found[root] = date
            break
    return found


def _receivable_section(account: Account, today: datetime.date) -> dict:
    owed = {
        payee: amount for payee, amount in balances.payee_balances(account).items() if amount > 0
    }
    since = _oldest_unpaid(account)
    names = dict(Payee.objects.filter(pk__in=owed).values_list("pk", "name"))
    rows = [
        {
            "payee": {"id": payee, "name": names.get(payee, "")},
            "balance": amount,
            "since": since.get(payee),
            "age_days": (today - since[payee]).days if payee in since else None,
        }
        for payee, amount in owed.items()
    ]
    rows.sort(key=lambda row: (row["since"] or today, row["payee"]["name"]))
    return {
        "account": _account_ref(account),
        "total": sum(owed.values(), ZERO),
        "rows": rows,
    }


def receivables(user: User) -> dict:
    """11303 لمن يفتح السندات ولمن يُعدّ سداده أو إعدامه. 11301 لمن يقرأ المرتبات (R52)."""
    role = authority.reading_role(user)
    errors = authority.can_read_documents(user) or role in _RECEIVABLE_CLERKS
    advances = authority.can_read_payroll(user)
    if not (errors or advances):
        raise _denied()
    codes = []
    if errors:
        codes.append(rules.RECEIVABLE_ERRORS)
    if advances:
        codes.append(rules.ADVANCES)
    today = time.today()
    accounts = {account.code: account for account in Account.objects.filter(code__in=codes)}
    sections = [_receivable_section(accounts[code], today) for code in codes if code in accounts]
    return {
        "as_of": today,
        "total": sum((section["total"] for section in sections), ZERO),
        "sections": sections,
    }


# ---------- استقطاعات لم تُورَّد (القسم 14.2) ----------


def _can_read_dues(user: User) -> bool:
    return authority.can_read_aggregates(user) or authority.reading_role(user) == Role.EXPENSE_CLERK


def _liabilities():
    return Account.objects.filter(code__in=rules.DEDUCTION_LIABILITIES).order_by("code")


def _pending_remittance(account: Account) -> Decimal:
    """ما في سندات توريد لم تُرحَّل بعد: مسودة أو في المحطات."""
    return (
        Voucher.objects.filter(type=VoucherType.PAYMENT, lines__account=account)
        .exclude(status__in=(*POSTED, VoucherStatus.CANCELLED))
        .aggregate(total=Sum("lines__amount", filter=Q(lines__account=account)))["total"]
        or ZERO
    )


def deductions_due(user: User) -> dict:
    if not _can_read_dues(user):
        raise _denied()
    may_remit = authority.capacity(user).role in rules.PREPARERS[VoucherType.PAYMENT]
    sections = []
    for account in _liabilities():
        months = (
            JournalLine.objects.filter(account=account)
            .values("entry__fiscal_year__year", "entry__period__month")
            .annotate(withheld=Sum("credit"), remitted=Sum("debit"))
            .order_by("entry__fiscal_year__year", "entry__period__month")
        )
        running = ZERO
        rows = []
        for row in months:
            running += row["withheld"] - row["remitted"]
            rows.append(
                {
                    "year": row["entry__fiscal_year__year"],
                    "month": row["entry__period__month"],
                    "withheld": row["withheld"],
                    "remitted": row["remitted"],
                    "balance": running,
                }
            )
        pending = _pending_remittance(account)
        sections.append(
            {
                "account": _account_ref(account),
                "balance": running,
                "pending": pending,
                "can_remit": bool(may_remit and running - pending > 0),
                "months": rows,
            }
        )
    return {
        "as_of": time.today(),
        "total": sum((section["balance"] for section in sections), ZERO),
        "sections": sections,
    }


def remit_draft(actor: User, account_id: int, *, ip: str | None = None) -> Voucher:
    """مسودة سند `PAYMENT` بالرصيد على حساب الالتزام. تمر بمحطاتها، بلا دمغة ولا فحص موازنة."""
    authority.require_role(actor, *rules.PREPARERS[VoucherType.PAYMENT])
    account = _liabilities().filter(pk=account_id).first()
    if account is None:
        raise AppError("NOT_FOUND", "حساب الاستقطاع غير موجود.", status_code=404)
    due = balances.balance(account) - _pending_remittance(account)
    if due <= 0:
        raise AppError(
            "NOTHING_TO_REMIT",
            f"لا رصيد يُورَّد على الحساب {account.code}، أو هو في سند توريد لم يُرحَّل بعد.",
            status_code=409,
        )
    text = f"توريد {account.name}"
    return services.create_voucher(
        actor,
        {
            "type": VoucherType.PAYMENT,
            "description": text,
            "lines": [{"account": account.pk, "amount": due, "description": text}],
        },
        ip=ip,
    )


# ---------- تجاوزات بعد الصرف (القسم 12.5) ----------


def _item_ref(item: BudgetItem) -> dict:
    return {"id": item.pk, "code": item.code, "name": item.name}


def _voucher_ref(voucher: Voucher, amount: Decimal) -> dict:
    return {
        "id": voucher.pk,
        "type": voucher.type,
        "type_label": voucher.get_type_display(),
        "number": voucher.number,
        "date": voucher.effective_date or voucher.date,
        "status": voucher.status,
        "status_label": voucher.get_status_display(),
        "amount": amount,
    }


def overruns(user: User, year: int | None = None) -> dict:
    """بنود متاحها سالب: عجز كل بند، وما أوصله إليه من عمولات بنكية وتسويات عهد معلّقة."""
    if not authority.can_read_aggregates(user):
        raise _denied()
    budgets = Budget.objects.filter(status=BudgetStatus.APPROVED).select_related("fiscal_year")
    if year is not None:
        budgets = budgets.filter(fiscal_year__year=year)
    else:
        budgets = budgets.exclude(fiscal_year__status="CLOSED")
    years = []
    for budget in budgets.order_by("fiscal_year__year"):
        fiscal_year = budget.fiscal_year
        positions = availability.positions(budget)
        short = {
            pk: pos for pk, pos in positions.items() if not pos.is_reserve and pos.available < 0
        }
        items = BudgetItem.objects.in_bulk(short)
        charges = (
            JournalLine.objects.filter(
                entry__fiscal_year=fiscal_year,
                entry__voucher__type=VoucherType.BANK_CHARGE,
                budget_item__in=short,
                debit__gt=0,
            )
            .select_related("entry__voucher")
            .order_by("date", "id")
        )
        held = (
            Commitment.objects.filter(
                fiscal_year=fiscal_year,
                item__in=short,
                status=CommitmentStatus.ACTIVE,
                voucher__type=VoucherType.CUSTODY_SETTLEMENT,
                voucher__status=VoucherStatus.ON_HOLD_BUDGET,
            )
            .select_related("voucher")
            .order_by("voucher__arrived_at", "id")
        )
        rows = []
        for pk, pos in sorted(short.items(), key=lambda pair: items[pair[0]].code):
            rows.append(
                {
                    "item": _item_ref(items[pk]),
                    "effective": pos.effective,
                    "actual": pos.spent,
                    "committed": pos.committed,
                    "available": pos.available,
                    "deficit": -pos.available,
                    "bank_charges": [
                        _voucher_ref(line.entry.voucher, line.debit)
                        for line in charges
                        if line.budget_item_id == pk
                    ],
                    "held_settlements": [
                        _voucher_ref(row.voucher, row.amount) for row in held if row.item_id == pk
                    ],
                }
            )
        years.append(
            {
                "year": fiscal_year.year,
                "deficit": sum((row["deficit"] for row in rows), ZERO),
                "items": rows,
            }
        )
    return {"years": years}


# ---------- خزينة العملة الأجنبية (القسم 13) ----------


def fc_treasury(user: User) -> dict:
    """رصيد كل حساب عملة أجنبية بعملته وبالجنيه، وسعر خروجه الآن، ورصيد 21201."""
    role = authority.reading_role(user)
    if not (authority.can_read_aggregates(user) or role in (Role.TREASURER, Role.EXPENSE_CLERK)):
        raise _denied()
    today = time.today()
    rows = []
    for account in Account.objects.exclude(currency="").filter(is_postable=True).order_by("code"):
        foreign = balances.fc_balance(account)
        book = balances.balance(account)
        rows.append(
            {
                "account": _account_ref(account),
                "currency": account.currency,
                "is_active": account.is_active,
                "fc_balance": foreign,
                "book_balance": book,
                # سعر الخروج = الدفتري ÷ رصيد العملة (متوسط مرجّح)، ويُحسب لحظة الترحيل.
                "exit_rate": calc.exit_rate(foreign, book),
            }
        )
    holding = Account.objects.filter(kind=AccountKind.FC_HOLDING, is_postable=True).first()
    year = FiscalYear.objects.filter(start_date__lte=today, end_date__gte=today).first()
    return {
        "as_of": today,
        "accounts": rows,
        "holding": {
            "account": _account_ref(holding),
            "balance": balances.balance(holding),
        }
        if holding is not None
        else None,
        # R37: يُحوَّل كامل الرصيد بتاريخ لا يتجاوز آخر يوم في السنة.
        "convert_by": year.end_date if year is not None else None,
    }
