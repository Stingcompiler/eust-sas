"""قراءات الموازنة: شاشة الإدخال، تقرير الأداء (القسم 12.4)، وموقف الاحتياط.

كل رقم تجميع لحظة السؤال من القيود والحجوزات والمناقلات (R8). لا شيء منها مخزَّن.
"""

import datetime
from decimal import ROUND_HALF_UP, Decimal

from accounts import chart_service
from accounts.models import FiscalYear, YearStatus
from budgets import availability, budget_service, hooks, reserve_service
from budgets.models import (
    Budget,
    BudgetChapter,
    BudgetItem,
    BudgetStatus,
    ReserveSupplement,
    ReserveTransfer,
    SupplementStatus,
    TransferStatus,
)
from core import authority, time
from core.errors import AppError
from core.models import FinancialPolicy
from core.roles import Role
from importer import figures as history

ZERO = Decimal("0.00")


class ItemStatus:
    RESERVE = "RESERVE"
    HELD = "HELD"
    DEFICIT = "DEFICIT"
    EXHAUSTED = "EXHAUSTED"
    WARNING = "WARNING"
    OK = "OK"

    choices = [
        (RESERVE, "لا يُصرف منه"),
        (HELD, "سند معلَّق"),
        (DEFICIT, "عجز"),
        (EXHAUSTED, "استُنفد"),
        (WARNING, "قارب السقف"),
        (OK, "ضمن المتاح"),
    ]
    labels = dict(choices)


def _template():
    """الفصول فالأقسام فالبنود بترتيب القالب."""
    chapters = BudgetChapter.objects.prefetch_related("sections__items").order_by("no")
    for chapter in chapters:
        sections = sorted(chapter.sections.all(), key=lambda s: s.order)
        yield chapter, [(s, sorted(s.items.all(), key=lambda i: i.code)) for s in sections]


def _item_ref(item: BudgetItem) -> dict:
    return {
        "id": item.pk,
        "code": item.code,
        "name": item.name,
        "is_reserve": item.is_reserve,
        "is_active": item.is_active,
    }


def ratio(part: Decimal, whole: Decimal) -> str | None:
    """نسبة مئوية بخانة عشرية نصاً، أو لا شيء حين لا سقف يُنسب إليه."""
    if whole <= 0:
        return None
    return str((part * 100 / whole).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP))


# ---------- قائمة السنوات ----------


def years(user) -> list[dict]:
    cap = authority.capacity(user)
    budgets = {b.fiscal_year_id: b for b in Budget.objects.all()}
    rows = []
    for year in FiscalYear.objects.order_by("-year"):
        budget = budgets.get(year.pk)
        rows.append(
            {
                "year": year.year,
                "year_status": year.status,
                "status": budget.status if budget else None,
                "status_label": budget.get_status_display() if budget else "لم تُدخل",
                "can_create": budget is None
                and year.status == YearStatus.OPEN
                and cap.role == Role.VICE_DEAN,
            }
        )
    return rows


# ---------- السنة السابقة من البيانات التاريخية (القسم 19.2) ----------


class _Prior:
    """عمود "سنة سابقة (تاريخي)" لمدى من السنة. لا يُجمع مع رقم من الدفاتر (R50).

    بلا بيانات منشورة للسنة السابقة لا عمود، فلا يُقرأ غيابها صفراً.
    """

    def __init__(self, year: int, date_from: datetime.date, date_to: datetime.date):
        self.year = year - 1 if history.available(year - 1) else None
        self.date_from, self.date_to = history.year_before(date_from, date_to)
        self.found = history.by_item(self.date_from, self.date_to) if self.year else {}
        self.total = sum(self.found.values(), ZERO)
        self.taken = ZERO

    def take(self, item_id: int) -> Decimal:
        amount = self.found.get(item_id, ZERO)
        self.taken += amount
        return amount

    def summary(self) -> dict | None:
        """بعد قراءة البنود كلها. ما لم يظهر في بند معروض: غير مصنف."""
        if self.year is None:
            return None
        return {
            "year": self.year,
            "date_from": self.date_from,
            "date_to": self.date_to,
            "unclassified": self.total - self.taken,
            "total": self.total,
        }


# ---------- شاشة الإدخال ----------


