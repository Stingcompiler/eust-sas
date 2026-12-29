"""العكس بعد الصرف (القسم 14.3، D26، D39): طلب، فموافقة المدير المالي ثم المراجع، فقيد عكسي.

لكل سطر حقّان مستقلان، كلٌّ مرة واحدة (R35): إعادة تصنيف، واسترداد (`RECOVERED` أو
`NOT_RECOVERED`). القيد العكسي يأخذ حسابه وبنده وسنته ومستفيده من السطر الذي يحمل المبلغ الآن
(`bearing_line`، R56)، ويُكتب بـ `post_entry()` بمصدر `REVERSAL` (R59). كشف المرتبات يُعكس لموظف
بعينه من تفاصيله المحفوظة، بما يسجّله تطبيق المرتبات في `vouchers.extensions`. وسطر الأصل الثابت
حق استرداده لكل بطاقة من بطاقاته (`registers.recovery`، D43).

ترتيب الأقفال كما في السندات: قفل الكتابة المالية، ثم صف السند، ثم سطوره. فطلبان متزامنان على
السطر نفسه ينجح أحدهما ويُرفض الآخر.
"""

import datetime
from dataclasses import dataclass, field
from decimal import Decimal

from django.db import transaction
from django.db.models import F, Q

from accounts.models import Account, AccountKind, AccountType, Payee, YearStatus
from budgets import control, mapping
from core import audit, authority, notify, time
from core.errors import AppError
from core.models import User
from core.roles import Role
from ledger import services as ledger
from ledger.models import EntrySource, JournalLine
from ledger.services import Line
from registers import recovery
from vouchers import extensions, reading, rules
from vouchers.models import (
    REVERSAL_OPEN,
    LineKind,
    Recovery,
    ReversalCase,
    ReversalLine,
    ReversalRequest,
    ReversalScope,
    ReversalStatus,
    Voucher,
    VoucherLine,
    VoucherStatus,
    VoucherType,
)

ZERO = Decimal("0.00")

# ما يُعكس: سندات المصروف. القبض والتحويل والسلفة وصرف العهدة تُصحَّح بسنداتها (القسم 14.3).
REVERSIBLE = frozenset(
    {
        VoucherType.PAYMENT,
        VoucherType.PAYROLL,
        VoucherType.CUSTODY_SETTLEMENT,
        VoucherType.BANK_CHARGE,
    }
)
RECOVERY_CASES = (ReversalCase.RECOVERED, ReversalCase.NOT_RECOVERED)
_RECOVERY_OF = {
    ReversalCase.RECOVERED: Recovery.RECOVERED,
    ReversalCase.NOT_RECOVERED: Recovery.RECEIVABLE,
}
# من يوافق عند كل حالة: المدير المالي ثم المراجع الداخلي.
_APPROVER = {
    ReversalStatus.REQUESTED: Role.FINANCE_MANAGER,
    ReversalStatus.FM_APPROVED: Role.INTERNAL_AUDITOR,
}


def _refuse(code: str, message: str, *, status: int = 409, **details) -> AppError:
    return AppError(code, message, status_code=status, details=details)


def _money(value: Decimal) -> str:
    return f"{value:,.2f}"


@dataclass(frozen=True, kw_only=True)
class Subject:
    """ما يعكسه الطلب: سطر سند بمبلغه، أو موظف في كشف مرتبات."""

    amount: Decimal
    line: VoucherLine | None = None
    unit: object | None = None
    # في استرداد سطر أصل ثابت: حصة كل بطاقة، ومجموعها `amount`.
    shares: tuple[recovery.Share, ...] = ()


@dataclass(kw_only=True)
class Plan:
    """القيد العكسي وما يتبعه على السطور، قبل ترحيله."""

    lines: list[Line] = field(default_factory=list)
    # ما يدخل النقد أو يُحمَّل ذمة، بعد ما عُكس من استقطاعات المستفيد.
    net: Decimal = ZERO
    # سطور استقطاع ودمغة تُعكس مع هذا الطلب.
    deductions: list[VoucherLine] = field(default_factory=list)
    adjustment: bool = False


# ---------- القراءة ----------


def _lines_of(voucher: Voucher):
    return voucher.lines.select_related(
        "account",
        "payee__merged_into",
        "rule__liability_account",
        "rule__expense_account",
        "bearing_line__account",
        "bearing_line__entry",
        "origin_line",
    )


def _normal(voucher: Voucher) -> list[VoucherLine]:
    return list(_lines_of(voucher).filter(kind=LineKind.NORMAL))


def visible(user: User):
    """طلبات العكس على السندات التي يراها المستخدم (R52)، وما قدّمه، وما ينتظر استلامه نقده."""
    own = Q(requested_by=user)
    if authority.reading_role(user) == Role.TREASURER:
        own |= Q(case=ReversalCase.RECOVERED)
    return ReversalRequest.objects.filter(Q(voucher__in=reading.visible(user)) | own)


def get_for(user: User, pk: int) -> ReversalRequest:
    row = (
        visible(user)
        .select_related(
            "voucher__cash_account",
            "voucher__fiscal_year",
            "target_account",
            "recovered_to_account",
            "debtor",
            "requested_by",
            "fm_approved_by",
            "auditor_approved_by",
            "received_by",
            "rejected_by",
            "journal_entry__fiscal_year",
        )
        .filter(pk=pk)
        .first()
    )
    if row is None:
        raise AppError("NOT_FOUND", "طلب العكس غير موجود.", status_code=404)
    return row


def busy(voucher: Voucher, *, exclude: ReversalRequest | None = None) -> tuple[dict, dict]:
    """السطور والموظفون الذين عليهم طلب لم ينتهِ أمره: (سطر → طلب، موظف → طلب)."""
    rows = ReversalLine.objects.filter(request__voucher=voucher, request__status__in=REVERSAL_OPEN)
    if exclude is not None:
        rows = rows.exclude(request=exclude)
    lines, units = {}, {}
    for row in rows:
        if row.voucher_line_id is not None:
            lines[row.voucher_line_id] = row.request_id
        else:
            units[row.payroll_line_id] = row.request_id
    return lines, units


def subjects_of(request: ReversalRequest) -> list[Subject]:
    rows = request.lines.select_related(
        "voucher_line__account",
        "voucher_line__payee__merged_into",
        "voucher_line__bearing_line__account",
        "voucher_line__bearing_line__entry",
        "payroll_line__employee__payee__merged_into",
    )
    shares = recovery.shares_of(request)
    return [
        Subject(
            amount=row.amount,
            line=row.voucher_line,
            unit=row.payroll_line,
            shares=shares.get(row.voucher_line_id, ()),
        )
        for row in rows
    ]


