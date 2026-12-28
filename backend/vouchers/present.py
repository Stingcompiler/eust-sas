"""ما يعود من مسارات السندات: أشكال العرض تُبنى هنا من السند وحسبته، ولا منطق مالي فيها.

كل رقم مشتق (المجاميع، الصافي، القيد المتوقع، عمر السند) يُحسب هنا في الخادم (R64).
"""

from django.db.models import Q

from budgets import control
from core import time
from core.models import OrgSettings, User
from core.roles import Role
from ledger.models import JournalEntry
from vouchers import reversal, rules, services
from vouchers.drafts import Draft
from vouchers.models import EDITABLE, POSTED, WAITING, LineKind, Recovery, Voucher
from workflow.models import ApprovalStep
from workflow.paths import STATION_ROLE, Action, Path, Station


def _account(account) -> dict | None:
    if account is None:
        return None
    return {
        "id": account.pk,
        "code": account.code,
        "name": account.name,
        "kind": account.kind,
        "currency": account.currency,
    }


def _payee(payee) -> dict | None:
    return {"id": payee.pk, "name": payee.name} if payee is not None else None


def _age_days(voucher: Voucher) -> int | None:
    if voucher.arrived_at is None:
        return None
    arrived = voucher.arrived_at.astimezone(time.org_tz()).date()
    return (time.today() - arrived).days


def summary(voucher: Voucher) -> dict:
    return {
        "id": voucher.pk,
        "type": voucher.type,
        "type_label": voucher.get_type_display(),
        "status": voucher.status,
        "status_label": voucher.get_status_display(),
        "version": voucher.version,
        "revision": voucher.revision,
        "number": voucher.number,
        "year": voucher.fiscal_year.year if voucher.fiscal_year_id else None,
        "payment_order_no": voucher.payment_order_no,
        "payment_order_year": voucher.payment_order_year,
        "date": voucher.date,
        "effective_date": voucher.effective_date,
        "description": voucher.description,
        "net_total": voucher.net_total,
        "cash_account": _account(voucher.cash_account),
        "journal_purpose": voucher.journal_purpose,
        "journal_purpose_label": voucher.get_journal_purpose_display()
        if voucher.journal_purpose
        else "",
        "current_station": voucher.current_station,
        "current_station_label": voucher.get_current_station_display()
        if voucher.current_station
        else "",
        "created_by": voucher.created_by.full_name,
        "late_entry": voucher.late_entry,
        "waiting_since": voucher.arrived_at,
        "age_days": _age_days(voucher),
    }


def issue(problem: rules.Problem) -> dict:
    return {
        "code": problem.code,
        "message": problem.message,
        "field": problem.field,
        "line": problem.line,
        "blocks_save": not problem.incomplete,
    }


def preview(result: services.Preview) -> dict:
    computed = result.computation
    return {
        "gross_total": computed.gross_total,
        "deductions_total": computed.deductions_total,
        "net_total": computed.net_total,
        "college_cost": computed.college_cost,
        "currency": computed.currency,
        "payees": services.payee_rows(computed),
        "lines": services.line_rows(computed),
        "deductions": services.deduction_rows(computed),
        "rules": services.rule_rows(computed),
        "entry": services.entry_rows(computed),
        "fc": services.fc_row(computed),
        "budget": list(computed.budget),
        "issues": [issue(problem) for problem in result.problems],
        "can_submit": not result.problems,
    }


def _step(step: ApprovalStep) -> dict:
    return {
        "id": step.pk,
        "version": step.version,
        "station": step.station,
        "station_label": step.get_station_display(),
        "action": step.action,
        "action_label": step.get_action_display(),
        "actor": step.actor.full_name,
        "actor_id": step.actor_id,
        # الموقّع نائب: اسم الأصيل الذي وقّع عنه (القسم 17.3).
        "acting_for": step.acting_for.principal.full_name if step.acting_for_id else None,
        "reason": step.reason,
        "paper_signed_on": step.paper_signed_on,
        # السنة التي فُحصت عليها الموازنة أو رُحّل فيها السند بهذه الخطوة (القسم 15.5).
        "budget_year": step.fiscal_year.year if step.fiscal_year_id else None,
        "at": step.at,
    }


def steps_of(voucher: Voucher, version: int | None = None) -> list[dict]:
    rows = voucher.steps.select_related("actor", "acting_for__principal", "fiscal_year")
    if version is not None:
        rows = rows.filter(version=version)
    return [_step(step) for step in rows]


