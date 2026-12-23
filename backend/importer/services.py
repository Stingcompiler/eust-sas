"""رفع البيانات التاريخية وتحليلها ومراجعتها ونشرها وسحبها (القسم 19.2، D34، R50).

لا خدمة هنا تكتب في غير جداول هذا التطبيق وسجل التدقيق. النشر يُظهر الدفعة في المقارنة وحدها.
"""

from django.db import transaction

from accounts.models import Account, AccountKind, AccountType
from budgets.models import BudgetItem
from core import attachments, audit, authority, time
from core.errors import AppError
from core.models import User
from core.roles import Permission, Role
from importer import workbook
from importer.models import (
    DATE_FLAGS,
    EDITABLE,
    PARSABLE,
    BatchStatus,
    ColumnMapping,
    EntryStatus,
    Flag,
    HistoricalEntry,
    ImportBatch,
)
from importer.workbook import SheetLayout, header_key
from ocr import services as ocr

KEEP = object()


def _reviewer(actor: User):
    return authority.require_permission(actor, Permission.RUN_IMPORT)


def _locked(batch_id: int, allowed: tuple[str, ...], message: str) -> ImportBatch:
    batch = (
        ImportBatch.objects.select_for_update(of=("self",))
        .select_related("file")
        .filter(pk=batch_id)
        .first()
    )
    if batch is None:
        raise AppError("NOT_FOUND", "الدفعة غير موجودة.", status_code=404)
    if batch.status not in allowed:
        raise AppError(
            "BATCH_STATE_INVALID", message, status_code=409, details={"status": batch.status}
        )
    return batch


def _editable(batch_id: int) -> ImportBatch:
    return _locked(batch_id, EDITABLE, "الدفعة منشورة أو لم تُحلَّل. المنشورة تُسحب ثم تُعدَّل.")


def _record(action: str, batch: ImportBatch, actor: User, cap, ip, *, before=None, after=None):
    audit.record(
        action=action,
        object_type="ImportBatch",
        object_id=batch.pk,
        before=before,
        after=after,
        user=actor,
        acting_for=cap.acting_for,
        ip=ip,
    )


# ---------- الرفع والتحليل ----------


@transaction.atomic
def upload(actor: User, file, *, ip: str | None = None) -> ImportBatch:
    cap = _reviewer(actor)
    attachment = attachments.store(actor, file, spreadsheet=True, ip=ip)
    # يُقرأ مرة قبل أن تُنشأ الدفعة: ملف لا يُفتح لا تبقى له دفعة.
    workbook.read(attachments.path_for(attachment.sha256))
    batch = ImportBatch.objects.create(file=attachment, uploaded_by=actor)
    attachments.link(attachment, batch)
    _record("HISTORY_UPLOADED", batch, actor, cap, ip, after={"sha256": attachment.sha256})
    return batch


def outline(actor: User, batch_id: int) -> list[dict]:
    """أوراق الملف كما هي، باقتراح النظام أو بما حدده المستخدم آخر مرة."""
    _reviewer(actor)
    batch = ImportBatch.objects.select_related("file").filter(pk=batch_id).first()
    if batch is None:
        raise AppError("NOT_FOUND", "الدفعة غير موجودة.", status_code=404)
    found = workbook.outline(workbook.read(attachments.path_for(batch.file.sha256)))
    chosen = {row["sheet"]: row for row in batch.layout}
    if chosen:
        for sheet in found:
            sheet["selected"] = sheet["sheet"] in chosen
            sheet.update(chosen.get(sheet["sheet"], {}))
    return found


