"""من يقرأ البيانات التاريخية، وأشكال قراءتها للشاشة."""

from decimal import Decimal

from django.db.models import Count, Q, Sum

from core import attachments, authority
from core.errors import AppError
from core.models import Attachment, User
from core.roles import Permission, Role
from importer.models import (
    EDITABLE,
    PARSABLE,
    BatchStatus,
    EntryStatus,
    Flag,
    HistoricalEntry,
    ImportBatch,
    WrittenState,
)

ZERO = Decimal("0.00")
ACTIONS = ("PARSE", "REVIEW", "PUBLISH", "WITHDRAW")


def runs(user: User) -> bool:
    return Permission.RUN_IMPORT in authority.effective_permissions(user)


def can_read(user: User) -> bool:
    """من يرفع ويراجع، والمدير المالي لأنه ينشر، ومن يفتح السندات. البيان قد يحمل أسماء."""
    return authority.can_read_documents(user) or runs(user)


def require_reader(user: User) -> None:
    if not can_read(user):
        raise AppError("PERMISSION_DENIED", "ليست لديك صلاحية للبيانات التاريخية.", status_code=403)


def _file(user: User, attachment: Attachment) -> bool:
    return can_read(user)


attachments.policy("importer.importbatch")(_file)
attachments.policy("importer.historicalentry")(_file)


def _actions(user: User, batch: ImportBatch, waiting: int) -> list[str]:
    found = []
    if runs(user):
        if batch.status in PARSABLE:
            found.append("PARSE")
        if batch.status in EDITABLE:
            found.append("REVIEW")
    if authority.capacity(user).role == Role.FINANCE_MANAGER:
        if batch.status in EDITABLE and not waiting:
            found.append("PUBLISH")
        if batch.status == BatchStatus.PUBLISHED:
            found.append("WITHDRAW")
    return found


def _rows(rows) -> list[dict]:
    found = []
    for batch in rows.select_related("file", "uploaded_by", "published_by", "withdrawn_by"):
        found.append(
            {
                "id": batch.pk,
                "file": batch.file,
                "year": batch.year,
                "status": batch.status,
                "status_label": batch.get_status_display(),
                "uploaded_by": batch.uploaded_by.full_name,
                "uploaded_at": batch.created_at,
                "published_by": batch.published_by.full_name if batch.published_by else None,
                "published_at": batch.published_at,
                "withdrawn_by": batch.withdrawn_by.full_name if batch.withdrawn_by else None,
                "withdrawn_at": batch.withdrawn_at,
                "waiting": batch.waiting,
                "ready": batch.ready,
                "skipped": batch.skipped,
                "total": batch.total or ZERO,
            }
        )
    return found


def _counted():
    def of(status: str) -> Q:
        return Q(entries__status=status)

    return ImportBatch.objects.annotate(
        waiting=Count("entries", filter=of(EntryStatus.NEEDS_REVIEW)),
        ready=Count("entries", filter=of(EntryStatus.READY)),
        skipped=Count("entries", filter=of(EntryStatus.SKIPPED)),
        total=Sum("entries__amount", filter=of(EntryStatus.READY)),
    ).order_by("-id")


def batches(user: User) -> list[dict]:
    require_reader(user)
    return _rows(_counted())


def account_ref(account) -> dict | None:
    if account is None:
        return None
    return {"id": account.pk, "code": account.code, "name": account.name}


def _columns(batch: ImportBatch) -> list[dict]:
    """أعمدة البنود بحركاتها. `accounts` أكثر من واحد حين غيّر المراجع حساب بعضها."""
    found: dict[str, dict] = {}
    rows = batch.entries.exclude(status=EntryStatus.SKIPPED).select_related("account")
    for entry in rows.order_by("id"):
        row = found.setdefault(
            entry.column_key,
            {"header": entry.column_header, "entries": 0, "total": ZERO, "accounts": {}},
        )
        row["entries"] += 1
        row["total"] += entry.amount
        row["accounts"].setdefault(entry.account_id, account_ref(entry.account))
    return [
        {**row, "accounts": [ref for ref in row["accounts"].values() if ref is not None]}
        for row in found.values()
    ]


