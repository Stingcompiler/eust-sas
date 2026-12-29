"""الأرصدة الافتتاحية: الخطوة 3 من القسم المالي في معالج الإعداد (القسم 19.1 و8.6).

المدير المالي يدخل الأرصدة كما هي في تاريخ بدء التشغيل، والنظام يكوّن سطور القيد: كل حساب في
جانب طبيعته، والفرق على 31101. القيد سند `JOURNAL` بغرض `OPENING` يؤكده المراجع الداخلي،
ومصدر قيده `OPENING` فلا يدخل في فعلي الموازنة. واحد قائم فقط.

جداول أقساط السلف القائمة تُدخل مع أرصدتها على 11301، ومجموع كل موظف يساوي رصيده (القسم 10.4).
وبطاقات الأصول القائمة تُدخل مع أرصدة حساباتها، وتسري بترحيل القيد (القسم 16.2).
"""

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

from django.db import transaction

from accounts import fiscal_service
from accounts.models import Account, NormalBalance, Payee
from core import audit, authority, time
from core.errors import AppError
from core.models import User
from core.roles import Role
from payroll import advances
from payroll.models import OpeningAdvance
from vouchers import calc, extensions, rules
from vouchers.drafts import ZERO, AssetInput, Draft, LineInput, assets_from
from vouchers.models import (
    EDITABLE,
    JournalPurpose,
    LineKind,
    Voucher,
    VoucherLine,
    VoucherStatus,
    VoucherType,
)

DESCRIPTION = "الأرصدة الافتتاحية في تاريخ بدء التشغيل"
_CENT = Decimal("0.01")


@dataclass(frozen=True, kw_only=True)
class Row:
    account: Account
    amount: Decimal
    payee: Payee | None = None
    fc_amount: Decimal | None = None
    fx_rate: Decimal | None = None
    # أقساط السلفة القائمة: [{"month", "amount"}].
    schedule: list[dict] | None = None
    # بطاقات رصيد الأصل الثابت.
    assets: tuple[AssetInput, ...] = ()


def current() -> Voucher | None:
    """القيد الافتتاحي القائم، أياً كانت حالته غير الملغاة."""
    return (
        Voucher.objects.filter(journal_purpose=JournalPurpose.OPENING)
        .exclude(status=VoucherStatus.CANCELLED)
        .select_related("created_by")
        .first()
    )


def accounts():
    """ما تُدخل له أرصدة افتتاحية: حسابات الترحيل النشطة من الأصول والالتزامات، و21201."""
    rows = Account.objects.filter(is_postable=True, is_active=True).order_by("code")
    return [account for account in rows if rules.opening_account_allowed(account)]


def _field_error(index: int, field: str, code: str, message: str) -> AppError:
    return AppError(
        code, message, fields={f"rows.{index}.{field}": [message]}, details={"row": index}
    )


