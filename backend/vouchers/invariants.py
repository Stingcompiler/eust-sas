"""I2 لسلاسل السندات وأوامر الدفع، و I8 و I9 و I10 (القسم 22.1، R61).

يقرأ الجداول كما هي: غايته أن يكشف ما تسلل رغم الكود والقيود.
"""

from decimal import Decimal

from django.db import connections
from django.db.models import Q, Sum

from accounts.models import Account, AccountKind, Payee
from budgets.models import (
    Budget,
    BudgetAccountMap,
    BudgetItem,
    BudgetStatus,
    Commitment,
    CommitmentKind,
    CommitmentStatus,
)
from core.invariants import Violation, invariant
from ledger import balances
from ledger.invariants import entry_numbers_contiguous
from ledger.models import EntrySource, JournalLine
from registers import recovery
from vouchers import numbering, rules
from vouchers.models import (
    Recovery,
    ReversalCase,
    ReversalLine,
    ReversalStatus,
    VoucherLine,
    VoucherVersion,
)

ZERO = Decimal("0.00")

_VOUCHER_SERIES = """
SELECT v.type, y.year, COUNT(*), MIN(v.number), MAX(v.number), COUNT(DISTINCT v.number)
FROM vouchers_voucher v JOIN accounts_fiscalyear y ON y.id = v.fiscal_year_id
WHERE v.number IS NOT NULL
GROUP BY v.type, y.year ORDER BY v.type, y.year
"""
_ORDER_SERIES = """
SELECT payment_order_year, COUNT(*), MIN(payment_order_no), MAX(payment_order_no),
       COUNT(DISTINCT payment_order_no)
FROM vouchers_voucher WHERE payment_order_no IS NOT NULL
GROUP BY payment_order_year ORDER BY payment_order_year
"""

# I8: حسابات يلزمها مستفيد ورصيده عليها لا يخالف طبيعتها. حسابات العهدة بنوعها (المرحلة 8).
NATURAL_PAYEE_ACCOUNTS = ("21102", "11301", "11303")


def _check_series(found, sequences, seen, key, label, count, lowest, highest, distinct) -> None:
    seen.add(key)
    if distinct != count:
        found.append(Violation("I2", key, f"رقم مكرر في {label}."))
    if lowest != 1 or highest != distinct:
        found.append(Violation("I2", key, f"فجوة في أرقام {label}: ليست متصلة من 1."))
    if sequences.get(key) != highest:
        found.append(
            Violation(
                "I2",
                key,
                f"السلسلة تقف عند {sequences.get(key, 0)}، وآخر رقم في {label} {highest}.",
            )
        )


@invariant("I2")
def numbers_contiguous(using: str) -> list[Violation]:
    """كل سلسلة ترقيم في كل سنة متصلة: القيود، وكل نوع سند، وأوامر الدفع."""
    found = entry_numbers_contiguous(using)
    with connections[using].cursor() as cursor:
        cursor.execute(
            "SELECT key, last_value FROM ledger_sequence WHERE key NOT LIKE %s", ["JE-%"]
        )
        sequences = dict(cursor.fetchall())
        seen: set[str] = set()
        cursor.execute(_VOUCHER_SERIES)
        for kind, year, count, lowest, highest, distinct in cursor.fetchall():
            key = numbering.voucher_key(kind, year)
            label = f"سندات {kind} لسنة {year}"
            _check_series(found, sequences, seen, key, label, count, lowest, highest, distinct)
        cursor.execute(_ORDER_SERIES)
        for year, count, lowest, highest, distinct in cursor.fetchall():
            key = numbering.order_key(year)
            label = f"أوامر الدفع لسنة {year}"
            _check_series(found, sequences, seen, key, label, count, lowest, highest, distinct)
    for key, last_value in sorted(sequences.items()):
        if key not in seen and last_value != 0:
            found.append(Violation("I2", key, f"السلسلة تقف عند {last_value} ولا سند فيها."))
    return found


