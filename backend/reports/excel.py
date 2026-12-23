"""تصدير التقرير إلى Excel من بنيته التي عادت إلى الشاشة، فلا يصدر عمود لا يراه المستخدم (17.4).

ورقة لكل جدول. الأرقام أرقام والتواريخ تواريخ، وكل تصدير حدث في سجل التدقيق.
"""

import datetime
import io
import re
from decimal import Decimal

from django.db import transaction
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font
from openpyxl.utils import get_column_letter

from core import audit, time
from core.errors import AppError
from core.models import User
from reports.engine import Kind, Result, Row, Style, Table

MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
_FORMATS = {
    Kind.MONEY: "#,##0.00",
    Kind.COUNT: "#,##0",
    Kind.RATE: "#,##0.000000",
    Kind.PERCENT: "0.0%",
    Kind.DATE: "dd/mm/yyyy",
    Kind.MONTH: "mm/yyyy",
    Kind.DATETIME: "dd/mm/yyyy hh:mm",
}
_WIDTHS = {Kind.TEXT: 34, Kind.CODE: 14, Kind.MONEY: 18, Kind.DATETIME: 18}
# علامات اتجاه النص في العناوين: لا معنى لها في الخلية.
_ISOLATES = re.compile("[\u2066-\u2069]")
_SHEET_BAD = re.compile(r"[\[\]:*?/\\]")


def _plain(text: str) -> str:
    return _ISOLATES.sub("", text)


def _value(value, kind: str):
    if value is None or value == "":
        return None
    if kind == Kind.PERCENT:
        return Decimal(value) / 100
    if kind == Kind.DATETIME:
        return value.astimezone(time.org_tz()).replace(tzinfo=None)
    if isinstance(value, Decimal | int | datetime.date):
        return value
    return _plain(str(value))


def _sheet_name(book: Workbook, title: str) -> str:
    base = _SHEET_BAD.sub("-", _plain(title))[:31].strip() or "تقرير"
    name, no = base, 2
    while name in book.sheetnames:
        suffix = f" {no}"
        name, no = base[: 31 - len(suffix)] + suffix, no + 1
    return name


def _put(sheet, row: int, column: int, value, *, bold=False, indent=0, fmt=None) -> None:
    cell = sheet.cell(row=row, column=column, value=value)
    if isinstance(value, str):
        # اسم يبدأ بـ "=" يبقى نصاً ولا يصير معادلة.
        cell.data_type = "s"
    if fmt and value is not None and not isinstance(value, str):
        cell.number_format = fmt
    if bold:
        cell.font = Font(bold=True)
    if indent:
        cell.alignment = Alignment(indent=indent)


def _write(sheet, table: Table, heading: list[str]) -> int:
    """يعيد رقم أول صف فارغ بعد الجدول."""
    sheet.sheet_view.rightToLeft = True
    line = 1
    for text in heading:
        _put(sheet, line, 1, _plain(text), bold=line == 1)
        line += 1
    line += 1
    for index, column in enumerate(table.columns, start=1):
        _put(sheet, line, index, column.label, bold=True)
        sheet.column_dimensions[get_column_letter(index)].width = _WIDTHS.get(column.kind, 14)
    sheet.freeze_panes = sheet.cell(row=line + 1, column=1)
    line += 1

    def add(row: Row) -> None:
        for index, (column, cell) in enumerate(zip(table.columns, row.cells, strict=True), start=1):
            # الإزاحة تُظهر المستوى على عمود الاسم.
            indented = row.indent if column.kind == Kind.TEXT else 0
            _put(
                sheet,
                line,
                index,
                _value(cell.value, column.kind),
                bold=row.style != Style.PLAIN,
                indent=indented,
                fmt=_FORMATS.get(column.kind),
            )

    for row in table.rows:
        add(row)
        line += 1
    if not table.rows:
        _put(sheet, line, 1, _plain(table.empty))
        line += 1
    if table.footer is not None:
        add(table.footer)
        line += 1
    return line


@transaction.atomic
def export(user: User, result: Result, *, ip: str | None = None) -> bytes:
    spec, body = result.spec, result.report
    if body.prompt:
        raise AppError("REPORT_INCOMPLETE", body.prompt)
    book = Workbook()
    book.remove(book.active)
    for index, table in enumerate(body.tables):
        sheet = book.create_sheet(_sheet_name(book, table.title))
        heading = [spec.title, body.subtitle] if len(body.tables) == 1 else []
        if not heading:
            heading = [f"{spec.title}: {table.title}", body.subtitle]
        end = _write(sheet, table, heading)
        if index == 0:
            for offset, note in enumerate(body.notes, start=1):
                _put(sheet, end + offset, 1, _plain(note))
    out = io.BytesIO()
    book.save(out)
    audit.record(
        action="REPORT_EXPORTED",
        object_type="Report",
        object_id=spec.key,
        after={
            "title": spec.title,
            "params": {
                item.param.key: item.value for item in result.fields if item.value not in (None, "")
            },
        },
        user=user,
        ip=ip,
    )
    return out.getvalue()