# ---------- الفحص ----------


def check_voucher(voucher: Voucher) -> None:
    if voucher.type not in REVERSIBLE:
        raise _refuse(
            "REVERSAL_TYPE_NOT_ALLOWED",
            f"{voucher.get_type_display()} لا يُعكس بطلب عكس: يُصحَّح بسند جديد أو بقيد تسوية.",
        )
    if voucher.status == VoucherStatus.REVERSED:
        raise _refuse("VOUCHER_REVERSED", "السند معكوس كله، فلا يُعكس منه شيء.")
    if voucher.status != VoucherStatus.PAID:
        raise _refuse("VOUCHER_NOT_POSTED", "العكس لسند مرحَّل. ما لم يُرحَّل يُرجَع أو يُلغى.")
    if voucher.cash_account is not None and voucher.cash_account.currency:
        raise _refuse(
            "REVERSAL_FC_NOT_SUPPORTED",
            "سند صُرف من حساب عملة أجنبية لا يُعكس بطلب عكس: فرق سعره في 21201.",
        )


def _taken(subject: Subject, lines: dict, units: dict, exclude: ReversalRequest | None):
    """الطلب الذي يحجز حق ما اختير ولم ينتهِ أمره. في استرداد أصل: على البطاقة نفسها، لا على السطر."""
    if subject.line is None:
        return units.get(subject.unit.pk)
    held = lines.get(subject.line.pk)
    if held is None or not subject.shares:
        return held
    waiting = recovery.pending([share.asset.pk for share in subject.shares], exclude=exclude)
    if waiting:
        return next(iter(waiting.values()))
    return _open_reclassify(subject.line, exclude)


def _open_reclassify(line: VoucherLine, exclude: ReversalRequest | None = None) -> int | None:
    rows = ReversalLine.objects.filter(
        voucher_line=line,
        request__status__in=REVERSAL_OPEN,
        request__case=ReversalCase.RECLASSIFY,
    )
    if exclude is not None:
        rows = rows.exclude(request=exclude)
    return rows.values_list("request_id", flat=True).first()


def _check_line(case: str, subject: Subject) -> None:
    line, amount = subject.line, subject.amount
    bearing = line.bearing_line
    where = {"line": line.pk, "line_no": line.line_no}
    if bearing is None:
        raise _refuse("LINE_NOT_TRACKED", "سطر بلا قيد يحمل مبلغه، فلا يُعكس.", **where)
    if case == ReversalCase.RECLASSIFY:
        if line.reclassified:
            raise _refuse(
                "LINE_ALREADY_RECLASSIFIED",
                f"السطر {line.line_no} أُعيد تصنيفه مرة، ولا يُعاد ثانية (R35).",
                **where,
            )
        if line.recovery != Recovery.NONE:
            raise _refuse(
                "RECLASSIFY_AFTER_RECOVERY",
                f"السطر {line.line_no} استُرد، فلا يُعاد تصنيفه بعد الاسترداد (R35).",
                **where,
            )
        if amount != line.amount:
            raise _refuse("RECLASSIFY_FULL_LINE", "إعادة التصنيف للسطر كله، لا لجزء منه.", **where)
        return
    if recovery.is_asset(line):
        # R35: الحق لكل بطاقة، فاسترداد بطاقة لا يستنفد حق غيرها في السطر.
        recovery.check(line, subject.shares, amount)
        return
    if line.recovery != Recovery.NONE:
        raise _refuse(
            "LINE_ALREADY_RECOVERED",
            f"حق الاسترداد في السطر {line.line_no} استُنفد: «{line.get_recovery_display()}» "
            "(R35). خطأ آخر يُصحَّح بسند جديد.",
            **where,
        )
    if amount <= 0 or amount > line.amount:
        raise _refuse(
            "RECOVERY_AMOUNT_INVALID",
            f"مبلغ الاسترداد في السطر {line.line_no} أكبر من صفر ولا يتجاوز {_money(line.amount)}.",
            status=400,
            **where,
        )


def _check_target(voucher: Voucher, target: Account | None, subjects: list[Subject]) -> None:
    if target is None:
        raise AppError(
            "TARGET_ACCOUNT_REQUIRED",
            "اختر الحساب الصحيح الذي يُنقل إليه المبلغ.",
            fields={"target_account": ["اختر الحساب الصحيح."]},
        )
    allowed = rules.line_rule(voucher.type)
    if not target.is_postable or not target.is_active or target.currency or not allowed(target):
        raise AppError(
            "ACCOUNT_NOT_ALLOWED",
            f"الحساب {target.code} {target.name} لا يُكتب عليه في {voucher.get_type_display()}.",
            fields={"target_account": ["حساب غير مسموح لهذا السند."]},
        )
    for subject in subjects:
        bearing = subject.line.bearing_line
        if recovery.is_asset(subject.line) != (target.kind == AccountKind.FIXED_ASSET):
            raise AppError(
                "RECLASSIFY_ASSET_KIND",
                "سطر الأصل الثابت يُعاد تصنيفه إلى حساب أصل ثابت وحده، لأن بطاقاته تتبعه. "
                "وسطر المصروف لا يصير أصلاً بلا بطاقات: يُسترد ويُعاد بسند جديد.",
                fields={"target_account": ["أصل ثابت إلى أصل ثابت، ومصروف إلى مصروف."]},
            )
        if bearing.account_id == target.pk:
            raise _refuse(
                "RECLASSIFY_SAME_ACCOUNT",
                f"السطر {subject.line.line_no} على الحساب {target.code} نفسه.",
                status=400,
            )
        if target.requires_payee and bearing.payee_id is None:
            raise _refuse(
                "PAYEE_REQUIRED",
                f"الحساب {target.code} يلزمه مستفيد، والسطر {subject.line.line_no} بلا مستفيد.",
                status=400,
            )


def _reclass_date(voucher: Voucher) -> tuple[datetime.date, bool]:
    """إعادة التصنيف داخل سنة السند الأصلي وحدها. المقفلة مبدئياً بقيد تسوية، والنهائية لا تُقبل."""
    year = voucher.fiscal_year
    if year.status == YearStatus.CLOSED:
        raise _refuse(
            "YEAR_CLOSED",
            f"السنة {year.year} مقفلة نهائياً، فلا يُعاد تصنيف سطر منها.",
        )
    today = time.today()
    return min(today, year.end_date), year.status == YearStatus.SOFT_CLOSED


