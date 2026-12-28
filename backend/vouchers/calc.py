"""حسبة السند: المجاميع، صافي كل مستفيد، تكلفة الكلية، والقيد الذي سيُرحَّل (القسم 8.4).

دالة واحدة للمعاينة وللترحيل (R64): ما تعرضه الواجهة قبل الإرسال هو ما يُرحَّل، ما لم تتغير
قاعدة بينهما، وحينها يُطبَّق D36.
"""

import datetime
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal

from accounts.models import Account, AccountKind, Payee
from deductions.models import Calc
from ledger import balances
from vouchers import extensions, ports
from vouchers.drafts import ZERO, Draft
from vouchers.models import LineKind, VoucherLine, VoucherType


@dataclass(frozen=True, kw_only=True)
class EntryLine:
    account: Account
    debit: Decimal = ZERO
    credit: Decimal = ZERO
    description: str = ""
    payee: Payee | None = None
    fc_amount: Decimal | None = None
    fx_rate: Decimal | None = None
    voucher_line: VoucherLine | None = None
    # ترتيب السطر المولَّد في `Computation.generated`، ليُربط بسطره المحفوظ عند الترحيل.
    generated: int | None = None


@dataclass(frozen=True, kw_only=True)
class PayeeNet:
    payee: Payee | None
    gross: Decimal
    deductions: Decimal

    @property
    def net(self) -> Decimal:
        return self.gross - self.deductions


@dataclass(frozen=True, kw_only=True)
class LineNet:
    """نصيب سطر السند من استقطاعات مستفيده، وصافيه."""

    line_no: int
    amount: Decimal
    deductions: Decimal

    @property
    def net(self) -> Decimal:
        return self.amount - self.deductions


_RATE = Decimal("0.000001")
FC_REVENUE = "41203"


@dataclass(frozen=True, kw_only=True)
class FcMove:
    """حركة السند على حساب العملة (القسم 13.2). `book` و`exit_rate` لما يخرج من الحساب وحده."""

    currency: str
    fc_amount: Decimal
    fx_rate: Decimal
    # قيمة = fc × سعر اليوم.
    value: Decimal
    # دفتري = fc × سعر الخروج، وسعر الخروج = الرصيد الدفتري ÷ الرصيد بالعملة لحظة الحسبة.
    exit_rate: Decimal | None = None
    book: Decimal | None = None

    @property
    def difference(self) -> Decimal | None:
        """قيمة − دفتري: إلى 21201، دائناً إن كان موجباً ومديناً إن كان سالباً (R36)."""
        return self.value - self.book if self.book is not None else None


def exit_rate(held: Decimal, book_balance: Decimal) -> Decimal | None:
    """سعر الخروج = الرصيد الدفتري ÷ الرصيد بالعملة (القسم 13.1). بلا رصيد عملة لا سعر."""
    if held <= 0:
        return None
    return max((book_balance / held).quantize(_RATE, rounding=ROUND_HALF_UP), _RATE)


def fc_leaving(
    cash: Account,
    fc_amount: Decimal,
    rate: Decimal,
    value: Decimal,
    *,
    as_of: datetime.date | None = None,
) -> FcMove:
    """ما يخرج من حساب العملة بسعر خروجه. إخراج الرصيد كله يُخرج رصيده الدفتري كله (I9).

    `as_of`: يوم القيد. السعر يُحسب على رصيد ذلك اليوم، فما قُبض بعده يبقى بسعره، ورصيد آخر
    السنة يصير كما كان لو سُجّل الخروج في يومه (R37). يستوي فيه سند أُدخل متأخراً (القسم 8.5)
    وسند عادي سُجّل صرفه بعد يومه.
    """
    held = balances.fc_balance(cash, as_of=as_of)
    book_balance = balances.balance(cash, as_of=as_of)
    if held <= 0 or fc_amount <= 0:
        # لا رصيد يُحسب منه سعر خروج: الفحص يرفض السند، والمعاينة تعرض قيمته بسعر اليوم.
        exit_rate, book = rate, value
    elif fc_amount >= held:
        exit_rate, book = book_balance / held, book_balance
    else:
        exit_rate = book_balance / held
        book = (fc_amount * book_balance / held).quantize(ZERO, rounding=ROUND_HALF_UP)
    exit_rate = max(exit_rate.quantize(_RATE, rounding=ROUND_HALF_UP), _RATE)
    return FcMove(
        currency=cash.currency,
        fc_amount=fc_amount,
        fx_rate=rate,
        value=value,
        exit_rate=exit_rate,
        book=max(book, ZERO),
    )


def _holding() -> Account:
    return Account.objects.get(kind=AccountKind.FC_HOLDING, is_postable=True)