def entry(user, budget: Budget) -> dict:
    cap = authority.capacity(user)
    lines = {line.item_id: line for line in budget.lines.all()}
    fiscal_year = budget.fiscal_year
    prior = _Prior(fiscal_year.year, fiscal_year.start_date, fiscal_year.end_date)
    chapters = []
    total = reserve_total = ZERO
    for chapter, sections in _template():
        section_rows = []
        chapter_total = ZERO
        for section, items in sections:
            rows = []
            section_total = ZERO
            for item in items:
                line = lines.get(item.pk)
                ceiling = line.ceiling if line else ZERO
                if item.is_reserve:
                    reserve_total += ceiling
                section_total += ceiling
                rows.append(
                    {
                        "item": _item_ref(item),
                        "ceiling": ceiling,
                        "pre_golive_actual": line.pre_golive_actual if line else ZERO,
                        "pre_golive_transfer": line.pre_golive_transfer if line else ZERO,
                    }
                )
            chapter_total += section_total
            section_rows.append(
                {"id": section.pk, "name": section.name, "total": section_total, "lines": rows}
            )
        total += chapter_total
        chapters.append(
            {
                "no": chapter.no,
                "name": chapter.name,
                "total": chapter_total,
                "sections": section_rows,
            }
        )
    revenue = [
        {
            "account": {"id": row.account.pk, "code": row.account.code, "name": row.account.name},
            "amount": row.amount,
            "fc_amount": row.fc_amount,
            "fx_rate": row.fx_rate,
            "currency": row.account.currency,
        }
        for row in budget.revenue_estimates.select_related("account").order_by("account__code")
    ]
    for chapter in chapters:
        for section in chapter["sections"]:
            for row in section["lines"]:
                row["historical"] = prior.take(row["item"]["id"])
    draft = budget.status == BudgetStatus.DRAFT
    vice = cap.role == Role.VICE_DEAN
    blockers = budget_service.blockers(budget) if budget.status != BudgetStatus.APPROVED else []
    return {
        "year": budget.fiscal_year.year,
        "status": budget.status,
        "status_label": budget.get_status_display(),
        "note": budget.note,
        "document": budget.document,
        "entered_by": budget.entered_by.full_name,
        "submitted_at": budget.submitted_at,
        "confirmed_by": budget.confirmed_by.full_name if budget.confirmed_by_id else None,
        "confirmed_at": budget.confirmed_at,
        "earmark_entry": budget.earmark_entry.number if budget.earmark_entry_id else None,
        # ما قبل بدء التشغيل يُدخل للسنة الأولى وحدها، إذا بدأ التشغيل وسطها.
        "pre_golive": budget_service.mid_year_start(budget.fiscal_year),
        "chapters": chapters,
        "revenue": revenue,
        "historical": prior.summary(),
        "totals": {
            "expenses": total - reserve_total,
            "reserve": reserve_total,
            "total": total,
            "revenue": sum((row["amount"] for row in revenue), ZERO),
        },
        "unlinked_accounts": chart_service.unlinked_accounts().count(),
        "blockers": blockers,
        "can_edit": draft and vice,
        "can_submit": draft and vice and not blockers,
        "can_decide": budget.status == BudgetStatus.PENDING_DEAN and cap.role == Role.DEAN,
    }


# ---------- تقرير الأداء ----------


def period(fiscal_year: FiscalYear, *, month=None, date_from=None, date_to=None):
    """مدى التقرير داخل السنة: شهر، أو مدى، أو السنة حتى تاريخه."""
    today = time.today()
    if month is not None:
        if not 1 <= month <= 12:
            raise AppError("VALIDATION_ERROR", "الشهر بين 1 و12.", fields={"month": ["غير صالح."]})
        start = datetime.date(fiscal_year.year, month, 1)
        following = datetime.date(fiscal_year.year + (month == 12), month % 12 + 1, 1)
        date_from, date_to = start, following - datetime.timedelta(days=1)
    date_from = max(date_from or fiscal_year.start_date, fiscal_year.start_date)
    date_to = min(date_to or min(today, fiscal_year.end_date), fiscal_year.end_date)
    if date_from > date_to:
        raise AppError(
            "VALIDATION_ERROR",
            "بداية المدى بعد نهايته، أو المدى خارج السنة.",
            fields={"date_from": ["راجع المدى."]},
        )
    return date_from, date_to


def _add(total: dict, row: dict) -> None:
    for key in (
        "approved",
        "supplements",
        "covered",
        "effective",
        "actual",
        "committed",
        "available",
        "historical",
    ):
        total[key] = total.get(key, ZERO) + row[key]


def _closed(total: dict) -> dict:
    for key in (
        "approved",
        "supplements",
        "covered",
        "effective",
        "actual",
        "committed",
        "available",
        "historical",
    ):
        total.setdefault(key, ZERO)
    total["ratio"] = ratio(total["actual"], total["effective"])
    return total