@transaction.atomic
def parse(
    actor: User, batch_id: int, layouts: list[SheetLayout], *, ip: str | None = None
) -> ImportBatch:
    """يحلل الأوراق المختارة. تحليل جديد يمحو ما سبقه ومراجعته، ولا يُعاد بعد أول نشر."""
    cap = _reviewer(actor)
    batch = _locked(batch_id, PARSABLE, "الدفعة نُشرت من قبل، فلا تُحلَّل من جديد. عدّل حركاتها.")
    names = [layout.sheet for layout in layouts]
    if len(set(names)) != len(names):
        raise AppError("LAYOUT_INVALID", "ورقة محددة مرتين.", fields={"sheets": ["ورقة مكررة."]})
    parsed = workbook.parse(workbook.read(attachments.path_for(batch.file.sha256)), layouts)
    if parsed.year > time.today().year:
        raise AppError(
            "HISTORICAL_YEAR_INVALID",
            f"أغلب التواريخ في سنة \u2066{parsed.year}\u2069، وهي لم تأت بعد. راجع عمود التاريخ.",
        )
    keys = {header_key(entry.header) for entry in parsed.entries}
    mapping = {
        row.normalized_header: row.account
        for row in ColumnMapping.objects.filter(normalized_header__in=keys).select_related(
            "account"
        )
    }
    rows = []
    for entry in parsed.entries:
        key = header_key(entry.header)
        account = mapping.get(key)
        flags = entry.flags | (set() if account else {Flag.UNMAPPED_COLUMN})
        rows.append(
            HistoricalEntry(
                batch=batch,
                sheet_name=entry.sheet[:64],
                row_no=entry.row,
                column_header=entry.header,
                column_key=key,
                raw_date=entry.raw_date,
                date=entry.date,
                amount=entry.amount,
                raw_description=entry.description,
                description=entry.description,
                account=account,
                budget_item_id=account.budget_item_id if account else None,
                flags=sorted(flags),
                status=EntryStatus.NEEDS_REVIEW if flags else EntryStatus.READY,
            )
        )
    before = {"entries": batch.entries.count(), "year": batch.year}
    batch.entries.all().delete()
    HistoricalEntry.objects.bulk_create(rows, batch_size=1000)
    batch.year = parsed.year
    batch.status = BatchStatus.PARSED
    batch.layout = [
        {
            "sheet": layout.sheet,
            "header_row": layout.header_row,
            "date_column": layout.date_column,
            "description_column": layout.description_column,
            "item_columns": layout.item_columns,
        }
        for layout in layouts
    ]
    batch.parse_report = {"sheets": parsed.sheets}
    batch.save(update_fields=["year", "status", "layout", "parse_report", "updated_at"])
    _record(
        "HISTORY_PARSED",
        batch,
        actor,
        cap,
        ip,
        before=before,
        after={"entries": len(rows), "year": parsed.year},
    )
    return batch


# ---------- المراجعة ----------


def eligible_accounts():
    """ما صُرف على بند: حسابات المصروفات والأصول الثابتة، ومنها المعطَّل اليوم."""
    return Account.objects.filter(is_postable=True).filter(
        type=AccountType.EXPENSE
    ) | Account.objects.filter(is_postable=True, kind=AccountKind.FIXED_ASSET)


def _account(account_id: int | None) -> Account | None:
    if account_id is None:
        return None
    account = eligible_accounts().filter(pk=account_id).first()
    if account is None:
        raise AppError(
            "ACCOUNT_NOT_ALLOWED",
            "اختر حساب مصروف أو أصل ثابت.",
            fields={"account": ["ليس حساب مصروف ولا أصل ثابت."]},
        )
    return account


def _in_year(entry: HistoricalEntry, year: int | None) -> bool:
    return entry.date is not None and entry.date.year == year


def _settle(entry: HistoricalEntry, batch: ImportBatch) -> None:
    """حركة زالت علاماتها كلها صارت جاهزة. وما فقد شرط الجاهزية يعود إلى المراجعة."""
    if entry.status == EntryStatus.SKIPPED:
        return
    if not _in_year(entry, batch.year):
        entry.status = EntryStatus.NEEDS_REVIEW
    elif not entry.flags:
        entry.status = EntryStatus.READY


def _flag(entry: HistoricalEntry, flag: str, on: bool) -> None:
    flags = set(entry.flags) - {flag}
    entry.flags = sorted(flags | {flag} if on else flags)


def _reviewing(batch: ImportBatch) -> None:
    if batch.status == BatchStatus.PARSED:
        batch.status = BatchStatus.IN_REVIEW
        batch.save(update_fields=["status", "updated_at"])