def _debtor_of(subject: Subject, debtor: Payee | None) -> Payee | None:
    payee = subject.line.payee if subject.line is not None else subject.unit.employee.payee
    payee = payee.root if payee is not None else None
    return payee or debtor


def _check(
    voucher: Voucher,
    case: str,
    subjects: list[Subject],
    *,
    target: Account | None,
    cash: Account | None,
    debtor: Payee | None,
    exclude: ReversalRequest | None = None,
) -> None:
    """ما يُفحص عند الطلب، ويُعاد عند الترحيل والسطور مقفلة."""
    check_voucher(voucher)
    if not subjects:
        raise AppError(
            "REVERSAL_LINES_REQUIRED",
            "اختر ما يُعكس من السند.",
            fields={"lines": ["اختر سطراً واحداً على الأقل."]},
        )
    payroll = voucher.type == VoucherType.PAYROLL
    if payroll and case == ReversalCase.RECLASSIFY:
        raise _refuse(
            "REVERSAL_PAYROLL_RECLASSIFY",
            "كشف المرتبات يُعكس لموظف بعينه، ولا يُعاد تصنيف سطوره المجمّعة.",
        )
    lines, units = busy(voucher, exclude=exclude)
    for subject in subjects:
        taken = _taken(subject, lines, units, exclude)
        if taken is not None:
            raise _refuse(
                "REVERSAL_PENDING",
                "على ما اخترته طلب عكس لم ينتهِ أمره. يُبت فيه أولاً.",
                request=taken,
            )
        if subject.line is not None:
            _check_line(case, subject)
        elif subject.unit.recovery != Recovery.NONE:
            raise _refuse(
                "LINE_ALREADY_RECOVERED",
                f"سبق عكس مرتب {subject.unit.employee.payee.name} في هذا الكشف (R35).",
            )
    if case == ReversalCase.RECLASSIFY:
        _reclass_date(voucher)
        _check_target(voucher, target, subjects)
        return
    if case == ReversalCase.RECOVERED:
        if (
            cash is None
            or cash.kind not in rules.PAYING_KINDS
            or not cash.is_postable
            or not cash.is_active
            or cash.currency
        ):
            raise AppError(
                "CASH_ACCOUNT_REQUIRED",
                "اختر حساب البنك أو الخزينة الذي يُستلم فيه المبلغ المسترد.",
                fields={"recovered_to_account": ["حساب بنك أو خزينة بالجنيه."]},
            )
        return
    for subject in subjects:
        who = _debtor_of(subject, debtor)
        if who is None:
            raise AppError(
                "DEBTOR_REQUIRED",
                "السطر بلا مستفيد. اختر من يُحمَّل الذمة.",
                fields={"debtor": ["اختر المستلم الذي يُحمَّل الذمة."]},
            )
        if not who.is_active:
            raise AppError(
                "PAYEE_INACTIVE", f"المستفيد {who.name} معطَّل.", fields={"debtor": ["معطَّل."]}
            )


# ---------- الطلب ----------


def _locked_voucher(voucher_id: int) -> Voucher:
    voucher = (
        Voucher.objects.select_for_update(of=("self",))
        .select_related("cash_account", "fiscal_year", "journal_entry__fiscal_year", "created_by")
        .filter(pk=voucher_id)
        .first()
    )
    if voucher is None:
        raise AppError("NOT_FOUND", "السند غير موجود.", status_code=404)
    return voucher


def _audit_view(request: ReversalRequest) -> dict:
    return {
        "voucher": request.voucher_id,
        "case": request.case,
        "scope": request.scope,
        "status": request.status,
        "version": request.version,
        "reason": request.reason,
        "target_account": request.target_account.code if request.target_account_id else None,
        "recovered_to_account": request.recovered_to_account.code
        if request.recovered_to_account_id
        else None,
        "debtor": request.debtor_id,
        "entry_date": request.entry_date.isoformat() if request.entry_date else None,
        "lines": [
            {
                "line": row.voucher_line_id,
                "employee": row.payroll_line_id,
                "amount": f"{row.amount:.2f}",
            }
            for row in request.lines.all()
        ],
        "assets": [
            {"asset": row.asset_id, "kind": row.kind, "amount": f"{row.amount:.2f}"}
            for row in request.asset_recoveries.all()
        ],
    }


def _record(
    action: str, request: ReversalRequest, actor: User, cap, ip, *, before=None, extra=None
):
    after = _audit_view(request)
    if extra:
        after.update(extra)
    audit.record(
        action=action,
        object_type="ReversalRequest",
        object_id=request.pk,
        before=before,
        after=after,
        user=actor,
        acting_for=cap.acting_for,
        ip=ip,
    )


def _title(request: ReversalRequest) -> str:
    voucher = request.voucher
    return f"{request.get_case_display()} في {voucher.get_type_display()} رقم {voucher.number}"


def _link(request: ReversalRequest) -> str:
    return f"/reversals/view/?id={request.pk}"


def _asset_subject(line: VoucherLine, shares: tuple[recovery.Share, ...]) -> Subject:
    return Subject(amount=sum((s.amount for s in shares), ZERO), line=line, shares=shares)


def _resolve(
    voucher: Voucher, case: str, scope: str, rows: list[dict], units: list[int]
) -> list[Subject]:
    """سطور الطلب من حقوله. `WHOLE`: كل سطور السند، أو كل موظفي الكشف، كاملة."""
    handler = extensions.reversal_handler(voucher)
    if handler is not None:
        people = {unit.pk: unit for unit in handler.units(voucher)}
        if scope == ReversalScope.WHOLE:
            chosen = list(people.values())
        else:
            missing = [pk for pk in units if pk not in people]
            if missing:
                raise AppError(
                    "REVERSAL_LINE_INVALID",
                    "في الطلب موظف ليس في هذا الكشف.",
                    fields={"employees": ["موظف ليس في الكشف."]},
                )
            chosen = [people[pk] for pk in dict.fromkeys(units)]
        return [Subject(amount=handler.amount_of(unit), unit=unit) for unit in chosen]
    lines = {line.pk: line for line in _normal(voucher)}
    recovering = case in RECOVERY_CASES
    if scope == ReversalScope.WHOLE:
        return [
            _asset_subject(line, recovery.whole(line))
            if recovering and recovery.is_asset(line)
            else Subject(amount=line.amount, line=line)
            for line in lines.values()
        ]
    found, seen = [], set()
    for row in rows:
        line = lines.get(row["line"])
        if line is None or line.pk in seen:
            raise AppError(
                "REVERSAL_LINE_INVALID",
                "في الطلب سطر ليس من سطور هذا السند، أو مكرر.",
                fields={"lines": ["سطر ليس من سطور السند."]},
            )
        seen.add(line.pk)
        if recovering and recovery.is_asset(line):
            # لا مبلغ يُكتب على سطر الأصل: مبلغه مجموع حصص بطاقاته (القسم 14.3).
            found.append(_asset_subject(line, recovery.resolve(line, row.get("assets") or [])))
            continue
        if row.get("assets"):
            raise AppError(
                "ASSET_CARDS_NOT_ALLOWED",
                "البطاقات لاسترداد سطر على أصل ثابت وحده.",
                fields={"lines": ["بطاقات على سطر ليس أصلاً ثابتاً."]},
            )
        amount = row.get("amount")
        found.append(Subject(amount=line.amount if amount is None else amount, line=line))
    return found


