"""شروط الإقفال (القسم 15.1). كل فحص على حالة الدفاتر في آخر يوم من السنة، لا في تاريخ اليوم.

`blockers` ما يمنع الإقفال (R37، R57). `notes` ما يُعرض ولا يمنع، ويُحفظ مع الطلب كما رآه المدير
المالي: العهد القائمة وأعمارها، الاستقطاعات التي لم تُورَّد، الذمم المدينة، السندات التي ما زالت
في المحطات.
"""

from dataclasses import dataclass, field
from decimal import Decimal

from django.db.models import Q

from accounts.models import Account, FiscalYear, YearStatus
from banking import services as banking
from budgets import availability, mapping
from budgets.models import BudgetItem, Commitment, CommitmentStatus
from closing.models import ClosingStage
from core import time
from core.errors import AppError
from custody import standing
from custody.models import Custodian
from ledger import balances
from vouchers.models import WAITING, Voucher, VoucherStatus

ZERO = Decimal("0.00")
DEDUCTION_LIABILITIES = ("21103", "21104", "21105", "21106")
RECEIVABLES = ("11301", "11303")
_HELD = (CommitmentStatus.ACTIVE, CommitmentStatus.PENDING_BUDGET)


@dataclass(frozen=True)
class Blocker:
    code: str
    message: str
    details: dict = field(default_factory=dict)

    def row(self) -> dict:
        return {"code": self.code, "message": self.message, "details": self.details}


def _money(value: Decimal) -> str:
    return f"{value:.2f}"


def _account_ref(account: Account) -> dict:
    return {"id": account.pk, "code": account.code, "name": account.name}


# ---------- ما يمنع ----------


def _state(year: FiscalYear, stage: str) -> list[Blocker]:
    """ترتيب المراحل والسنوات: المبدئي لسنة مفتوحة انتهت، والنهائي لسنة مقفلة مبدئياً."""
    if stage == ClosingStage.SOFT:
        if year.status != YearStatus.OPEN:
            return [Blocker("YEAR_NOT_OPEN", f"السنة {year.year} أُقفلت مبدئياً من قبل.")]
        if time.today() <= year.end_date:
            return [
                Blocker(
                    "YEAR_NOT_ENDED",
                    f"السنة {year.year} لم ينتهِ آخر يوم فيها. تُقفل من أول يوم بعدها.",
                )
            ]
        # قيد الاعتراف بإيراد العملة يُحسب من رصيد آخر السنة: سنة لم تُقفل قبلها تضاعفه.
        earlier = FiscalYear.objects.filter(year__lt=year.year, status=YearStatus.OPEN)
    else:
        if year.status == YearStatus.OPEN:
            return [Blocker("YEAR_NOT_SOFT_CLOSED", f"السنة {year.year} لم تُقفل مبدئياً بعد.")]
        if year.status == YearStatus.CLOSED:
            return [Blocker("YEAR_CLOSED", f"السنة {year.year} مقفلة نهائياً.")]
        earlier = FiscalYear.objects.filter(year__lt=year.year).exclude(status=YearStatus.CLOSED)
    years = sorted(earlier.values_list("year", flat=True))
    if years:
        listed = "، ".join(str(item) for item in years)
        verb = "تُقفل" if stage == ClosingStage.SOFT else "تُقفل نهائياً"
        return [
            Blocker(
                "EARLIER_YEAR_OPEN",
                f"السنوات {verb} بترتيبها. قبل {year.year} سنة لم {verb}: {listed}.",
                {"years": years},
            )
        ]
    return []


def _foreign_currency(year: FiscalYear) -> list[Blocker]:
    """R37: رصيد في حساب عملة أجنبية في آخر يوم من السنة. ما قُبض بعده لا يمنع."""
    rows = []
    for account in Account.objects.filter(is_postable=True).exclude(currency="").order_by("code"):
        amount = balances.fc_balance(account, as_of=year.end_date)
        book = balances.balance(account, as_of=year.end_date)
        if amount or book:
            rows.append(
                {
                    "account": _account_ref(account),
                    "currency": account.currency,
                    "fc_balance": _money(amount),
                    "book_balance": _money(book),
                }
            )
    if not rows:
        return []
    names = "، ".join(f"{row['account']['code']} {row['account']['name']}" for row in rows)
    return [
        Blocker(
            "FC_BALANCE_AT_YEAR_END",
            f"في آخر يوم من السنة رصيد بالعملة الأجنبية في: {names}. يُحوَّل كله إلى الجنيه "
            "بتاريخ لا يتجاوز آخر يوم فيها. تحويل وقع قبل نهايتها ولم يُسجَّل يُدخل بسند تحويل "
            "متأخر بتاريخه.",
            {"accounts": rows},
        )
    ]


