"""محرك القيود: `post_entry()` هو المدخل الوحيد لإنشاء قيد (R6، ARCHITECTURE 4).

القيد يُنشأ مرحَّلاً برقمه وسطوره في معاملة واحدة، ولا يُعدَّل ولا يُحذف بعدها. كل ما تفحصه
الدالة هنا يفحصه محفّز في قاعدة البيانات أيضاً حيث يمكن (الترحيل 0006).

ترتيب الأقفال ثابت: قفل سجل التدقيق أولاً (`audit.lock()`)، ثم سلسلة الترقيم. خدمة تغيّر حالة
فترة أو سنة أو حساب تأخذ قفل التدقيق قبل قفل صفّها، فلا ترى الدالة حالة تتغير تحتها.
"""

import datetime
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from decimal import Decimal

from django.db import transaction

from accounts.models import Account, FiscalYear, Payee, Period, PeriodStatus, YearStatus
from budgets import mapping
from core import audit, authority, time
from core.errors import AppError
from core.models import User
from ledger import dates, hooks, numbering
from ledger.models import EntrySource, JournalEntry, JournalLine

ZERO = Decimal("0.00")
_CENT = Decimal("0.01")
_RATE_STEP = Decimal("0.000001")
_MAX_AMOUNT = Decimal("9999999999999999.99")

# R59: قيود يولّدها النظام من أصل معتمد. تُرحَّل على حساب معطَّل وعلى حساب payroll_only.
SYSTEM_SOURCES = frozenset(
    {
        EntrySource.CLOSING,
        EntrySource.REVERSAL,
        EntrySource.FC_RECOGNITION,
        EntrySource.RESERVE_EARMARK,
        EntrySource.RESERVE_RELEASE,
    }
)
# R5: قيود الإقفال تُرحَّل ولو كانت فترتها مقفلة. قيد باقي الاحتياط يلحق بها بـ year_close.
CLOSING_SOURCES = frozenset({EntrySource.CLOSING, EntrySource.FC_RECOGNITION})
# القسم 12.3: المصادر التي يحمل سطرها بند موازنة حسابه.
BUDGET_SOURCES = frozenset(
    {
        EntrySource.PAYMENT,
        EntrySource.PAYROLL,
        EntrySource.CUSTODY_SETTLEMENT,
        EntrySource.BANK_CHARGE,
        EntrySource.JOURNAL,
    }
)


@dataclass(frozen=True, kw_only=True)
class Line:
    """سطر مطلوب ترحيله. البند ورقم السطر يملؤهما المحرك، لا المستدعي (R49)."""

    account: Account
    debit: Decimal = ZERO
    credit: Decimal = ZERO
    description: str = ""
    payee: Payee | None = None
    fc_amount: Decimal | None = None
    fx_rate: Decimal | None = None
    # السطر الذي يعكسه هذا السطر، في قيد REVERSAL وحده (R56).
    reverses_line: JournalLine | None = None
    # سطر السند الذي ولّد هذا السطر (`vouchers.VoucherLine`)، إن وُجد.
    voucher_line: object | None = None


def _money(value, *, label: str, line_no: int) -> Decimal:
    """المبالغ Decimal بخانتين. الكسر الزائد يُرفض ولا يُقرَّب: التقريب قرار المستدعي."""
    if isinstance(value, bool) or not isinstance(value, Decimal | int):
        raise TypeError(f"السطر {line_no}: {label} يُمرَّر Decimal، لا {type(value).__name__}.")
    amount = Decimal(value)
    if not amount.is_finite() or amount < 0 or amount > _MAX_AMOUNT:
        raise AppError("AMOUNT_INVALID", f"السطر {line_no}: {label} غير صالح.")
    if amount != amount.quantize(_CENT):
        raise AppError("AMOUNT_PRECISION", f"السطر {line_no}: {label} بأكثر من خانتين عشريتين.")
    return amount.quantize(_CENT)