@transaction.atomic
def map_column(
    actor: User, batch_id: int, header: str, account_id: int | None, *, ip: str | None = None
) -> ImportBatch:
    """يربط عنواناً بحسابه، ويحفظ الربط لما يُستورد بعده.

    حركة غُيّر حسابها بيد المراجع تبقى كما غيّرها. والدفعات الأخرى لا تتغير.
    """
    cap = _reviewer(actor)
    batch = _editable(batch_id)
    key = header_key(header)
    rows = list(batch.entries.select_for_update().filter(column_key=key))
    if not rows:
        raise AppError("NOT_FOUND", "لا عمود بهذا العنوان في الدفعة.", status_code=404)
    account = _account(account_id)
    old = ColumnMapping.objects.select_for_update().filter(normalized_header=key).first()
    before = old.account_id if old else None
    if account is None:
        if old:
            old.delete()
    elif old:
        old.account = account
        old.save(update_fields=["account", "updated_at"])
    else:
        ColumnMapping.objects.create(normalized_header=key, account=account)
    # ما كان على حساب العمود السابق. الدفعة قد تكون حُلِّلت قبل ربط غيّرته دفعة أخرى.
    common = _column_account(rows)
    for entry in rows:
        if entry.account_id not in (None, before, common):
            continue
        entry.account = account
        entry.budget_item_id = account.budget_item_id if account else None
        _flag(entry, Flag.UNMAPPED_COLUMN, account is None)
        if account is None and entry.status == EntryStatus.READY:
            entry.status = EntryStatus.NEEDS_REVIEW
        _settle(entry, batch)
    HistoricalEntry.objects.bulk_update(
        rows, ["account", "budget_item", "flags", "status"], batch_size=1000
    )
    _reviewing(batch)
    _record(
        "HISTORY_COLUMN_MAPPED",
        batch,
        actor,
        cap,
        ip,
        before={"header": key, "account": before},
        after={"header": key, "account": account.pk if account else None},
    )
    return batch


def _column_account(rows: list[HistoricalEntry]) -> int | None:
    """الحساب الغالب على حركات العمود: ما رُبط به حين حُلِّل."""
    counts: dict[int | None, int] = {}
    for entry in rows:
        counts[entry.account_id] = counts.get(entry.account_id, 0) + 1
    return max(counts, key=lambda pk: counts[pk])


@transaction.atomic
def update_entry(
    actor: User,
    entry_id: int,
    *,
    date=KEEP,
    description=KEEP,
    account=KEEP,
    budget_item=KEEP,
    status=KEEP,
    document=KEEP,
    ip: str | None = None,
) -> HistoricalEntry:
    """تصحيح حركة قبل النشر. ما راجعه الإنسان تزول علامته، والأصل يبقى في `raw_*`."""
    cap = _reviewer(actor)
    found = HistoricalEntry.objects.filter(pk=entry_id).values_list("batch_id", flat=True).first()
    if found is None:
        raise AppError("NOT_FOUND", "الحركة غير موجودة.", status_code=404)
    batch = _editable(found)
    entry = HistoricalEntry.objects.select_for_update().get(pk=entry_id)
    before = _values(entry)
    if date is not KEEP:
        if date is None or date.year != batch.year:
            message = f"التاريخ في سنة الدفعة \u2066{batch.year}\u2069."
            raise AppError("HISTORICAL_DATE_OUT_OF_YEAR", message, fields={"date": [message]})
        entry.date = date
        entry.flags = sorted(set(entry.flags) - DATE_FLAGS)
    if description is not KEEP:
        entry.description = description.strip()
        _flag(entry, Flag.MISSING_DESCRIPTION, not entry.description)
    if account is not KEEP:
        chosen = _account(account)
        entry.account = chosen
        entry.budget_item_id = chosen.budget_item_id if chosen else None
        _flag(entry, Flag.UNMAPPED_COLUMN, chosen is None)
    if budget_item is not KEEP:
        if (
            budget_item is not None
            and not BudgetItem.objects.filter(pk=budget_item, is_reserve=False).exists()
        ):
            raise AppError(
                "VALIDATION_ERROR", "البند غير موجود.", fields={"budget_item": ["غير موجود."]}
            )
        entry.budget_item_id = budget_item
    if document is not KEEP and document is not None:
        entry.document = ocr.claim_for(actor, document, entry)
    if status is not KEEP:
        entry.status = status
        if status == EntryStatus.READY and not _in_year(entry, batch.year):
            message = f"تاريخ الحركة ليس في سنة الدفعة \u2066{batch.year}\u2069. صحّحه أو استبعدها."
            raise AppError("HISTORICAL_DATE_OUT_OF_YEAR", message, fields={"date": [message]})
    else:
        _settle(entry, batch)
    entry.save()
    _reviewing(batch)
    after = _values(entry)
    if after != before:
        _record(
            "HISTORY_ENTRY_EDITED",
            batch,
            actor,
            cap,
            ip,
            before={"entry": entry.pk, **before},
            after={"entry": entry.pk, **after},
        )
    return entry