def performance(budget: Budget, *, month=None, date_from=None, date_to=None) -> dict:
    """القسم 12.4: لكل بند المصدَّق، المغطّى من الاحتياط، السقف الفعّال، الفعلي، الملتزم به، المتاح.

    `الفعلي` ما وقع في المدى، وما صُرف قبل البدء يُحسب في مدى يبدأ من أول السنة. `المغطّى` و`المتاح`
    موقف البند حتى نهاية المدى، و`الملتزم به` الحجوزات النشطة الآن.
    """
    year = budget.fiscal_year
    date_from, date_to = period(year, month=month, date_from=date_from, date_to=date_to)
    from_start = date_from == year.start_date
    lines = {line.item_id: line for line in budget.lines.all()}
    in_range = availability.actuals(year, date_from=date_from, date_to=date_to)
    to_date = availability.actuals(year, date_to=date_to)
    held = availability.committed(year)
    incoming = availability.transfers_in(budget, until=date_to)
    added = availability.supplements(budget, until=date_to)
    prior = _Prior(year.year, date_from, date_to)
    threshold = FinancialPolicy.load().budget_warning_threshold
    stuck: dict[int, list[dict]] = {}
    for row in hooks.held_vouchers(budget):
        stuck.setdefault(row["item"], []).append(row)

    chapters = []
    totals: dict = {}
    grand: dict = {}
    reserve_row = None
    for chapter, sections in _template():
        chapter_total: dict = {}
        section_rows = []
        for section, items in sections:
            section_total: dict = {}
            rows = []
            for item in items:
                line = lines.get(item.pk)
                ceiling = line.ceiling if line else ZERO
                moved = line.pre_golive_transfer if line else ZERO
                if item.is_reserve:
                    out = moved + sum(incoming.values(), ZERO)
                    row = {
                        "item": _item_ref(item),
                        "approved": ceiling,
                        "supplements": added,
                        "covered": -out,
                        "effective": ceiling + added - out,
                        "actual": ZERO,
                        "committed": ZERO,
                        "available": ceiling + added - out,
                        "historical": ZERO,
                        "ratio": None,
                        "status": ItemStatus.RESERVE,
                        "held": [],
                    }
                    reserve_row = row
                else:
                    before = line.pre_golive_actual if line else ZERO
                    covered = moved + incoming.get(item.pk, ZERO)
                    effective = ceiling + covered
                    actual = in_range.get(item.pk, ZERO) + (before if from_start else ZERO)
                    committed = held.get(item.pk, ZERO)
                    spent = to_date.get(item.pk, ZERO) + before
                    available = effective - spent - committed
                    used = spent + committed
                    if item.pk in stuck:
                        status = ItemStatus.HELD
                    elif available < 0:
                        status = ItemStatus.DEFICIT
                    elif available == 0 and used > 0:
                        status = ItemStatus.EXHAUSTED
                    elif used > 0 and used >= threshold * effective:
                        status = ItemStatus.WARNING
                    else:
                        status = ItemStatus.OK
                    row = {
                        "item": _item_ref(item),
                        "approved": ceiling,
                        "supplements": ZERO,
                        "covered": covered,
                        "effective": effective,
                        "actual": actual,
                        "committed": committed,
                        "available": available,
                        "historical": prior.take(item.pk),
                        "ratio": ratio(actual, effective),
                        "status": status,
                        "held": stuck.get(item.pk, []),
                    }
                    if not item.is_active and not any(
                        row[key]
                        for key in ("approved", "covered", "actual", "committed", "historical")
                    ):
                        # بند معطَّل لا رقم له في هذه السنة: لا يُعرض.
                        continue
                    _add(totals, row)
                row["status_label"] = ItemStatus.labels[row["status"]]
                _add(section_total, row)
                rows.append(row)
            _add(chapter_total, _closed(section_total))
            section_rows.append(
                {"id": section.pk, "name": section.name, "total": section_total, "items": rows}
            )
        _add(grand, _closed(chapter_total))
        chapters.append(
            {
                "no": chapter.no,
                "name": chapter.name,
                "total": chapter_total,
                "sections": section_rows,
            }
        )
    transfers = ReserveTransfer.objects.filter(budget=budget, status=TransferStatus.EXECUTED)
    return {
        "year": year.year,
        "date_from": date_from,
        "date_to": date_to,
        "year_to_date": from_start,
        "warning_threshold": threshold,
        "chapters": chapters,
        # مجموع البنود التي يُصرف منها، ثم الاحتياط، ثم الإجمالي العام بهما.
        "items_total": _closed(totals),
        "reserve": reserve_row,
        "grand_total": _closed(grand),
        "historical": prior.summary(),
        "transfers_count": transfers.filter(journal_entry__date__lte=date_to).count(),
        "held_count": len({row["voucher"] for rows in stuck.values() for row in rows}),
    }


