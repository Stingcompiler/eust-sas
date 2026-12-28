"""دورة الدفعة: رفع، تحليل، مراجعة، نشر، سحب. و R50: لا أثر لها في الدفاتر."""

import datetime
from decimal import Decimal

import pytest
from freezegun import freeze_time

from accounts import fiscal_service
from accounts.models import FiscalYear, Period
from budgets import availability
from core import time
from core.errors import AppError
from core.models import AuditLog
from importer import figures, services
from importer.models import BatchStatus, ColumnMapping, EntryStatus, Flag, ImportBatch
from ledger import balances
from ledger.models import JournalEntry, JournalLine
from ocr import services as ocr
from tests.budgets.helpers import approved_budget, item_of
from tests.factories import account, client_for, pdf
from tests.importer import helpers
from tests.reports.helpers import follow, footer, href, named, table, view
from vouchers import opening
from vouchers import services as vouchers

D = Decimal
PAPER = "51201"


@pytest.fixture
def clerk(books):
    helpers.grant(books)
    return books.clerk


def expense(people=None):
    """حساب مصروف مربوط ببند، غير حسابات المرتبات."""
    return (
        services.eligible_accounts()
        .filter(budget_item__isnull=False, payroll_only=False, type="EXPENSE")
        .order_by("code")
        .first()
    )


def refuses(code: str, func, *args, **kwargs) -> AppError:
    with pytest.raises(AppError) as error:
        func(*args, **kwargs)
    assert error.value.app_code == code
    return error.value


def _books_state(bank) -> dict:
    """كل ما لا يجوز أن تغيّره البيانات التاريخية."""
    return {
        "bank": balances.balance(bank),
        "entries": JournalEntry.objects.count(),
        "lines": JournalLine.objects.count(),
        "years": list(FiscalYear.objects.order_by("pk").values_list("pk", "year", "status")),
        "periods": list(Period.objects.order_by("pk").values_list("pk", "status")),
        "actuals": availability.actuals(FiscalYear.objects.get(year=time.today().year)),
    }


@freeze_time("2031-05-15T09:00:00Z")
def test_R50_published_history_never_touches_the_books(staff, chart, invariants_hold):
    """قبول المرحلة 13: بنك افتتاحيه 1,000,000 ومصروف قديم بـ 100,000."""
    # بدء التشغيل وسط السنة: ما قبله فترات مقفلة.
    fiscal_service.set_go_live(staff.fm, datetime.date(time.today().year, 4, 1))
    bank = account("11104")
    voucher = opening.save(staff.fm, [{"account": bank.pk, "amount": D("1000000")}])
    voucher = vouchers.submit(staff.fm, voucher.pk)
    vouchers.confirm(staff.auditor, voucher.pk, version=voucher.version)
    approved_budget(staff)
    helpers.grant(staff)
    spent = expense()

    before = _books_state(bank)
    assert before["bank"] == D("1000000") and "CLOSED" in {row[1] for row in before["periods"]}

    batch = helpers.parsed(staff.clerk, helpers.simple(3, 100000, text="مصروف قديم"))
    services.map_column(staff.clerk, batch.pk, "قرطاسية", spent.pk)
    year = str(time.today().year)

    def compared() -> bool:
        found = table(view(staff.fm, "monthly", year=year), "expenses")
        return any(column["key"] == "historical" for column in found["columns"])

    assert not compared() and _books_state(bank) == before

    services.publish(staff.fm, batch.pk)
    assert _books_state(bank) == before
    found = table(view(staff.fm, "monthly", year=year), "expenses")
    row = named(found, spent.code)
    assert row["historical"] == "100000.00" and row["total"] == "0.00"
    # عمود مستقل: مجموع الدفاتر لا يتغير به.
    assert footer(found)["historical"] == "100000.00" and footer(found)["total"] == "0.00"
    detail = follow(staff.fm, href(found, spent.code, "historical"))
    assert table(detail)["rows"][0]["cells"][3]["value"] == "مصروف قديم"

    services.withdraw(staff.fm, batch.pk)
    assert not compared() and _books_state(bank) == before