def _positive_lines(lines: Iterable[Line]) -> list[tuple[Line, Decimal, Decimal]]:
    """R2 و R53: يُسقط السطر الذي لا مبلغ فيه، ويرفض سطراً فيه الطرفان."""
    kept = []
    for position, line in enumerate(lines, start=1):
        debit = _money(line.debit, label="المدين", line_no=position)
        credit = _money(line.credit, label="الدائن", line_no=position)
        if debit and credit:
            raise AppError(
                "LINE_TWO_SIDED", f"السطر {position}: السطر مدين أو دائن، لا الاثنان معاً."
            )
        if debit or credit:
            kept.append((line, debit, credit))
    return kept


def _period_for(
    date: datetime.date, source: str, *, adjustment: bool, year_close: bool
) -> tuple[FiscalYear, Period]:
    """R5 و R38: فترة التاريخ الفعلي، مفتوحة هي وسنتها، عدا ما استثنته القاعدتان."""
    period = (
        Period.objects.select_related("fiscal_year")
        .filter(start_date__lte=date, end_date__gte=date)
        .first()
    )
    if period is None:
        raise AppError("PERIOD_NOT_FOUND", "لا سنة مالية في النظام تضم هذا التاريخ.")
    # القيد الافتتاحي تاريخه يوم البدء نفسه، فلا استثناء له ولا لغيره.
    early = dates.before_go_live(date)
    if early is not None:
        raise early
    fiscal_year = period.fiscal_year
    closing = source in CLOSING_SOURCES or year_close
    if fiscal_year.status == YearStatus.CLOSED:
        raise AppError(
            "YEAR_CLOSED",
            f"السنة المالية {fiscal_year.year} مقفلة نهائياً ولا تقبل قيداً.",
            status_code=409,
        )
    if fiscal_year.status == YearStatus.SOFT_CLOSED and not (adjustment or closing):
        raise AppError(
            "YEAR_SOFT_CLOSED",
            f"السنة المالية {fiscal_year.year} مقفلة مبدئياً: لا يُقبل فيها إلا قيد تسوية نهاية السنة.",
            status_code=409,
        )
    if period.status == PeriodStatus.CLOSED and not closing:
        raise AppError(
            "PERIOD_CLOSED",
            f"فترة شهر {period.month} من سنة {fiscal_year.year} مقفلة. "
            "يعيد المدير المالي فتحها إن لزم.",
            status_code=409,
        )
    return fiscal_year, period


def open_period(date: datetime.date) -> tuple[FiscalYear, Period]:
    """فترة التاريخ وسنتها إن قبلتا قيداً عادياً الآن. وإلا الخطأ الذي سيرفض به الترحيل."""
    return _period_for(date, EntrySource.OPENING, adjustment=False, year_close=False)


def _check_reversal(source: str, reverses: JournalEntry | None, kept: list) -> None:
    if source == EntrySource.OPENING and reverses is not None:
        _check_opening_reversal(reverses, kept)
        return
    if (source == EntrySource.REVERSAL) != (reverses is not None):
        raise AppError(
            "REVERSAL_LINK_INVALID",
            "القيد العكسي يرتبط بقيده الأصلي، وغيره لا يرتبط بقيد (R6).",
        )
    if reverses is not None and reverses.source == EntrySource.REVERSAL:
        raise AppError("REVERSAL_OF_REVERSAL", "القيد العكسي لا يُعكس.", status_code=409)