# ---------- الاحتياط ----------


def transfer_row(transfer: ReserveTransfer, user=None) -> dict:
    waiting = (
        reserve_service.pending_seats(transfer)
        if transfer.status == TransferStatus.PENDING_MEMBERS
        else []
    )
    seat = reserve_service.seat_of(user) if user is not None else None
    cap = authority.capacity(user) if user is not None else None
    pending = transfer.status == TransferStatus.PENDING_MEMBERS
    mine = False
    if pending and seat is not None:
        name = seat[0]
        mine = (
            any(row["seat"] == name and row["user"] in (None, user.pk) for row in waiting)
            and not transfer.confirmations.filter(user=user).exists()
        )
    auditor = cap is not None and cap.role == Role.INTERNAL_AUDITOR
    return {
        "id": transfer.pk,
        "year": transfer.budget.fiscal_year.year,
        "to_item": _item_ref(transfer.to_item),
        "amount": transfer.amount,
        "status": transfer.status,
        "status_label": transfer.get_status_display(),
        "meeting_date": transfer.meeting_date,
        "attendees": transfer.attendees,
        "minutes": transfer.minutes,
        "held_voucher": transfer.held_voucher_id,
        "to_cash_account": (
            {
                "id": transfer.to_cash_account.pk,
                "code": transfer.to_cash_account.code,
                "name": transfer.to_cash_account.name,
            }
            if transfer.to_cash_account_id
            else None
        ),
        "created_by": transfer.created_by.full_name,
        "created_at": transfer.created_at,
        "executed_at": transfer.executed_at,
        "entry": transfer.journal_entry.number if transfer.journal_entry_id else None,
        "confirmations": [
            {
                "seat": row.seat,
                "label": Role(row.seat).label if row.seat in Role.values else "عضو اللجنة",
                "user": row.user.full_name,
                "acting": row.acting_for_id is not None,
                "confirmed_at": row.confirmed_at,
            }
            for row in transfer.confirmations.select_related("user").order_by("id")
        ],
        "waiting": [row["label"] for row in waiting],
        "can_confirm": mine,
        "can_execute": pending and auditor and not waiting,
        "can_withdraw": pending and auditor,
    }


def supplement_row(row: ReserveSupplement, user=None) -> dict:
    cap = authority.capacity(user) if user is not None else None
    return {
        "id": row.pk,
        "year": row.budget.fiscal_year.year,
        "amount": row.amount,
        "status": row.status,
        "status_label": row.get_status_display(),
        "decision": row.decision,
        "note": row.note,
        "entered_by": row.entered_by.full_name,
        "created_at": row.created_at,
        "confirmed_by": row.confirmed_by.full_name if row.confirmed_by_id else None,
        "decided_at": row.decided_at,
        "entry": row.journal_entry.number if row.journal_entry_id else None,
        "can_decide": row.status == SupplementStatus.PENDING_DEAN
        and cap is not None
        and cap.role == Role.DEAN,
    }


