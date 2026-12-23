"""قيود الإقفال (القسم 15.2): يولّدها النظام وحده، وتُرحَّل بـ `post_entry()` كغيرها.

- `CLOSING` بتاريخ آخر يوم: كل حساب إيراد أو مصروف بعكس رصيده في السنة، والفرق إلى 31102.
- باقي الاحتياط: مدين 31103، دائن 31102 بالمتاح في بند الاحتياط.
- `FC_RECOGNITION` بتاريخ أول يوم من السنة التالية: رصيد 21201 في آخر يوم إلى 41203.

الدوال تقفل ما بقي لا ما كان: تُستدعى للإقفال الأول وللتكميلي بعده بالحساب نفسه. قيد الإقفال
الأول لا يُحذف ولا يُعدَّل، وكل قيد يُرحَّل بعده في السنة يتبعه قيد تكميلي بأثره (R38). قيد
مبلغه صفر لا يُنشأ (R53).
"""

from decimal import Decimal

from django.db.models import Sum

from accounts.models import Account, AccountKind, AccountType, FiscalYear, YearStatus
from budgets import availability, mapping
from budgets.budget_service import RESERVE_EQUITY, RETAINED_SURPLUS
from closing.models import ClosingEntry, ClosingEntryKind
from core.errors import AppError
from core.models import User
from ledger import balances, hooks
from ledger import services as ledger
from ledger.models import EntrySource, JournalEntry, JournalLine
from ledger.services import Line

ZERO = Decimal("0.00")
FC_REVENUE = "41203"
_RESULT_TYPES = (AccountType.REVENUE, AccountType.EXPENSE)


def _after(trigger: JournalEntry | None) -> str:
    return f" بعد القيد {trigger.number}" if trigger is not None else ""


def _keep(year: FiscalYear, kind: str, entry, trigger) -> JournalEntry | None:
    if entry is not None:
        ClosingEntry.objects.create(fiscal_year=year, kind=kind, entry=entry, trigger=trigger)
    return entry


def close_results(
    year: FiscalYear, actor: User, *, trigger: JournalEntry | None = None, ip: str | None = None
) -> JournalEntry | None:
    """يصفّر ما بقي من أرصدة الإيرادات والمصروفات في السنة: سطر لكل حساب بلا مستفيد (R59)."""
    sums = (
        JournalLine.objects.filter(entry__fiscal_year=year, account__type__in=_RESULT_TYPES)
        .values("account_id")
        .annotate(debit=Sum("debit"), credit=Sum("credit"))
    )
    nets = {row["account_id"]: row["debit"] - row["credit"] for row in sums}
    accounts = Account.objects.in_bulk([pk for pk, net in nets.items() if net])
    lines = []
    surplus = ZERO
    for account in sorted(accounts.values(), key=lambda row: row.code):
        net = nets[account.pk]
        # رصيد مدين يُقفل دائناً، ورصيد دائن يُقفل مديناً.
        lines.append(
            Line(account=account, credit=net) if net > 0 else Line(account=account, debit=-net)
        )
        surplus -= net
    if not lines:
        return None
    if surplus:
        # تسوية بين حسابي نتيجة لا فرق لها: لا سطر بمبلغ صفر (R53).
        retained = Account.objects.get(code=RETAINED_SURPLUS)
        lines.append(
            Line(account=retained, credit=surplus)
            if surplus > 0
            else Line(account=retained, debit=-surplus)
        )
    label = "إقفال تكميلي لسنة" if trigger is not None else "إقفال إيرادات ومصروفات سنة"
    entry = ledger.post_entry(
        date=year.end_date,
        description=f"{label} {year.year}{_after(trigger)}",
        source=EntrySource.CLOSING,
        lines=lines,
        posted_by=actor,
        ip=ip,
    )
    return _keep(year, ClosingEntryKind.CLOSING, entry, trigger)