def test_R50_importer_never_reaches_the_posting_service():
    """لا سطر في التطبيق يستورد خدمة الترحيل ولا نماذج القيد."""
    import ast
    from pathlib import Path

    for path in Path(services.__file__).parent.glob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf8"))):
            names = []
            if isinstance(node, ast.ImportFrom):
                names = [node.module or ""]
            elif isinstance(node, ast.Import):
                names = [name.name for name in node.names]
            assert not any(name.split(".")[0] == "ledger" for name in names), path.name


def test_entries_and_flags_after_parsing(clerk):
    batch = helpers.parsed(clerk, {"مارس": helpers.march()})
    assert batch.status == BatchStatus.PARSED and batch.year == helpers.last_year()
    assert batch.entries.count() == 6
    # خريطة الأعمدة تبدأ فارغة: كلها "غير مصنف".
    assert all(Flag.UNMAPPED_COLUMN in row.flags for row in batch.entries.all())
    swapped = helpers.entry(batch, "أحبار")
    assert swapped.amount == D("250.50") and swapped.column_header == "قرطاسية"
    assert (swapped.sheet_name, swapped.row_no) == ("مارس", 4)


def test_mapping_is_saved_for_the_next_file(clerk):
    spent = expense()
    batch = helpers.parsed(clerk, {"مارس": helpers.march()})
    services.map_column(clerk, batch.pk, "صيانة  المباني", spent.pk)
    paint = helpers.entry(batch, "طلاء")
    assert paint.account == spent and paint.budget_item == spent.budget_item
    # لا علامة أخرى عليها، فصارت جاهزة.
    assert paint.status == EntryStatus.READY
    assert helpers.entry(batch, "أحبار").status == EntryStatus.NEEDS_REVIEW
    # العنوان نفسه بإملاء آخر.
    again = helpers.parsed(clerk, helpers.simple(4, 10, header="صيانه المبانى"))
    assert again.entries.get().account == spent
    assert again.entries.get().status == EntryStatus.READY


def test_mapping_keeps_what_the_reviewer_changed(clerk):
    first, second, third = services.eligible_accounts().order_by("code")[:3]
    batch = helpers.parsed(clerk, {"مارس": helpers.march()})
    services.map_column(clerk, batch.pk, "قرطاسية", first.pk)
    changed = helpers.entry(batch, "أحبار")
    services.update_entry(clerk, changed.pk, account=second.pk)
    services.map_column(clerk, batch.pk, "قرطاسية", third.pk)
    assert helpers.entry(batch, "أحبار").account == second
    assert helpers.entry(batch, "أوراق طباعة").account == third
    services.map_column(clerk, batch.pk, "قرطاسية", None)
    assert not ColumnMapping.objects.exists()
    assert helpers.entry(batch, "أوراق طباعة").status == EntryStatus.NEEDS_REVIEW
    assert Flag.UNMAPPED_COLUMN in helpers.entry(batch, "أوراق طباعة").flags


def test_only_expense_and_asset_accounts(clerk):
    batch = helpers.parsed(clerk, helpers.simple(3, 10))
    refuses(
        "ACCOUNT_NOT_ALLOWED",
        services.map_column,
        clerk,
        batch.pk,
        "قرطاسية",
        account("11104").pk,
    )


def test_corrections_clear_flags(clerk):
    batch = helpers.parsed(clerk, {"مارس": helpers.march()})
    services.map_column(clerk, batch.pk, "صيانة  المباني", expense().pk)
    row = helpers.entry(batch, "أقفال")
    refuses("HISTORICAL_DATE_OUT_OF_YEAR", services.update_entry, clerk, row.pk, date=time.today())
    fixed = services.update_entry(clerk, row.pk, date=datetime.date(batch.year, 3, 10))
    assert fixed.flags == [] and fixed.status == EntryStatus.READY
    # الأصل كما كُتب.
    assert fixed.raw_date == f"10//5/{batch.year}"
    batch.refresh_from_db()
    assert batch.status == BatchStatus.IN_REVIEW
    log = AuditLog.objects.filter(action="HISTORY_ENTRY_EDITED").latest("id")
    assert log.before["date"] == f"{batch.year}-05-10"
    assert log.after["date"] == f"{batch.year}-03-10"