@transaction.atomic
def request_reversal(actor: User, voucher_id: int, data: dict, *, ip: str | None = None):
    """يطلبه مُعدّ السند أو محاسب بدوره، بسبب مكتوب (القسم 14.3)."""
    audit.lock()
    voucher = _locked_voucher(voucher_id)
    # مُعدّ السند، أو محاسب بدوره ولو لم يُعدّه هو.
    cap = authority.require_role(actor, *rules.PREPARERS.get(voucher.type, ()))
    check_voucher(voucher)
    reason = " ".join((data.get("reason") or "").split())
    if len(reason) < 5:
        raise AppError(
            "REVERSAL_REASON_REQUIRED",
            "اكتب سبب العكس.",
            fields={"reason": ["اكتب سبب العكس."]},
        )
    case, scope = data["case"], data["scope"]
    subjects = _resolve(voucher, case, scope, data.get("lines") or [], data.get("employees") or [])
    target = cash = debtor = None
    if case == ReversalCase.RECLASSIFY:
        target = Account.objects.filter(pk=data.get("target_account")).first()
    elif case == ReversalCase.RECOVERED:
        cash = Account.objects.filter(pk=data.get("recovered_to_account")).first()
    elif data.get("debtor"):
        debtor = Payee.objects.select_related("merged_into").filter(pk=data["debtor"]).first()
        debtor = debtor.root if debtor is not None else None
    _check(voucher, case, subjects, target=target, cash=cash, debtor=debtor)
    request = ReversalRequest.objects.create(
        voucher=voucher,
        scope=scope,
        case=case,
        reason=reason,
        target_account=target,
        recovered_to_account=cash,
        debtor=debtor if case == ReversalCase.NOT_RECOVERED else None,
        requested_by=actor,
    )
    ReversalLine.objects.bulk_create(
        ReversalLine(
            request=request,
            voucher_line=subject.line,
            payroll_line=subject.unit,
            amount=subject.amount,
        )
        for subject in subjects
    )
    for subject in subjects:
        recovery.store(request, subject.line, subject.shares)
    _record("REVERSAL_REQUESTED", request, actor, cap, ip)
    notify.send_to_roles(
        [Role.FINANCE_MANAGER],
        kind="REVERSAL_REQUESTED",
        title=f"طلب عكس ينتظر موافقتك: {_title(request)}",
        body=reason,
        link=_link(request),
    )
    return request


# ---------- القيد العكسي ----------


def _prior_year_account() -> Account:
    return Account.objects.get(code=rules.PRIOR_YEAR_RECOVERY)


def credit_account(original: JournalLine, fiscal_year) -> Account:
    """R56: دائن العكس حساب السطر الحامل. ومن سنة سابقة، ما كان سيقع على مصروف يقع على 41204."""
    account = original.account
    if original.entry.fiscal_year_id != fiscal_year.pk and account.type == AccountType.EXPENSE:
        return _prior_year_account()
    return account


def _reclassify_plan(request: ReversalRequest, subjects: list[Subject], fiscal_year) -> Plan:
    """مدين الحساب الصحيح، دائن حساب السطر الحامل وبنده. لا أثر على النقد ولا الدمغة."""
    target = request.target_account
    plan = Plan()
    effects: dict[int, Decimal] = {}
    to_item = mapping.item_ids_for([target], fiscal_year)[target.pk]
    text = f"إعادة تصنيف: {request.reason}"
    for subject in subjects:
        line, bearing = subject.line, subject.line.bearing_line
        plan.lines.append(
            Line(
                account=target,
                debit=line.amount,
                description=text,
                payee=Payee.objects.get(pk=bearing.payee_id) if bearing.payee_id else None,
                voucher_line=line,
            )
        )
        plan.lines.append(
            Line(
                account=bearing.account,
                credit=line.amount,
                description=text,
                reverses_line=bearing,
                voucher_line=line,
            )
        )
        from_item = bearing.budget_item_id
        if to_item != from_item:
            if to_item is not None:
                effects[to_item] = effects.get(to_item, ZERO) + line.amount
            if from_item is not None:
                effects[from_item] = effects.get(from_item, ZERO) - line.amount
    # R47: بين حسابين على البند نفسه الأثر صفر وتمر ولو استُنفد السقف. بين بندين يُفحص المستقبِل.
    effects = {item: amount for item, amount in effects.items() if amount}
    overruns = control.check(fiscal_year, effects) if effects else []
    if overruns:
        raise control.exceeded(overruns)
    return plan


def _fully(line: VoucherLine, taken: dict[int, Decimal]) -> bool:
    """السطر مسترد كاملاً بعد هذا الطلب: لا يبقى منه شيء قائماً."""
    if line.pk in taken:
        # سطر الأصل يُسترد ببطاقاته على طلبات، فيُضم ما سبق إلى ما في هذا الطلب.
        return line.recovered_amount + taken[line.pk] == line.amount
    return line.recovery != Recovery.NONE and line.recovered_amount == line.amount