def reserve(user, budget: Budget) -> dict:
    """موقف الاحتياط ومناقلاته واعتماداته الإضافية، وما يستطيعه المستخدم عليها."""
    cap = authority.capacity(user)
    position = availability.reserve_position(budget)
    policy = FinancialPolicy.load()
    open_year = budget.fiscal_year.status == YearStatus.OPEN
    approved = budget.status == BudgetStatus.APPROVED
    transfers = (
        ReserveTransfer.objects.filter(budget=budget)
        .select_related(
            "budget__fiscal_year",
            "to_item",
            "minutes",
            "to_cash_account",
            "created_by",
            "journal_entry",
        )
        .order_by("-id")
    )
    supplements = (
        ReserveSupplement.objects.filter(budget=budget)
        .select_related(
            "budget__fiscal_year", "decision", "entered_by", "confirmed_by", "journal_entry"
        )
        .order_by("-id")
    )
    deficits = []
    if approved:
        for item_id, row in availability.positions(budget).items():
            if not row.is_reserve and row.available < 0:
                deficits.append((item_id, -row.available))
    items = BudgetItem.objects.in_bulk([item_id for item_id, _ in deficits])
    return {
        "year": budget.fiscal_year.year,
        "approved": approved,
        "ceiling": position.ceiling,
        "supplements": position.supplements,
        "transferred": -position.covered,
        "available": position.available,
        "member_confirmation": policy.reserve_transfer_member_confirmation,
        # حين يكون لمال الاحتياط حساب مستقل تلزم المناقلة حساباً جارياً يستلمه.
        "needs_cash_account": policy.reserve_cash_account_id is not None,
        "deficits": [
            {"item": _item_ref(items[item_id]), "amount": amount}
            for item_id, amount in sorted(deficits, key=lambda pair: items[pair[0]].code)
        ],
        "held": [
            {
                "voucher": row["voucher"],
                "title": row["title"],
                "description": row["description"],
                "item": _item_ref(BudgetItem.objects.get(pk=row["item"])),
                "overrun": row["overrun"],
            }
            for row in (hooks.held_vouchers(budget) if approved else [])
        ],
        "transfers": [transfer_row(row, user) for row in transfers],
        "supplement_requests": [supplement_row(row, user) for row in supplements],
        "can_transfer": approved and open_year and cap.role == Role.INTERNAL_AUDITOR,
        "can_supplement": approved and open_year and cap.role == Role.VICE_DEAN,
    }


# ---------- ما ينتظرني ----------


class PendingKind:
    BUDGET = "BUDGET"
    RESERVE_SUPPLEMENT = "RESERVE_SUPPLEMENT"
    RESERVE_TRANSFER = "RESERVE_TRANSFER"

    choices = [
        (BUDGET, "موازنة"),
        (RESERVE_SUPPLEMENT, "اعتماد إضافي للاحتياط"),
        (RESERVE_TRANSFER, "مناقلة من الاحتياط"),
    ]


def pending(user) -> list[dict]:
    """ما يقف عند المستخدم من الموازنة: تأكيد العميد، وتأكيد عضو اللجنة، وتنفيذ المراجع."""
    cap = authority.capacity(user)
    items = []
    if cap.role == Role.DEAN:
        budgets = Budget.objects.select_related("fiscal_year", "entered_by", "document")
        for budget in budgets.filter(status=BudgetStatus.PENDING_DEAN):
            total = sum((line.ceiling for line in budget.lines.all()), ZERO)
            items.append(
                {
                    "kind": PendingKind.BUDGET,
                    "id": budget.pk,
                    "year": budget.fiscal_year.year,
                    "action": "CONFIRM",
                    "title": "اعتماد الموازنة",
                    "subject": f"موازنة سنة {budget.fiscal_year.year}",
                    "amount": total,
                    "requested_by": budget.entered_by.full_name,
                    "created_at": budget.submitted_at,
                    "attachment": budget.document,
                }
            )
        rows = ReserveSupplement.objects.select_related(
            "budget__fiscal_year", "entered_by", "decision"
        )
        for row in rows.filter(status=SupplementStatus.PENDING_DEAN):
            items.append(
                {
                    "kind": PendingKind.RESERVE_SUPPLEMENT,
                    "id": row.pk,
                    "year": row.budget.fiscal_year.year,
                    "action": "CONFIRM",
                    "title": "اعتماد إضافي للاحتياط",
                    "subject": f"احتياط موازنة سنة {row.budget.fiscal_year.year}",
                    "amount": row.amount,
                    "requested_by": row.entered_by.full_name,
                    "created_at": row.created_at,
                    "attachment": row.decision,
                }
            )
    transfers = ReserveTransfer.objects.select_related(
        "budget__fiscal_year",
        "to_item",
        "created_by",
        "minutes",
        "to_cash_account",
        "journal_entry",
    ).filter(status=TransferStatus.PENDING_MEMBERS)
    for transfer in transfers:
        row = transfer_row(transfer, user)
        action = "CONFIRM" if row["can_confirm"] else "EXECUTE" if row["can_execute"] else None
        if action is None:
            continue
        items.append(
            {
                "kind": PendingKind.RESERVE_TRANSFER,
                "id": transfer.pk,
                "year": row["year"],
                "action": action,
                "title": "مناقلة من الاحتياط",
                "subject": f"إلى البند {transfer.to_item.code} {transfer.to_item.name}",
                "amount": transfer.amount,
                "requested_by": transfer.created_by.full_name,
                "created_at": transfer.created_at,
                "attachment": transfer.minutes,
            }
        )
    items.sort(key=lambda item: item["created_at"])
    return items