def _values(entry: HistoricalEntry) -> dict:
    return {
        "date": entry.date.isoformat() if entry.date else None,
        "description": entry.description,
        "account": entry.account_id,
        "budget_item": entry.budget_item_id,
        "status": entry.status,
        "document": entry.document_id,
    }


@transaction.atomic
def resolve(
    actor: User,
    batch_id: int,
    *,
    status: str,
    flag: str = "",
    column: str = "",
    ip: str | None = None,
) -> int:
    """يقبل ما يحتاج مراجعة كما هو، أو يستبعده، بعلامة أو عمود أو كله. يعيد عدد ما تغيّر.

    حركة تاريخها خارج سنة الدفعة لا تُقبل هكذا: تُصحَّح أو تُستبعد.
    """
    cap = _reviewer(actor)
    batch = _editable(batch_id)
    rows = batch.entries.filter(status=EntryStatus.NEEDS_REVIEW)
    if flag:
        rows = rows.filter(flags__contains=[flag])
    if column:
        rows = rows.filter(column_key=header_key(column))
    if status == EntryStatus.READY:
        rows = rows.filter(date__year=batch.year)
    changed = rows.update(status=status, updated_at=time.now())
    if changed:
        _reviewing(batch)
        _record(
            "HISTORY_ENTRIES_RESOLVED",
            batch,
            actor,
            cap,
            ip,
            after={"status": status, "flag": flag, "column": column, "entries": changed},
        )
    return changed


# ---------- النشر والسحب ----------


@transaction.atomic
def publish(actor: User, batch_id: int, *, ip: str | None = None) -> ImportBatch:
    """المدير المالي ينشر دفعة روجعت كلها، فتظهر في المقارنة. الدفاتر لا تتغير (R50)."""
    cap = authority.require_role(actor, Role.FINANCE_MANAGER)
    batch = _locked(batch_id, EDITABLE, "الدفعة منشورة أو لم تُحلَّل بعد.")
    waiting = batch.entries.filter(status=EntryStatus.NEEDS_REVIEW).count()
    if waiting:
        raise AppError(
            "ENTRIES_NEED_REVIEW",
            f"حركات تحتاج مراجعة: \u2066{waiting}\u2069. اقبلها أو صحّحها أو استبعدها ثم انشر.",
            status_code=409,
            details={"waiting": waiting},
        )
    if not batch.entries.filter(status=EntryStatus.READY).exists():
        raise AppError("NO_ENTRIES", "لا حركة جاهزة في الدفعة.", status_code=409)
    twin = ImportBatch.objects.filter(
        status=BatchStatus.PUBLISHED, file__sha256=batch.file.sha256
    ).first()
    if twin is not None:
        raise AppError(
            "FILE_ALREADY_PUBLISHED",
            f"الملف نفسه منشور في الدفعة \u2066{twin.pk}\u2069، فتُحسب مبالغه مرتين. اسحبها أولاً.",
            status_code=409,
            details={"batch": twin.pk},
        )
    before = {"status": batch.status}
    batch.status = BatchStatus.PUBLISHED
    batch.published_by, batch.published_at = actor, time.now()
    batch.withdrawn_by = batch.withdrawn_at = None
    batch.save()
    ready = batch.entries.filter(status=EntryStatus.READY).count()
    _record(
        "HISTORY_PUBLISHED",
        batch,
        actor,
        cap,
        ip,
        before=before,
        after={"status": batch.status, "year": batch.year, "entries": ready},
    )
    return batch


@transaction.atomic
def withdraw(actor: User, batch_id: int, *, ip: str | None = None) -> ImportBatch:
    """يخفي الدفعة من التقارير. لا قيد يُعكس لأنه لا قيد."""
    cap = authority.require_role(actor, Role.FINANCE_MANAGER)
    batch = _locked(batch_id, (BatchStatus.PUBLISHED,), "الدفعة ليست منشورة.")
    batch.status = BatchStatus.WITHDRAWN
    batch.withdrawn_by, batch.withdrawn_at = actor, time.now()
    batch.save()
    _record(
        "HISTORY_WITHDRAWN",
        batch,
        actor,
        cap,
        ip,
        before={"status": BatchStatus.PUBLISHED},
        after={"status": batch.status, "year": batch.year},
    )
    return batch
