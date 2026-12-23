"""ضبط قواعد الاستقطاع لحامل SET_DEDUCTION_RULES (القسم 4.6، D18).

التغيير نسخة جديدة بتاريخ سريان تُنهي سابقتها في اليوم الذي قبله. ما صُرف لا تتغير حسبته: تاريخ
السريان بعد آخر سند مرحَّل من الأنواع التي تنطبق عليها القاعدة. ما يتغير القيمة والتفعيل وحدهما:
من يتحمل، وعلى ماذا تنطبق، وحساباتها مقررة في D19 إلى D21.
"""

import datetime
from decimal import Decimal

from django.db import transaction
from django.db.models import Max, Q

from core import audit, authority, time
from core.errors import AppError
from core.models import FinancialPolicy, User
from core.roles import Permission
from deductions.models import Calc, DeductionRule, Target, TaxBracket
from deductions.rule_seed import ORDER, STAMP_ADVANCE
from vouchers.models import POSTED, WAITING, LineKind, Voucher, VoucherType

_ONE_DAY = datetime.timedelta(days=1)
# نوع السند الذي تدخله القاعدة. ما عدا هذه أهداف سطور سند الصرف بـ `payment_class`.
_TYPE_OF = {
    Target.PAYROLL: VoucherType.PAYROLL,
    Target.CUSTODY_SETTLEMENT: VoucherType.CUSTODY_SETTLEMENT,
    Target.ADVANCE: VoucherType.ADVANCE,
}


def _invalid(field: str, message: str, code: str = "VALIDATION_ERROR") -> AppError:
    return AppError(code, message, fields={field: [message]})


def _snapshot(rule: DeductionRule) -> dict:
    return {
        "code": rule.code,
        "is_active": rule.is_active,
        "effective_from": rule.effective_from.isoformat() if rule.effective_from else None,
        "effective_to": rule.effective_to.isoformat() if rule.effective_to else None,
        "rate": str(rule.rate.normalize()) if rule.rate is not None else None,
        "amount": f"{rule.amount:.2f}" if rule.amount is not None else None,
        "brackets": [
            {
                "from": f"{row.from_amount:.2f}",
                "to": f"{row.to_amount:.2f}" if row.to_amount is not None else None,
                "rate": str(row.rate.normalize()),
                "fixed": f"{row.fixed_amount:.2f}",
            }
            for row in rule.brackets.all()
        ],
    }


def _record(action: str, rule: DeductionRule, actor: User, cap, ip, *, before=None, after=None):
    audit.record(
        action=action,
        object_type="DeductionRule",
        object_id=rule.pk,
        before=before,
        after=after,
        user=actor,
        acting_for=cap.acting_for,
        ip=ip,
    )


def _authorize(actor: User):
    authority.require_financial_actor(actor)
    return authority.require_permission(actor, Permission.SET_DEDUCTION_RULES)


def _versions(code: str) -> list[DeductionRule]:
    """نسخ القاعدة من الأقدم. القفل المالي مأخوذ، فلا يُصرف سند والقاعدة تتغير."""
    return list(DeductionRule.objects.filter(code=code).prefetch_related("brackets"))


# ---------- السندات التي تمسها القاعدة ----------


def _touched(rule: DeductionRule) -> Q:
    """سندات الأنواع التي تنطبق عليها القاعدة."""
    kinds = [_TYPE_OF.get(target, VoucherType.PAYMENT) for target in rule.applies_to]
    return Q(type__in=kinds)


def last_posted(rule: DeductionRule) -> datetime.date | None:
    """تاريخ آخر سند مرحَّل حُسب أو كان يُحسب بهذه القاعدة. لا نسخة تسري فيه ولا قبله."""
    rows = Voucher.objects.filter(_touched(rule), status__in=POSTED)
    return rows.aggregate(last=Max("effective_date"))["last"]


def waiting_vouchers(rule: DeductionRule) -> int:
    """سندات في مسارها الآن تُعاد حسبتها عند صرفها بالنسخة السارية يومها (R26، D36)."""
    rows = Voucher.objects.filter(_touched(rule), status__in=WAITING)
    classes = [target for target in rule.applies_to if target not in _TYPE_OF]
    if classes:
        rows = rows.filter(
            lines__kind=LineKind.NORMAL, lines__account__payment_class__in=classes
        ).distinct()
    return rows.count()


# ---------- النسخ ----------