def test_bulk_accept_leaves_a_date_outside_the_year(clerk):
    year = helpers.last_year()
    rows = [
        ["التاريخ", "البيان", "بند"],
        [helpers.day(3, 2), "أول", 5],
        [helpers.day(3, 4), "ثان", 7],
        [helpers.day(3, 6, year - 9), "سنة أخرى", 6],
    ]
    batch = helpers.parsed(clerk, {"مارس": rows})
    assert services.resolve(clerk, batch.pk, status="READY") == 2
    odd = helpers.entry(batch, "سنة أخرى")
    assert odd.status == EntryStatus.NEEDS_REVIEW
    refuses("HISTORICAL_DATE_OUT_OF_YEAR", services.update_entry, clerk, odd.pk, status="READY")
    assert services.resolve(clerk, batch.pk, status="SKIPPED", flag=Flag.DATE_SUSPECT) == 1


def test_publish_needs_a_full_review_and_the_finance_manager(books, clerk):
    batch = helpers.parsed(clerk, {"مارس": helpers.march()})
    error = refuses("ENTRIES_NEED_REVIEW", services.publish, books.fm, batch.pk)
    assert error.details["waiting"] == 6
    services.resolve(clerk, batch.pk, status="READY")
    refuses("PERMISSION_DENIED", services.publish, clerk, batch.pk)
    refuses("PERMISSION_DENIED", services.publish, books.auditor, batch.pk)
    services.publish(books.fm, batch.pk)
    # المنشور لا يُعدَّل حتى يُسحب.
    row = helpers.entry(batch, "طلاء")
    refuses("BATCH_STATE_INVALID", services.update_entry, clerk, row.pk, description="آخر")
    refuses("BATCH_STATE_INVALID", services.resolve, clerk, batch.pk, status="SKIPPED")
    services.withdraw(books.fm, batch.pk)
    services.update_entry(clerk, row.pk, description="طلاء الممر")
    services.publish(books.fm, batch.pk)
    assert ImportBatch.objects.get(pk=batch.pk).withdrawn_at is None
    # ما نُشر مرة لا يُحلَّل من جديد: يمحو مراجعته.
    refuses("BATCH_STATE_INVALID", services.parse, clerk, batch.pk, [])


def test_the_same_file_is_not_published_twice(books, clerk):
    content = helpers.book(helpers.simple(3, 10))
    batches = []
    for _ in range(2):
        batch = services.upload(clerk, helpers.file(content))
        services.parse(clerk, batch.pk, helpers.suggested(clerk, batch))
        services.resolve(clerk, batch.pk, status="READY")
        batches.append(batch)
    services.publish(books.fm, batches[0].pk)
    refuses("FILE_ALREADY_PUBLISHED", services.publish, books.fm, batches[1].pk)
    detail = client_for(books.fm).get(f"/api/history/{batches[1].pk}/").json()
    assert detail["same_file"] == [batches[0].pk] and detail["same_year"] == [batches[0].pk]


def test_future_year_is_refused(clerk):
    rows = [["التاريخ", "البيان", "بند"], [helpers.day(3, 2, time.today().year + 1), "أول", 5]]
    batch = services.upload(clerk, helpers.file(helpers.book({"مارس": rows})))
    refuses(
        "HISTORICAL_YEAR_INVALID",
        services.parse,
        clerk,
        batch.pk,
        helpers.suggested(clerk, batch),
    )


