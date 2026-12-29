"""السندات: الإعداد، الإرسال، الاعتماد، الإرجاع، الصرف والتأكيد، الإلغاء (القسم 8.3).

كل إجراء معاملة واحدة: قفل الكتابة المالية (`audit.lock()`) أولاً، ثم صف السند، ثم ما يليهما.
السند لا يأخذ رقماً ولا قيداً إلا في `pay` أو `confirm` (R20)، والقيد يُكتب بـ `post_entry()` وحدها.
"""

import datetime
import hashlib
import json
from dataclasses import dataclass
from decimal import Decimal

from django.db import transaction
from django.db.models import Q

from accounts.models import Account, Payee
from budgets import control, hooks
from core import attachments, audit, authority, time
from core.errors import AppError
from core.models import User
from ledger import services as ledger
from ledger.models import EntrySource
from ledger.services import Line
from vouchers import budget, calc, drafts, extensions, numbering, ports, reading, rules
from vouchers.calc import Computation
from vouchers.drafts import Draft
from vouchers.models import (
    EDITABLE,
    WAITING,
    JournalPurpose,
    LineKind,
    Voucher,
    VoucherAttachment,
    VoucherLine,
    VoucherStatus,
    VoucherType,
    VoucherVersion,
)
from workflow import engine, paths
from workflow.models import ApprovalStep
from workflow.paths import Action, Station

# R57: العمولة البنكية خصمها البنك فعلاً، فتدخل الفعلي ولو صار المتاح سالباً، بلا حجز ولا فحص.
_UNCHECKED = frozenset({VoucherType.BANK_CHARGE})


@dataclass(frozen=True)
class Preview:
    computation: Computation
    problems: list[rules.Problem]


# ---------- أدوات ----------


def _locked(voucher_id: int) -> Voucher:
    voucher = (
        Voucher.objects.select_for_update(of=("self",))
        .select_related("cash_account", "created_by", "corrects_voucher", "custodian__payee")
        .filter(pk=voucher_id)
        .first()
    )
    if voucher is None:
        raise AppError("NOT_FOUND", "السند غير موجود.", status_code=404)
    return voucher


def _expect(voucher: Voucher, version: int | None, statuses) -> None:
    """السند كما رآه المستخدم: نسخته وحالته. غير ذلك يعيد قراءته قبل أي إجراء."""
    if version is not None and voucher.version != version:
        raise AppError(
            "VOUCHER_CHANGED",
            "تغيّر السند منذ فتحته. أعد قراءته ثم نفّذ الإجراء.",
            status_code=409,
            details={"version": voucher.version},
        )
    if voucher.status not in statuses:
        raise AppError(
            "VOUCHER_STATE",
            f"السند في حالة «{voucher.get_status_display()}»، وهذا الإجراء لا يُنفَّذ فيها.",
            status_code=409,
            details={"status": voucher.status},
        )


def _expect_revision(voucher: Voucher, revision: int | None) -> None:
    """المسودة كما رآها مُعدّها: حُفظت من نافذة أخرى بعدها، فلا يُحفظ فوقها ولا يُرسل ما لم يره.

    تُفحص والسجل مقفل في المعاملة، قبل أي كتابة أو تثبيت نسخة أو حجز.
    """
    if revision is not None and voucher.revision != revision:
        raise AppError(
            "VOUCHER_DRAFT_CHANGED",
            "عُدّلت المسودة من نافذة أخرى بعد أن فتحتها. أعد قراءتها وراجع ما تغيّر قبل الحفظ "
            "أو الإرسال.",
            status_code=409,
            details={"revision": voucher.revision},
        )


def _require_preparer(actor: User, voucher: Voucher):
    if voucher.created_by_id != actor.pk:
        raise AppError("NOT_PREPARER", "السند يعدّله ويرسله مُعدّه وحده.", status_code=403)
    return authority.require_role(actor, *rules.PREPARERS[voucher.type])


def attachments_count(voucher: Voucher) -> int:
    return voucher.attachment_links.filter(removed_version__isnull=True).count()


def _money(value: Decimal) -> str:
    return f"{value:.2f}"


def _audit_view(voucher: Voucher) -> dict:
    return {
        "type": voucher.type,
        "path": voucher.path,
        "status": voucher.status,
        "version": voucher.version,
        "station": voucher.current_station,
        "description": voucher.description,
        "cash_account": voucher.cash_account.code if voucher.cash_account_id else None,
        "effective_date": voucher.effective_date.isoformat() if voucher.effective_date else None,
        "purpose": voucher.journal_purpose,
        "custodian": voucher.custodian_id,
        "new_custody_ceiling": _money(voucher.new_custody_ceiling)
        if voucher.new_custody_ceiling is not None
        else None,
        "replenishes": voucher.replenishes_id,
        "cash_returned": _money(voucher.cash_returned),
        "fx_rate": str(voucher.fx_rate) if voucher.fx_rate is not None else None,
        "reconciliation": voucher.reconciliation_id,
        "gross": _money(voucher.gross_total),
        "net": _money(voucher.net_total),
        "number": voucher.number,
        "lines": [
            {
                "account": line.account.code,
                "amount": _money(line.amount or line.debit or line.credit),
                "side": "D" if line.debit else "C" if line.credit else "",
                "payee": line.payee_id,
                "lease": line.lease_id,
                "rent_month": line.rent_month.isoformat() if line.rent_month else None,
                "assets": [
                    f"{card.description}: {_money(card.cost)}" for card in line.assets.all()
                ],
            }
            for line in voucher.lines.filter(kind=LineKind.NORMAL)
            .select_related("account")
            .prefetch_related("assets")
        ],
    }


def _record(action: str, voucher: Voucher, actor: User, cap, ip, *, before=None, extra=None):
    after = _audit_view(voucher)
    if extra:
        after.update(extra)
    audit.record(
        action=action,
        object_type="Voucher",
        object_id=voucher.pk,
        before=before,
        after=after,
        user=actor,
        acting_for=cap.acting_for,
        ip=ip,
    )


# ---------- المسودة ----------


def _write(voucher: Voucher, draft: Draft) -> None:
    """يكتب حقول المسودة وسطورها. المجاميع من الحسبة نفسها التي تُعرض وتُرحَّل."""
    voucher.description = draft.description
    voucher.cash_account = draft.cash_account
    voucher.payment_method = draft.payment_method
    voucher.reference_no = draft.reference_no
    voucher.party = draft.party
    voucher.approval_ref = draft.approval_ref
    voucher.journal_purpose = draft.journal_purpose
    voucher.corrects_voucher = draft.corrects_voucher
    voucher.late_entry = draft.late_entry
    voucher.late_entry_reason = draft.late_entry_reason if draft.late_entry else ""
    voucher.paper_ref = draft.paper_ref
    voucher.advance_installments = draft.advance_installments
    voucher.advance_first_month = draft.advance_first_month
    voucher.custodian = draft.custodian
    voucher.new_custody_ceiling = draft.new_custody_ceiling
    voucher.replenishes = draft.replenishes
    voucher.cash_returned = draft.cash_returned
    voucher.fx_rate = draft.fx_rate
    voucher.reconciliation = draft.reconciliation if voucher.type in _UNCHECKED else None
    voucher.path = rules.path_for(draft)
    dated = voucher.type in rules.DATED_BY_PREPARER
    voucher.effective_date = draft.effective_date if dated else None
    computed = calc.compute(draft, on_date=time.today())
    voucher.gross_total = computed.gross_total
    voucher.deductions_total = computed.deductions_total
    voucher.net_total = computed.net_total
    if voucher.pk is not None:
        voucher.revision += 1
    voucher.save()
    voucher.lines.all().delete()
    VoucherLine.objects.bulk_create(
        VoucherLine(
            voucher=voucher,
            line_no=no,
            account=line.account,
            amount=line.amount,
            debit=line.debit,
            credit=line.credit,
            description=line.description,
            payee=line.payee,
            fc_amount=line.fc_amount,
            fx_rate=line.fx_rate,
            staff_advance=line.staff_advance,
            overtime_order=line.overtime_order,
            lease=line.lease,
            rent_month=line.rent_month,
            kind=LineKind.NORMAL,
        )
        for no, line in enumerate(draft.lines, start=1)
    )
    extensions.written(voucher, draft)
    _store_generated(voucher, computed)