def _fc_entry(
    draft: Draft, lines, generated, gross: Decimal, deductions: Decimal, on_date: datetime.date
):
    """قيد سند يحرّك حساب عملة أجنبية (القسم 13.2). لا فرق سعر على إيراد ولا مصروف (R36)."""
    cash, rate = draft.cash_account, draft.fx_rate
    fc_total = draft.fc_total
    text = draft.description
    if draft.type == VoucherType.RECEIPT:
        move = FcMove(currency=cash.currency, fc_amount=fc_total, fx_rate=rate, value=gross)
        entry = [
            EntryLine(account=cash, debit=gross, description=text, fc_amount=fc_total, fx_rate=rate)
        ]
        entry.extend(_credit_line(draft, line) for line in lines)
        return entry, move
    move = fc_leaving(cash, fc_total, rate, gross - deductions, as_of=on_date)
    holding = _holding()
    paying = draft.type == VoucherType.PAYMENT
    entry = [_debit_line(draft, line) for line in lines]
    entry.extend(
        EntryLine(account=g.debit_account, debit=g.amount, description=g.description, generated=no)
        for no, g in enumerate(generated)
        if g.debit_account is not None
    )
    difference = move.difference
    if paying:
        entry.append(EntryLine(account=holding, debit=gross, description=text))
    if difference < 0:
        entry.append(EntryLine(account=holding, debit=-difference, description="فرق سعر الخروج"))
    entry.append(
        EntryLine(
            account=cash,
            credit=move.book,
            description=text,
            fc_amount=fc_total,
            fx_rate=move.exit_rate,
        )
    )
    if difference > 0:
        entry.append(EntryLine(account=holding, credit=difference, description="فرق سعر الخروج"))
    if paying:
        # المصروف بالعملة يقابله إيراد مساوٍ في السنة نفسها.
        entry.append(
            EntryLine(account=Account.objects.get(code=FC_REVENUE), credit=gross, description=text)
        )
    entry.extend(
        EntryLine(
            account=g.credit_account,
            credit=g.amount,
            description=g.description,
            payee=g.payee.root if g.payee is not None else None,
            generated=no,
        )
        for no, g in enumerate(generated)
    )
    return entry, move


@dataclass(frozen=True, kw_only=True)
class Computation:
    gross_total: Decimal
    deductions_total: Decimal
    college_cost: Decimal
    currency: str
    payees: tuple[PayeeNet, ...]
    lines: tuple[LineNet, ...]
    generated: tuple[ports.Generated, ...]
    entry: tuple[EntryLine, ...]
    budget: tuple[dict, ...] = field(default=())
    distribution: tuple[dict, ...] = field(default=())
    # تفصيل حسبة أضافها `vouchers.extensions` (سطور كشف المرتبات بموظفيها).
    detail: object | None = None
    # سند على حساب عملة أجنبية: مبلغ العملة وسعر اليوم، وسعر الخروج وقيمته الدفترية (القسم 13).
    fc: FcMove | None = None

    @property
    def net_total(self) -> Decimal:
        return self.gross_total - self.deductions_total


def _debit_line(draft: Draft, line) -> EntryLine:
    return EntryLine(
        account=line.account,
        debit=line.amount,
        description=line.description or draft.description,
        payee=line.root_payee,
        voucher_line=line.source,
    )


def _credit_line(draft: Draft, line) -> EntryLine:
    return EntryLine(
        account=line.account,
        credit=line.amount,
        description=line.description or draft.description,
        payee=line.root_payee,
        voucher_line=line.source,
    )


def _custody_lines(draft: Draft, settled: Decimal) -> list[EntryLine]:
    """مدين حساب النقد بما أُعيد، ودائن عهدة الأمين بكل ما سُوّي."""
    rows = []
    if draft.cash_returned and draft.cash_account is not None:
        rows.append(
            EntryLine(
                account=draft.cash_account,
                debit=draft.cash_returned,
                description=draft.description,
            )
        )
    if draft.custodian is not None and settled:
        rows.append(
            EntryLine(
                account=draft.custodian.account,
                credit=settled,
                description=draft.description,
                payee=draft.custodian.payee.root,
            )
        )
    return rows


def _journal_entry(draft: Draft) -> tuple[EntryLine, ...]:
    return tuple(
        EntryLine(
            account=line.account,
            debit=line.debit,
            credit=line.credit,
            description=line.description or draft.description,
            payee=line.root_payee,
            fc_amount=line.fc_amount,
            fx_rate=line.fx_rate,
            voucher_line=line.source,
        )
        for line in draft.lines
        if line.debit or line.credit
    )


def _payee_nets(lines, generated) -> tuple[PayeeNet, ...]:
    gross: dict[int | None, Decimal] = {}
    people: dict[int | None, Payee | None] = {}
    for line in lines:
        payee = line.root_payee
        key = payee.pk if payee is not None else None
        people[key] = payee
        gross[key] = gross.get(key, ZERO) + line.amount
    withheld: dict[int | None, Decimal] = {}
    for item in generated:
        if item.kind != LineKind.DEDUCTION:
            continue
        key = item.payee.root.pk if item.payee is not None else None
        withheld[key] = withheld.get(key, ZERO) + item.amount
    return tuple(
        PayeeNet(payee=people[key], gross=gross[key], deductions=withheld.get(key, ZERO))
        for key in sorted(gross, key=lambda k: (k is None, k or 0))
    )