def _resolve(rows: list[dict]) -> list[Row]:
    by_id = Account.objects.in_bulk({row["account"] for row in rows})
    payees = Payee.objects.select_related("merged_into").in_bulk(
        {row["payee"] for row in rows if row.get("payee")}
    )
    seen: set[tuple[int, int | None]] = set()
    resolved = []
    for index, row in enumerate(rows, start=1):
        account = by_id.get(row["account"])
        if account is None:
            raise _field_error(index, "account", "NOT_FOUND", "الحساب غير موجود.")
        label = f"{account.code} {account.name}"
        if not account.is_postable or not rules.opening_account_allowed(account):
            raise _field_error(
                index,
                "account",
                "ACCOUNT_NOT_ALLOWED",
                f"الحساب {label} لا يُدخل له رصيد افتتاحي: الافتتاح للأصول والالتزامات.",
            )
        if not account.is_active:
            raise _field_error(index, "account", "ACCOUNT_INACTIVE", f"الحساب {label} معطَّل.")
        payee = payees.get(row["payee"]) if row.get("payee") else None
        if row.get("payee") and payee is None:
            raise _field_error(index, "payee", "NOT_FOUND", "المستفيد غير موجود.")
        if account.requires_payee and payee is None:
            raise _field_error(
                index, "payee", "PAYEE_REQUIRED", f"الحساب {label} يلزمه مستفيد لكل رصيد."
            )
        if payee is not None and (not payee.is_active or payee.merged_into_id):
            raise _field_error(index, "payee", "PAYEE_INACTIVE", f"المستفيد {payee.name} معطَّل.")
        if not account.requires_payee:
            payee = None
        key = (account.pk, payee.pk if payee else None)
        if key in seen:
            raise _field_error(
                index, "account", "OPENING_DUPLICATE", f"الحساب {label} مكرر. اجمع رصيده في سطر."
            )
        seen.add(key)

        fc_amount, fx_rate, amount = None, None, row.get("amount")
        if account.currency:
            fc_amount, fx_rate = row.get("fc_amount"), row.get("fx_rate")
            if not fc_amount or not fx_rate or fc_amount <= 0 or fx_rate <= 0:
                raise _field_error(
                    index,
                    "fc_amount",
                    "FC_FIELDS_REQUIRED",
                    f"الحساب {label} بعملة {account.currency}: اكتب رصيده بعملته وسعر الصرف.",
                )
            # القيمة الدفترية يحسبها الخادم (R64).
            amount = (fc_amount * fx_rate).quantize(_CENT, rounding=ROUND_HALF_UP)
        if not amount or amount <= 0:
            raise _field_error(index, "amount", "AMOUNT_INVALID", "اكتب الرصيد مبلغاً أكبر من صفر.")
        schedule = None
        if row.get("schedule"):
            if account.code != rules.ADVANCES:
                message = "جدول الأقساط لرصيد سلفة موظف وحده."
                raise _field_error(index, "schedule", "SCHEDULE_NOT_ALLOWED", message)
            try:
                schedule = advances.opening_schedule(row["schedule"])
            except AppError as error:
                raise _field_error(index, "schedule", error.app_code, error.message) from error
        resolved.append(
            Row(
                account=account,
                amount=amount,
                payee=payee,
                fc_amount=fc_amount,
                fx_rate=fx_rate,
                schedule=schedule,
                assets=assets_from(row.get("assets")),
            )
        )
    return resolved


def build_lines(rows: list[Row]) -> list[LineInput]:
    """كل حساب في جانب طبيعته، والفرق بين الجانبين على 31101 (القسم 8.6)."""
    lines = []
    debit = credit = ZERO
    for row in rows:
        on_debit = row.account.normal_balance == NormalBalance.DEBIT
        lines.append(
            LineInput(
                account=row.account,
                debit=row.amount if on_debit else ZERO,
                credit=ZERO if on_debit else row.amount,
                payee=row.payee,
                fc_amount=row.fc_amount,
                fx_rate=row.fx_rate,
                assets=row.assets,
            )
        )
        debit += row.amount if on_debit else ZERO
        credit += ZERO if on_debit else row.amount
    if debit != credit:
        equity = Account.objects.get(code=rules.OPENING_EQUITY)
        gap = debit - credit
        lines.append(
            LineInput(
                account=equity,
                debit=-gap if gap < 0 else ZERO,
                credit=gap if gap > 0 else ZERO,
            )
        )
    return lines


def _expect_revision(voucher: Voucher | None, revision: int | None, shown: int | None) -> None:
    """القيد كما عرضته الشاشة: حُفظ أو نشأ من نافذة أخرى بعدها، فلا يُحفظ فوقه. 0: لم تعرض قيداً.

    الرقم وحده لا يكفي: قيد حُذف وأُدخل غيره يبدأ عدّه من جديد، فيحمل الجديد رقم القديم.
    لذلك تقول الشاشة أي قيد عرضت (`shown`) مع رقمه.
    """
    if revision is None:
        return
    current_revision = voucher.revision if voucher is not None else 0
    current_id = voucher.pk if voucher is not None else None
    if revision != current_revision or shown != current_id:
        raise AppError(
            "VOUCHER_DRAFT_CHANGED",
            "عُدّلت الأرصدة الافتتاحية من نافذة أخرى بعد أن فتحتها. أعد قراءتها وراجع ما تغيّر "
            "قبل الحفظ.",
            status_code=409,
            details={"revision": current_revision},
        )