@invariant("I8")
def payee_balances_natural(using: str) -> list[Violation]:
    """لا رصيد مدين لمستفيد في 21102، ولا دائن في 11301 أو 11303 أو حساب عهدة.

    في نهاية كل يوم لا في آخر رصيد وحده: ذمة حُصّلت بتاريخ يسبق نشوءها رصيدها اليوم سليم
    ورصيد يوم تحصيلها مخالف.
    """
    found = []
    accounts = Account.objects.using(using).filter(is_postable=True)
    accounts = accounts.filter(code__in=NATURAL_PAYEE_ACCOUNTS) | accounts.filter(
        kind=AccountKind.CUSTODY
    )
    for account in accounts.order_by("code"):
        wrong = balances.payee_lows(account, using=using)
        names = dict(Payee.objects.using(using).filter(pk__in=wrong).values_list("pk", "name"))
        for payee_id, (date, amount) in sorted(wrong.items()):
            found.append(
                Violation(
                    "I8",
                    f"Payee#{payee_id}@{account.code}",
                    f"رصيد {names.get(payee_id, payee_id)} على الحساب {account.code} يخالف "
                    f"طبيعته بمبلغ {-amount} في نهاية يوم {date.strftime('%d/%m/%Y')}.",
                )
            )
    return found


@invariant("I5")
def post_fact_holds_match_what_was_sent(using: str) -> list[Violation]:
    """حجز ما خرج ماله يساوي أثر النسخة التي أُرسلت على بنود موازنة سنته المعتمدة (R57).

    يكمّل فحص I5 في الموازنة: ذاك يعدّ الحجوزات، وهذا يقارن مبالغها بمصدرها. حجز ينتظر موازنة
    سنته يُوزَّع عند اعتمادها، فلا يُقارن قبلها.
    """
    held: dict[tuple[int, int, int], dict[int, Decimal]] = {}
    rows = Commitment.objects.using(using).filter(
        kind=CommitmentKind.POST_FACT, status=CommitmentStatus.ACTIVE
    )
    for row in rows:
        key = (row.voucher_id, row.version, row.fiscal_year_id)
        held.setdefault(key, {})[row.item_id] = row.amount
    found = []
    for (voucher_id, version, year_id), amounts in sorted(held.items()):
        budget_id = (
            Budget.objects.using(using)
            .filter(fiscal_year_id=year_id, status=BudgetStatus.APPROVED)
            .values_list("pk", flat=True)
            .first()
        )
        if budget_id is None:
            continue
        snapshot = (
            VoucherVersion.objects.using(using)
            .filter(voucher_id=voucher_id, version=version)
            .values_list("snapshot", flat=True)
            .first()
        )
        net: dict[int, Decimal] = {}
        for line in (snapshot or {}).get("entry") or []:
            account_id = line["account"]["id"]
            moved = Decimal(line["debit"]) - Decimal(line["credit"])
            net[account_id] = net.get(account_id, ZERO) + moved
        item_of = dict(
            BudgetAccountMap.objects.using(using)
            .filter(budget_id=budget_id, account_id__in=net)
            .values_list("account_id", "item_id")
        )
        sent: dict[int, Decimal] = {}
        for account_id, moved in net.items():
            if account_id in item_of:
                item_id = item_of[account_id]
                sent[item_id] = sent.get(item_id, ZERO) + moved
        sent = {item_id: amount for item_id, amount in sent.items() if amount > 0}
        if sent == amounts:
            continue
        codes = dict(
            BudgetItem.objects.using(using)
            .filter(pk__in={*sent, *amounts})
            .values_list("pk", "code")
        )
        differs = "، ".join(
            f"البند {codes[item_id]}: الحجز {amounts.get(item_id, ZERO):,.2f} "
            f"وما أُرسل {sent.get(item_id, ZERO):,.2f}"
            for item_id in sorted({*sent, *amounts}, key=codes.get)
            if sent.get(item_id) != amounts.get(item_id)
        )
        found.append(
            Violation(
                "I5",
                f"Voucher#{voucher_id}",
                f"حجز النسخة {version} لا يساوي أثر ما أُرسل. {differs}.",
            )
        )
    return found