def _check_opening_reversal(reverses: JournalEntry, kept: list) -> None:
    """تصحيح الأرصدة الافتتاحية (QUESTIONS 291): القيد الافتتاحي يُعكس كله، مرة واحدة.

    عكسه مصدره `OPENING` لا `REVERSAL`: رصيد أول المدة في التقارير صافي سطور الافتتاح، وسطور
    `REVERSAL` استرداد لسطر سند مصروف (I10). وسطوره سطور الأصل نفسها بالطرف المقابل.
    """
    if reverses.source != EntrySource.OPENING or reverses.reverses_id is not None:
        raise AppError(
            "REVERSAL_LINK_INVALID",
            "القيد الافتتاحي لا يعكس إلا قيداً افتتاحياً أصلياً (R6).",
        )
    if reverses.reversed_by.exists():
        raise AppError("ENTRY_ALREADY_REVERSED", "القيد الافتتاحي معكوس من قبل.", status_code=409)
    original = Counter(
        (row.account_id, row.payee_id, row.credit, row.debit, row.fc_amount, row.fx_rate)
        for row in reverses.lines.all()
    )
    given = Counter(
        (
            line.account.pk,
            line.payee.pk if line.payee is not None else None,
            debit,
            credit,
            line.fc_amount,
            line.fx_rate,
        )
        for line, debit, credit in kept
    )
    if original != given:
        raise AppError(
            "REVERSAL_NOT_MIRROR",
            "عكس القيد الافتتاحي يعكس سطوره كلها بمبالغها، لا بعضها ولا غيرها.",
        )


def _fc_fields(line: Line, account: Account, line_no: int) -> tuple[Decimal | None, Decimal | None]:
    """R36: حقلا العملة على حساب العملة الأجنبية وحده."""
    if not account.currency:
        if line.fc_amount is not None or line.fx_rate is not None:
            raise AppError(
                "FC_FIELDS_NOT_ALLOWED",
                f"السطر {line_no}: الحساب {account.code} بالعملة المحلية، فلا يحمل مبلغ عملة ولا سعراً.",
            )
        return None, None
    if line.fc_amount is None or line.fx_rate is None:
        raise AppError(
            "FC_FIELDS_REQUIRED",
            f"السطر {line_no}: الحساب {account.code} بعملة أجنبية، فيلزمه مبلغ العملة وسعر الصرف.",
        )
    fc_amount = _money(line.fc_amount, label="مبلغ العملة", line_no=line_no)
    rate = line.fx_rate
    if isinstance(rate, bool) or not isinstance(rate, Decimal | int):
        raise TypeError(f"السطر {line_no}: سعر الصرف يُمرَّر Decimal، لا {type(rate).__name__}.")
    rate = Decimal(rate)
    if not rate.is_finite() or rate <= 0 or rate != rate.quantize(_RATE_STEP):
        raise AppError(
            "FX_RATE_INVALID",
            f"السطر {line_no}: سعر الصرف أكبر من صفر وبست خانات عشرية على الأكثر.",
        )
    return fc_amount, rate.quantize(_RATE_STEP)