def _flags(batch: ImportBatch) -> list[dict]:
    """كم حركة تنتظر المراجعة بكل علامة."""
    waiting = batch.entries.filter(status=EntryStatus.NEEDS_REVIEW)
    found = []
    for flag in Flag:
        rows = waiting.filter(flags__contains=[flag.value])
        count = rows.count()
        if count:
            found.append(
                {
                    "flag": flag.value,
                    "label": flag.label,
                    "entries": count,
                    # ما لا يُقبل كما هو: تاريخه خارج سنة الدفعة.
                    "blocked": count - rows.filter(date__year=batch.year).count(),
                }
            )
    return found


def _sheet(report: dict) -> dict:
    """تقرير ورقة. ما حُلّل قبل حفظ الإجمالي المكتوب مستقلاً يُعرض بلا فرق حتى يُعاد تحليله."""
    if "written_state" in report:
        return report
    compared = ("written", "columns", "rows")
    return {
        **report,
        **{f"{name}_total": None for name in compared},
        **{f"{name}_difference": None for name in compared[1:]},
        "difference": None,
        "written_state": WrittenState.NOT_COMPARED.value,
        "written_cell": None,
    }


def detail(user: User, batch_id: int) -> dict:
    require_reader(user)
    rows = _rows(_counted().filter(pk=batch_id))
    if not rows:
        raise AppError("NOT_FOUND", "الدفعة غير موجودة.", status_code=404)
    batch = ImportBatch.objects.select_related("file").get(pk=batch_id)
    others = ImportBatch.objects.exclude(pk=batch.pk).order_by("id")
    return {
        **rows[0],
        "actions": _actions(user, batch, rows[0]["waiting"]),
        "sheets": [_sheet(sheet) for sheet in batch.parse_report.get("sheets", [])],
        "columns": _columns(batch),
        "flags": _flags(batch),
        # الملف نفسه رُفع من قبل، وما هو منشور للسنة نفسها: كلاهما قد يُحسب مرتين.
        "same_file": list(
            others.filter(file__sha256=batch.file.sha256).values_list("pk", flat=True)
        ),
        "same_year": list(
            others.filter(status=BatchStatus.PUBLISHED, year=batch.year).values_list(
                "pk", flat=True
            )
            if batch.year
            else []
        ),
    }


def entries(user: User, batch_id: int, *, status="", flag="", column="", search=""):
    require_reader(user)
    if not ImportBatch.objects.filter(pk=batch_id).exists():
        raise AppError("NOT_FOUND", "الدفعة غير موجودة.", status_code=404)
    rows = HistoricalEntry.objects.filter(batch_id=batch_id).select_related(
        "account", "budget_item", "document__file"
    )
    if status:
        rows = rows.filter(status=status)
    if flag:
        rows = rows.filter(flags__contains=[flag])
    if column:
        rows = rows.filter(column_header=column)
    if search:
        rows = rows.filter(Q(description__icontains=search) | Q(raw_description__icontains=search))
    return rows


def entry_row(entry: HistoricalEntry) -> dict:
    item = entry.budget_item
    return {
        "id": entry.pk,
        "sheet": entry.sheet_name,
        "row": entry.row_no,
        "column": entry.column_header,
        "raw_date": entry.raw_date,
        "date": entry.date,
        "amount": entry.amount,
        "raw_description": entry.raw_description,
        "description": entry.description,
        "account": account_ref(entry.account),
        "budget_item": {"id": item.pk, "code": item.code, "name": item.name} if item else None,
        "flags": [{"flag": flag, "label": Flag(flag).label} for flag in entry.flags],
        "status": entry.status,
        "status_label": entry.get_status_display(),
        "document": entry.document.file if entry.document_id else None,
    }
