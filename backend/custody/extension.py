"""قواعد سندي العهدة في مسار السند (`vouchers.extensions`، القسم 11).

- `CUSTODY_ISSUE`: إنشاء عهدة أو رفع سقفها بـ `new_custody_ceiling`، أو استعاضة لتسوية مرحَّلة في
  حدود السقف القائم. السقف لا يتغير إلا أثراً لصرف السند.
- `CUSTODY_SETTLEMENT`: لا تتجاوز الرصيد غير المسوّى (R12)، وكل سطر في سقف العملية وبنود الأمين (R43).
"""

from decimal import Decimal

from core import audit
from custody import standing
from custody.models import Custodian
from custody.standing import ZERO
from vouchers import extensions
from vouchers.models import EDITABLE, POSTED, Voucher, VoucherStatus, VoucherType
from vouchers.rules import CUSTODY_TYPES, Problem, is_opening_correction, opening_changes


def _money(value: Decimal) -> str:
    return f"{value:,.2f}"


def _editing(draft) -> bool:
    """ما زال عند المُعدّ. بعد الإرسال يُحاسَب على الحدود التي أُرسل بها، والمال خرج فعلاً."""
    return draft.voucher is None or draft.voucher.status in EDITABLE


def _custodian(draft) -> list[Problem]:
    custodian = draft.custodian
    if custodian is None:
        return [Problem("CUSTODIAN_REQUIRED", "اختر أمين العهدة.", "custodian", incomplete=True)]
    if not custodian.is_active:
        return [Problem("CUSTODIAN_INACTIVE", f"عهدة {custodian.name} معطَّلة.", "custodian")]
    return []


# ---------- صرف العهدة ----------


def _issue_problems(draft) -> list[Problem]:
    found = _custodian(draft)
    custodian = draft.custodian
    if draft.cash_returned:
        found.append(
            Problem("CASH_RETURNED_NOT_ALLOWED", "النقد المُعاد في سند التسوية.", "cash_returned")
        )
    if len(draft.lines) > 1:
        found.append(Problem("CUSTODY_SINGLE_LINE", "سند صرف العهدة سطر واحد لأمين واحد.", "lines"))
    if custodian is not None:
        for no, line in enumerate(draft.lines, start=1):
            if line.account.pk != custodian.account_id or line.root_payee != custodian.payee:
                found.append(
                    Problem(
                        "CUSTODIAN_LINE_MISMATCH",
                        f"سطر السند على حساب عهدة {custodian.name} وباسمه.",
                        "account",
                        no,
                    )
                )
    raising, settlement = draft.new_custody_ceiling, draft.replenishes
    if raising is not None and settlement is not None:
        found.append(
            Problem(
                "CUSTODY_ISSUE_AMBIGUOUS",
                "السند إما استعاضة لتسوية وإما رفع للسقف، لا الاثنان.",
                "replenishes",
            )
        )
        return found
    if raising is None and settlement is None:
        found.append(
            Problem(
                "CUSTODY_CEILING_REQUIRED",
                "اكتب سقف العهدة الجديد، أو اختر التسوية التي يستعيضها السند.",
                "new_custody_ceiling",
                incomplete=True,
            )
        )
        return found
    if custodian is None:
        return found
    if raising is not None and raising <= custodian.ceiling:
        found.append(
            Problem(
                "CUSTODY_CEILING_NOT_RAISED",
                f"السقف الجديد يزيد على السقف القائم، وهو {_money(custodian.ceiling)}. "
                "ما دونه استعاضة لتسوية.",
                "new_custody_ceiling",
                details={"ceiling": f"{custodian.ceiling:.2f}"},
            )
        )
    if settlement is not None:
        found += _replenishes(draft, custodian, settlement)
    return found + _within_ceiling(draft, custodian)


def _replenishes(draft, custodian: Custodian, settlement: Voucher) -> list[Problem]:
    if (
        settlement.type != VoucherType.CUSTODY_SETTLEMENT
        or settlement.status != VoucherStatus.PAID
        or settlement.custodian_id != custodian.pk
    ):
        message = f"اختر تسوية مرحَّلة من عهدة {custodian.name}."
        return [Problem("REPLENISH_INVALID", message, "replenishes")]
    if (
        not standing.open_settlements(custodian, exclude=draft.voucher)
        .filter(pk=settlement.pk)
        .exists()
    ):
        message = "لهذه التسوية سند استعاضة آخر."
        return [Problem("REPLENISH_USED", message, "replenishes")]
    return []


def _within_ceiling(draft, custodian: Custodian) -> list[Problem]:
    """الرصيد بعد الصرف لا يتجاوز السقف. وعند الإعداد يُحسب معه ما ينتظر الصرف للأمين نفسه."""
    raising = draft.new_custody_ceiling
    ceiling = raising if raising is not None else custodian.ceiling
    held = standing.balance(custodian)
    if _editing(draft):
        held += standing.pending_issues(
            custodian, exclude=draft.voucher, replenishments_only=raising is None
        )
    amount = sum((line.amount for line in draft.lines), ZERO)
    if held + amount <= ceiling:
        return []
    room = max(ceiling - held, ZERO)
    return [
        Problem(
            "CUSTODY_CEILING_EXCEEDED",
            f"المبلغ يرفع العهدة فوق سقفها {_money(ceiling)}. المتاح حتى السقف {_money(room)}.",
            "amount",
            1,
            {"ceiling": f"{ceiling:.2f}", "room": f"{room:.2f}", "requested": f"{amount:.2f}"},
        )
    ]


# ---------- التسوية ----------