def _check_brackets(rows: list[dict]) -> list[dict]:
    """شرائح متصلة تصاعدية: كل شريحة تبدأ حيث تنتهي سابقتها، والأخيرة بلا حد أعلى."""
    rows = sorted(rows, key=lambda row: row["from_amount"])
    for no, row in enumerate(rows, start=1):
        last = no == len(rows)
        if last != (row["to_amount"] is None):
            message = (
                "الشريحة الأخيرة بلا حد أعلى، لتشمل كل ما فوقها."
                if last
                else f"الشريحة {no} يلزمها حد أعلى: بعدها شريحة أخرى."
            )
            raise _invalid("brackets", message, "BRACKETS_INVALID")
        if not last and row["to_amount"] <= row["from_amount"]:
            raise _invalid(
                "brackets",
                f"الشريحة {no}: حدها الأعلى يلزم أن يزيد على بدايتها.",
                "BRACKETS_INVALID",
            )
        if not last and rows[no]["from_amount"] != row["to_amount"]:
            raise _invalid(
                "brackets",
                f"الشريحة {no + 1} تبدأ حيث تنتهي الشريحة {no}، بلا فجوة ولا تداخل.",
                "BRACKETS_INVALID",
            )
    return rows


def _values(
    rule: DeductionRule,
    *,
    is_active: bool,
    rate: Decimal | None,
    amount: Decimal | None,
    brackets: list[dict] | None,
) -> tuple[dict, list[dict]]:
    """قيمة النسخة بحسب طريقة حساب قاعدتها، ولا قيمة لطريقة غيرها."""
    if rule.calc != Calc.PERCENT and rate is not None:
        raise _invalid("rate", "هذه القاعدة لا تُحسب بنسبة.")
    if rule.calc != Calc.FIXED and amount is not None:
        raise _invalid("amount", "هذه القاعدة لا تُحسب بمبلغ ثابت.")
    if rule.calc != Calc.BRACKETS and brackets:
        raise _invalid("brackets", "هذه القاعدة لا تُحسب بشرائح.")
    if rule.calc == Calc.PERCENT and (rate is None or not 0 < rate <= 100):
        raise _invalid("rate", "اكتب النسبة رقماً أكبر من صفر ولا يزيد على 100.")
    if rule.calc == Calc.FIXED and (amount is None or amount <= 0):
        raise _invalid("amount", "اكتب مبلغاً أكبر من صفر. لإيقاف القاعدة عطّلها.")
    rows = _check_brackets(brackets or []) if rule.calc == Calc.BRACKETS else []
    if rule.calc == Calc.BRACKETS and is_active and not rows:
        raise _invalid("brackets", "أدخل الشرائح قبل تفعيل القاعدة.", "BRACKETS_REQUIRED")
    return {"rate": rate, "amount": amount, "is_active": is_active}, rows


def _same(rule: DeductionRule, values: dict, rows: list[dict]) -> bool:
    if any(getattr(rule, name) != value for name, value in values.items()):
        return False
    fields = ("from_amount", "to_amount", "rate", "fixed_amount")
    current = [tuple(getattr(row, name) for name in fields) for row in rule.brackets.all()]
    return current == [tuple(row[name] for name in fields) for row in rows]


@transaction.atomic
def revise(
    actor: User,
    code: str,
    *,
    based_on: int,
    effective_from: datetime.date,
    is_active: bool,
    rate: Decimal | None = None,
    amount: Decimal | None = None,
    brackets: list[dict] | None = None,
    ip: str | None = None,
) -> DeductionRule:
    cap = _authorize(actor)
    audit.lock()
    versions = _versions(code)
    if not versions:
        raise AppError("NOT_FOUND", "قاعدة الاستقطاع غير موجودة.", status_code=404)
    latest = versions[-1]
    if latest.pk != based_on:
        raise AppError(
            "RULE_CHANGED",
            "تغيّرت القاعدة بعد فتحها. راجع نسختها الأخيرة ثم أعد التعديل.",
            status_code=409,
        )
    if code == STAMP_ADVANCE and not is_active:
        raise _invalid(
            "is_active",
            "دمغة السلفة تُفعَّل وتُوقف من السياسة المالية، لا من القاعدة.",
            "RULE_FOLLOWS_POLICY",
        )
    values, rows = _values(latest, is_active=is_active, rate=rate, amount=amount, brackets=brackets)
    if _same(latest, values, rows):
        raise AppError("RULE_UNCHANGED", "لم يتغير شيء في القاعدة.")
    if latest.effective_from is not None and effective_from <= latest.effective_from:
        raise _invalid(
            "effective_from",
            f"للقاعدة نسخة تسري من {latest.effective_from:%d/%m/%Y}. اختر تاريخاً بعده، "
            "أو اسحبها إن لم تسرِ بعد.",
            "RULE_DATE_NOT_AFTER_LAST",
        )
    posted = last_posted(latest)
    if posted is not None and effective_from <= posted:
        raise _invalid(
            "effective_from",
            f"رُحّلت سندات تمسها القاعدة حتى {posted:%d/%m/%Y}. اختر تاريخ سريان بعده، "
            "فلا تتغير حسبة ما صُرف.",
            "RULE_DATE_POSTED",
        )
    before = _snapshot(latest)
    latest.effective_to = effective_from - _ONE_DAY
    latest.save(update_fields=["effective_to"])
    rule = DeductionRule.objects.create(
        code=latest.code,
        name=latest.name,
        effective_from=effective_from,
        applies_to=latest.applies_to,
        base_components=latest.base_components,
        calc=latest.calc,
        borne_by=latest.borne_by,
        liability_account_id=latest.liability_account_id,
        expense_account_id=latest.expense_account_id,
        per=latest.per,
        created_by=actor,
        **values,
    )
    TaxBracket.objects.bulk_create(TaxBracket(rule=rule, **row) for row in rows)
    _record("DEDUCTION_RULE_REVISED", rule, actor, cap, ip, before=before, after=_snapshot(rule))
    return rule