def _due_deductions(voucher: Voucher, taken: dict[int, Decimal]) -> list[VoucherLine]:
    """ما يُعكس من استقطاع ودمغة مع هذا الطلب (القسم 14.3، الأثر عند العكس الجزئي)."""
    rows = list(_lines_of(voucher))
    normal = [row for row in rows if row.kind == LineKind.NORMAL]
    everything = all(_fully(row, taken) for row in normal)
    due = []
    for row in rows:
        if row.kind == LineKind.NORMAL or row.recovery != Recovery.NONE:
            continue
        if row.payee_id is None:
            # دمغة مشتركة للسند: مع آخر سطر، بشرط ألا يبقى سطر قائم.
            if everything:
                due.append(row)
            continue
        owner = row.payee.root.pk
        own = [n for n in normal if n.payee_id is not None and n.payee.root.pk == owner]
        if own and all(_fully(n, taken) for n in own):
            due.append(row)
    return due


def _credits(subject: Subject, bearing: JournalLine, fiscal_year) -> list[tuple[Account, Decimal]]:
    """دائن سطر الاسترداد: حساب السطر الحامل، ولسطر الأصل جدول القسم 14.3 بحسب بطاقاته."""
    if not subject.shares:
        return [(credit_account(bearing, fiscal_year), subject.amount)]
    return recovery.credits(
        subject.shares,
        bearing.account,
        _prior_year_account(),
        same_year=_same_year(bearing, fiscal_year),
    )


def _same_year(bearing: JournalLine, fiscal_year) -> bool:
    return bearing.entry.fiscal_year_id == fiscal_year.pk


def _recovery_plan(
    request: ReversalRequest, voucher: Voucher, subjects: list[Subject], fiscal_year
) -> Plan:
    """قيد معاكس لأثر السطور باستقطاعاتها، دائنه حساب السطر الحامل وبنده."""
    plan = Plan()
    text = f"عكس: {request.reason}"
    taken = {subject.line.pk: subject.amount for subject in subjects}
    # ما يُسترد من كل مستلم، ليُحمَّل ذمته إن لم يُسترد.
    owed: dict[int | None, Decimal] = {}
    people: dict[int | None, Payee | None] = {}
    for subject in subjects:
        bearing = subject.line.bearing_line
        for account, amount in _credits(subject, bearing, fiscal_year):
            plan.lines.append(
                Line(
                    account=account,
                    credit=amount,
                    description=text,
                    reverses_line=bearing,
                    voucher_line=subject.line,
                )
            )
        who = _debtor_of(subject, request.debtor)
        key = who.pk if who is not None else None
        people[key] = who
        owed[key] = owed.get(key, ZERO) + subject.amount
    first = next(iter(owed))
    originals = {
        (row.voucher_line_id, row.debit > 0): row
        for row in voucher.journal_entry.lines.select_related("account", "entry").filter(
            voucher_line__isnull=False
        )
    }
    for row in _due_deductions(voucher, taken):
        plan.deductions.append(row)
        liability = originals[(row.pk, False)]
        expense = originals.get((row.pk, True))
        if expense is not None:
            # ما تحملته الكلية: يعود مصروفه، ويسقط التزامه. لا أثر على النقد.
            plan.lines.append(
                Line(
                    account=credit_account(expense, fiscal_year),
                    credit=row.amount,
                    description=text,
                    reverses_line=expense,
                    voucher_line=row,
                )
            )
            plan.lines.append(
                Line(
                    account=liability.account,
                    debit=row.amount,
                    description=text,
                    reverses_line=liability,
                )
            )
            continue
        # ما استُقطع من المستفيد لم يستلمه: يسقط التزامه، وينقص ما يُسترد منه.
        plan.lines.append(
            Line(
                account=liability.account,
                debit=row.amount,
                description=text,
                reverses_line=liability,
                voucher_line=row,
            )
        )
        key = row.payee.root.pk if row.payee_id is not None else first
        key = key if key in owed else first
        owed[key] -= row.amount
    if any(amount < 0 for amount in owed.values()):
        raise _refuse(
            "REVERSAL_NET_NEGATIVE",
            "الاستقطاع المعكوس مع هذه السطور أكبر مما يُسترد منها. اعكس سطور المستفيد معاً.",
        )
    _settle(plan, request, owed, people, text)
    return plan


def _settle(plan: Plan, request: ReversalRequest, owed: dict, people: dict, text: str) -> None:
    """مدين القيد: النقد المستلم، أو 11303 باسم كل مستلم."""
    plan.net = sum(owed.values(), ZERO)
    if request.case == ReversalCase.RECOVERED:
        plan.lines.append(
            Line(account=request.recovered_to_account, debit=plan.net, description=text)
        )
        return
    receivable = Account.objects.get(code=rules.RECEIVABLE_ERRORS)
    for key, amount in owed.items():
        plan.lines.append(
            Line(account=receivable, debit=amount, description=text, payee=people[key])
        )


def _payroll_plan(
    request: ReversalRequest, voucher: Voucher, subjects, fiscal_year, handler
) -> Plan:
    plan = Plan()
    text = f"عكس: {request.reason}"
    built = handler.build(voucher, [subject.unit for subject in subjects], fiscal_year, text)
    plan.lines.extend(built.lines)
    owed = {payee.pk: amount for payee, amount in built.nets}
    people = {payee.pk: payee for payee, _ in built.nets}
    _settle(plan, request, owed, people, text)
    return plan


def _apply_lines(
    request: ReversalRequest, subjects: list[Subject], plan: Plan, entry, *, actor: User, cap, ip
) -> None:
    posted = list(entry.lines.all())
    if request.case == ReversalCase.RECLASSIFY:
        for subject in subjects:
            carrying = next(
                row for row in posted if row.voucher_line_id == subject.line.pk and row.debit
            )
            VoucherLine.objects.filter(pk=subject.line.pk).update(
                bearing_line=carrying, reclassified=True
            )
            if recovery.is_asset(subject.line):
                recovery.move(subject.line, request.target_account)
        return
    state = _RECOVERY_OF[request.case]
    for subject in subjects:
        # غير الأصل يُسترد مرة، فما سبقها صفر. سطر الأصل يتراكم فيه ما استُرد ببطاقاته.
        VoucherLine.objects.filter(pk=subject.line.pk).update(
            recovery=state, recovered_amount=F("recovered_amount") + subject.amount
        )
        if subject.shares:
            recovery.apply(
                request,
                subject.shares,
                entry,
                same_year=_same_year(subject.line.bearing_line, entry.fiscal_year),
                actor=actor,
                acting_for=cap.acting_for,
                date=entry.date,
                ip=ip,
            )
    for row in plan.deductions:
        VoucherLine.objects.filter(pk=row.pk).update(recovery=state, recovered_amount=row.amount)