def test_comparison_by_budget_item(books, clerk):
    """أداء الموازنة وشاشة إدخالها: عمود لكل بند، وما لا بند له "غير مصنف"."""
    spent = expense()
    code = spent.budget_item.code
    approved_budget(books)
    batch = helpers.parsed(
        clerk,
        {
            "يناير": [
                ["التاريخ", "البيان", "قرطاسية", "متفرقات"],
                [helpers.day(1, 5), "شراء", 400, 30],
            ],
            "ديسمبر": [["التاريخ", "البيان", "قرطاسية"], [helpers.day(12, 5), "شراء", 600]],
        },
    )
    services.map_column(clerk, batch.pk, "قرطاسية", spent.pk)
    services.resolve(clerk, batch.pk, status="READY")
    client, year = client_for(books.fm), time.today().year
    assert client.get(f"/api/budgets/{year}/").json()["historical"] is None
    services.publish(books.fm, batch.pk)

    entry = client.get(f"/api/budgets/{year}/").json()
    assert entry["historical"]["year"] == year - 1
    assert (entry["historical"]["total"], entry["historical"]["unclassified"]) == (
        "1030.00",
        "30.00",
    )
    lines = [
        line
        for chapter in entry["chapters"]
        for section in chapter["sections"]
        for line in section["lines"]
    ]
    assert next(line for line in lines if line["item"]["code"] == code)["historical"] == "1000.00"

    # تقرير شهر يناير يقابله يناير وحده.
    report = client.get(f"/api/budgets/{year}/report/", {"month": 1}).json()
    assert report["historical"]["total"] == "430.00"
    assert report["historical"]["date_to"] == f"{year - 1}-01-31"
    assert report["items_total"]["historical"] == "400.00"
    assert report["items_total"]["actual"] == "0.00"

    shown = table(view(books.fm, "budget", year=str(year), month="1"), "items")
    assert named(shown, code)["historical"] == "400.00"
    assert named(shown, figures.UNCLASSIFIED)["historical"] == "30.00"
    assert footer(shown)["historical"] == "430.00"
    assert item_of(spent.code).code == code


@pytest.mark.parametrize(
    ("day", "back"),
    [
        (datetime.date(2028, 2, 29), datetime.date(2027, 2, 28)),
        (datetime.date(2029, 2, 28), datetime.date(2028, 2, 29)),
        (datetime.date(2029, 5, 12), datetime.date(2028, 5, 12)),
    ],
)
def test_same_day_of_the_year_before(day, back):
    assert figures.year_before(day, day)[0] == back


# ---------- الـ API والصلاحيات ----------


def test_report_saved_before_the_totals_were_separated_shows_no_match(books, clerk):
    """تقرير قديم حلّ فيه مجموع الأعمدة محل المكتوب: لا يُعرض فرقه الصفري كأنه مؤكَّد."""
    batch = helpers.parsed(clerk, {"مارس": helpers.march()})
    path = f"/api/history/{batch.pk}/"
    now = client_for(clerk).get(path).json()["sheets"][0]
    assert (now["written_state"], now["written_cell"], now["difference"]) == ("READ", "F9", "0.00")
    new = ("written_state", "written_cell", "columns_total", "columns_difference")
    old = {key: value for key, value in batch.parse_report["sheets"][0].items() if key not in new}
    batch.parse_report = {"sheets": [old]}
    batch.save(update_fields=["parse_report"])
    shown = client_for(clerk).get(path).json()["sheets"][0]
    assert (shown["total"], shown["written_state"]) == ("5650.50", "NOT_COMPARED")
    assert (shown["written_total"], shown["difference"]) == (None, None)


