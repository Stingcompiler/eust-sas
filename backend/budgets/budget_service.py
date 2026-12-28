"""الموازنة السنوية: إدخال الوكيل وتأكيد العميد (القسم 12.1، D15).

السقف يُدخل قبل الاعتماد ولا يُعدَّل بعده: الطريق الوحيد لزيادة بند مناقلة من الاحتياط (R23).
عند الاعتماد تثبت خريطة الحسابات (R49)، ويتولد قيد تخصيص الاحتياط إن كان له مبلغ (R53).
"""

from decimal import ROUND_HALF_UP, Decimal

from django.db import transaction

from accounts import chart_service
from accounts.models import Account, AccountType, FiscalYear, YearStatus
from budgets import control, hooks, mapping
from budgets.models import (
    Budget,
    BudgetItem,
    BudgetLine,
    BudgetRevenueEstimate,
    BudgetStatus,
)
from core import attachments, audit, authority, notify, time
from core.errors import AppError
from core.models import FinancialPolicy, User
from core.roles import Role
from ledger import services as ledger
from ledger.models import EntrySource
from ledger.services import Line

ZERO = Decimal("0.00")
# القسم 12.1 و12.3: تخصيص الاحتياط مدين الفائض المرحّل دائن الاحتياطي، والمناقلة عكسه.
RETAINED_SURPLUS = "31102"
RESERVE_EQUITY = "31103"


def _money(value: Decimal) -> str:
    return f"{value:.2f}"


def _fiscal_year(year: int) -> FiscalYear:
    fiscal_year = FiscalYear.objects.filter(year=year).first()
    if fiscal_year is None:
        raise AppError("NOT_FOUND", "السنة المالية غير موجودة.", status_code=404)
    return fiscal_year


def get(year: int) -> Budget:
    budget = (
        Budget.objects.select_related("fiscal_year", "entered_by", "confirmed_by", "document")
        .filter(fiscal_year__year=year)
        .first()
    )
    if budget is None:
        raise AppError("NOT_FOUND", "لا موازنة لهذه السنة بعد.", status_code=404)
    return budget


def _locked(year: int) -> Budget:
    budget = (
        Budget.objects.select_for_update(of=("self",))
        .select_related("fiscal_year", "entered_by")
        .filter(fiscal_year__year=year)
        .first()
    )
    if budget is None:
        raise AppError("NOT_FOUND", "لا موازنة لهذه السنة بعد.", status_code=404)
    return budget


def mid_year_start(fiscal_year: FiscalYear) -> bool:
    """السنة الأولى وقد بدأ التشغيل وسطها: لها وحدها حقلا ما قبل البدء (القسم 12.1)."""
    go_live = FinancialPolicy.load().go_live_date
    return (
        go_live is not None
        and go_live.year == fiscal_year.year
        and go_live > fiscal_year.start_date
    )


def _snapshot(budget: Budget) -> dict:
    lines = {
        line.item.code: [
            _money(line.ceiling),
            _money(line.pre_golive_actual),
            _money(line.pre_golive_transfer),
        ]
        for line in budget.lines.select_related("item").order_by("item__code")
        if line.ceiling or line.pre_golive_actual or line.pre_golive_transfer
    }
    return {
        "year": budget.fiscal_year.year,
        "status": budget.status,
        "document": budget.document_id,
        "total": _money(sum((Decimal(row[0]) for row in lines.values()), ZERO)),
        "lines": lines,
        "revenue": {
            row.account.code: _money(row.amount)
            for row in budget.revenue_estimates.select_related("account").order_by("account__code")
        },
    }


def _record(action: str, budget: Budget, actor: User, cap, ip, *, before=None, extra=None) -> None:
    after = _snapshot(budget)
    if extra:
        after.update(extra)
    audit.record(
        action=action,
        object_type="Budget",
        object_id=budget.pk,
        before=before,
        after=after,
        user=actor,
        acting_for=cap.acting_for,
        ip=ip,
    )


def _vice(actor: User):
    authority.require_financial_actor(actor)
    return authority.require_role(actor, Role.VICE_DEAN)


def _editable(budget: Budget) -> None:
    if budget.status != BudgetStatus.DRAFT:
        message = (
            "الموازنة معتمدة ولا يُعدَّل سقف بعد اعتمادها. زيادة بند تكون بمناقلة من الاحتياط."
            if budget.status == BudgetStatus.APPROVED
            else "الموازنة عند العميد للتأكيد، فلا تُعدَّل حتى يبت فيها."
        )
        raise AppError("BUDGET_LOCKED", message, status_code=409)