def _everything_recovered(voucher: Voucher, handler) -> bool:
    if handler is not None:
        return handler.all_reversed(voucher)
    return all(
        line.recovery != Recovery.NONE and line.recovered_amount == line.amount
        for line in voucher.lines.filter(kind=LineKind.NORMAL)
    )


def _post(
    request: ReversalRequest,
    voucher: Voucher,
    actor: User,
    cap,
    *,
    date: datetime.date,
    ip: str | None,
) -> None:
    """القيد العكسي وأثره على السطور في معاملة واحدة، والسطور مقفلة (R35)."""
    subjects = subjects_of(request)
    line_ids = [subject.line.pk for subject in subjects if subject.line is not None]
    # يُقفل السطر عند الترحيل، ثم تُقرأ حالته من جديد.
    list(VoucherLine.objects.select_for_update(of=("self",)).filter(pk__in=line_ids))
    recovery.lock([share for subject in subjects for share in subject.shares])
    handler = extensions.reversal_handler(voucher)
    if handler is not None:
        handler.lock(voucher, [subject.unit for subject in subjects])
    subjects = subjects_of(request)
    _check(
        voucher,
        request.case,
        subjects,
        target=request.target_account,
        cash=request.recovered_to_account,
        debtor=request.debtor,
        exclude=request,
    )
    adjustment = False
    if request.case == ReversalCase.RECLASSIFY:
        date, adjustment = _reclass_date(voucher)
    if date > time.today():
        raise AppError("DATE_FUTURE", "تاريخ القيد العكسي هو يوم حركته، فلا يكون قادماً.")
    if date < voucher.effective_date:
        raise AppError(
            "REVERSAL_DATE_BEFORE_VOUCHER",
            "تاريخ القيد العكسي لا يسبق تاريخ السند الذي يعكسه.",
            fields={"received_on": ["يسبق تاريخ السند."]},
        )
    fiscal_year = control.year_of(date)
    if fiscal_year is None:
        raise AppError("PERIOD_NOT_FOUND", "لا سنة مالية في النظام تضم هذا التاريخ.")
    if request.case == ReversalCase.RECLASSIFY:
        plan = _reclassify_plan(request, subjects, fiscal_year)
    elif handler is not None:
        plan = _payroll_plan(request, voucher, subjects, fiscal_year, handler)
    else:
        plan = _recovery_plan(request, voucher, subjects, fiscal_year)
    entry = ledger.post_entry(
        date=date,
        description=f"{_title(request)}: {request.reason}",
        source=EntrySource.REVERSAL,
        lines=plan.lines,
        posted_by=actor,
        reverses=voucher.journal_entry,
        voucher=voucher,
        adjustment=adjustment,
        ip=ip,
    )
    if entry is None:
        raise AppError("REVERSAL_EMPTY", "الطلب بلا مبلغ، فلا يُرحَّل.")
    if handler is not None:
        handler.apply(voucher, [subject.unit for subject in subjects], _RECOVERY_OF[request.case])
    else:
        _apply_lines(request, subjects, plan, entry, actor=actor, cap=cap, ip=ip)
    if request.case in RECOVERY_CASES and _everything_recovered(voucher, handler):
        # ما استُردت كل سطوره كاملة يصير معكوساً. غيره يبقى مرحَّلاً وتُعلَّم سطوره.
        voucher.status = VoucherStatus.REVERSED
        voucher.save(update_fields=["status", "updated_at"])
    request.status = ReversalStatus.POSTED
    request.journal_entry = entry
    request.entry_date = date
    request.posted_at = time.now()
    request.net_amount = plan.net
    request.version += 1
    request.save()
    _record(
        "REVERSAL_POSTED",
        request,
        actor,
        cap,
        ip,
        extra={"entry": entry.number, "year": entry.fiscal_year.year, "net": f"{plan.net:.2f}"},
    )
    notify.send(
        [request.requested_by],
        kind="REVERSAL_POSTED",
        title=f"رُحّل قيد العكس: {_title(request)}",
        link=_link(request),
    )


# ---------- المسار ----------


def _locked(request_id: int) -> tuple[ReversalRequest, Voucher]:
    """قفل السند أولاً ثم الطلب: الترتيب نفسه في كل إجراء."""
    voucher_id = (
        ReversalRequest.objects.filter(pk=request_id).values_list("voucher_id", flat=True).first()
    )
    if voucher_id is None:
        raise AppError("NOT_FOUND", "طلب العكس غير موجود.", status_code=404)
    voucher = _locked_voucher(voucher_id)
    request = (
        ReversalRequest.objects.select_for_update(of=("self",))
        .select_related("target_account", "recovered_to_account", "debtor", "requested_by")
        .get(pk=request_id)
    )
    request.voucher = voucher
    return request, voucher


def _expect(request: ReversalRequest, version: int | None, statuses) -> None:
    if version is not None and request.version != version:
        raise AppError(
            "REVERSAL_CHANGED",
            "تغيّر الطلب منذ فتحته. أعد قراءته ثم نفّذ الإجراء.",
            status_code=409,
            details={"version": request.version},
        )
    if request.status not in statuses:
        raise AppError(
            "REVERSAL_STATE",
            f"الطلب في حالة «{request.get_status_display()}»، وهذا الإجراء لا يُنفَّذ فيها.",
            status_code=409,
            details={"status": request.status},
        )


def _not_requester(request: ReversalRequest, actor: User) -> None:
    """R35: من قدّم الطلب لا يوافق عليه."""
    if request.requested_by_id == actor.pk:
        raise AppError(
            "SEGREGATION_VIOLATION",
            "قدّمتَ هذا الطلب، فلا توافق عليه. يوافق عليه غيرك (R35).",
            status_code=403,
        )