def _store_generated(voucher: Voucher, computed: Computation) -> list[VoucherLine]:
    """سطور الاستقطاع والدمغة كما حُسبت الآن، كل منها بنسخة قاعدته (R26). بترتيب `generated`."""
    extensions.store(voucher, computed)
    voucher.lines.exclude(kind=LineKind.NORMAL).delete()
    first = voucher.lines.count() + 1
    return VoucherLine.objects.bulk_create(
        VoucherLine(
            voucher=voucher,
            line_no=no,
            # ما تتحمله الكلية على حساب مصروفه، والمستقطع على حساب التزامه.
            account=item.debit_account or item.credit_account,
            amount=item.amount,
            description=item.description,
            payee=item.payee,
            kind=item.kind,
            rule=item.rule,
        )
        for no, item in enumerate(computed.generated, start=first)
    )


def _check_nets(draft: Draft, computed: Computation) -> None:
    for problem in rules.net_problems(draft, computed):
        raise problem.error()


def _entered_by_form(kind: str) -> None:
    """ما يُنشأ من نموذج السند. كشف المرتبات يولّده النظام من شاشته (القسم 10.2)."""
    if kind == VoucherType.PAYROLL:
        raise AppError(
            "PAYROLL_FROM_SCREEN",
            "كشف المرتبات يُولَّد ويُعدَّل من شاشة المرتبات.",
            status_code=409,
        )
    if kind not in rules.PREPARERS:
        raise AppError("VOUCHER_TYPE_UNAVAILABLE", "هذا النوع من السندات غير متاح بعد.")


@transaction.atomic
def create_voucher(actor: User, data: dict, *, ip: str | None = None) -> Voucher:
    kind = data["type"]
    _entered_by_form(kind)
    cap = authority.require_role(actor, *rules.PREPARERS[kind])
    draft = drafts.from_data(data)
    rules.check(draft, complete=False)
    audit.lock()
    voucher = Voucher(type=kind, created_by=actor, date=time.today())
    _write(voucher, draft)
    _record("VOUCHER_CREATED", voucher, actor, cap, ip)
    return voucher


@transaction.atomic
def update_voucher(
    actor: User,
    voucher_id: int,
    data: dict,
    *,
    revision: int | None = None,
    ip: str | None = None,
) -> Voucher:
    audit.lock()
    voucher = _locked(voucher_id)
    cap = _require_preparer(actor, voucher)
    _entered_by_form(voucher.type)
    _expect(voucher, None, EDITABLE)
    _expect_revision(voucher, revision)
    if voucher.journal_purpose == JournalPurpose.OPENING:
        raise AppError(
            "OPENING_FROM_WIZARD", "الأرصدة الافتتاحية تُعدَّل من معالج الإعداد.", status_code=409
        )
    draft = drafts.from_data(data, voucher=voucher)
    rules.check(draft, complete=False, attachments=attachments_count(voucher))
    before = _audit_view(voucher)
    _write(voucher, draft)
    _record("VOUCHER_UPDATED", voucher, actor, cap, ip, before=before)
    return voucher


@transaction.atomic
def delete_draft(actor: User, voucher_id: int, *, ip: str | None = None) -> None:
    """مسودة لم تُرسل قط تُحذف. ما أُرسل مرة يُلغى ولا يُحذف، فخطواته ونسخه باقية."""
    audit.lock()
    voucher = _locked(voucher_id)
    cap = _require_preparer(actor, voucher)
    if voucher.status != VoucherStatus.DRAFT or voucher.versions.exists():
        raise AppError(
            "VOUCHER_NOT_DRAFT",
            "السند أُرسل من قبل، فلا يُحذف. يمكنك إلغاؤه.",
            status_code=409,
        )
    before = _audit_view(voucher)
    for link in voucher.attachment_links.select_related("attachment"):
        attachment = link.attachment
        attachment.content_type, attachment.object_id = None, None
        attachment.save(update_fields=["content_type", "object_id"])
    pk = voucher.pk
    voucher.delete()
    audit.record(
        action="VOUCHER_DELETED",
        object_type="Voucher",
        object_id=pk,
        before=before,
        user=actor,
        acting_for=cap.acting_for,
        ip=ip,
    )


def preview(actor: User, data: dict) -> Preview:
    """معاينة مسودة لم تُحفظ (ARCHITECTURE 3.2). تحسب ولا تكتب."""
    kind = data["type"]
    _entered_by_form(kind)
    authority.require_role(actor, *rules.PREPARERS[kind])
    voucher = None
    if data.get("voucher"):
        voucher = Voucher.objects.filter(pk=data["voucher"], created_by=actor, type=kind).first()
        if voucher is None:
            raise AppError("NOT_FOUND", "السند غير موجود.", status_code=404)
    draft = drafts.from_data(data, voucher=voucher)
    count = attachments_count(voucher) if voucher is not None else 0
    computed = calc.compute(draft, on_date=time.today())
    return Preview(
        computed, rules.problems(draft, attachments=count) + rules.net_problems(draft, computed)
    )


def describe(voucher: Voucher) -> Preview:
    """حسبة السند المحفوظ، وما يمنع إرساله.

    المسودة تُحسب بقواعد اليوم. وما أُرسل يُعرض بسطوره المولَّدة المحفوظة مع نسخته: من يوقّع يرى
    الأرقام التي يوقّع عليها ولو تغيّرت قاعدة بعد الإرسال، وتغيّرها يقوله `will_recheck`.
    """
    draft = Draft.from_voucher(voucher)
    on_date = voucher.effective_date or time.today()
    stored = None
    if voucher.status not in EDITABLE:
        stored = ports.stored_lines(draft, voucher)
    computed = calc.compute(draft, on_date=on_date, generated=stored)
    found = []
    if voucher.status in EDITABLE:
        found = rules.problems(draft, attachments=attachments_count(voucher))
        found += rules.net_problems(draft, computed)
    return Preview(computed, found)


def will_recheck(voucher: Voucher) -> bool:
    """تغيّرت قاعدة بعد الإرسال: الصرف اليوم يفتح نسخة جديدة بدل أن يُصرف (D36)."""
    if voucher.status not in WAITING or voucher.path not in paths.PAY_PATHS:
        return False
    draft = Draft.from_voucher(voucher)
    today = time.today()
    computed = calc.compute(draft, on_date=today)
    if _differs(computed, current_snapshot(voucher)):
        return True
    if voucher.status != VoucherStatus.READY_TO_PAY:
        return False
    found = budget.effect(draft, computed.entry, today)
    step = _budget_step(voucher)
    approved = budget.amounts_of(step.budget_distribution) if step is not None else None
    return approved is None or (
        step.fiscal_year_id == _pk(found.year) and approved != found.amounts
    )


