"""ملف Excel مصنوع بصيغة "ورقة شهرية بأعمدة بنود". لا بيانات حقيقية فيه."""

import datetime
import io

from django.core.files.uploadedfile import SimpleUploadedFile
from openpyxl import Workbook

from core import access_service, attachments, time
from core.roles import Permission
from importer import services, workbook
from importer.models import HistoricalEntry, ImportBatch
from importer.workbook import SheetLayout

HEAD = ["م", "التاريخ", "البيان", "قرطاسية", "صيانة  المباني", "الإجمالي"]


def last_year() -> int:
    return time.today().year - 1


def day(month: int, no: int, year: int | None = None) -> datetime.datetime:
    return datetime.datetime(year or last_year(), month, no)


def march() -> list[list]:
    """ورقة مارس فيها ما ذكره القبول: تاريخ مقلوب، ونص، و`10//5/<سنة>`، وخلية فارغة."""
    year = last_year()
    return [
        ["كشف المصروفات"],
        HEAD,
        [1, day(3, 5), "أوراق طباعة", 1000, None, 1000],
        # كُتب 7/3 فحفظه Excel الثالث من يوليو: اليوم صار رقم الشهر.
        [2, day(7, 3), "أحبار", 250.5, None, 250.5],
        [3, f"12/3/{year}", "طلاء", None, 4000, 4000],
        [4, f"10//5/{year}", "أقفال", None, 75, 75],
        [5, None, "مفاتيح", None, 25, 25],
        [6, day(3, 20), None, 300, 0, 300],
        [None, "الإجمالي", None, "=SUM(D3:D8)", "=SUM(E3:E8)", 5650.5],
    ]


def book(sheets: dict[str, list[list]]) -> bytes:
    made = Workbook()
    made.remove(made.active)
    for name, rows in sheets.items():
        sheet = made.create_sheet(name)
        for row in rows:
            sheet.append(row)
    out = io.BytesIO()
    made.save(out)
    return out.getvalue()


def file(content: bytes, name: str = "history.xlsx") -> SimpleUploadedFile:
    return SimpleUploadedFile(name, content, content_type=attachments.XLSX)


def grant(people, user=None) -> None:
    """صلاحية الاستيراد يطلبها مدير النظام ويؤكدها العميد."""
    row = access_service.request_permission(
        people.admin, user_id=(user or people.clerk).pk, permission=Permission.RUN_IMPORT
    )
    access_service.confirm_permission(people.dean, row.pk)


def suggested(user, batch: ImportBatch) -> list[SheetLayout]:
    """ما يقترحه النظام كما هو."""
    keys = ("sheet", "header_row", "date_column", "description_column", "item_columns")
    return [
        SheetLayout(**{key: sheet[key] for key in keys})
        for sheet in services.outline(user, batch.pk)
        if sheet["selected"]
    ]


def parsed(user, sheets: dict[str, list[list]]) -> ImportBatch:
    batch = services.upload(user, file(book(sheets)))
    return services.parse(user, batch.pk, suggested(user, batch))


def entry(batch: ImportBatch, description: str) -> HistoricalEntry:
    return batch.entries.get(raw_description=description)


def simple(month: int, amount, *, header: str = "قرطاسية", text: str = "شراء") -> dict:
    """ورقة بحركة واحدة."""
    name = f"{workbook._MONTHS[month][0]}"
    return {name: [["التاريخ", "البيان", header], [day(month, 5), text, amount]]}