def _build_line(
    entry_source: str,
    fiscal_year: FiscalYear,
    account: Account,
    line: Line,
    debit: Decimal,
    credit: Decimal,
    line_no: int,
    items: dict[int, int | None],
    *,
    system: bool,
) -> JournalLine:
    # R3، واستثناء R59 للحساب المعطَّل.
    if not account.is_postable:
        raise AppError(
            "ACCOUNT_NOT_POSTABLE",
            f"السطر {line_no}: الحساب {account.code} تجميعي ولا يقبل القيود. اختر حساباً تحته.",
        )
    if not account.is_active and not system:
        raise AppError(
            "ACCOUNT_INACTIVE", f"السطر {line_no}: الحساب {account.code} معطَّل ولا يقبل القيود."
        )
    # R44، واستثناء R59.
    if account.payroll_only and entry_source != EntrySource.PAYROLL and not system:
        raise AppError(
            "ACCOUNT_PAYROLL_ONLY",
            f"السطر {line_no}: الحساب {account.code} لا يقبل سطوراً إلا من سند مرتبات.",
        )

    payee = line.payee
    original = line.reverses_line
    if original is not None:
        if entry_source != EntrySource.REVERSAL:
            raise AppError(
                "REVERSES_LINE_NOT_ALLOWED",
                f"السطر {line_no}: مرجع السطر المعكوس للقيد العكسي وحده.",
            )
        if (debit > 0) == (original.debit > 0):
            raise AppError(
                "REVERSES_LINE_SAME_SIDE",
                f"السطر {line_no}: السطر العكسي في الطرف المقابل لسطره الأصلي.",
            )
        # R59: سطر العكس يحمل مستفيد سطره الأصلي.
        if payee is not None and payee.pk != original.payee_id:
            raise AppError(
                "REVERSES_LINE_PAYEE",
                f"السطر {line_no}: السطر العكسي يحمل مستفيد سطره الأصلي.",
            )
        payee_id = original.payee_id
    else:
        payee_id = payee.pk if payee is not None else None

    if entry_source == EntrySource.CLOSING:
        # R59: سطور الإقفال بلا مستفيد، ولو كان الحساب يلزمه.
        if payee_id is not None:
            raise AppError("CLOSING_LINE_PAYEE", f"السطر {line_no}: سطر الإقفال لا يحمل مستفيداً.")
    elif account.requires_payee and payee_id is None:
        raise AppError(
            "PAYEE_REQUIRED", f"السطر {line_no}: الحساب {account.code} يلزمه مستفيد في كل سطر."
        )

    fc_amount, fx_rate = _fc_fields(line, account, line_no)

    # R49 والقسم 12.3: البند يثبت على السطر الآن.
    budget_item_id = None
    if original is not None:
        # R56: بند السطر المعكوس، ولا بند إن كان من سنة سابقة.
        if original.entry.fiscal_year_id == fiscal_year.pk:
            budget_item_id = original.budget_item_id
    elif entry_source in BUDGET_SOURCES or entry_source == EntrySource.REVERSAL:
        budget_item_id = items[account.pk]

    return JournalLine(
        line_no=line_no,
        account=account,
        debit=debit,
        credit=credit,
        description=line.description.strip(),
        payee_id=payee_id,
        fc_amount=fc_amount,
        fx_rate=fx_rate,
        budget_item_id=budget_item_id,
        reverses_line=original,
        voucher_line_id=line.voucher_line.pk if line.voucher_line is not None else None,
    )


