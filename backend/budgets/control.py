"""الرقابة على الموازنة: دالة الفحص الواحدة (R47)، والحجوزات (القسم 4.5)، والتنبيه المبكر.

المعادلة واحدة في كل موضع، عند المراجع وعند الصرف، وللسند العادي ولتسوية العهدة:

    لكل بند يمسه السند في السنة:   المطلوب − حجز النسخة النشط على البند  ≤  المتاح

والمتاح محسوب بعد طرح كل الحجوزات النشطة، ومنها حجز النسخة نفسها. الدالة لا تعرف نوع السند ولا
مساره: تأخذ أثره على كل بند وحجزه القائم، وتعيد ما تجاوز. ما يُفعل بالتجاوز قرار المستدعي.

تُستدعى داخل معاملة الكتابة وقفل التدقيق مأخوذ. البنود المتأثرة تُقفل بترتيب رمزها قبل القراءة.
"""

from dataclasses import dataclass
from decimal import Decimal

from accounts.models import FiscalYear
from budgets import availability, mapping
from budgets.models import (
    Budget,
    BudgetItem,
    BudgetLine,
    Commitment,
    CommitmentKind,
    CommitmentStatus,
)
from core import attachments, notify, time
from core.errors import AppError
from core.models import FinancialPolicy
from core.roles import Role

ZERO = Decimal("0.00")
_HELD = (CommitmentStatus.ACTIVE, CommitmentStatus.PENDING_BUDGET)
ALL_KINDS = (CommitmentKind.NORMAL, CommitmentKind.POST_FACT)


@dataclass(frozen=True, kw_only=True)
class Overrun:
    """بند لا يتسع للسند: `amount` مبلغ التجاوز."""

    item: BudgetItem
    year: int
    required: Decimal
    own: Decimal
    available: Decimal

    @property
    def amount(self) -> Decimal:
        return shortfall(self.required, self.own, self.available)


def shortfall(required: Decimal, own: Decimal, available: Decimal) -> Decimal:
    """معادلة R47 في موضعها الوحيد: ما يزيد به (المطلوب − حجز النسخة) على المتاح. صفر: يمر."""
    return max(required - own - available, ZERO)


def year_of(date) -> FiscalYear | None:
    return FiscalYear.objects.filter(start_date__lte=date, end_date__gte=date).first()


def require_approved(fiscal_year: FiscalYear | None) -> Budget:
    """R45: لا حجز ولا صرف على بند في سنة لم تُعتمد موازنتها."""
    budget = mapping.approved_budget(fiscal_year)
    if budget is None:
        year = f" لسنة {fiscal_year.year}" if fiscal_year is not None else ""
        raise AppError(
            "BUDGET_NOT_APPROVED",
            f"لا موازنة معتمدة{year}. يُدخلها الوكيل ويؤكدها العميد، ثم يمر السند.",
            status_code=409,
        )
    return budget


def ensure_lines(budget: Budget, item_ids) -> None:
    """بند دخل القالب بعد إنشاء الموازنة: سطره بسقف صفر، ليُقفل ويُحسب مثل غيره."""
    have = set(
        BudgetLine.objects.filter(budget=budget, item_id__in=item_ids).values_list(
            "item_id", flat=True
        )
    )
    BudgetLine.objects.bulk_create(
        [BudgetLine(budget=budget, item_id=item_id) for item_id in set(item_ids) - have],
        ignore_conflicts=True,
    )


def check(
    fiscal_year: FiscalYear | None,
    effects: dict[int, Decimal],
    own: dict[int, Decimal] | None = None,
) -> list[Overrun]:
    """دالة فحص الموازنة (R47). `effects` أثر السند على كل بند يمسه، و`own` حجز نسخته النشط.

    تعيد قائمة ما تجاوز، فارغة إن مر. سند لا يمس بنداً يمر بلا موازنة.
    """
    if not effects:
        return []
    budget = require_approved(fiscal_year)
    ensure_lines(budget, effects)
    return _evaluate(budget, effects, own or {}, lock=True)


def peek(fiscal_year: FiscalYear | None, effects, own=None) -> list[Overrun]:
    """المعادلة نفسها للقراءة: بلا قفل ولا كتابة. سنة بلا موازنة معتمدة لا تجاوز يُعرض لها."""
    budget = mapping.approved_budget(fiscal_year)
    if budget is None or not effects:
        return []
    return _evaluate(budget, effects, own or {}, lock=False)