def test_api_from_upload_to_publish(books, clerk):
    client = client_for(clerk)
    content = helpers.book({"مارس": helpers.march()})
    made = client.post("/api/history/", {"file": helpers.file(content)})
    assert made.status_code == 201, made.content.decode()
    batch = made.json()
    assert batch["status"] == "UPLOADED" and batch["actions"] == ["PARSE"]
    path = f"/api/history/{batch['id']}"
    sheet = client.get(f"{path}/outline/").json()["sheets"][0]
    assert sheet["sample"][2]["cells"][1] == f"05/03/{helpers.last_year()}"
    keys = ("sheet", "header_row", "date_column", "description_column", "item_columns")
    body = {"sheets": [{key: sheet[key] for key in keys}]}

    def send(method, url, data=None, **headers):
        return getattr(client, method)(url, data or {}, content_type="application/json", **headers)

    done = send("post", f"{path}/parse/", body).json()
    assert done["sheets"][0]["total"] == "5650.50" and done["waiting"] == 6
    page = client.get(f"{path}/entries/", {"flag": "DATE_SWAPPED"}).json()
    assert [row["description"] for row in page["results"]] == ["أحبار"]
    assert page["results"][0]["amount"] == "250.50"
    mapped = send("post", f"{path}/columns/", {"header": "قرطاسية", "account": expense().pk}).json()
    assert next(row for row in mapped["columns"] if row["header"] == "قرطاسية")["accounts"]
    fixed = send("patch", f"/api/history/entries/{page['results'][0]['id']}/", {"status": "READY"})
    assert fixed.json()["status"] == "READY"
    assert send("post", f"{path}/resolve/", {"status": "READY"}).json()["waiting"] == 0

    fm = client_for(books.fm)
    assert "PUBLISH" in fm.get(f"{path}/").json()["actions"]
    assert fm.post(f"{path}/publish/").status_code == 400
    first = fm.post(f"{path}/publish/", HTTP_IDEMPOTENCY_KEY="history-publish-1")
    assert first.status_code == 200 and first.json()["status"] == "PUBLISHED"
    again = fm.post(f"{path}/publish/", HTTP_IDEMPOTENCY_KEY="history-publish-1")
    assert again.status_code == 200 and again["Idempotent-Replay"] == "true"


def test_who_sees_and_who_writes(books, clerk):
    batch = helpers.parsed(clerk, helpers.simple(3, 10))
    path = f"/api/history/{batch.pk}/"
    file = f"/files/{batch.file_id}/"
    for user, seen in [
        (books.fm, True),
        (books.auditor, True),
        (books.dean, True),
        (clerk, True),
        (books.treasurer, False),
        (books.viewer, False),
        (books.admin, False),
    ]:
        client = client_for(user)
        assert client.get(path).status_code == (200 if seen else 403), user.username
        assert client.get(file).status_code == (200 if seen else 404), user.username
        shown = {
            item["key"]
            for group in client.get("/api/auth/me/").json()["nav"]
            for item in group["items"]
        }
        assert ("history" in shown) == seen, user.username
    # القراءة لا تكفي للكتابة: المدير المالي ينشر ولا يراجع بلا الصلاحية.
    refuses("PERMISSION_DENIED", services.resolve, books.fm, batch.pk, status="READY")
    refuses("PERMISSION_DENIED", services.upload, books.fm, helpers.file(b"PK\x03\x04"))


def test_xlsx_is_accepted_here_only(clerk):
    client = client_for(clerk)
    content = helpers.book(helpers.simple(3, 10))
    refused = client.post("/api/attachments/", {"file": helpers.file(content)})
    assert refused.json()["code"] == "FILE_TYPE_NOT_ALLOWED"
    refused = client.post("/api/history/", {"file": pdf()})
    assert refused.json()["code"] == "FILE_TYPE_NOT_ALLOWED"
    refused = client.post("/api/history/", {"file": helpers.file(b"PK\x03\x04 junk")})
    assert refused.json()["code"] == "WORKBOOK_UNREADABLE"
    assert not ImportBatch.objects.exists()


def test_document_suggests_a_missing_description(clerk):
    """القسم 19.3: المستند يُربط بالحركة حين يقبل المراجع بيانه."""
    batch = helpers.parsed(clerk, {"مارس": helpers.march()})
    row = helpers.entry(batch, "")
    document = ocr.upload(clerk, pdf())
    fixed = services.update_entry(clerk, row.pk, description="صيانة طابعة", document=document.pk)
    assert fixed.document == document and Flag.MISSING_DESCRIPTION not in fixed.flags
    document.file.refresh_from_db()
    assert document.file.object_id == str(row.pk) or document.file.object_id == row.pk