@transaction.atomic
def post_entry(
    *,
    date: datetime.date,
    description: str,
    source: str,
    lines: Iterable[Line],
    posted_by: User,
    reverses: JournalEntry | None = None,
    voucher=None,
    adjustment: bool = False,
    year_close: bool = False,
    ip: str | None = None,
) -> JournalEntry | None:
    """يرحّل قيداً متوازناً ويعيده، أو يعيد None إن لم يكن فيه مبلغ (R53).

    - `date`: التاريخ الفعلي للحركة (R5). وقت الترحيل يُحفظ في `posted_at` ولا يحدد الفترة.
    - `voucher`: السند الذي ولّد القيد (`vouchers.Voucher`). يُكتب مع القيد ولا يُعدَّل بعده.
    - `adjustment`: القيد من سند تسوية نهاية السنة (`YEAR_END_ADJUSTMENT`)، فيُقبل في سنة
      مقفلة مبدئياً (R38). السند ومساره مسؤولية المستدعي.
    - `year_close`: القيد يولّده الإقفال (قيد باقي الاحتياط)، فيُرحَّل ولو كانت فترته مقفلة (R5).
      قيدا `CLOSING` و`FC_RECOGNITION` كذلك دائماً.

    السطر الذي لا مبلغ فيه يُسقط. قيد لم يبقَ فيه سطر لا يُنشأ ولا يستهلك رقماً.
    """
    if source not in EntrySource.values:
        raise ValueError(f"مصدر قيد غير معروف: {source}")
    if year_close and source != EntrySource.RESERVE_RELEASE:
        raise ValueError("year_close لقيد باقي الاحتياط وحده.")
    kept = _positive_lines(lines)
    if not kept:
        return None

    description = description.strip()
    if not description:
        raise AppError("ENTRY_DESCRIPTION_REQUIRED", "اكتب بيان القيد.")
    total_debit = sum((debit for _, debit, _ in kept), ZERO)
    total_credit = sum((credit for _, _, credit in kept), ZERO)
    if total_debit != total_credit:
        raise AppError(
            "ENTRY_UNBALANCED",
            "القيد غير متوازن: مجموع المدين لا يساوي مجموع الدائن.",
            details={"debit": str(total_debit), "credit": str(total_credit)},
        )
    _check_reversal(source, reverses, kept)
    # قيود الإقفال تاريخها بالقاعدة (آخر يوم، أو أول يوم من السنة الجديدة) لا بيوم إدخالها.
    if date > time.today() and source not in CLOSING_SOURCES and not year_close:
        raise AppError("ENTRY_DATE_FUTURE", "تاريخ القيد هو يوم الحركة الفعلي، فلا يكون قادماً.")
    cap = authority.require_financial_actor(posted_by)

    # من هنا تُقرأ حالة الفترة والحسابات تحت قفل الكتابة المالية، فلا تتغير قبل التثبيت.
    audit.lock()
    fiscal_year, period = _period_for(date, source, adjustment=adjustment, year_close=year_close)
    accounts = Account.objects.select_related("budget_item").in_bulk(
        {line.account.pk for line, _, _ in kept}
    )
    # خريطة موازنة السنة إن اعتُمدت، وإلا الربط الحالي (budgets.mapping).
    items = mapping.item_ids_for(accounts.values(), fiscal_year)
    # R59. وعكس القيد الافتتاحي كذلك: أصله معتمد، وحسابه قد عُطّل بعده.
    system = source in SYSTEM_SOURCES or reverses is not None
    rows = [
        _build_line(
            source,
            fiscal_year,
            accounts[line.account.pk],
            line,
            debit,
            credit,
            line_no,
            items,
            system=system,
        )
        for line_no, (line, debit, credit) in enumerate(kept, start=1)
    ]

    number = numbering.take(numbering.entry_key(fiscal_year.year))
    entry = JournalEntry.objects.create(
        fiscal_year=fiscal_year,
        period=period,
        number=number,
        date=date,
        description=description,
        source=source,
        reverses=reverses,
        voucher=voucher,
        posted_by=posted_by,
        posted_at=time.now(),
    )
    for row in rows:
        row.entry = entry
        row.date = date
    JournalLine.objects.bulk_create(rows)
    audit.record(
        action="ENTRY_POSTED",
        object_type="JournalEntry",
        object_id=entry.pk,
        after={
            "year": fiscal_year.year,
            "number": number,
            "date": date.isoformat(),
            "source": source,
            "total": str(total_debit),
            "lines": len(rows),
            "reverses": reverses.pk if reverses is not None else None,
            "voucher": voucher.pk if voucher is not None else None,
        },
        user=posted_by,
        acting_for=cap.acting_for,
        ip=ip,
    )
    hooks.entry_posted(entry, rows, posted_by, ip)
    return entry


def reverse_opening(
    entry: JournalEntry,
    *,
    description: str,
    posted_by: User,
    voucher=None,
    ip: str | None = None,
) -> JournalEntry:
    """يعكس قيداً افتتاحياً كله بتاريخه (QUESTIONS 291). القيد الصحيح يرحّله المستدعي معه.

    القيدان في معاملة المستدعي: يُرحَّلان معاً أو لا يُرحَّل منهما شيء.
    """
    rows = entry.lines.select_related("account", "payee").order_by("line_no")
    return post_entry(
        date=entry.date,
        description=description,
        source=EntrySource.OPENING,
        lines=[
            Line(
                account=row.account,
                debit=row.credit,
                credit=row.debit,
                description=row.description,
                payee=row.payee,
                fc_amount=row.fc_amount,
                fx_rate=row.fx_rate,
            )
            for row in rows
        ],
        posted_by=posted_by,
        reverses=entry,
        voucher=voucher,
        ip=ip,
    )