def _evaluate(budget: Budget, effects, own, *, lock: bool) -> list[Overrun]:
    fiscal_year = budget.fiscal_year
    positions = availability.positions(budget, effects, lock=lock)
    items = BudgetItem.objects.in_bulk(effects)
    found = []
    for item_id in sorted(effects, key=lambda pk: items[pk].code):
        required = effects[item_id]
        held = own.get(item_id, ZERO)
        available = positions[item_id].available
        if shortfall(required, held, available) > 0:
            found.append(
                Overrun(
                    item=items[item_id],
                    year=fiscal_year.year,
                    required=required,
                    own=held,
                    available=available,
                )
            )
    return found


def describe(overruns: list[Overrun]) -> str:
    """التجاوز بكلمات تُعرض للمراجع وتُحفظ مع خطوة التعليق."""
    parts = []
    for row in overruns:
        if row.available < 0:
            parts.append(
                f"البند {row.item.code} متاحه سالب بمبلغ {-row.available:,.2f}، "
                "فلا يمر عليه سند حتى يُغطّى من الاحتياط"
            )
        else:
            parts.append(f"يتجاوز المتاح في البند {row.item.code} بمبلغ {row.amount:,.2f}")
    return "، و".join(parts) + "."


def exceeded(overruns: list[Overrun], *, held: bool = False) -> AppError:
    tail = " عُلِّق السند على الموازنة حتى يُغطّى من الاحتياط أو يُرجَع." if held else ""
    return AppError(
        "BUDGET_EXCEEDED",
        "السند " + describe(overruns) + tail,
        status_code=409,
        details={"overruns": overrun_rows(overruns), "held": held},
    )


def overrun_rows(overruns: list[Overrun]) -> list[dict]:
    return [
        {
            "item": {"id": row.item.pk, "code": row.item.code, "name": row.item.name},
            "year": row.year,
            "required": f"{row.required:.2f}",
            "own": f"{row.own:.2f}",
            "available": f"{row.available:.2f}",
            "overrun": f"{row.amount:.2f}",
        }
        for row in overruns
    ]


# ---------- الحجوزات ----------


def own_active(voucher, fiscal_year) -> dict[int, Decimal]:
    """حجز النسخة الحالية النشط على كل بند في السنة. غيابه صفر."""
    rows = Commitment.objects.filter(
        voucher=voucher,
        version=voucher.version,
        fiscal_year=fiscal_year,
        status=CommitmentStatus.ACTIVE,
    )
    return dict(rows.values_list("item_id", "amount"))


def reserve(
    voucher,
    fiscal_year: FiscalYear,
    effects: dict[int, Decimal],
    *,
    kind: str = CommitmentKind.NORMAL,
) -> list[Commitment]:
    """حجز واحد لكل (سند، نسخة، بند، سنة) بمجموع أثر السند على البند.

    `NORMAL` بعد نجاح الفحص عند المراجع. بند عليه حجز نشط للنسخة (تسوية عهدة) لا يأخذ حجزاً
    ثانياً. `POST_FACT` بلا فحص، ولو صار المتاح سالباً (R57)، وعلى سنة لم تُعتمد موازنتها
    يُنشأ `PENDING_BUDGET` (القسم 15.5).
    """
    status = CommitmentStatus.ACTIVE
    if kind == CommitmentKind.POST_FACT:
        if mapping.approved_budget(fiscal_year) is None:
            status = CommitmentStatus.PENDING_BUDGET
    else:
        require_approved(fiscal_year)
    existing = {
        row.item_id: row
        for row in Commitment.objects.select_for_update().filter(
            voucher=voucher, version=voucher.version, fiscal_year=fiscal_year
        )
    }
    made = []
    for item_id, amount in sorted(effects.items()):
        if amount <= 0:
            continue
        row = existing.get(item_id)
        if row is None:
            made.append(
                Commitment.objects.create(
                    voucher=voucher,
                    version=voucher.version,
                    item_id=item_id,
                    fiscal_year=fiscal_year,
                    amount=amount,
                    kind=kind,
                    status=status,
                )
            )
        elif row.status in _HELD:
            # حجز قائم للنسخة نفسها: يبقى كما هو، ولا حجز ثانٍ. وما خرج ماله لا يسقط بالإرجاع.
            if kind == CommitmentKind.POST_FACT and row.kind != kind:
                row.kind = kind
                row.save(update_fields=["kind", "updated_at"])
            continue
        elif row.status == CommitmentStatus.RELEASED:
            row.amount, row.kind, row.status = amount, kind, status
            row.release_reason, row.release_attachment = "", None
            row.save()
            made.append(row)
        else:
            raise AppError(
                "COMMITMENT_CONSUMED", "حجز هذه النسخة استُهلك بترحيلها.", status_code=409
            )
    return made


