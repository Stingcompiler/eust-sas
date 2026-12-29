"""أشكال عرض العقود والأصول: كل رقم مشتق يُحسب في الخادم (R64)."""

from core import time
from core.models import User
from registers import assets, lease_services, leases
from registers.models import FixedAsset, Lease
from vouchers.models import POSTED, VoucherLine


def _account(account) -> dict:
    return {"id": account.pk, "code": account.code, "name": account.name}


def _voucher(voucher) -> dict:
    return {
        "id": voucher.pk,
        "type": voucher.type,
        "type_label": voucher.get_type_display(),
        "number": voucher.number,
        "year": voucher.fiscal_year.year if voucher.fiscal_year_id else None,
        "date": voucher.effective_date or voucher.date,
    }


# ---------- العقود ----------


def _month(row: leases.Month, today) -> dict:
    return {
        "month": row.month,
        "due_on": row.due_on,
        "rent": row.rent,
        "paid": row.paid,
        "remaining": row.remaining,
        "is_due": row.is_due,
        "overdue": row.overdue,
        "days_late": row.age(today) if row.overdue else None,
    }


def lease_row(row: leases.Standing) -> dict:
    lease = row.lease
    return {
        "id": lease.pk,
        "tenant": {"id": lease.tenant.root.pk, "name": lease.tenant.root.name},
        "premises": {
            "id": lease.premises_id,
            "name": lease.premises.name,
            "location": lease.premises.location,
        },
        "monthly_rent": lease.monthly_rent,
        "start_date": lease.start_date,
        "end_date": lease.end_date,
        "ended_on": lease.ended_on,
        "due_day": lease.due_day,
        "deposit_amount": lease.deposit_amount,
        "status": lease.status,
        "status_label": lease.get_status_display(),
        "due": row.due,
        "paid": row.paid,
        "prepaid": row.prepaid,
        "overdue": row.overdue,
        "overdue_months": row.overdue_months,
        "ages": [
            {"key": key, "label": label, "amount": row.ages[key]}
            for key, label, _ in leases.BUCKETS
        ],
        "deposit_held": row.deposit,
    }


def lease_list(user: User) -> dict:
    today = time.today()
    rows = [leases.standing(lease, today) for lease in leases.rows()]
    counted = [row for row in rows if row.lease.status in leases.COLLECTABLE]
    # التأمين للسلسلة كلها، فلا يُجمع مرتين لعقد وما جدّده.
    deposits = {tuple(leases.chain(row.lease)): row.deposit for row in counted}
    zero = leases.ZERO
    return {
        "today": today,
        "can_create": lease_services.can_manage(user),
        "totals": {
            "due": sum((row.due for row in counted), zero),
            "paid": sum((row.paid for row in counted), zero),
            "overdue": sum((row.overdue for row in counted), zero),
            "deposit_held": sum(deposits.values(), zero),
        },
        "rows": [lease_row(row) for row in rows],
    }


def lease_detail(user: User, lease: Lease) -> dict:
    today = time.today()
    row = leases.standing(lease, today)
    receipts = (
        VoucherLine.objects.filter(lease=lease, voucher__status__in=POSTED)
        .select_related("voucher__fiscal_year", "account")
        .order_by("-voucher__effective_date", "-voucher_id", "line_no")
    )
    successor = lease.successors.exclude(status="REJECTED").first()
    return {
        **lease_row(row),
        "attachment": lease.attachment,
        "entered_by": lease.entered_by.full_name,
        "confirmed_by": lease.confirmed_by.full_name if lease.confirmed_by else None,
        "confirmed_at": lease.confirmed_at,
        "rejection_reason": lease.rejection_reason,
        "supersedes": lease.supersedes_id,
        "superseded_by": successor.pk if successor else None,
        "months": [_month(month, today) for month in row.months],
        "movements": [
            {
                "id": line.pk,
                "voucher": _voucher(line.voucher),
                "account": _account(line.account),
                "rent_month": line.rent_month,
                "amount": line.amount,
            }
            for line in receipts
        ],
        "actions": lease_services.actions_for(user, lease),
    }


def _open_months(lease: Lease, exclude_voucher) -> list[dict]:
    pending = leases.pending_by_month(lease, exclude=exclude_voucher)
    return [
        {
            "month": row.month,
            "due_on": row.due_on,
            "remaining": max(row.remaining - pending.get(row.month, leases.ZERO), leases.ZERO),
        }
        for row in leases.months(lease)
    ]


def lease_options(exclude_voucher=None, *, deposits_only: bool = False) -> list[dict]:
    """عقود يُربط بها سطر السند، وشهور كل عقد وما بقي من كل شهر لهذا السند.

    `deposits_only` لمن يردّ التأمين: العقود التي بقي تأمينها، بلا شهورها ولا إيجارها.
    """
    found = []
    for lease in leases.rows().filter(status__in=leases.COLLECTABLE):
        held = max(leases.deposit_held(lease), leases.ZERO)
        if deposits_only and not held:
            continue
        months = [] if deposits_only else _open_months(lease, exclude_voucher)
        found.append(
            {
                "id": lease.pk,
                "tenant": {"id": lease.tenant.root.pk, "name": lease.tenant.root.name},
                "premises": lease.premises.name,
                "status": lease.status,
                "status_label": lease.get_status_display(),
                "deposit_held": held,
                "months": months,
            }
        )
    return found


# ---------- الأصول ----------


def asset_row(asset: FixedAsset) -> dict:
    return {
        "id": asset.pk,
        "description": asset.description,
        "serial_no": asset.serial_no,
        "account": _account(asset.account),
        "location": asset.location,
        "keeper": asset.keeper,
        "acquired_on": asset.acquired_on,
        "cost": asset.cost,
        "status": asset.status,
        "status_label": asset.get_status_display(),
    }


def asset_detail(user: User, asset: FixedAsset) -> dict:
    recoveries = asset.recoveries.filter(journal_entry__isnull=False).select_related("request")
    return {
        **asset_row(asset),
        "voucher": _voucher(asset.voucher_line.voucher),
        "voucher_line_no": asset.voucher_line.line_no,
        "disposal_decision": asset.disposal_decision,
        "changes": [
            {
                "id": row.pk,
                "changed_on": row.changed_on,
                "from_location": row.from_location,
                "to_location": row.to_location,
                "from_keeper": row.from_keeper,
                "to_keeper": row.to_keeper,
                "from_status": row.from_status,
                "from_status_label": row.get_from_status_display(),
                "to_status": row.to_status,
                "to_status_label": row.get_to_status_display(),
                "note": row.note,
                "recorded_by": row.recorded_by.full_name,
            }
            for row in asset.changes.select_related("recorded_by")
        ],
        "recoveries": [
            {
                "id": row.pk,
                "request": row.request_id,
                "kind": row.kind,
                "kind_label": row.get_kind_display(),
                "amount": row.amount,
            }
            for row in recoveries
        ],
        "actions": assets.actions_for(user, asset),
    }


def asset_match() -> dict:
    rows = [row for row in assets.match() if row.count or row.ledger or row.cards]
    zero = assets.ZERO
    return {
        "matched": not any(row.difference for row in rows),
        "cards_total": sum((row.cards for row in rows), zero),
        "ledger_total": sum((row.ledger for row in rows), zero),
        "accounts": [
            {
                "account": _account(row.account),
                "count": row.count,
                "cards": row.cards,
                "ledger": row.ledger,
                "difference": abs(row.difference),
                # أي الجانبين أكبر حين يختلفان.
                "larger": "" if not row.difference else "LEDGER" if row.difference > 0 else "CARDS",
            }
            for row in rows
        ],
    }