@transaction.atomic
def approve(actor: User, request_id: int, *, version: int | None = None, ip: str | None = None):
    """موافقة المدير المالي ثم المراجع الداخلي. بعد المراجع يُرحَّل ما لا ينتظر نقداً."""
    audit.lock()
    request, voucher = _locked(request_id)
    _expect(request, version, tuple(_APPROVER))
    cap = authority.require_role(actor, _APPROVER[request.status])
    _not_requester(request, actor)
    before = _audit_view(request)
    now = time.now()
    if request.status == ReversalStatus.REQUESTED:
        request.status = ReversalStatus.FM_APPROVED
        request.fm_approved_by, request.fm_approved_at = actor, now
        request.version += 1
        request.save()
        _record("REVERSAL_FM_APPROVED", request, actor, cap, ip, before=before)
        notify.send_to_roles(
            [Role.INTERNAL_AUDITOR],
            kind="REVERSAL_REQUESTED",
            title=f"طلب عكس ينتظر موافقتك: {_title(request)}",
            body=request.reason,
            link=_link(request),
        )
        return request
    request.status = ReversalStatus.AUDITOR_APPROVED
    request.auditor_approved_by, request.auditor_approved_at = actor, now
    request.version += 1
    request.save()
    _record("REVERSAL_AUDITOR_APPROVED", request, actor, cap, ip, before=before)
    if request.case == ReversalCase.RECOVERED:
        # يُرحَّل عند تأكيد أمين الخزينة استلام النقد، بتاريخ الاستلام.
        notify.send_to_roles(
            [Role.TREASURER],
            kind="REVERSAL_AWAITING_CASH",
            title=f"أكّد استلام المبلغ المسترد: {_title(request)}",
            body=request.reason,
            link=_link(request),
        )
        return request
    _post(request, voucher, actor, cap, date=time.today(), ip=ip)
    return request


@transaction.atomic
def receive(
    actor: User,
    request_id: int,
    *,
    version: int | None = None,
    received_on: datetime.date | None = None,
    ip: str | None = None,
):
    """أمين الخزينة يؤكد استلام النقد المسترد في حسابه، فيُرحَّل القيد بتاريخ الاستلام."""
    audit.lock()
    request, voucher = _locked(request_id)
    _expect(request, version, (ReversalStatus.AUDITOR_APPROVED,))
    if request.case != ReversalCase.RECOVERED:
        raise _refuse("REVERSAL_NOT_CASH", "هذا الطلب لا ينتظر استلام نقد.")
    cap = authority.require_role(actor, Role.TREASURER)
    _not_requester(request, actor)
    request.received_by = actor
    _post(request, voucher, actor, cap, date=received_on or time.today(), ip=ip)
    return request


@transaction.atomic
def reject(
    actor: User,
    request_id: int,
    *,
    reason: str,
    version: int | None = None,
    ip: str | None = None,
):
    """يرفضه من يقف عنده، أو يسحبه مقدّمه قبل أن يُرحَّل. فيتحرر حق سطوره."""
    audit.lock()
    request, _ = _locked(request_id)
    _expect(request, version, REVERSAL_OPEN)
    reason = " ".join(reason.split())
    if len(reason) < 5:
        raise AppError(
            "REJECTION_REASON_REQUIRED", "اكتب سبب الرفض.", fields={"reason": ["اكتب السبب."]}
        )
    if request.requested_by_id == actor.pk:
        cap = authority.capacity(actor)
    elif request.status == ReversalStatus.FM_APPROVED:
        cap = authority.require_role(actor, Role.INTERNAL_AUDITOR)
    else:
        # عند المدير المالي، أو طلب استرداد اعتُمد ولم يصل نقده.
        cap = authority.require_role(actor, Role.FINANCE_MANAGER)
    before = _audit_view(request)
    request.status = ReversalStatus.REJECTED
    request.rejected_by, request.rejection_reason = actor, reason
    request.version += 1
    request.save()
    _record("REVERSAL_REJECTED", request, actor, cap, ip, before=before)
    if request.requested_by_id != actor.pk:
        notify.send(
            [request.requested_by],
            kind="REVERSAL_REJECTED",
            title=f"رُفض طلب العكس: {_title(request)}",
            body=reason,
            link=_link(request),
        )
    return request


# ---------- ما يستطيعه المستخدم ----------


def can_request(user: User, voucher: Voucher) -> bool:
    """يطلب العكس مُعدّ السند أو محاسب بدوره، لسند مرحَّل من نوع يُعكس."""
    if voucher.type not in REVERSIBLE or voucher.status != VoucherStatus.PAID:
        return False
    if voucher.cash_account is not None and voucher.cash_account.currency:
        return False
    return authority.capacity(user).role in rules.PREPARERS[voucher.type]


def voucher_for(user: User, voucher_id: int) -> Voucher:
    """السند الذي يُطلب عكسه: ما يراه المستخدم، أو سند مرحَّل يُعدّ نوعه بدوره (القسم 14.3).

    ما لا يُعكس نوعه لا يُفتح لزميل مُعدّه: لا طلب يحتاجه (السؤال 290).
    """
    voucher = (
        Voucher.objects.select_related("cash_account", "created_by", "fiscal_year")
        .filter(pk=voucher_id)
        .first()
    )
    if voucher is not None and not reading.can_read(user, voucher):
        role = authority.capacity(user).role
        posted = voucher.status in (VoucherStatus.PAID, VoucherStatus.REVERSED)
        asks = voucher.type in REVERSIBLE and role in rules.PREPARERS[voucher.type]
        if not (posted and asks):
            voucher = None
    if voucher is None:
        raise AppError("NOT_FOUND", "السند غير موجود.", status_code=404)
    return voucher


def target_accounts(voucher: Voucher) -> list[Account]:
    """الحسابات التي يُعاد تصنيف سطر المصروف إليها: ما تقبله سطور هذا النوع، عدا الأصول الثابتة."""
    allowed = rules.line_rule(voucher.type)
    rows = Account.objects.filter(is_postable=True, is_active=True, currency="").order_by("code")
    return [a for a in rows if a.kind != AccountKind.FIXED_ASSET and allowed(a)]


def asset_accounts(voucher: Voucher) -> list[Account]:
    """الحسابات التي يُعاد تصنيف سطر الأصل إليها: أصول ثابتة مثله، وبطاقاته تتبعه."""
    allowed = rules.line_rule(voucher.type)
    rows = Account.objects.filter(
        is_postable=True, is_active=True, kind=AccountKind.FIXED_ASSET
    ).order_by("code")
    return [a for a in rows if allowed(a)]


def cash_accounts() -> list[Account]:
    """حسابات البنوك والخزائن بالجنيه التي يُستلم فيها المسترد."""
    return list(
        Account.objects.filter(
            is_postable=True, is_active=True, kind__in=rules.PAYING_KINDS, currency=""
        ).order_by("code")
    )