@transaction.atomic
def save(
    actor: User,
    rows: list[dict],
    *,
    revision: int | None = None,
    shown: int | None = None,
    ip: str | None = None,
) -> Voucher:
    """يحفظ الأرصدة مسودة قيد افتتاحي ويكوّن سطوره. يُرسل ويُؤكَّد بمسار السند نفسه.

    `revision` و`shown`: مراجعة القيد الذي عرضته شاشة المعالج ومعرّفه (`None`: لم تعرض قيداً)،
    ويُفحصان والقيد مقفل قبل أي كتابة. الخدمات الداخلية لا نافذة لها فلا تمرر `revision`.
    """
    cap = authority.require_role(actor, Role.FINANCE_MANAGER)
    go_live = fiscal_service.go_live_date()
    if go_live is None:
        raise AppError(
            "GO_LIVE_REQUIRED", "حدّد تاريخ بدء التشغيل أولاً، ثم أدخل الأرصدة الافتتاحية."
        )
    if not rows:
        raise AppError("LINES_REQUIRED", "أدخل رصيداً واحداً على الأقل، أو تخطَّ هذه الخطوة.")
    resolved = _resolve(rows)
    audit.lock()
    voucher = current()
    if voucher is not None:
        voucher = Voucher.objects.select_for_update().get(pk=voucher.pk)
        if voucher.status not in EDITABLE:
            raise AppError(
                "OPENING_LOCKED",
                f"القيد الافتتاحي في حالة «{voucher.get_status_display()}»، فلا تُعدَّل أرصدته.",
                status_code=409,
            )
    _expect_revision(voucher, revision, shown)
    if voucher is None:
        voucher = Voucher(
            type=VoucherType.JOURNAL,
            path=rules.PATH_OF[VoucherType.JOURNAL],
            journal_purpose=JournalPurpose.OPENING,
            date=time.today(),
        )
    lines = build_lines(resolved)
    draft = Draft(
        type=VoucherType.JOURNAL,
        description=DESCRIPTION,
        lines=tuple(lines),
        effective_date=go_live,
        journal_purpose=JournalPurpose.OPENING,
        system=True,
        voucher=voucher if voucher.pk else None,
    )
    # تاريخ بدء قادم ومرفق ناقص لا يمنعان حفظ الأرصدة: يمنعان إرسال القيد (R19).
    for problem in rules.problems(draft):
        if not problem.incomplete and problem.code != "DATE_FUTURE":
            raise problem.error()
    computed = calc.compute(draft, on_date=go_live)
    # القيد لمنصب المدير المالي: من حفظه آخراً هو مُعدّه الذي يرسله.
    voucher.created_by = actor
    voucher.description = DESCRIPTION
    voucher.effective_date = go_live
    voucher.gross_total = computed.gross_total
    voucher.deductions_total = ZERO
    voucher.net_total = computed.gross_total
    voucher.revision += 1
    voucher.save()
    voucher.lines.all().delete()
    VoucherLine.objects.bulk_create(
        VoucherLine(
            voucher=voucher,
            line_no=no,
            account=line.account,
            debit=line.debit,
            credit=line.credit,
            payee=line.payee,
            fc_amount=line.fc_amount,
            fx_rate=line.fx_rate,
            kind=LineKind.NORMAL,
        )
        for no, line in enumerate(lines, start=1)
    )
    extensions.written(voucher, draft)
    voucher.opening_advances.all().delete()
    OpeningAdvance.objects.bulk_create(
        OpeningAdvance(voucher=voucher, payee=row.payee, schedule=row.schedule)
        for row in resolved
        if row.schedule
    )
    audit.record(
        action="OPENING_SAVED",
        object_type="Voucher",
        object_id=voucher.pk,
        after={
            "date": go_live.isoformat(),
            "total": f"{computed.gross_total:.2f}",
            "lines": [
                {
                    "account": line.account.code,
                    "debit": f"{line.debit:.2f}",
                    "credit": f"{line.credit:.2f}",
                    "payee": line.payee.pk if line.payee else None,
                    "assets": [f"{card.description}: {card.cost:.2f}" for card in line.assets],
                }
                for line in lines
            ],
            "schedules": [
                {"payee": row.payee.pk, "installments": row.schedule}
                for row in resolved
                if row.schedule
            ],
        },
        user=actor,
        acting_for=cap.acting_for,
        ip=ip,
    )
    return voucher


def rows_of(voucher: Voucher) -> list[VoucherLine]:
    """ما أدخله المدير المالي: سطور القيد عدا سطر 31101 الذي كوّنه النظام."""
    return [
        line
        for line in voucher.lines.select_related("account", "payee")
        if line.account.code != rules.OPENING_EQUITY
    ]