_SIGNING = (Action.SUBMIT, Action.APPROVE, Action.PAY, Action.CONFIRM)
# إعادة فحص المراجع بعد تغيّر السنة توقيع على النسخة. إعادة الحسبة عند الصرف ليست توقيعاً.
_YEAR_RECHECK = Q(action=Action.RECHECK, station=Station.INTERNAL_AUDITOR)


def route_of(voucher: Voucher, stations: list[str], version: int) -> list[dict]:
    """محطات النسخة بترتيبها: من وقّع ومتى، وأين يقف السند. منها خانات التوقيع في المطبوع."""
    signing = Q(action__in=_SIGNING) | _YEAR_RECHECK
    signed = {
        step.station: step
        for step in voucher.steps.filter(signing, version=version)
        .select_related("actor", "acting_for__principal")
        .order_by("id")
    }
    current = voucher.current_station if voucher.version == version else ""
    rows = []
    for station in stations:
        # سند عاد إلى المراجع بتغيّر السنة يقف عنده: توقيعه السابق على سنة انتهت لا يُعرض توقيعاً.
        step = None if station == current else signed.get(station)
        role = STATION_ROLE.get(station)
        state = "DONE" if step else "CURRENT" if station == current else "PENDING"
        rows.append(
            {
                "station": station,
                "station_label": Station(station).label,
                "role_label": Role(role).label if role else "",
                "state": state,
                "signer": step.actor.full_name if step else None,
                "acting_for": step.acting_for.principal.full_name
                if step and step.acting_for_id
                else None,
                "paper_signed_on": step.paper_signed_on if step else None,
                "at": step.at if step else None,
            }
        )
    return rows


def posted_entry(entry: JournalEntry) -> dict:
    lines = entry.lines.select_related("account", "payee").order_by("line_no")
    return {
        "number": entry.number,
        "year": entry.fiscal_year.year,
        "date": entry.date,
        "source": entry.source,
        "lines": [
            {
                "line_no": line.line_no,
                "account": {
                    "id": line.account_id,
                    "code": line.account.code,
                    "name": line.account.name,
                },
                "debit": f"{line.debit:.2f}",
                "credit": f"{line.credit:.2f}",
                "description": line.description,
                "payee": _payee(line.payee),
                "fc_amount": f"{line.fc_amount:.2f}" if line.fc_amount is not None else None,
                "fx_rate": line.fx_rate,
            }
            for line in lines
        ],
    }


def _lease(lease) -> dict | None:
    if lease is None:
        return None
    return {
        "id": lease.pk,
        "tenant": lease.tenant.root.name,
        "premises": lease.premises.name,
    }


def _reconciliation(rec) -> dict | None:
    if rec is None:
        return None
    return {
        "id": rec.pk,
        "account": {"id": rec.account_id, "code": rec.account.code, "name": rec.account.name},
        "year": rec.period.fiscal_year.year,
        "month": rec.period.month,
        "status": rec.status,
        "status_label": rec.get_status_display(),
    }


def _bearing_account(line) -> dict | None:
    bearing = line.bearing_line
    if bearing is None:
        return None
    account = bearing.account
    return {"id": account.pk, "code": account.code, "name": account.name}


def _corrects(voucher: Voucher | None) -> dict | None:
    if voucher is None:
        return None
    return {
        "id": voucher.pk,
        "type": voucher.type,
        "type_label": voucher.get_type_display(),
        "number": voucher.number,
        "year": voucher.fiscal_year.year if voucher.fiscal_year_id else None,
        "description": voucher.description,
        "cash_account": _account(voucher.cash_account),
        "net_total": voucher.net_total,
    }


def _custodian(custodian) -> dict | None:
    if custodian is None:
        return None
    return {
        "id": custodian.pk,
        "name": custodian.payee.name,
        "account": _account(custodian.account),
    }