def _reconciliations(year: FiscalYear) -> list[Blocker]:
    """R37: لكل حساب بنك، كل شهر مطلوب حتى نهاية السنة اعتُمدت مطابقته. المعفى لا يُنتظر."""
    rows = []
    for account in banking.bank_accounts():
        waiting = [
            banking.month_label(state.period)
            for state in banking.months(account, until=year.end_date)
            if state.awaited
        ]
        if waiting:
            rows.append({"account": _account_ref(account), "months": waiting})
    if not rows:
        return []
    listed = "؛ ".join(f"{row['account']['name']}: {'، '.join(row['months'])}" for row in rows)
    return [
        Blocker(
            "RECONCILIATION_PENDING",
            f"شهور مطلوبة لم تُعتمد مطابقتها حتى نهاية السنة. {listed}.",
            {"accounts": rows},
        )
    ]


def _negative_items(year: FiscalYear) -> list[Blocker]:
    """R57: بند متاحه سالب في السنة (القسم 12.5)."""
    budget = mapping.approved_budget(year)
    if budget is None:
        return []
    positions = availability.positions(budget)
    short = {pk: row for pk, row in positions.items() if row.available < 0}
    if not short:
        return []
    items = BudgetItem.objects.in_bulk(short)
    rows = [
        {
            "item": {"id": pk, "code": items[pk].code, "name": items[pk].name},
            "available": _money(short[pk].available),
        }
        for pk in sorted(short, key=lambda pk: items[pk].code)
    ]
    codes = "، ".join(row["item"]["code"] for row in rows)
    return [
        Blocker(
            "BUDGET_ITEM_NEGATIVE",
            f"بنود متاحها سالب في السنة: {codes}. تُغطّى من الاحتياط قبل الإقفال.",
            {"items": rows},
        )
    ]


def blockers(year: FiscalYear, stage: str) -> list[Blocker]:
    found = _state(year, stage)
    if found:
        return found
    return [*_foreign_currency(year), *_reconciliations(year), *_negative_items(year)]


def blocked(found: list[Blocker]) -> AppError:
    return AppError(
        "CLOSING_BLOCKED",
        found[0].message
        if len(found) == 1
        else "شروط الإقفال لم تكتمل: " + " ".join(item.message for item in found),
        status_code=409,
        details={"blockers": [item.row() for item in found]},
    )


# ---------- ما يُعرض ولا يمنع ----------


def _custody(year: FiscalYear) -> list[dict]:
    rows = []
    for custodian in Custodian.objects.select_related("payee", "account").order_by("id"):
        aging = standing.aging(custodian, as_of=year.end_date)
        if not aging.balance:
            continue
        rows.append(
            {
                "custodian": {"id": custodian.pk, "name": custodian.name},
                "account": _account_ref(custodian.account),
                "balance": _money(aging.balance),
                "ages": [
                    {"key": key, "label": label, "amount": _money(aging.buckets[key])}
                    for key, label, _ in standing.BUCKETS
                ],
            }
        )
    return rows


def _deductions(year: FiscalYear) -> list[dict]:
    rows = []
    for account in Account.objects.filter(code__in=DEDUCTION_LIABILITIES).order_by("code"):
        amount = balances.balance(account, as_of=year.end_date)
        if amount:
            rows.append({"account": _account_ref(account), "balance": _money(amount)})
    return rows


def _receivables(year: FiscalYear) -> list[dict]:
    rows = []
    for account in Account.objects.filter(code__in=RECEIVABLES).order_by("code"):
        owed = balances.payee_balances(account, as_of=year.end_date)
        if owed:
            rows.append(
                {
                    "account": _account_ref(account),
                    "debtors": len(owed),
                    "balance": _money(sum(owed.values(), ZERO)),
                }
            )
    return rows


def year_vouchers(year: FiscalYear):
    """سندات لم تُرحَّل وهي من هذه السنة: تاريخ مستندها فيها، أو لها حجز قائم عليها."""
    held = Commitment.objects.filter(fiscal_year=year, status__in=_HELD).values("voucher_id")
    return (
        Voucher.objects.filter(status__in=(*WAITING, VoucherStatus.RETURNED))
        .filter(
            Q(pk__in=held)
            | Q(effective_date__gte=year.start_date, effective_date__lte=year.end_date)
        )
        .order_by("id")
    )


def _in_stations(year: FiscalYear) -> list[dict]:
    return [
        {
            "id": voucher.pk,
            "type": voucher.type,
            "type_label": voucher.get_type_display(),
            "description": voucher.description,
            "status": voucher.status,
            "status_label": voucher.get_status_display(),
            "station": voucher.current_station,
            "net": _money(voucher.net_total),
        }
        for voucher in year_vouchers(year)
    ]


def notes(year: FiscalYear) -> dict:
    return {
        "as_of": year.end_date.isoformat(),
        "custody": _custody(year),
        "deductions": _deductions(year),
        "receivables": _receivables(year),
        "vouchers": _in_stations(year),
    }