def options(user: User, voucher: Voucher) -> dict:
    """ما يُعكس من السند الآن: حق كل سطر أو موظف، وما عليه من طلب لم ينتهِ."""
    allowed = can_request(user, voucher)
    reason = ""
    try:
        check_voucher(voucher)
    except AppError as error:
        reason = error.message
    handler = extensions.reversal_handler(voucher)
    busy_lines, busy_units = busy(voucher)
    lines, employees = [], []
    if handler is not None:
        for unit in handler.units(voucher):
            free = unit.recovery == Recovery.NONE and unit.pk not in busy_units
            employees.append(
                {
                    "id": unit.pk,
                    "payee": {"id": unit.employee.payee_id, "name": unit.employee.payee.name},
                    "gross": handler.amount_of(unit),
                    "net": unit.net,
                    "recovery": unit.recovery,
                    "pending_request": busy_units.get(unit.pk),
                    "can_recover": free,
                }
            )
    else:
        for line in _normal(voucher):
            bearing = line.bearing_line
            asset = recovery.is_asset(line)
            open_request = busy_lines.get(line.pk)
            free = bearing is not None and open_request is None
            untouched = line.recovery == Recovery.NONE
            cards = []
            if asset:
                cards = recovery.options(line, blocked=_open_reclassify(line) is not None)
            lines.append(
                {
                    "id": line.pk,
                    "line_no": line.line_no,
                    "account": _ref(bearing.account if bearing is not None else line.account),
                    "payee": {"id": line.payee_id, "name": line.payee.name}
                    if line.payee_id
                    else None,
                    "description": line.description,
                    "amount": line.amount,
                    "recovery": line.recovery,
                    "recovered_amount": line.recovered_amount,
                    "reclassified": line.reclassified,
                    "pending_request": open_request,
                    "can_reclassify": free and untouched and not line.reclassified,
                    "can_recover": any(card["can_return"] or card["can_reduce"] for card in cards)
                    if asset
                    else free and untouched,
                    "is_asset": asset,
                    "assets": cards,
                }
            )
    payroll = handler is not None
    has_assets = any(line["is_asset"] for line in lines)
    return {
        "can_request": allowed and not reason,
        "blocked_reason": reason,
        "cases": [
            {"value": value, "label": label}
            for value, label in ReversalCase.choices
            if not (payroll and value == ReversalCase.RECLASSIFY)
        ],
        "lines": lines,
        "employees": employees,
        "target_accounts": [] if payroll else [_ref(a) for a in target_accounts(voucher)],
        "asset_accounts": [_ref(a) for a in asset_accounts(voucher)] if has_assets else [],
        "cash_accounts": [_ref(a) for a in cash_accounts()],
    }


def _ref(account: Account) -> dict:
    return {"id": account.pk, "code": account.code, "name": account.name}


def _user(user: User | None) -> str | None:
    return user.full_name if user is not None else None


def detail(user: User, request: ReversalRequest) -> dict:
    from vouchers import present

    voucher = request.voucher
    entry = request.journal_entry
    rows = []
    for subject in subjects_of(request):
        line, unit = subject.line, subject.unit
        payee = line.payee if line is not None else unit.employee.payee
        bearing = line.bearing_line if line is not None else None
        rows.append(
            {
                "voucher_line": line.pk if line is not None else None,
                "line_no": line.line_no if line is not None else None,
                "employee": unit.pk if unit is not None else None,
                "account": _ref(bearing.account if bearing is not None else line.account)
                if line is not None
                else None,
                "payee": {"id": payee.pk, "name": payee.name} if payee is not None else None,
                "description": line.description if line is not None else "",
                "line_amount": line.amount if line is not None else subject.amount,
                "amount": subject.amount,
                "assets": recovery.share_rows(subject.shares),
            }
        )
    return {
        "id": request.pk,
        "version": request.version,
        "voucher": {
            "id": voucher.pk,
            "type": voucher.type,
            "type_label": voucher.get_type_display(),
            "number": voucher.number,
            "year": voucher.fiscal_year.year if voucher.fiscal_year_id else None,
            "description": voucher.description,
            "status": voucher.status,
            "status_label": voucher.get_status_display(),
        },
        "scope": request.scope,
        "scope_label": request.get_scope_display(),
        "case": request.case,
        "case_label": request.get_case_display(),
        "status": request.status,
        "status_label": request.get_status_display(),
        "reason": request.reason,
        "target_account": _ref(request.target_account) if request.target_account_id else None,
        "recovered_to_account": _ref(request.recovered_to_account)
        if request.recovered_to_account_id
        else None,
        "debtor": {"id": request.debtor_id, "name": request.debtor.name}
        if request.debtor_id
        else None,
        "amount": sum((row["amount"] for row in rows), ZERO),
        # ما دخل النقد أو حُمّل ذمة، بعد ما عُكس من استقطاع. فارغ حتى الترحيل.
        "net_amount": request.net_amount if request.status == ReversalStatus.POSTED else None,
        "entry_date": request.entry_date,
        "requested_by": request.requested_by.full_name,
        "requested_by_id": request.requested_by_id,
        "requested_at": request.created_at,
        "fm_approved_by": _user(request.fm_approved_by),
        "fm_approved_at": request.fm_approved_at,
        "auditor_approved_by": _user(request.auditor_approved_by),
        "auditor_approved_at": request.auditor_approved_at,
        "received_by": _user(request.received_by),
        "rejected_by": _user(request.rejected_by),
        "rejection_reason": request.rejection_reason,
        "posted_at": request.posted_at,
        "lines": rows,
        "entry": present.posted_entry(entry) if entry is not None else None,
        "actions": actions_for(user, request),
    }


def actions_for(user: User, request: ReversalRequest) -> list[str]:
    role = authority.capacity(user).role
    mine = request.requested_by_id == user.pk
    found = []
    if request.status in _APPROVER and role == _APPROVER[request.status] and not mine:
        found += ["APPROVE", "REJECT"]
    if request.status == ReversalStatus.AUDITOR_APPROVED:
        if request.case == ReversalCase.RECOVERED and role == Role.TREASURER and not mine:
            found.append("RECEIVE")
        if role == Role.FINANCE_MANAGER and not mine:
            found.append("REJECT")
    if mine and request.status in REVERSAL_OPEN:
        found.append("WITHDRAW")
    return found


def inbox(user: User):
    """طلبات العكس التي تقف عند المستخدم بدوره."""
    role = authority.capacity(user).role
    waiting = Q(pk__in=[])
    if role == Role.FINANCE_MANAGER:
        waiting = Q(status=ReversalStatus.REQUESTED)
    elif role == Role.INTERNAL_AUDITOR:
        waiting = Q(status=ReversalStatus.FM_APPROVED)
    elif role == Role.TREASURER:
        waiting = Q(status=ReversalStatus.AUDITOR_APPROVED, case=ReversalCase.RECOVERED)
    return visible(user).filter(waiting).exclude(requested_by=user)