def detail(user: User, voucher: Voucher) -> dict:
    path = voucher.path
    if voucher.versions.exists() and voucher.status not in EDITABLE:
        stations = services.current_snapshot(voucher)["route"]
    else:
        # لم يُرسل بعد: المسار الذي سيأخذه لو أُرسل الآن.
        draft = Draft.from_voucher(voucher)
        path = rules.path_for(draft)
        stations = list(rules.route_for(draft))
    entry = None
    if voucher.status in POSTED:
        entry = posted_entry(
            JournalEntry.objects.select_related("fiscal_year").get(pk=voucher.journal_entry_id)
        )
    # ما أدخله المُعدّ. السطور المولَّدة في `preview.deductions` بقواعدها.
    lines = voucher.lines.filter(kind=LineKind.NORMAL).select_related(
        "account",
        "payee",
        "bearing_line__account",
        "lease__tenant__merged_into",
        "lease__premises",
    )
    lines = lines.prefetch_related("assets")
    actions = services.actions_for(user, voucher)
    if reversal.can_request(user, voucher):
        actions.append("REVERSE")
    links = voucher.attachment_links.select_related("attachment")
    described = services.describe(voucher)
    return {
        **summary(voucher),
        "path": path,
        "path_label": Path(path).label,
        "confirmed_at": voucher.confirmed_at,
        "payment_method": voucher.payment_method,
        "payment_method_label": voucher.get_payment_method_display()
        if voucher.payment_method
        else "",
        "reference_no": voucher.reference_no,
        "party": voucher.party,
        "approval_ref": voucher.approval_ref,
        "gross_total": voucher.gross_total,
        "deductions_total": voucher.deductions_total,
        "late_entry_reason": voucher.late_entry_reason,
        "paper_ref": voucher.paper_ref,
        "corrects_voucher": _corrects(voucher.corrects_voucher),
        "created_by_id": voucher.created_by_id,
        "advance_installments": voucher.advance_installments,
        "advance_first_month": voucher.advance_first_month,
        "custodian": _custodian(voucher.custodian),
        "new_custody_ceiling": voucher.new_custody_ceiling,
        "replenishes": _corrects(voucher.replenishes),
        "cash_returned": voucher.cash_returned,
        "fx_rate": voucher.fx_rate,
        "reconciliation": _reconciliation(voucher.reconciliation),
        "reversals": [
            {
                "id": row.pk,
                "case": row.case,
                "case_label": row.get_case_display(),
                "status": row.status,
                "status_label": row.get_status_display(),
                "requested_at": row.created_at,
            }
            for row in voucher.reversals.order_by("-id")
        ],
        # خرج ماله قبل الفحص: إلغاؤه بسبب ومرفق يثبت رد المبلغ (القسم 12.5).
        "cancel_needs_proof": control.has_post_fact(voucher),
        "payroll_run": getattr(getattr(voucher, "payroll_run", None), "pk", None),
        "lines": [
            {
                "id": line.pk,
                "line_no": line.line_no,
                "account": _account(line.account),
                "amount": line.amount,
                "debit": line.debit,
                "credit": line.credit,
                "description": line.description,
                "payee": _payee(line.payee),
                "kind": line.kind,
                "fc_amount": line.fc_amount,
                "fx_rate": line.fx_rate,
                "staff_advance": line.staff_advance_id,
                "overtime_order": line.overtime_order_id,
                "lease": _lease(line.lease),
                "rent_month": line.rent_month,
                "assets": list(line.assets.all()),
                "recovery": line.recovery,
                "recovery_label": line.get_recovery_display()
                if line.recovery != Recovery.NONE
                else "",
                "recovered_amount": line.recovered_amount,
                "reclassified": line.reclassified,
                "bearing_account": _bearing_account(line),
            }
            for line in lines
        ],
        "attachments": [
            {
                "id": link.attachment_id,
                "original_name": link.attachment.original_name,
                "mime": link.attachment.mime,
                "size": link.attachment.size,
                "removed": link.removed_version is not None,
            }
            for link in links
        ],
        "route": route_of(voucher, stations, voucher.version),
        "steps": steps_of(voucher),
        "versions": [
            {
                "version": row.version,
                "submitted_at": row.submitted_at,
                "starts_at_station": row.starts_at_station,
                "sha256": row.sha256,
            }
            for row in voucher.versions.all()
        ],
        "preview": preview(described),
        "will_recheck": services.will_recheck(voucher),
        "recheck": services.recheck_changes(voucher),
        "entry": entry,
        "actions": actions,
        "in_approval": voucher.status in WAITING,
    }


def version(voucher: Voucher, number: int) -> dict | None:
    row = voucher.versions.filter(version=number).first()
    if row is None:
        return None
    return {
        "version": row.version,
        "submitted_at": row.submitted_at,
        "starts_at_station": row.starts_at_station,
        "sha256": row.sha256,
        "is_current": row.version == voucher.version,
        "snapshot": row.snapshot,
        "route": route_of(voucher, row.snapshot["route"], row.version),
        "steps": steps_of(voucher, row.version),
    }


def printable(user: User, voucher: Voucher) -> dict:
    """بيانات السند المطبوع (DESIGN_SYSTEM 8.1): ترويسة المؤسسة، السند، وخانات توقيع محطاته."""
    org = OrgSettings.load()
    return {
        "org": {"name": org.name, "logo": org.logo_url},
        "printed_at": time.now(),
        "printed_by": user.full_name,
        "voucher": detail(user, voucher),
    }
