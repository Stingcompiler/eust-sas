"""أشكال عرض العهد: كل رقم هنا من دفتر الأستاذ أو من سندات لم تُرحَّل، ويُحسب في الخادم (R64)."""

import datetime

from core import time
from custody import services, standing
from custody.models import Custodian, CustodyCount
from custody.standing import ZERO
from ledger import balances
from ledger.models import EntrySource
from vouchers import rules
from vouchers.models import Voucher, VoucherType


def _account(account) -> dict:
    return {"id": account.pk, "code": account.code, "name": account.name}


def _source_label(source: str) -> str:
    """اسم نوع السند. ما لا سند له بنوعه على عهدة: الافتتاحي والعكس."""
    others = {EntrySource.OPENING: "رصيد افتتاحي", EntrySource.REVERSAL: "عكس"}
    if source in others:
        return others[source]
    return VoucherType(source).label if source in VoucherType.values else source


def _buckets(aging: standing.Aging) -> list[dict]:
    return [
        {"key": key, "label": label, "amount": aging.buckets[key]}
        for key, label in standing.AGE_CHOICES
    ]


def count(row: CustodyCount) -> dict:
    return {
        "id": row.pk,
        "custodian": row.custodian_id,
        "custodian_name": row.custodian.payee.name,
        "counted_at": row.counted_at,
        "cash_counted": row.cash_counted,
        "receipts_total": row.receipts_total,
        "expected": row.expected,
        "difference": row.difference,
        "note": row.note,
        "counted_by": row.counted_by.full_name,
    }


def custodian(row: Custodian) -> dict:
    last = services.last_count(row)
    return {
        "id": row.pk,
        "name": row.payee.name,
        "payee": row.payee_id,
        "account": _account(row.account),
        "ceiling": row.ceiling,
        "per_txn_limit": row.per_txn_limit,
        "allowed_items": [
            {"id": item.pk, "code": item.code, "name": item.name}
            for item in sorted(row.allowed_items.all(), key=lambda item: item.code)
        ],
        "is_active": row.is_active,
        "balance": standing.balance(row),
        "pending_settlements": standing.pending_settlements(row),
        "can_set_ceiling": services.opening_ceiling_allowed(row),
        "last_counted_at": last.counted_at if last is not None else None,
    }


def option(row: Custodian, line_accounts, item_of: dict, exclude: Voucher | None) -> dict:
    """ما يحتاجه مُعدّ سند العهدة: الحساب، والمتاح، والحسابات المسموحة، والتسويات غير المستعاضة."""
    held = standing.balance(row)
    settling = standing.pending_settlements(row, exclude=exclude)
    waiting = standing.pending_issues(row, exclude=exclude, replenishments_only=True)
    allowed = {item.pk for item in row.allowed_items.all()}
    return {
        "id": row.pk,
        "name": row.payee.name,
        "payee": row.payee_id,
        "account": _account(row.account),
        "ceiling": row.ceiling,
        "per_txn_limit": row.per_txn_limit,
        "balance": held,
        "unsettled": max(held - settling, ZERO),
        "room": max(row.ceiling - held - waiting, ZERO),
        "accounts": [account.pk for account in line_accounts if item_of[account.pk] in allowed],
        "open_settlements": [
            {
                "id": voucher.pk,
                "number": voucher.number,
                "year": voucher.fiscal_year.year,
                "date": voucher.effective_date,
                "description": voucher.description,
                "amount": voucher.gross_total,
            }
            for voucher in standing.open_settlements(row, exclude=exclude)
        ],
    }


def options(exclude: Voucher | None = None) -> list[dict]:
    line_accounts = rules.line_accounts(VoucherType.CUSTODY_SETTLEMENT)
    item_of = standing.items_of(line_accounts)
    return [
        option(row, line_accounts, item_of, exclude)
        for row in services.custodians().filter(is_active=True)
    ]


def statement(row: Custodian, date_from: datetime.date, date_to: datetime.date) -> dict:
    """كشف العهدة (القسم 11): المصروف والمسوّى والرصيد بأعماره في نهاية المدى، وحركات المدى."""
    aging = standing.aging(row, as_of=date_to)
    found = balances.statement(row.account, date_from=date_from, date_to=date_to, payee=row.payee)
    vouchers = dict(
        Voucher.objects.filter(
            journal_entry__in={line.entry_id for line in found.lines}
        ).values_list("journal_entry", "pk")
    )
    return {
        "custodian": custodian(row),
        "date_from": date_from,
        "date_to": date_to,
        "issued": aging.issued,
        "settled": aging.settled,
        "unsettled": aging.balance,
        "buckets": _buckets(aging),
        # ما قُدّم ولم يُرحَّل اليوم، لا في نهاية المدى: السند الواقف لا تاريخ قيد له.
        "pending_settlements": standing.pending_settlements(row)
        if date_to >= time.today()
        else ZERO,
        "opening": found.opening,
        "closing": found.closing,
        "movement_debit": found.movement.debit,
        "movement_credit": found.movement.credit,
        "lines": [
            {
                "line_id": line.line_id,
                "date": line.date,
                "source": line.source,
                "source_label": _source_label(line.source),
                "entry_number": line.number,
                "entry_year": line.year,
                "voucher": vouchers.get(line.entry_id),
                "description": line.description,
                "issued": line.debit,
                "settled": line.credit,
                "balance": line.balance,
            }
            for line in found.lines
        ],
    }