# ---------- المرفقات ----------


def _revised(voucher: Voucher) -> None:
    """مرفق أُضيف أو أُزيل: المسودة تغيّرت كما تتغيّر بحفظ سطورها."""
    voucher.revision += 1
    voucher.save(update_fields=["revision", "updated_at"])


@transaction.atomic
def add_attachment(
    actor: User, voucher_id: int, attachment_id: int, *, ip: str | None = None
) -> VoucherAttachment:
    audit.lock()
    voucher = _locked(voucher_id)
    cap = _require_preparer(actor, voucher)
    _expect(voucher, None, EDITABLE)
    attachment = attachments.claim(attachment_id, actor, required=True, what="المرفق")
    attachments.link(attachment, voucher)
    link = VoucherAttachment.objects.create(
        voucher=voucher, attachment=attachment, added_by=actor, added_version=voucher.version
    )
    _revised(voucher)
    audit.record(
        action="VOUCHER_ATTACHMENT_ADDED",
        object_type="Voucher",
        object_id=voucher.pk,
        after={"attachment": attachment.pk, "sha256": attachment.sha256},
        user=actor,
        acting_for=cap.acting_for,
        ip=ip,
    )
    return link


@transaction.atomic
def remove_attachment(
    actor: User, voucher_id: int, attachment_id: int, *, ip: str | None = None
) -> None:
    audit.lock()
    voucher = _locked(voucher_id)
    cap = _require_preparer(actor, voucher)
    _expect(voucher, None, EDITABLE)
    link = (
        voucher.attachment_links.select_related("attachment")
        .filter(attachment_id=attachment_id, removed_version__isnull=True)
        .first()
    )
    if link is None:
        raise AppError("NOT_FOUND", "المرفق غير موجود على هذا السند.", status_code=404)
    attachment = link.attachment
    if voucher.versions.exists():
        # دخل نسخة مثبَّتة أو قد يكون: يبقى مربوطاً لتُعرض نسخته كما اعتُمدت (R48).
        link.removed_version = voucher.version + 1
        link.save(update_fields=["removed_version"])
    else:
        link.delete()
        attachment.content_type, attachment.object_id = None, None
        attachment.save(update_fields=["content_type", "object_id"])
    _revised(voucher)
    audit.record(
        action="VOUCHER_ATTACHMENT_REMOVED",
        object_type="Voucher",
        object_id=voucher.pk,
        before={"attachment": attachment.pk, "sha256": attachment.sha256},
        user=actor,
        acting_for=cap.acting_for,
        ip=ip,
    )


# ---------- تثبيت النسخة (R48) ----------


def _account_ref(account: Account | None) -> dict | None:
    if account is None:
        return None
    return {"id": account.pk, "code": account.code, "name": account.name}


def _payee_ref(payee: Payee | None) -> dict | None:
    return {"id": payee.pk, "name": payee.name} if payee is not None else None


def entry_rows(computed: Computation) -> list[dict]:
    """القيد المتوقع كما يُعرض ويُثبَّت: بالترتيب الذي سيُرحَّل به."""
    return [
        {
            "line_no": no,
            "account": _account_ref(line.account),
            "debit": _money(line.debit),
            "credit": _money(line.credit),
            "description": line.description,
            "payee": _payee_ref(line.payee),
            "fc_amount": _money(line.fc_amount) if line.fc_amount is not None else None,
            "fx_rate": str(line.fx_rate) if line.fx_rate is not None else None,
        }
        for no, line in enumerate(computed.entry, start=1)
    ]


def fc_row(computed: Computation) -> dict | None:
    """حركة السند على حساب العملة الأجنبية، كما تُعرض وتُثبَّت (القسم 13.2)."""
    move = computed.fc
    if move is None:
        return None
    return {
        "currency": move.currency,
        "fc_amount": _money(move.fc_amount),
        "fx_rate": str(move.fx_rate),
        "value": _money(move.value),
        "exit_rate": str(move.exit_rate) if move.exit_rate is not None else None,
        "book": _money(move.book) if move.book is not None else None,
        "difference": _money(move.difference) if move.difference is not None else None,
    }


def payee_rows(computed: Computation) -> list[dict]:
    return [
        {
            "payee": _payee_ref(row.payee),
            "gross": _money(row.gross),
            "deductions": _money(row.deductions),
            "net": _money(row.net),
        }
        for row in computed.payees
    ]


def line_rows(computed: Computation) -> list[dict]:
    return [
        {
            "line_no": row.line_no,
            "amount": _money(row.amount),
            "deductions": _money(row.deductions),
            "net": _money(row.net),
        }
        for row in computed.lines
    ]


def rule_rows(computed: Computation) -> list[dict]:
    """مجموع كل قاعدة في السند: مبلغها، ومن يتحملها، والحساب الذي تقع عليه."""
    found: dict[str, dict] = {}
    for item in computed.generated:
        row = found.setdefault(
            item.rule.code,
            {
                "rule_code": item.rule.code,
                "name": item.description,
                "borne_by": item.rule.borne_by,
                "account": _account_ref(item.debit_account or item.credit_account),
                "amount": Decimal("0"),
                "count": 0,
            },
        )
        row["amount"] += item.amount
        row["count"] += 1
    return [{**row, "amount": _money(row["amount"])} for row in found.values()]


def deduction_rows(computed: Computation) -> list[dict]:
    return [
        {
            "kind": item.kind,
            "account": _account_ref(item.credit_account),
            "amount": _money(item.amount),
            "payee": _payee_ref(item.payee),
            "description": item.description,
            "rule_code": item.rule.code,
            "rule_effective_from": (
                item.rule.effective_from.isoformat() if item.rule.effective_from else None
            ),
        }
        for item in computed.generated
    ]


def _snapshot(
    voucher: Voucher, draft: Draft, computed: Computation, route, on_date: datetime.date
) -> dict:
    cash = draft.cash_account
    return {
        "type": voucher.type,
        "path": voucher.path,
        "version": voucher.version,
        "route": list(route),
        "computed_on": on_date.isoformat(),
        "description": draft.description,
        "date": voucher.date.isoformat(),
        "effective_date": draft.effective_date.isoformat() if draft.effective_date else None,
        "cash_account": _account_ref(cash),
        "currency": computed.currency,
        "fx_rate": str(draft.fx_rate) if draft.fx_rate is not None else None,
        "fc_amount": _money(computed.fc.fc_amount) if computed.fc is not None else None,
        "reconciliation": draft.reconciliation.pk if draft.reconciliation is not None else None,
        "payment_method": draft.payment_method,
        "reference_no": draft.reference_no,
        "party": draft.party,
        "approval_ref": draft.approval_ref,
        "journal_purpose": draft.journal_purpose,
        "corrects_voucher": draft.corrects_voucher.pk if draft.corrects_voucher else None,
        "late_entry": draft.late_entry,
        "late_entry_reason": draft.late_entry_reason,
        "paper_ref": draft.paper_ref,
        "lines": [
            {
                "line_no": no,
                "account": _account_ref(line.account),
                "amount": _money(line.amount),
                "debit": _money(line.debit),
                "credit": _money(line.credit),
                "description": line.description,
                "payee": _payee_ref(line.payee),
                "fc_amount": _money(line.fc_amount) if line.fc_amount is not None else None,
            }
            for no, line in enumerate(draft.lines, start=1)
        ],
        "attachments": [
            {
                "id": link.attachment_id,
                "sha256": link.attachment.sha256,
                "name": link.attachment.original_name,
            }
            for link in voucher.attachment_links.filter(
                removed_version__isnull=True
            ).select_related("attachment")
        ],
        "deductions": deduction_rows(computed),
        "totals": {
            "gross": _money(computed.gross_total),
            "deductions": _money(computed.deductions_total),
            "net": _money(computed.net_total),
        },
        "payees": payee_rows(computed),
        "college_cost": _money(computed.college_cost),
        "budget_distribution": list(computed.distribution),
        "entry": entry_rows(computed),
        **extensions.snapshot(voucher, computed),
    }