# ---------- الإدخال ----------


@transaction.atomic
def create_budget(actor: User, year: int, *, ip: str | None = None) -> Budget:
    """موازنة السنة مسودةً: سطر بسقف صفر لكل بند، وخريطة منسوخة من ربط الحسابات (R49)."""
    cap = _vice(actor)
    fiscal_year = FiscalYear.objects.select_for_update().filter(year=year).first()
    if fiscal_year is None:
        raise AppError("NOT_FOUND", "السنة المالية غير موجودة.", status_code=404)
    if fiscal_year.status != YearStatus.OPEN:
        raise AppError("YEAR_NOT_OPEN", "السنة مقفلة، فلا تُدخل لها موازنة.", status_code=409)
    if Budget.objects.filter(fiscal_year=fiscal_year).exists():
        raise AppError("BUDGET_EXISTS", "لهذه السنة موازنة قائمة.", status_code=409)
    budget = Budget.objects.create(fiscal_year=fiscal_year, entered_by=actor)
    BudgetLine.objects.bulk_create(
        BudgetLine(budget=budget, item=item) for item in BudgetItem.objects.all()
    )
    mapping.resync(budget)
    _record("BUDGET_CREATED", budget, actor, cap, ip)
    return budget


def _amount(row: dict, name: str) -> Decimal:
    return row.get(name) or ZERO


def _write_lines(budget: Budget, rows: list[dict]) -> None:
    items = BudgetItem.objects.in_bulk([row["item"] for row in rows])
    lines = {line.item_id: line for line in budget.lines.select_for_update()}
    first_year = mid_year_start(budget.fiscal_year)
    for position, row in enumerate(rows, start=1):
        item = items.get(row["item"])
        field = f"lines.{position}"
        if item is None:
            raise AppError(
                "VALIDATION_ERROR", "راجع الحقول المعلَّمة.", fields={field: ["البند غير موجود."]}
            )
        ceiling = _amount(row, "ceiling")
        before = _amount(row, "pre_golive_actual")
        moved = _amount(row, "pre_golive_transfer")
        if not item.is_active and (ceiling or before or moved):
            raise AppError(
                "BUDGET_ITEM_INACTIVE",
                f"البند {item.code} معطَّل، فلا يُدخل له سقف.",
                fields={field: ["بند معطَّل."]},
            )
        if (before or moved) and not first_year:
            raise AppError(
                "PRE_GOLIVE_NOT_ALLOWED",
                "ما صُرف وما نوقل قبل بدء التشغيل يُدخلان للسنة الأولى وحدها، إذا بدأ التشغيل وسطها.",
                fields={field: ["لا يُدخل لهذه السنة."]},
            )
        if item.is_reserve and before:
            raise AppError(
                "RESERVE_NOT_SPENDABLE",
                "بند الاحتياط لا يُصرف منه: يُدخل له ما نوقل منه قبل البدء، لا ما صُرف.",
                fields={field: ["لا صرف من الاحتياط."]},
            )
        line = lines.get(item.pk) or BudgetLine(budget=budget, item=item)
        line.ceiling, line.pre_golive_actual, line.pre_golive_transfer = ceiling, before, moved
        line.save()


def _write_revenue(budget: Budget, rows: list[dict]) -> None:
    accounts = Account.objects.in_bulk([row["account"] for row in rows])
    budget.revenue_estimates.all().delete()
    seen: set[int] = set()
    for position, row in enumerate(rows, start=1):
        account = accounts.get(row["account"])
        field = f"revenue.{position}"
        valid = (
            account is not None
            and account.type == AccountType.REVENUE
            and account.is_postable
            and account.pk not in seen
        )
        if not valid:
            raise AppError(
                "REVENUE_ACCOUNT_INVALID",
                "تقدير الإيراد لحساب إيراد من المستوى الرابع، مرة واحدة لكل حساب.",
                fields={field: ["حساب غير صالح."]},
            )
        seen.add(account.pk)
        fc_amount, fx_rate = row.get("fc_amount"), row.get("fx_rate")
        if (fc_amount is None) != (fx_rate is None):
            raise AppError(
                "FC_FIELDS_TOGETHER",
                "مبلغ العملة وسعر الصرف يُدخلان معاً.",
                fields={field: ["أكمل الحقلين."]},
            )
        if fc_amount is not None:
            # R64: المبلغ بالجنيه يحسبه الخادم من مبلغ العملة وسعرها.
            amount = (fc_amount * fx_rate).quantize(ZERO, rounding=ROUND_HALF_UP)
        else:
            amount = _amount(row, "amount")
        BudgetRevenueEstimate.objects.create(
            budget=budget, account=account, amount=amount, fc_amount=fc_amount, fx_rate=fx_rate
        )