def _settlement_problems(draft) -> list[Problem]:
    found = _custodian(draft)
    if draft.new_custody_ceiling is not None or draft.replenishes is not None:
        found.append(
            Problem(
                "CUSTODY_FIELDS_NOT_ALLOWED",
                "السقف والاستعاضة لسند صرف العهدة وحده.",
                "new_custody_ceiling",
            )
        )
    custodian = draft.custodian
    if custodian is None:
        return found
    if _editing(draft):
        found += _line_limits(draft, custodian)
    return found + _unsettled(draft, custodian)


def _line_limits(draft, custodian: Custodian) -> list[Problem]:
    """R43. الحد والبنود كما هي عند الإرسال: تغييرها بعده لا يحبس تسوية خرج مالها."""
    found = []
    allowed = set(custodian.allowed_items.values_list("pk", flat=True))
    item_of = standing.items_of({line.account for line in draft.lines})
    for no, line in enumerate(draft.lines, start=1):
        if line.amount > custodian.per_txn_limit:
            found.append(
                Problem(
                    "CUSTODY_TXN_LIMIT",
                    f"المبلغ {_money(line.amount)} أكبر من سقف العملية في عهدة "
                    f"{custodian.name}، وهو {_money(custodian.per_txn_limit)}.",
                    "amount",
                    no,
                    {"limit": f"{custodian.per_txn_limit:.2f}"},
                )
            )
        if item_of[line.account.pk] not in allowed:
            found.append(
                Problem(
                    "CUSTODY_ITEM_NOT_ALLOWED",
                    f"الحساب {line.account.code} {line.account.name} ليس من بنود عهدة "
                    f"{custodian.name}.",
                    "account",
                    no,
                    {"account": line.account.code},
                )
            )
    return found


def _unsettled(draft, custodian: Custodian) -> list[Problem]:
    """R12. عند الإعداد يُطرح ما قُدّمت به تسويات أخرى: المبلغ نفسه لا يُسوّى مرتين."""
    total = sum((line.amount for line in draft.lines), ZERO) + draft.cash_returned
    left = standing.balance(custodian)
    if _editing(draft):
        left -= standing.pending_settlements(custodian, exclude=draft.voucher)
    if total <= left:
        return []
    left = max(left, ZERO)
    return [
        Problem(
            "CUSTODY_EXCEEDED",
            f"التسوية {_money(total)} أكبر من الرصيد غير المسوّى في عهدة {custodian.name}، "
            f"وهو {_money(left)}.",
            "lines",
            details={"balance": f"{left:.2f}", "requested": f"{total:.2f}"},
        )
    ]


def _correction_problems(draft) -> list[Problem]:
    """تصحيح القيد الافتتاحي (QUESTIONS 291): لا يرفع رصيد عهدة فوق سقفها القائم."""
    found = []
    for row in opening_changes(draft.corrects_voucher, draft.lines):
        if row.payee is None or row.difference <= 0:
            continue
        custodian = Custodian.objects.filter(
            payee=row.payee, account=row.account, ceiling__gt=0
        ).first()
        if custodian is None:
            continue
        held = standing.balance(custodian) + row.difference
        if held > custodian.ceiling:
            found.append(
                Problem(
                    "CUSTODY_CEILING_EXCEEDED",
                    f"التصحيح يرفع رصيد عهدة {custodian.name} إلى {_money(held)}، فوق سقفها "
                    f"{_money(custodian.ceiling)}.",
                    "amount",
                    row.line_no,
                    {"ceiling": f"{custodian.ceiling:.2f}", "balance": f"{held:.2f}"},
                )
            )
    return found


# ---------- التسجيل في مسار السند ----------


class CustodyExtension(extensions.Extension):
    def problems(self, draft):
        if draft.type == VoucherType.CUSTODY_ISSUE:
            return _issue_problems(draft)
        if draft.type == VoucherType.CUSTODY_SETTLEMENT:
            return _settlement_problems(draft)
        posted = draft.voucher is not None and draft.voucher.status in POSTED
        if is_opening_correction(draft) and not posted:
            return _correction_problems(draft)
        if (
            draft.custodian is not None
            or draft.new_custody_ceiling is not None
            or draft.replenishes is not None
            or draft.cash_returned
        ):
            message = "أمين العهدة وسقفها لسندي العهدة وحدهما."
            return [Problem("CUSTODY_FIELDS_NOT_ALLOWED", message, "custodian")]
        return []

    def posted(self, voucher):
        """السقف الجديد يسري مع صرف سنده، في المعاملة نفسها."""
        if voucher.type != VoucherType.CUSTODY_ISSUE or voucher.new_custody_ceiling is None:
            return
        custodian = Custodian.objects.select_for_update().get(pk=voucher.custodian_id)
        before, custodian.ceiling = custodian.ceiling, voucher.new_custody_ceiling
        custodian.save(update_fields=["ceiling", "updated_at"])
        step = voucher.steps.order_by("-id").first()
        audit.record(
            action="CUSTODY_CEILING_CHANGED",
            object_type="Custodian",
            object_id=custodian.pk,
            before={"ceiling": f"{before:.2f}"},
            after={"ceiling": f"{custodian.ceiling:.2f}", "voucher": voucher.pk},
            user=step.actor,
            acting_for=step.acting_for_id,
        )

    def snapshot(self, voucher, computed):
        if voucher.type not in CUSTODY_TYPES:
            return {}
        custodian, settlement = voucher.custodian, voucher.replenishes
        return {
            "custody": {
                "custodian": {"id": custodian.pk, "name": custodian.name},
                "new_ceiling": f"{voucher.new_custody_ceiling:.2f}"
                if voucher.new_custody_ceiling is not None
                else None,
                "cash_returned": f"{voucher.cash_returned:.2f}",
                "replenishes": settlement.pk if settlement is not None else None,
            }
        }


extensions.register(CustodyExtension())