def release(voucher, reason: str, *, kinds=(CommitmentKind.NORMAL,)) -> int:
    """يحرر حجوزات السند التي لم تُستهلك. حجز ما صُرف فعلاً لا يسقط من هنا إلا بطلب صريح."""
    rows = Commitment.objects.filter(voucher=voucher, status__in=_HELD, kind__in=kinds)
    return rows.update(
        status=CommitmentStatus.RELEASED, release_reason=reason, updated_at=time.now()
    )


def release_post_fact(voucher, actor, *, reason: str, attachment_id: int | None) -> int:
    """القسم 12.5: إلغاء تسوية خرج مالها يلزمه سبب ومرفق يثبت زوال الأثر، وعندها يتحرر حجزها."""
    reason = " ".join((reason or "").split())
    if len(reason) < 5:
        raise AppError(
            "RELEASE_REASON_REQUIRED",
            "اكتب سبب الإلغاء: المال خرج، فلا يسقط حجزه بلا سبب.",
            fields={"reason": ["اكتب السبب."]},
        )
    proof = attachments.claim(attachment_id, actor, required=True, what="ما يثبت رد المبلغ")
    rows = list(
        Commitment.objects.select_for_update().filter(
            voucher=voucher, status__in=_HELD, kind=CommitmentKind.POST_FACT
        )
    )
    if not rows:
        return 0
    attachments.link(proof, rows[0])
    for row in rows:
        row.status = CommitmentStatus.RELEASED
        row.release_reason, row.release_attachment = reason, proof
        row.save()
    return len(rows)


def has_post_fact(voucher) -> bool:
    return Commitment.objects.filter(
        voucher=voucher, status__in=_HELD, kind=CommitmentKind.POST_FACT
    ).exists()


def replace_post_fact(voucher, fiscal_year, effects: dict[int, Decimal]) -> None:
    """حجز ما خرج ماله لنسخة السند الحالية، بدل حجز نسخته السابقة، في المعاملة نفسها.

    تُستدعى عند الإرسال وإعادة التقديم وإعادة الحسبة: لا لحظة بلا حجز، ولا حجزان معاً (12.5).
    """
    Commitment.objects.filter(
        voucher=voucher, status__in=_HELD, kind=CommitmentKind.POST_FACT
    ).exclude(version=voucher.version, fiscal_year=fiscal_year).update(
        status=CommitmentStatus.RELEASED,
        release_reason=f"استُبدل بحجز النسخة {voucher.version}.",
        updated_at=time.now(),
    )
    reserve(voucher, fiscal_year, effects, kind=CommitmentKind.POST_FACT)


def consume(voucher, fiscal_year) -> int:
    """عند الترحيل: حجز النسخة يُستهلك مع القيد في المعاملة نفسها، مرة واحدة."""
    rows = Commitment.objects.filter(
        voucher=voucher,
        version=voucher.version,
        fiscal_year=fiscal_year,
        status=CommitmentStatus.ACTIVE,
    )
    return rows.update(status=CommitmentStatus.CONSUMED, updated_at=time.now())


# ---------- التنبيه المبكر ----------


def warn(fiscal_year: FiscalYear | None, item_ids) -> list[str]:
    """القسم 12.2: حين يبلغ (الفعلي + الحجوزات) حد التنبيه من السقف الفعّال، مرة واحدة لكل بند."""
    budget = mapping.approved_budget(fiscal_year)
    item_ids = set(item_ids)
    if budget is None or not item_ids:
        return []
    threshold = FinancialPolicy.load().budget_warning_threshold
    lines = (
        BudgetLine.objects.select_for_update(of=("self",))
        .select_related("item")
        .filter(budget=budget, item_id__in=item_ids, warned_at__isnull=True, item__is_reserve=False)
        .order_by("item__code")
    )
    positions = availability.positions(budget, item_ids)
    warned = []
    for line in lines:
        position = positions[line.item_id]
        if position.used <= 0 or position.used < threshold * position.effective:
            continue
        line.warned_at = time.now()
        line.save(update_fields=["warned_at", "updated_at"])
        warned.append(line.item.code)
        notify.send_to_roles(
            [Role.VICE_DEAN, Role.FINANCE_MANAGER, Role.INTERNAL_AUDITOR],
            kind="BUDGET_WARNING",
            title=f"البند {line.item.code} بلغ حد التنبيه من سقفه",
            body=(
                f"{line.item.name}: المنصرف والمحجوز {position.used:,.2f} "
                f"من سقف فعّال {position.effective:,.2f}، والمتاح {position.available:,.2f}."
            ),
            link=f"/budget/report/?year={fiscal_year.year}",
        )
    return warned