def release_reserve(year: FiscalYear, actor: User, *, ip: str | None = None) -> JournalEntry | None:
    """باقي الاحتياط يعود إلى الفائض المرحّل. مال الاحتياط نفسه لا يتحرك بهذا القيد (15.2)."""
    budget = mapping.approved_budget(year)
    if budget is None:
        return None
    left = availability.reserve_position(budget, lock=True).available
    if left <= 0:
        return None
    entry = ledger.post_entry(
        date=year.end_date,
        description=f"باقي احتياط موازنة سنة {year.year} عند إقفالها",
        source=EntrySource.RESERVE_RELEASE,
        lines=[
            Line(account=Account.objects.get(code=RESERVE_EQUITY), debit=left),
            Line(account=Account.objects.get(code=RETAINED_SURPLUS), credit=left),
        ],
        posted_by=actor,
        year_close=True,
        ip=ip,
    )
    return _keep(year, ClosingEntryKind.RESERVE, entry, None)


def following_year(year: FiscalYear) -> FiscalYear:
    found = FiscalYear.objects.filter(year=year.year + 1).first()
    if found is None:
        raise AppError(
            "NEXT_YEAR_MISSING",
            f"السنة المالية {year.year + 1} غير منشأة، وفيها يُرحَّل قيد إيراد العملة.",
            status_code=409,
        )
    return found


def recognize_fc(
    year: FiscalYear, actor: User, *, trigger: JournalEntry | None = None, ip: str | None = None
) -> JournalEntry | None:
    """ما لم يُعترف به من رصيد 21201 في آخر يوم من السنة، بتاريخ أول يوم من التي بعدها.

    الفرق لا الرصيد: قيد تسوية غيّر رصيد آخر يوم بعد الإقفال يولّد قيداً تكميلياً بما تغيّر،
    مديناً أو دائناً. ما قُبض في السنة التالية لا يدخل فيه.
    """
    holding = Account.objects.get(kind=AccountKind.FC_HOLDING, is_postable=True)
    owed = balances.balance(holding, as_of=year.end_date)
    done = JournalLine.objects.filter(
        account=holding,
        entry__closing_of__fiscal_year=year,
        entry__closing_of__kind=ClosingEntryKind.FC_RECOGNITION,
    ).aggregate(debit=Sum("debit"), credit=Sum("credit"))
    difference = owed - ((done["debit"] or ZERO) - (done["credit"] or ZERO))
    if not difference:
        return None
    revenue = Account.objects.get(code=FC_REVENUE)
    debit, credit = (holding, revenue) if difference > 0 else (revenue, holding)
    label = "تكملة إيراد" if trigger is not None else "إيراد"
    entry = ledger.post_entry(
        date=following_year(year).start_date,
        description=f"{label} العملة الأجنبية المرحّل من سنة {year.year}{_after(trigger)}",
        source=EntrySource.FC_RECOGNITION,
        lines=[
            Line(account=debit, debit=abs(difference)),
            Line(account=credit, credit=abs(difference)),
        ],
        posted_by=actor,
        ip=ip,
    )
    return _keep(year, ClosingEntryKind.FC_RECOGNITION, entry, trigger)


@hooks.on_entry_posted
def _supplement(entry: JournalEntry, lines, actor: User, ip: str | None) -> None:
    """R38: قيد رُحّل في سنة مقفلة مبدئياً يتبعه إقفاله التكميلي في المعاملة نفسها.

    قيد اعتراف تكميلي من سنة سابقة يقع هنا أيضاً إن كانت سنته مقفلة مبدئياً، فيُقفل إيراده
    ويُرحَّل ما غيّره من رصيد 21201 إلى التي بعدها.
    """
    year = entry.fiscal_year
    if entry.source == EntrySource.CLOSING or year.status != YearStatus.SOFT_CLOSED:
        return
    close_results(year, actor, trigger=entry, ip=ip)
    recognize_fc(year, actor, trigger=entry, ip=ip)