@invariant("I9")
def fc_zero_means_book_zero(using: str) -> list[Violation]:
    """حساب عملة أجنبية رصيده بالعملة صفر رصيده الدفتري صفر (القسم 13.2).

    يُفحص في نهاية كل يوم تحرّك فيه الحساب: خروج أُرّخ قبل قبض لاحق وحُسب سعره عليه يترك يومه
    بعملة صفر ودفتري غير صفر، ولو بدا آخر الرصيد سليماً. يُذكر أول يوم انكسر فيه.
    """
    found = []
    for account in Account.objects.using(using).exclude(currency="").filter(is_postable=True):
        days = (
            JournalLine.objects.using(using)
            .filter(account=account)
            .values("date")
            .annotate(
                debits=Sum("debit"),
                credits=Sum("credit"),
                incoming=Sum("fc_amount", filter=Q(debit__gt=0)),
                outgoing=Sum("fc_amount", filter=Q(credit__gt=0)),
            )
            .order_by("date")
        )
        foreign = book = ZERO
        for day in days:
            foreign += (day["incoming"] or ZERO) - (day["outgoing"] or ZERO)
            book += (day["debits"] or ZERO) - (day["credits"] or ZERO)
            if not foreign and book:
                found.append(
                    Violation(
                        "I9",
                        f"Account#{account.code}",
                        f"رصيد الحساب {account.code} بالعملة صفر في {day['date']:%d/%m/%Y} "
                        f"ورصيده الدفتري {book}.",
                    )
                )
                break
    return found


def _reversal_lines(using: str) -> dict[int, list[tuple]]:
    """سطور القيود العكسية المربوطة بسطور السندات: سطر السند → [(سطر القيد، حالة طلبه)]."""
    rows = (
        JournalLine.objects.using(using)
        .filter(entry__source=EntrySource.REVERSAL, voucher_line__isnull=False)
        .select_related("account", "entry__reversal_request")
        .order_by("entry_id", "line_no")
    )
    found: dict[int, list[tuple]] = {}
    for row in rows:
        request = getattr(row.entry, "reversal_request", None)
        found.setdefault(row.voucher_line_id, []).append((row, request.case if request else None))
    return found