@transaction.atomic
def withdraw(actor: User, version_id: int, *, ip: str | None = None) -> str:
    """يسحب نسخة لم يحن تاريخ سريانها، فتعود سابقتها مفتوحة. ما سرى لا يُسحب. يعيد رمز القاعدة."""
    cap = _authorize(actor)
    audit.lock()
    rule = DeductionRule.objects.prefetch_related("brackets").filter(pk=version_id).first()
    if rule is None:
        raise AppError("NOT_FOUND", "نسخة القاعدة غير موجودة.", status_code=404)
    if rule.effective_from is None or rule.effective_from <= time.today():
        raise AppError(
            "RULE_VERSION_STARTED",
            "بدأ سريان هذه النسخة، فلا تُسحب. أنشئ نسخة جديدة بتاريخ لاحق.",
            status_code=409,
        )
    if rule.effective_to is not None:
        raise AppError(
            "RULE_VERSION_NOT_LAST", "بعد هذه النسخة نسخة أخرى. اسحب الأخيرة أولاً.", status_code=409
        )
    before = _snapshot(rule)
    _record("DEDUCTION_RULE_WITHDRAWN", rule, actor, cap, ip, before=before)
    ends = rule.effective_from - _ONE_DAY
    rule.delete()
    previous = DeductionRule.objects.get(code=rule.code, effective_to=ends)
    previous.effective_to = None
    previous.save(update_fields=["effective_to"])
    return rule.code


# ---------- القراءة ----------


def catalog() -> list[dict]:
    """كل قاعدة بنسختها السارية اليوم، وما بعدها إن وُجد، وتاريخ نسخها من الأحدث."""
    today = time.today()
    grouped: dict[str, list[DeductionRule]] = {}
    rows = DeductionRule.objects.select_related(
        "liability_account", "expense_account", "created_by"
    ).prefetch_related("brackets")
    for rule in rows:
        grouped.setdefault(rule.code, []).append(rule)
    advance_stamp = FinancialPolicy.load().advance_stamp
    found = []
    for code in sorted(grouped, key=lambda c: ORDER.get(c, len(ORDER))):
        versions = grouped[code]
        started = [v for v in versions if v.effective_from is None or v.effective_from <= today]
        current, latest = started[-1], versions[-1]
        follows_policy = code == STAMP_ADVANCE
        found.append(
            {
                "code": code,
                "rule": current,
                "is_active": advance_stamp if follows_policy else current.is_active,
                "follows_policy": follows_policy,
                "current": current,
                "next": latest if latest.pk != current.pk else None,
                "versions": versions[::-1],
                "waiting_vouchers": waiting_vouchers(current),
                "last_posted": last_posted(current),
            }
        )
    return found


@transaction.atomic
def mark_reviewed(actor: User, *, ip: str | None = None) -> FinancialPolicy:
    """الخطوة 4 من المعالج (القسم 19.1): راجع حامل الصلاحية القواعد والشرائح."""
    cap = _authorize(actor)
    FinancialPolicy.load()
    policy = FinancialPolicy.objects.select_for_update().get(pk=1)
    policy.deductions_reviewed_at = time.now()
    policy.save(update_fields=["deductions_reviewed_at"])
    audit.record(
        action="DEDUCTIONS_REVIEWED",
        object_type="FinancialPolicy",
        object_id=policy.pk,
        user=actor,
        acting_for=cap.acting_for,
        ip=ip,
    )
    return policy