@transaction.atomic
def save_budget(
    actor: User,
    year: int,
    *,
    lines: list[dict] | None = None,
    revenue: list[dict] | None = None,
    document_id: int | None = None,
    ip: str | None = None,
) -> Budget:
    """يحفظ ما أُرسل: سطور السقوف المذكورة، وتقديرات الإيرادات كاملة، ووثيقة اللجنة."""
    cap = _vice(actor)
    budget = _locked(year)
    _editable(budget)
    before = _snapshot(budget)
    if lines is not None:
        _write_lines(budget, lines)
    if revenue is not None:
        _write_revenue(budget, revenue)
    if document_id is not None and document_id != budget.document_id:
        document = attachments.claim(document_id, actor, required=True, what="وثيقة لجنة الموازنة")
        attachments.link(document, budget)
        budget.document = document
    budget.save()
    after = _snapshot(budget)
    if after != before:
        _record("BUDGET_SAVED", budget, actor, cap, ip, before=before)
    return budget


# ---------- الإرسال والتأكيد ----------


def blockers(budget: Budget) -> list[dict]:
    """ما يمنع إرسال الموازنة واعتمادها. القائمة الفارغة: جاهزة."""
    found = []
    if budget.document_id is None:
        found.append(
            {
                "code": "BUDGET_DOCUMENT_REQUIRED",
                "message": "أرفق وثيقة لجنة الموازنة.",
                "accounts": [],
            }
        )
    unlinked = list(chart_service.unlinked_accounts().values_list("code", flat=True))
    if unlinked:
        # R25: لا تُعتمد موازنة قبل اكتمال ربط الحسابات.
        found.append(
            {
                "code": "BUDGET_UNLINKED_ACCOUNTS",
                "message": "حسابات نشطة غير مربوطة ببند ولا معفاة: "
                + "، ".join(unlinked)
                + ". اربطها من شجرة الحسابات أولاً.",
                "accounts": unlinked,
            }
        )
    lines = list(budget.lines.select_related("item"))
    if not any(line.ceiling for line in lines):
        found.append(
            {"code": "BUDGET_EMPTY", "message": "أدخل سقف بند واحد على الأقل.", "accounts": []}
        )
    reserve = next((line for line in lines if line.item.is_reserve), None)
    moved_in = sum((line.pre_golive_transfer for line in lines if not line.item.is_reserve), ZERO)
    moved_out = reserve.pre_golive_transfer if reserve is not None else ZERO
    if moved_in != moved_out:
        found.append(
            {
                "code": "PRE_GOLIVE_TRANSFER_MISMATCH",
                "message": f"ما خرج من الاحتياط قبل البدء {moved_out:,.2f} "
                f"لا يساوي مجموع ما ورد إلى البنود {moved_in:,.2f}.",
                "accounts": [],
            }
        )
    elif reserve is not None and moved_out > reserve.ceiling:
        found.append(
            {
                "code": "RESERVE_OVERDRAWN",
                "message": "ما خرج من الاحتياط قبل البدء يتجاوز سقفه.",
                "accounts": [],
            }
        )
    return found


def _require_ready(budget: Budget) -> None:
    found = blockers(budget)
    if found:
        first = found[0]
        raise AppError(
            first["code"],
            first["message"],
            status_code=409,
            details={"blockers": found},
        )


@transaction.atomic
def submit_budget(actor: User, year: int, *, ip: str | None = None) -> Budget:
    cap = _vice(actor)
    budget = _locked(year)
    _editable(budget)
    _require_ready(budget)
    mapping.resync(budget)
    budget.status = BudgetStatus.PENDING_DEAN
    budget.submitted_at = time.now()
    budget.entered_by = actor
    budget.note = ""
    budget.save()
    _record("BUDGET_SUBMITTED", budget, actor, cap, ip)
    notify.send_to_roles(
        [Role.DEAN],
        kind="BUDGET",
        title=f"موازنة سنة {budget.fiscal_year.year} تنتظر تأكيدك",
        link=f"/budget/?year={budget.fiscal_year.year}",
    )
    return budget