def _share(item: ports.Generated, amounts: dict[int, Decimal]) -> dict[int, Decimal]:
    """يوزّع استقطاعاً على السطور التي حُسب عليها، ومجموع الأنصبة هو مبلغه تماماً.

    النسبة بقدر كل سطر وفرق التقريب على الأخير. والمبلغ الثابت على أول سطر يتسع له.
    """
    numbers = [no for no in item.covers if no in amounts]
    if not numbers:
        return {}
    shares = {}
    left = item.amount
    if item.rule.calc == Calc.FIXED:
        for no in numbers:
            shares[no] = min(left, amounts[no])
            left -= shares[no]
    else:
        base = sum((amounts[no] for no in numbers), ZERO)
        for no in numbers:
            part = (item.amount * amounts[no] / base).quantize(ZERO, rounding=ROUND_HALF_UP)
            shares[no] = min(part, left)
            left -= shares[no]
    shares[numbers[-1]] += left
    return shares


def _line_nets(draft: Draft, generated) -> tuple[LineNet, ...]:
    amounts = {no: line.amount for no, line in enumerate(draft.lines, start=1) if line.amount}
    taken: dict[int, Decimal] = {}
    for item in generated:
        if item.kind == LineKind.DEDUCTION:
            for no, share in _share(item, amounts).items():
                taken[no] = taken.get(no, ZERO) + share
    return tuple(
        LineNet(line_no=no, amount=amount, deductions=taken.get(no, ZERO))
        for no, amount in amounts.items()
    )


def compute(
    draft: Draft,
    *,
    on_date: datetime.date,
    generated: list[ports.Generated] | None = None,
) -> Computation:
    """حسبة السند بقواعد `on_date`، أو بسطوره المولَّدة المحفوظة `generated` لما انتهى أمره."""
    extended = extensions.compute(draft, on_date, generated is not None)
    if extended is not None:
        return extended
    currency = draft.cash_account.currency if draft.cash_account is not None else ""
    if draft.is_journal:
        entry = _journal_entry(draft)
        total = sum((line.debit for line in entry), ZERO)
        return Computation(
            gross_total=total,
            deductions_total=ZERO,
            college_cost=total,
            currency=currency,
            payees=(),
            lines=(),
            generated=(),
            entry=entry,
            budget=tuple(ports.budget_positions(draft, entry, on_date)),
            distribution=tuple(ports.budget_distribution(draft, entry, on_date)),
        )

    lines = [line for line in draft.lines if line.amount]
    gross = sum((line.amount for line in lines), ZERO)
    if generated is None:
        generated = ports.deduction_lines(draft, on_date)
    generated = tuple(generated)
    deductions = sum((g.amount for g in generated if g.kind == LineKind.DEDUCTION), ZERO)
    borne = sum((g.amount for g in generated if g.kind != LineKind.DEDUCTION), ZERO)

    entry: list[EntryLine] = []
    cash = draft.cash_account
    settling = draft.type == VoucherType.CUSTODY_SETTLEMENT
    move = None
    if settling:
        # ما أعاده الأمين نقداً من عهدته يُسوّى مع مصروفاته (القسم 8.4).
        gross += draft.cash_returned
    if draft.is_fc and draft.fx_rate:
        entry, move = _fc_entry(draft, lines, generated, gross, deductions, on_date)
    elif draft.type == VoucherType.RECEIPT:
        # القسم 8.4: مدين حساب القبض، دائن حسابات السطور.
        if cash is not None and gross:
            entry.append(EntryLine(account=cash, debit=gross, description=draft.description))
        entry.extend(_credit_line(draft, line) for line in lines)
    else:
        # الصرف والتحويل: مدين حسابات السطور وما تتحمله الكلية، دائن النقد بالصافي والالتزامات.
        entry.extend(_debit_line(draft, line) for line in lines)
        entry.extend(
            EntryLine(
                account=g.debit_account, debit=g.amount, description=g.description, generated=no
            )
            for no, g in enumerate(generated)
            if g.debit_account is not None
        )
        if settling:
            entry.extend(_custody_lines(draft, gross))
        elif cash is not None and gross - deductions:
            entry.append(
                EntryLine(account=cash, credit=gross - deductions, description=draft.description)
            )
        entry.extend(
            EntryLine(
                account=g.credit_account,
                credit=g.amount,
                description=g.description,
                payee=g.payee.root if g.payee is not None else None,
                generated=no,
            )
            for no, g in enumerate(generated)
        )

    return Computation(
        gross_total=gross,
        deductions_total=deductions,
        college_cost=gross + borne,
        currency=currency,
        # التسوية لا تصرف لمستفيد: مالها خرج من العهدة.
        payees=() if settling else _payee_nets(lines, generated),
        lines=_line_nets(draft, generated),
        generated=generated,
        entry=tuple(entry),
        budget=tuple(ports.budget_positions(draft, entry, on_date)),
        distribution=tuple(ports.budget_distribution(draft, entry, on_date)),
        fc=move,
    )