@invariant("I10")
def recovery_chains_hold(using: str) -> list[Violation]:
    """سلسلة كل سطر: ما استُرد منه يساوي `recovered_amount`، وإعادة تصنيفه متصلة (R35، R56).

    يُفحص على سطور القيود المربوطة بالسطر لا على رصيد حساب، فيصح للاسترداد على 41204 وبعد
    الإقفال. وفي كشف المرتبات على مستوى الموظف.
    """
    found = []
    linked = _reversal_lines(using)
    lines = (
        VoucherLine.objects.using(using)
        .filter(Q(origin_line__isnull=False) | Q(pk__in=list(linked)))
        .select_related("origin_line", "voucher")
    )
    for line in lines:
        subject = f"VoucherLine#{line.pk}"
        origin = line.origin_line
        if origin is None:
            found.append(Violation("I10", subject, "سطر قيد عكسي مربوط بسطر بلا قيد أصلي."))
            continue
        carried_on_debit = origin.debit > 0
        recovered = ZERO
        reclass_debits, reclass_credits = [], []
        for row, case in linked.get(line.pk, []):
            if case is None:
                found.append(
                    Violation("I10", subject, f"سطر قيد عكسي ({row.pk}) بلا طلب عكس مرحَّل.")
                )
            elif case == ReversalCase.RECLASSIFY:
                (reclass_debits if row.debit else reclass_credits).append(row)
            else:
                amount = row.credit if carried_on_debit else row.debit
                recovered += amount
                if not amount:
                    found.append(Violation("I10", subject, "سطر استرداد في طرف السطر الذي يعكسه."))
                if row.reverses_line_id != line.bearing_line_id:
                    found.append(
                        Violation("I10", subject, "سطر استرداد لا يعكس السطر الحامل للمبلغ.")
                    )
        if recovered != line.recovered_amount:
            found.append(
                Violation(
                    "I10",
                    subject,
                    f"مجموع سطور الاسترداد {recovered}، والمسجَّل على السطر {line.recovered_amount}.",
                )
            )
        if recovered > line.amount:
            found.append(
                Violation("I10", subject, f"استُرد {recovered} من سطر مبلغه {line.amount}.")
            )
        # سلسلة إعادة التصنيف: دائنها الحامل السابق، وآخر مدين فيها الحامل الحالي.
        if len(reclass_debits) != len(reclass_credits) or len(reclass_debits) > 1:
            found.append(Violation("I10", subject, "سلسلة إعادة التصنيف مقطوعة أو مكررة."))
            continue
        if bool(reclass_debits) != line.reclassified:
            found.append(Violation("I10", subject, "علامة إعادة التصنيف لا توافق قيودها."))
            continue
        if reclass_debits:
            if reclass_credits[0].reverses_line_id != line.origin_line_id:
                found.append(
                    Violation("I10", subject, "دائن إعادة التصنيف ليس السطر الحامل السابق.")
                )
            if line.bearing_line_id != reclass_debits[0].pk:
                found.append(
                    Violation("I10", subject, "السطر الحامل ليس آخر مدين في إعادة التصنيف.")
                )
        elif line.bearing_line_id != line.origin_line_id:
            found.append(Violation("I10", subject, "السطر الحامل تغيّر بلا إعادة تصنيف."))
    # سطر استرداد على 41204 لا يحمل بنداً.
    carrying = JournalLine.objects.using(using).filter(
        entry__source=EntrySource.REVERSAL,
        account__code=rules.PRIOR_YEAR_RECOVERY,
        budget_item__isnull=False,
    )
    for row in carrying:
        found.append(
            Violation(
                "I10",
                f"JournalLine#{row.pk}",
                f"سطر استرداد على {rules.PRIOR_YEAR_RECOVERY} يحمل بنداً.",
            )
        )
    found += _recovery_rights(using)
    found += recovery.violations(using)
    return found


def _recovery_rights(using: str) -> list[Violation]:
    """R35: حق الاسترداد مرة واحدة لكل سطر ولكل موظف، وحالته توافق طلبه المرحَّل.

    سطر الأصل الثابت حقّه لكل بطاقة، ويُفحص في `registers.recovery.violations`.
    """
    from payroll.models import PayrollLine

    found = []
    posted = ReversalLine.objects.using(using).filter(
        request__status=ReversalStatus.POSTED,
        request__case__in=(ReversalCase.RECOVERED, ReversalCase.NOT_RECOVERED),
    )
    by_card = recovery.asset_lines(using)
    seen_lines: dict[int, int] = {}
    seen_people: dict[int, int] = {}
    for row in posted:
        if row.voucher_line_id in by_card:
            continue
        if row.voucher_line_id is not None:
            seen_lines[row.voucher_line_id] = seen_lines.get(row.voucher_line_id, 0) + 1
        else:
            seen_people[row.payroll_line_id] = seen_people.get(row.payroll_line_id, 0) + 1
    for line_id, count in sorted(seen_lines.items()):
        if count > 1:
            found.append(Violation("I10", f"VoucherLine#{line_id}", "استُرد السطر أكثر من مرة."))
    for unit_id, count in sorted(seen_people.items()):
        if count > 1:
            found.append(Violation("I10", f"PayrollLine#{unit_id}", "عُكس مرتب الموظف أكثر من مرة."))
    marked = set(
        PayrollLine.objects.using(using)
        .exclude(recovery=Recovery.NONE)
        .values_list("pk", flat=True)
    )
    for unit_id in sorted(marked ^ set(seen_people)):
        found.append(
            Violation(
                "I10",
                f"PayrollLine#{unit_id}",
                "حالة عكس الموظف في الكشف لا توافق طلبات العكس المرحَّلة.",
            )
        )
    return found