def _reserve_line(budget: Budget) -> BudgetLine | None:
    return budget.lines.filter(item__is_reserve=True).first()


def post_reserve_entry(
    *, actor: User, description: str, source: str, amount: Decimal, ip, extra=()
):
    """قيد الاحتياط بتاريخ اليوم: التخصيص مدين 31102 دائن 31103، والمناقلة عكسه (القسم 12).

    `extra` سطور النقد حين يكون للاحتياط حساب نقدي مستقل.
    """
    go_live = FinancialPolicy.load().go_live_date
    if go_live is None or time.today() < go_live:
        raise AppError(
            "BEFORE_GO_LIVE",
            "هذا الإجراء يولّد قيداً، ولا قيد قبل تاريخ بدء التشغيل. نفّذه من يوم البدء.",
            status_code=409,
        )
    retained = Account.objects.get(code=RETAINED_SURPLUS)
    reserve = Account.objects.get(code=RESERVE_EQUITY)
    debit, credit = (
        (retained, reserve) if source == EntrySource.RESERVE_EARMARK else (reserve, retained)
    )
    return ledger.post_entry(
        date=time.today(),
        description=description,
        source=source,
        lines=[Line(account=debit, debit=amount), Line(account=credit, credit=amount), *extra],
        posted_by=actor,
        ip=ip,
    )


@transaction.atomic
def decide_budget(
    actor: User, year: int, *, confirm: bool, note: str = "", ip: str | None = None
) -> Budget:
    """العميد يؤكد فتصير `APPROVED`، أو يعيدها إلى الوكيل مسودةً بملاحظته."""
    authority.require_financial_actor(actor)
    cap = authority.require_role(actor, Role.DEAN)
    audit.lock()
    budget = _locked(year)
    if budget.status != BudgetStatus.PENDING_DEAN:
        raise AppError("REQUEST_NOT_PENDING", "الموازنة ليست بانتظار التأكيد.", status_code=409)
    before = _snapshot(budget)
    note = " ".join(note.split())
    if not confirm:
        if len(note) < 5:
            raise AppError(
                "NOTE_REQUIRED",
                "اكتب للوكيل ما يُصحَّح في الموازنة.",
                fields={"note": ["اكتب الملاحظة."]},
            )
        budget.status, budget.note = BudgetStatus.DRAFT, note
        budget.save()
        _record("BUDGET_RETURNED", budget, actor, cap, ip, before=before)
        notify.send(
            [budget.entered_by],
            kind="BUDGET",
            title=f"أعاد العميد موازنة سنة {year} للتصحيح",
            body=note,
            link=f"/budget/?year={year}",
        )
        return budget

    if budget.fiscal_year.status != YearStatus.OPEN:
        raise AppError("YEAR_NOT_OPEN", "السنة مقفلة، فلا تُعتمد لها موازنة.", status_code=409)
    _require_ready(budget)
    # R49: الخريطة تطابق الربط الحالي لحظة الاعتماد، ثم تثبت.
    mapping.resync(budget)
    control.ensure_lines(budget, BudgetItem.objects.values_list("pk", flat=True))
    budget.status = BudgetStatus.APPROVED
    budget.confirmed_by, budget.confirmed_at = actor, time.now()
    # والمعفى لحظتها يُسجَّل: يبقى بلا بند في هذه السنة ولو رُبط بعدها.
    mapping.record_exemptions(budget)
    reserve = _reserve_line(budget)
    earmark = reserve.ceiling - reserve.pre_golive_transfer if reserve is not None else ZERO
    if earmark > 0:
        budget.earmark_entry = post_reserve_entry(
            actor=actor,
            description=f"تخصيص احتياط موازنة سنة {year}",
            source=EntrySource.RESERVE_EARMARK,
            amount=earmark,
            ip=ip,
        )
    budget.save()
    # القسم 15.5: حجوزات تنتظر هذه الموازنة تصير نشطة بخريطتها، قبل أي سند آخر.
    hooks.budget_approved(budget)
    _record(
        "BUDGET_APPROVED", budget, actor, cap, ip, before=before, extra={"earmark": _money(earmark)}
    )
    notify.send(
        [budget.entered_by],
        kind="BUDGET",
        title=f"اعتُمدت موازنة سنة {year}",
        link=f"/budget/?year={year}",
    )
    return budget