def _freeze(
    voucher: Voucher,
    draft: Draft,
    computed: Computation,
    route,
    *,
    starts_at: str,
    on_date: datetime.date,
) -> VoucherVersion:
    snapshot = _snapshot(voucher, draft, computed, route, on_date)
    canonical = json.dumps(snapshot, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return VoucherVersion.objects.create(
        voucher=voucher,
        version=voucher.version,
        submitted_at=time.now(),
        starts_at_station=starts_at,
        snapshot=snapshot,
        sha256=hashlib.sha256(canonical.encode("utf-8")).hexdigest(),
    )


def current_snapshot(voucher: Voucher) -> dict:
    return voucher.versions.get(version=voucher.version).snapshot


def recheck_changes(voucher: Voucher) -> dict | None:
    """ما اختلف في نسخة أعادت الحسبة فتحها عن سابقتها، ليراه من يعتمدها (D36). غيرها: لا شيء.

    نسخة الإرسال تبدأ من المُعدّ. التي تفتحها إعادة الحسبة عند الصرف أو انتقال السنة (D41) تبدأ
    من المدير المالي.
    """
    previous = voucher.version - 1
    shots = {
        row.version: row for row in voucher.versions.filter(version__in=(previous, voucher.version))
    }
    opened = shots.get(voucher.version)
    if opened is None or previous not in shots or opened.starts_at_station == Station.PREPARER:
        return None
    before, after = shots[previous].snapshot, opened.snapshot
    nets = {row["payee"]["id"] if row["payee"] else None: row for row in after["payees"]}
    payees = []
    for row in before["payees"]:
        now = nets.get(row["payee"]["id"] if row["payee"] else None)
        if now is not None and now["net"] != row["net"]:
            payees.append({"payee": now["payee"], "before": row["net"], "after": now["net"]})
    return {
        "from_version": previous,
        "net_before": before["totals"]["net"],
        "net_after": after["totals"]["net"],
        "college_cost_before": before["college_cost"],
        "college_cost_after": after["college_cost"],
        "payees": payees,
    }


def _store_totals(voucher: Voucher, computed: Computation) -> None:
    voucher.gross_total = computed.gross_total
    voucher.deductions_total = computed.deductions_total
    voucher.net_total = computed.net_total


def _title(voucher: Voucher) -> str:
    return f"{voucher.get_type_display()} بمبلغ {voucher.net_total:,.2f}"


# ---------- المسار ----------


@transaction.atomic
def submit(
    actor: User, voucher_id: int, *, revision: int | None = None, ip: str | None = None
) -> Voucher:
    """يرسل السند للاعتماد ويثبّت نسخته. إعادة تقديم سند مُرجَع نسخة جديدة من المحطة الأولى (R21).

    `revision`: مراجعة المسودة التي يراها المُعدّ. إن حُفظت بعدها من نافذة أخرى لا يُرسل شيء.
    """
    audit.lock()
    voucher = _locked(voucher_id)
    cap = _require_preparer(actor, voucher)
    _expect(voucher, None, EDITABLE)
    _expect_revision(voucher, revision)
    draft = Draft.from_voucher(voucher)
    extensions.gate(voucher, Station.PREPARER)
    rules.check(draft, complete=True, attachments=attachments_count(voucher))
    today = time.today()
    computed = calc.compute(draft, on_date=today)
    _check_nets(draft, computed)
    # المسار الساري لحظة الإرسال: تغييره بعدها لا يمس ما أُرسل (القسم 11).
    voucher.path = rules.path_for(draft)
    route = rules.route_for(draft)
    if voucher.status == VoucherStatus.RETURNED:
        voucher.version += 1
    _store_totals(voucher, computed)
    _store_generated(voucher, computed)
    _freeze(voucher, draft, computed, route, starts_at=route[0], on_date=today)
    if voucher.type in budget.POST_FACT_TYPES:
        # R57: المال خرج، فيُحجز أثره كاملاً من لحظة الإرسال ولو صار المتاح سالباً.
        found = budget.effect(draft, computed.entry, today)
        control.replace_post_fact(voucher, found.year, found.amounts)
    engine.record(voucher, station=Station.PREPARER, actor=actor, cap=cap, action=Action.SUBMIT)
    voucher.status = VoucherStatus.IN_APPROVAL
    voucher.current_station = route[1]
    voucher.arrived_at = time.now()
    voucher.save()
    _record("VOUCHER_SUBMITTED", voucher, actor, cap, ip)
    engine.notify_arrival(voucher, route[1], title=f"وصلك {_title(voucher)}")
    return voucher


def _station_signer(actor: User, voucher: Voucher):
    cap = engine.signer(actor, voucher.current_station)
    engine.check_segregation(voucher, actor, voucher.current_station)
    return cap


# ---------- الموازنة في المسار ----------


def _pk(row) -> int | None:
    return row.pk if row is not None else None


def _budget_step(voucher: Voucher) -> ApprovalStep | None:
    """خطوة المراجع التي فُحصت بها الموازنة للنسخة الحالية: سنتها وتوزيعها (R48)."""
    return (
        ApprovalStep.objects.filter(
            voucher=voucher,
            version=voucher.version,
            station=Station.INTERNAL_AUDITOR,
            action__in=(Action.APPROVE, Action.RECHECK),
            budget_distribution__isnull=False,
        )
        .order_by("-id")
        .first()
    )


def _check_date(voucher: Voucher, signed_on: datetime.date | None = None) -> datetime.date:
    """يوم فحص الموازنة: اليوم. ولسند صُرف ورقياً ثم أُدخل يوم توقيعه على الورق (القسم 8.5):
    سنته سنة صرفه الفعلي عند المراجع وعند الترحيل معاً، فلا يُفحص على سنة يوم إدخاله.

    يوم الصرف الفعلي إن عُرف مقدَّم على يوم التوقيع: سند وُقّع في سنة وصُرف في التي بعدها يعيده
    الصرف إلى المراجع بتاريخ صرفه (`_paid_in_another_year`)."""
    if not voucher.late_entry:
        return time.today()
    known = voucher.effective_date or signed_on
    return known or engine.last_paper_signature(voucher) or time.today()


def _stored_effect(voucher: Voucher, signed_on: datetime.date | None = None) -> budget.Effect:
    """أثر النسخة كما اعتُمدت: بسطورها المولَّدة المحفوظة، على سنة الفحص عند المراجع."""
    draft = Draft.from_voucher(voucher)
    on_date = _check_date(voucher, signed_on)
    computed = calc.compute(draft, on_date=on_date, generated=ports.stored_lines(draft, voucher))
    return budget.effect(draft, computed.entry, on_date)


def _budget_gate(
    voucher: Voucher, actor: User, cap, ip, *, signed_on: datetime.date | None = None
) -> tuple[budget.Effect, list]:
    """فحص المراجع (R22، R47). التجاوز يعلّق السند `ON_HOLD_BUDGET`، والنجاح يفرج عمّا كان معلَّقاً.

    تعيد أثر السند وما تجاوز. سنة بلا موازنة معتمدة ترفض الإجراء كله (R45): السند ينتظر بلا تعليق.
    """
    found = _stored_effect(voucher, signed_on)
    overruns = control.check(found.year, found.amounts, control.own_active(voucher, found.year))
    station = voucher.current_station
    if overruns:
        if voucher.status != VoucherStatus.ON_HOLD_BUDGET:
            reason = "السند " + control.describe(overruns)
            engine.record(
                voucher,
                station=station,
                actor=actor,
                cap=cap,
                action=Action.HOLD,
                reason=reason,
                fiscal_year=found.year,
                budget_distribution=found.rows,
            )
            voucher.status = VoucherStatus.ON_HOLD_BUDGET
            voucher.save()
            _record(
                "VOUCHER_HELD",
                voucher,
                actor,
                cap,
                ip,
                extra={"at_station": station, "overruns": control.overrun_rows(overruns)},
            )
            engine.notify_preparer(
                voucher,
                kind="VOUCHER_HELD",
                title=f"عُلِّق {_title(voucher)} على الموازنة",
                body=reason,
            )
        return found, overruns
    if voucher.status == VoucherStatus.ON_HOLD_BUDGET:
        _release_hold(voucher, actor, cap, ip, reason="اتسع المتاح للسند.")
    return found, []


def _release_hold(voucher: Voucher, actor: User, cap, ip, *, reason: str) -> None:
    engine.record(
        voucher,
        station=voucher.current_station,
        actor=actor,
        cap=cap,
        action=Action.RELEASE,
        reason=reason,
    )
    voucher.status = VoucherStatus.IN_APPROVAL
    voucher.save()
    _record("VOUCHER_RELEASED", voucher, actor, cap, ip)


@hooks.on_available_increased
def _release_covered(budget_row, actor: User, cap, ip) -> None:
    """القسم 12.3، الخطوة 7: بعد مناقلة، السند المعلَّق الذي صار يتسع له بنده يعود قابلاً للموافقة."""
    held = (
        Voucher.objects.select_for_update(of=("self",))
        .select_related("cash_account", "created_by", "corrects_voucher")
        .filter(status=VoucherStatus.ON_HOLD_BUDGET)
        .order_by("arrived_at", "id")
    )
    for voucher in held:
        found = _stored_effect(voucher)
        if _pk(found.year) != budget_row.fiscal_year_id:
            continue
        if control.check(found.year, found.amounts, control.own_active(voucher, found.year)):
            continue
        _release_hold(voucher, actor, cap, ip, reason="غُطّي التجاوز بمناقلة من الاحتياط.")
        engine.notify_arrival(
            voucher,
            voucher.current_station,
            title=f"غُطّي تجاوز {_title(voucher)} ويمكن الموافقة عليه",
        )


@hooks.held_vouchers_provider
def _held_on(budget_row) -> list[dict]:
    """ما يعلّمه تقرير الأداء: كل بند يتجاوزه سند معلَّق، بمبلغ تجاوزه."""
    rows = []
    held = Voucher.objects.filter(status=VoucherStatus.ON_HOLD_BUDGET).order_by("arrived_at", "id")
    for voucher in held.select_related("cash_account", "corrects_voucher"):
        found = _stored_effect(voucher)
        if _pk(found.year) != budget_row.fiscal_year_id:
            continue
        own = control.own_active(voucher, found.year)
        for row in control.peek(found.year, found.amounts, own):
            rows.append(
                {
                    "voucher": voucher.pk,
                    "title": _title(voucher),
                    "description": voucher.description,
                    "item": row.item.pk,
                    "overrun": row.amount,
                }
            )
    return rows


def approve(
    actor: User,
    voucher_id: int,
    *,
    version: int | None = None,
    paper_signed_on: datetime.date | None = None,
    ip: str | None = None,
) -> Voucher:
    """موافقة المحطة. عند المراجع يُفحص المتاح: إن تجاوزه السند عُلِّق وبقي التعليق، ورُفع `BUDGET_EXCEEDED`."""
    with transaction.atomic():
        voucher, overruns = _approve(actor, voucher_id, version, paper_signed_on, ip)
    if overruns:
        raise control.exceeded(overruns, held=True)
    return voucher


def _approve(
    actor: User,
    voucher_id: int,
    version: int | None,
    paper_signed_on: datetime.date | None,
    ip: str | None,
):
    audit.lock()
    voucher = _locked(voucher_id)
    _expect(voucher, version, (VoucherStatus.IN_APPROVAL, VoucherStatus.ON_HOLD_BUDGET))
    route = current_snapshot(voucher)["route"]
    station = voucher.current_station
    onward = engine.following(route, station)
    if onward is None:
        verb = "تصرف" if voucher.path in paths.PAY_PATHS else "تؤكد"
        raise AppError(
            "FINAL_STATION",
            f"هذه آخر محطة في المسار: {verb} السند ولا توافق عليه.",
            status_code=409,
        )
    cap = _station_signer(actor, voucher)
    signed_on = rules.paper_signature(voucher, paper_signed_on)
    on_pay_path = voucher.path in paths.PAY_PATHS
    checked = {}
    extensions.gate(voucher, station)
    action = Action.APPROVE
    if station == Station.INTERNAL_AUDITOR:
        # القسم 15.5: نسخة وافق عليها المراجع ثم عادت إليه بتغيّر السنة: موافقته إعادة فحص.
        if _budget_step(voucher) is not None:
            action = Action.RECHECK
        found, overruns = _budget_gate(voucher, actor, cap, ip, signed_on=signed_on)
        if overruns:
            return voucher, overruns
        # حجز واحد لكل بند. ما له حجز قائم (تسوية عهدة) لا يأخذ ثانياً.
        if found.amounts:
            control.reserve(voucher, found.year, found.amounts)
        checked = {"fiscal_year": found.year, "budget_distribution": found.rows}
    if station == Station.FINANCE_MANAGER and on_pay_path and voucher.payment_order_no is None:
        # أمر الدفع يصدره المدير المالي، مرة واحدة للسند.
        year = time.today().year
        voucher.payment_order_no = numbering.take_order(year)
        voucher.payment_order_year = year
    engine.record(
        voucher,
        station=station,
        actor=actor,
        cap=cap,
        action=action,
        paper_signed_on=signed_on,
        **checked,
    )
    voucher.current_station = onward
    voucher.arrived_at = time.now()
    if on_pay_path and engine.following(route, onward) is None:
        voucher.status = VoucherStatus.READY_TO_PAY
    voucher.save()
    extra = {"at_station": station}
    if signed_on is not None:
        extra["paper_signed_on"] = signed_on
    if action == Action.RECHECK:
        extra["rechecked_for_year"] = found.year.year
    _record("VOUCHER_APPROVED", voucher, actor, cap, ip, extra=extra)
    engine.notify_arrival(voucher, onward, title=f"وصلك {_title(voucher)}")
    if checked:
        control.warn(checked["fiscal_year"], found.amounts)
    return voucher, []


@transaction.atomic
def return_voucher(
    actor: User,
    voucher_id: int,
    *,
    reason: str,
    version: int | None = None,
    ip: str | None = None,
) -> Voucher:
    """R21: أي محطة تعيد السند إلى مُعدّه بسبب مكتوب."""
    audit.lock()
    voucher = _locked(voucher_id)
    _expect(voucher, version, WAITING)
    reason = " ".join(reason.split())
    if len(reason) < 5:
        raise AppError(
            "RETURN_REASON_REQUIRED",
            "اكتب سبب الإرجاع ليصحّح المُعدّ سنده.",
            fields={"reason": ["اكتب سبب الإرجاع."]},
        )
    cap = _station_signer(actor, voucher)
    station = voucher.current_station
    engine.record(
        voucher, station=station, actor=actor, cap=cap, action=Action.RETURN, reason=reason
    )
    voucher.status = VoucherStatus.RETURNED
    voucher.current_station = ""
    voucher.arrived_at = time.now()
    voucher.save()
    # حجز السند العادي يتحرر بإرجاعه. حجز ما خرج ماله يبقى (القسم 12.5).
    control.release(voucher, "أُرجع السند إلى مُعدّه.")
    _record("VOUCHER_RETURNED", voucher, actor, cap, ip, extra={"at_station": station})
    engine.notify_preparer(
        voucher, kind="VOUCHER_RETURNED", title=f"أُعيد إليك {_title(voucher)}", body=reason
    )
    return voucher


@transaction.atomic
def cancel(
    actor: User,
    voucher_id: int,
    *,
    reason: str = "",
    attachment_id: int | None = None,
    ip: str | None = None,
) -> Voucher:
    """المُعدّ يلغي سنداً أُرسل ولم يُرحَّل. المسودة التي لم تُرسل تُحذف.

    سند خرج ماله قبل الفحص (حجز `POST_FACT`) لا يُلغى إلا بسبب ومرفق يثبت رد المبلغ (القسم 12.5).
    """
    audit.lock()
    voucher = _locked(voucher_id)
    cap = _require_preparer(actor, voucher)
    if voucher.status == VoucherStatus.DRAFT and not voucher.versions.exists():
        raise AppError("VOUCHER_IS_DRAFT", "مسودة لم تُرسل: احذفها بدل إلغائها.", status_code=409)
    _expect(voucher, None, (*WAITING, VoucherStatus.RETURNED))
    before = _audit_view(voucher)
    if control.has_post_fact(voucher):
        control.release_post_fact(voucher, actor, reason=reason, attachment_id=attachment_id)
    control.release(voucher, "أُلغي السند.")
    voucher.status = VoucherStatus.CANCELLED
    voucher.current_station = ""
    voucher.arrived_at = None
    voucher.save()
    extensions.cancelled(voucher)
    extra = {"reason": " ".join(reason.split())} if reason.strip() else None
    _record("VOUCHER_CANCELLED", voucher, actor, cap, ip, before=before, extra=extra)
    return voucher


# ---------- الترحيل ----------


def _differs(computed: Computation, approved: dict) -> bool:
    """R48: صافي مستفيد أو تكلفة الكلية أو العملة غير ما اعتُمد. المدموج يُقارن بأصله."""
    ids = [row["payee"]["id"] for row in approved["payees"] if row["payee"]]
    roots = {
        p.pk: p.root.pk for p in Payee.objects.select_related("merged_into").filter(pk__in=ids)
    }
    before: dict[int | None, Decimal] = {}
    for row in approved["payees"]:
        key = roots.get(row["payee"]["id"]) if row["payee"] else None
        before[key] = before.get(key, Decimal("0")) + Decimal(row["net"])
    now = {(row.payee.pk if row.payee else None): row.net for row in computed.payees}
    return (
        before != now
        or Decimal(approved["college_cost"]) != computed.college_cost
        or approved["currency"] != computed.currency
    )


def _distribution_differs(voucher: Voucher, draft: Draft, computed, date) -> bool:
    """R48: توزيع الصرف على البنود غير ما فحصه المراجع وحُفظ مع خطوته.

    اختلاف السنة وحده ليس اختلاف توزيع: السند العادي يعود إلى المراجع في مهمة أول يوم من السنة
    (القسم 15.5)، فلا يُصرف هنا. وسند أُدخل متأخراً يسبقه `_paid_in_another_year`.
    """
    found = budget.effect(draft, computed.entry, date)
    step = _budget_step(voucher)
    approved = budget.amounts_of(step.budget_distribution) if step is not None else None
    if approved is None:
        # نسخة وافق عليها المراجع قبل أن يُفحص توزيعها: تعود إليه بنسخة جديدة.
        return bool(found.amounts)
    if step.fiscal_year_id == _pk(found.year):
        return approved != found.amounts
    if not approved and not found.amounts:
        return False
    raise AppError(
        "BUDGET_YEAR_CHANGED",
        "فُحصت موازنة السند على سنة غير سنة تاريخ الصرف. يعود إلى المراجع الداخلي ليفحصه "
        "على موازنة سنة الصرف.",
        status_code=409,
        fields={"effective_date": ["سنة غير التي فُحص عليها السند."]},
    )


def _post(
    voucher: Voucher,
    actor: User,
    cap,
    draft: Draft,
    computed: Computation,
    *,
    date: datetime.date,
    action: str,
    ip: str | None,
) -> Voucher:
    """الرقم والقيد في معاملة الإجراء نفسها (R20). الرقم آخراً، بعد كل فحص قد يرفض."""
    if (computed.gross_total, computed.net_total) != (voucher.gross_total, voucher.net_total):
        raise AppError(
            "TOTALS_MISMATCH", "مجاميع السند لا تطابق سطوره. أعد السند إلى مُعدّه.", status_code=409
        )
    # R47: المبلغ النهائي ناقصاً حجز النسخة لا يتجاوز المتاح. ما حُجز عند المراجع يمر بحجزه.
    found = budget.effect(draft, computed.entry, date)
    if voucher.type not in _UNCHECKED:
        overruns = control.check(found.year, found.amounts, control.own_active(voucher, found.year))
        if overruns:
            raise control.exceeded(overruns)
    opening = voucher.journal_purpose == JournalPurpose.OPENING
    # تصحيح أرصدة افتتاحية: يُعكس القيد الساري كله أولاً، والصحيح يُرحَّل بعده في المعاملة نفسها.
    original = _reverse_opening(voucher, actor, cap, ip) if opening else None
    # القاعدة نفسها قد تكون جُدّدت بالقيمة ذاتها: يُحفظ ما رُحّل به فعلاً.
    generated = _store_generated(voucher, computed)
    entry = ledger.post_entry(
        date=date,
        description=voucher.description,
        source=EntrySource.OPENING if opening else voucher.type,
        lines=[
            Line(
                account=line.account,
                debit=line.debit,
                credit=line.credit,
                description=line.description,
                payee=line.payee,
                fc_amount=line.fc_amount,
                fx_rate=line.fx_rate,
                voucher_line=line.voucher_line
                if line.generated is None
                else generated[line.generated],
            )
            for line in computed.entry
        ],
        posted_by=actor,
        voucher=voucher,
        adjustment=voucher.journal_purpose == JournalPurpose.YEAR_END_ADJUSTMENT,
        ip=ip,
    )
    if entry is None:
        raise AppError("VOUCHER_EMPTY", "السند بلا مبلغ، فلا يُرحَّل.")
    track_lines(entry)
    station = voucher.current_station
    engine.record(
        voucher,
        station=station,
        actor=actor,
        cap=cap,
        action=action,
        fiscal_year=entry.fiscal_year,
        budget_distribution=found.rows,
        # يوم الصرف الفعلي هو يوم توقيع الخزينة على الورق.
        paper_signed_on=date if voucher.late_entry else None,
    )
    # الحجز يُستهلك مع القيد في المعاملة نفسها، مرة واحدة. وما بقي للسند على سنة أخرى يتحرر.
    control.consume(voucher, entry.fiscal_year)
    control.release(voucher, "رُحّل السند.", kinds=control.ALL_KINDS)
    voucher.number = numbering.take_number(voucher.type, entry.fiscal_year.year)
    voucher.fiscal_year = entry.fiscal_year
    voucher.journal_entry = entry
    voucher.effective_date = date
    voucher.confirmed_at = time.now()
    voucher.status = VoucherStatus.PAID
    voucher.current_station = ""
    voucher.arrived_at = None
    voucher.save()
    if original is not None:
        extensions.replaced(original, voucher)
    else:
        extensions.posted(voucher)
    name = "VOUCHER_PAID" if action == Action.PAY else "VOUCHER_CONFIRMED"
    _record(
        name,
        voucher,
        actor,
        cap,
        ip,
        extra={"at_station": station, "year": entry.fiscal_year.year, "entry": entry.number},
    )
    engine.notify_preparer(voucher, kind="VOUCHER_POSTED", title=f"رُحّل {_title(voucher)}")
    control.warn(entry.fiscal_year, found.amounts)
    return voucher


def _reverse_opening(voucher: Voucher, actor: User, cap, ip: str | None) -> Voucher | None:
    """يعكس القيد الافتتاحي الذي يصححه `voucher` ويجعله «معكوس». None: ليس تصحيحاً.

    يبقى الأصل بسطوره وقيده، وقيد عكسه مربوط به (`reverses`)، وما حل محله يشير إليه
    (`corrects_voucher`). يُستدعى قبل ترحيل الصحيح، والاثنان في معاملة التأكيد نفسها.
    """
    if voucher.corrects_voucher_id is None:
        return None
    original = (
        Voucher.objects.select_for_update(of=("self",))
        .select_related("journal_entry", "fiscal_year")
        .get(pk=voucher.corrects_voucher_id)
    )
    if original.journal_purpose != JournalPurpose.OPENING or original.status != VoucherStatus.PAID:
        raise AppError(
            "OPENING_CORRECTION_STALE",
            "القيد الافتتاحي الذي يصححه هذا التصحيح لم يعد سارياً.",
            status_code=409,
        )
    before = _audit_view(original)
    counter = ledger.reverse_opening(
        original.journal_entry,
        description=f"عكس القيد الافتتاحي رقم {original.number} لتصحيحه: {voucher.description}",
        posted_by=actor,
        voucher=original,
        ip=ip,
    )
    original.status = VoucherStatus.REVERSED
    original.save(update_fields=["status", "updated_at"])
    _record(
        "OPENING_REVERSED",
        original,
        actor,
        cap,
        ip,
        before=before,
        extra={
            "entry": counter.number,
            "year": counter.fiscal_year.year,
            "replaced_by": voucher.pk,
            "reason": voucher.description,
        },
    )
    return original


def track_lines(entry) -> None:
    """R56: كل سطر سند يعرف سطر القيد الذي حمّل مبلغه. عند الترحيل هو الأصل وهو الحامل.

    سطر تتحمله الكلية (دمغة، حصة تأمين) له سطران في القيد: مصروفه هو الذي يحمل المبلغ.
    """
    carrying = {}
    for line in entry.lines.filter(voucher_line__isnull=False).order_by("line_no"):
        if line.voucher_line_id not in carrying or line.debit:
            carrying[line.voucher_line_id] = line
    for line_id, line in carrying.items():
        VoucherLine.objects.filter(pk=line_id).update(origin_line=line, bearing_line=line)


def _paid_in_another_year(voucher: Voucher, draft: Draft, computed, date) -> dict | None:
    """القسم 8.5 و R48: سند أُدخل متأخراً وفحصه المراجع على سنة غير سنة صرفه الفعلي.

    يوم التوقيع على الورق في سنة ويوم الصرف في التي بعدها: موازنة سنة الصرف لم يفحصها أحد. تعيد
    ما يُسجَّل مع إعادة الفحص، أو None إن طابقت السنة أو لم يمس السند بنداً في أي منهما.
    """
    step = _budget_step(voucher)
    if not voucher.late_entry or step is None:
        return None
    found = budget.effect(draft, computed.entry, date)
    if step.fiscal_year_id == _pk(found.year):
        return None
    if not budget.amounts_of(step.budget_distribution) and not found.amounts:
        return None
    signed_on = engine.last_paper_signature(voucher)
    return {
        "paid_on": date.isoformat(),
        "paper_signed_on": signed_on.isoformat() if signed_on else None,
        "checked_year": step.fiscal_year.year if step.fiscal_year else None,
        "pay_year": found.year.year if found.year else None,
    }


def _recheck(
    voucher: Voucher, actor: User, cap, draft: Draft, computed, date, ip, *, moved: dict | None
) -> Voucher:
    """D36: الحسبة اختلفت عمّا اعتُمد. لا يُصرف شيء، ونسخة بالأرقام الجديدة تبدأ من المدير المالي.

    `moved`: سند أُدخل متأخراً وصُرف في سنة غير التي فُحص عليها. يُحفظ يوم صرفه الفعلي على السند،
    فيفحصه المراجع على موازنة سنته.
    """
    why = "اختلفت حسبة الصرف"
    if moved is not None:
        why = f"تاريخ الصرف الفعلي في سنة {moved['pay_year']}، وفُحص السند على سنة أخرى"
        voucher.effective_date = date
    engine.record(
        voucher,
        station=voucher.current_station,
        actor=actor,
        cap=cap,
        action=Action.RECHECK,
        reason=f"{why}.",
    )
    before = _audit_view(voucher)
    start = reopen_version(voucher, draft, computed, date, reason=f"{why}، وفُتحت نسخة جديدة.")
    _record("VOUCHER_RECHECK", voucher, actor, cap, ip, before=before, extra=moved)
    title = f"اختلفت حسبة {_title(voucher)} عند الصرف ويلزم اعتمادها"
    if moved is not None:
        title = f"صُرف {_title(voucher)} في سنة غير التي فُحص عليها ويلزم اعتماده"
    engine.notify_arrival(voucher, start, title=title)
    return voucher


def reopen_version(voucher: Voucher, draft: Draft, computed, date, *, reason: str) -> str:
    """نسخة جديدة بأرقام الحسبة تبدأ من المدير المالي (D36، D41). تعيد محطتها الأولى.

    الحجز العادي للنسخة القديمة يتحرر، والمراجع يحجز للجديدة حين تصله. حجز ما خرج ماله ينتقل إلى
    النسخة الجديدة في المعاملة نفسها: لا لحظة بلا حجز، ولا نسختان صاحبتا حجز.
    """
    full = current_snapshot(voucher)["route"]
    start = paths.RECHECK_START
    route = full[full.index(start) :] if start in full else full
    carried = control.has_post_fact(voucher)
    control.release(voucher, reason)
    voucher.version += 1
    _store_totals(voucher, computed)
    _store_generated(voucher, computed)
    _freeze(voucher, draft, computed, route, starts_at=route[0], on_date=date)
    if carried:
        found = budget.effect(draft, computed.entry, date)
        control.replace_post_fact(voucher, found.year, found.amounts)
    voucher.status = VoucherStatus.IN_APPROVAL
    voucher.current_station = route[0]
    voucher.arrived_at = time.now()
    voucher.save()
    return route[0]


def _change_cash_account(
    voucher: Voucher, account_id: int | None, method: str | None, reference: str | None
) -> dict:
    """أمين الخزينة يغيّر حساب الصرف إلى حساب بالعملة نفسها وحدها (القسم 8.3). يُسجَّل التغيير."""
    changed = {}
    if account_id is not None and account_id != voucher.cash_account_id:
        account = Account.objects.filter(pk=account_id).first()
        if account is None:
            raise AppError("NOT_FOUND", "حساب الصرف غير موجود.", status_code=404)
        if voucher.cash_account is None:
            raise AppError(
                "CASH_ACCOUNT_NOT_ALLOWED",
                "هذه التسوية لا تحرّك نقداً، فلا حساب نقد لها.",
                fields={"cash_account": ["لا نقد في هذا السند."]},
            )
        if account.currency != voucher.cash_account.currency:
            raise AppError(
                "CASH_ACCOUNT_CURRENCY",
                "حساب الصرف يتغير إلى حساب بالعملة نفسها. تغيير العملة يتطلب إرجاع السند.",
                fields={"cash_account": ["عملة مختلفة."]},
            )
        changed["cash_account"] = [voucher.cash_account.code, account.code]
        voucher.cash_account = account
    takes_method = voucher.type not in rules.WITHOUT_METHOD
    if method and method != voucher.payment_method and takes_method:
        changed["payment_method"] = [voucher.payment_method, method]
        voucher.payment_method = method
    if reference is not None and reference.strip() != voucher.reference_no:
        changed["reference_no"] = [voucher.reference_no, reference.strip()]
        voucher.reference_no = reference.strip()
    return changed


@transaction.atomic
def pay(
    actor: User,
    voucher_id: int,
    *,
    version: int | None = None,
    effective_date: datetime.date | None = None,
    cash_account: int | None = None,
    payment_method: str | None = None,
    reference_no: str | None = None,
    ip: str | None = None,
) -> Voucher:
    """الصرف (القسم 8.3): تُعاد الحسبة بقواعد يوم الصرف وتُقارن بما اعتُمد، ثم الرقم والقيد."""
    audit.lock()
    voucher = _locked(voucher_id)
    _expect(voucher, version, (VoucherStatus.READY_TO_PAY,))
    if voucher.path not in paths.PAY_PATHS:
        raise AppError("NOT_PAY_PATH", "هذا السند يُؤكَّد ولا يُصرف.", status_code=409)
    cap = _station_signer(actor, voucher)
    # سند أُدخل متأخراً وعُرف يوم صرفه الفعلي: هو تاريخه ما لم يكتب أمين الخزينة غيره.
    known = voucher.effective_date if voucher.late_entry else None
    date = effective_date or known or time.today()
    rules.pay_date_problem(
        voucher, date, engine.last_signature_date(voucher), engine.last_paper_signature(voucher)
    )
    extensions.gate(voucher, voucher.current_station)
    changed = _change_cash_account(voucher, cash_account, payment_method, reference_no)
    draft = Draft.from_voucher(voucher)
    # R60: حدود الأرصدة والحسابات المسموحة تُعاد هنا والقفل مأخوذ، على رصيد تاريخ القيد.
    rules.check(draft, complete=True, attachments=attachments_count(voucher), on_date=date)
    rules.dated_fc_exit_problem(draft, date)
    computed = calc.compute(draft, on_date=date)
    _check_nets(draft, computed)
    if changed:
        audit.record(
            action="VOUCHER_CASH_CHANGED",
            object_type="Voucher",
            object_id=voucher.pk,
            after=changed,
            user=actor,
            acting_for=cap.acting_for,
            ip=ip,
        )
    moved = _paid_in_another_year(voucher, draft, computed, date)
    if (
        moved is not None
        or _differs(computed, current_snapshot(voucher))
        or _distribution_differs(voucher, draft, computed, date)
    ):
        return _recheck(voucher, actor, cap, draft, computed, date, ip, moved=moved)
    return _post(voucher, actor, cap, draft, computed, date=date, action=Action.PAY, ip=ip)


def confirm(
    actor: User, voucher_id: int, *, version: int | None = None, ip: str | None = None
) -> Voucher:
    """آخر محطة في المسارات القصيرة: التأكيد يرحّل السند بتاريخ مستنده.

    إن كان المؤكِّد المراجع الداخلي وتجاوز السند المتاح عُلِّق وبقي التعليق، كما في `approve`.
    """
    with transaction.atomic():
        voucher, overruns = _confirm(actor, voucher_id, version, ip)
    if overruns:
        raise control.exceeded(overruns, held=True)
    return voucher


def _confirm(actor: User, voucher_id: int, version: int | None, ip: str | None):
    audit.lock()
    voucher = _locked(voucher_id)
    _expect(voucher, version, (VoucherStatus.IN_APPROVAL, VoucherStatus.ON_HOLD_BUDGET))
    if voucher.path in paths.PAY_PATHS:
        raise AppError("NOT_CONFIRM_PATH", "هذا السند يُصرف ولا يُؤكَّد.", status_code=409)
    route = current_snapshot(voucher)["route"]
    if engine.following(route, voucher.current_station) is not None:
        raise AppError(
            "NOT_FINAL_STATION",
            "بعد هذه المحطة محطة أخرى. وافق على السند ليصلها.",
            status_code=409,
        )
    cap = _station_signer(actor, voucher)
    if voucher.current_station == Station.INTERNAL_AUDITOR:
        _, overruns = _budget_gate(voucher, actor, cap, ip)
        if overruns:
            return voucher, overruns
    draft = Draft.from_voucher(voucher)
    date = voucher.effective_date
    rules.check(draft, complete=True, attachments=attachments_count(voucher), on_date=date)
    rules.dated_fc_exit_problem(draft, date)
    computed = calc.compute(draft, on_date=date)
    posted = _post(voucher, actor, cap, draft, computed, date=date, action=Action.CONFIRM, ip=ip)
    return posted, []


# ---------- القراءة ----------


def actions_for(user: User, voucher: Voucher) -> list[str]:
    """ما يستطيعه المستخدم على السند الآن. الواجهة تعرضه، والإجراء نفسه يعيد الفحص."""
    found = []
    cap = authority.capacity(user)
    mine = voucher.created_by_id == user.pk and cap.role in rules.PREPARERS.get(voucher.type, ())
    if mine:
        if voucher.status in EDITABLE:
            found += ["EDIT", "SUBMIT"]
            found.append("CANCEL" if voucher.versions.exists() else "DELETE")
        elif voucher.status in WAITING:
            found.append("CANCEL")
    if voucher.status in WAITING and not mine and cap.role is not None:
        if paths.STATION_ROLE.get(voucher.current_station) == cap.role:
            route = current_snapshot(voucher)["route"]
            final = engine.following(route, voucher.current_station) is None
            if not final:
                found.append("APPROVE")
            elif voucher.status == VoucherStatus.READY_TO_PAY:
                found.append("PAY")
            elif voucher.path not in paths.PAY_PATHS:
                found.append("CONFIRM")
            found.append("RETURN")
    return found


def inbox(user: User):
    """ما يقف عند المستخدم: سندات محطته، وما أُعيد إليه من سنداته (القسم 8.3)."""
    cap = authority.capacity(user)
    waiting = Q(pk__in=[])
    if cap.role is not None:
        stations = engine.roles_stations(cap.role)
        waiting = Q(status__in=WAITING, current_station__in=stations) & ~Q(created_by=user)
    returned = Q(status=VoucherStatus.RETURNED, created_by=user)
    return (
        reading.visible(user)
        .filter(waiting | returned)
        .select_related("cash_account", "created_by", "fiscal_year")
        .order_by("arrived_at", "id")
    )
