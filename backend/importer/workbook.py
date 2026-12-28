"""قراءة ملف Excel بصيغة "ورقة شهرية بأعمدة بنود" (القسم 19.2). قراءة خالصة: لا قاعدة بيانات هنا.

كل خلية رقمية غير صفرية في أعمدة البنود حركة. الإجماليات المكتوبة في الملف لا يُعتمد عليها: صفها
يُستبعد، ويُعرض الفرق بينها وبين المحسوب.
"""

import datetime
import re
import zipfile
from collections import Counter
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from pathlib import Path

from openpyxl import load_workbook
from openpyxl.utils import get_column_letter
from openpyxl.utils.datetime import from_excel

from core.errors import AppError
from core.text import normalize_arabic
from importer.models import Flag, WrittenState

CENT = Decimal("0.01")
ZERO = Decimal("0.00")
MAX_UNPACKED = 200 * 1024 * 1024
MAX_ROWS = 20_000
MAX_COLUMNS = 200
MAX_ENTRIES = 50_000
SAMPLE_ROWS = 6
SHOWN_UNREAD = 50

_HAMZA = str.maketrans({"ؤ": "و", "ئ": "ي", "ء": None})
_TOTAL = re.compile(r"^(ال)?(اجمالي|مجموع|جمله)|^(grand )?total\b")
_TEXT_DATE = re.compile(r"(\d{1,2})\s*[/\-.]+\s*(\d{1,2})\s*[/\-.]+\s*(\d{4})")
_SUM = re.compile(r"\bSUM\s*\(|\bSUBTOTAL\s*\(", re.IGNORECASE)
# خلية تاريخ فقدت تنسيقها تعود رقماً تسلسلياً. ما خارج هذا المدى ليس تاريخاً.
_SERIALS = range(20_000, 80_000)

_MONTHS = {
    1: ("يناير", "january", "jan"),
    2: ("فبراير", "february", "feb"),
    3: ("مارس", "march", "mar"),
    4: ("ابريل", "april", "apr"),
    5: ("مايو", "may"),
    6: ("يونيو", "يونيه", "june", "jun"),
    7: ("يوليو", "يوليه", "july", "jul"),
    8: ("اغسطس", "august", "aug"),
    9: ("سبتمبر", "september", "sep", "sept"),
    10: ("اكتوبر", "october", "oct"),
    11: ("نوفمبر", "november", "nov"),
    12: ("ديسمبر", "december", "dec"),
}
_WORD = re.compile(r"[^\W\d_]+")


def header_key(text: str) -> str:
    """العنوان مطبَّعاً للبحث في `ColumnMapping`: المسافات، ه/ة، ى/ي، والهمزات."""
    return normalize_arabic(str(text)).translate(_HAMZA).strip(" :.")[:200]


def month_of(sheet_name: str) -> int | None:
    """شهر الورقة من اسمها إن احتوى اسم شهر."""
    words = {word.removeprefix("ل") for word in _WORD.findall(header_key(sheet_name))} | set(
        _WORD.findall(header_key(sheet_name))
    )
    for no, names in _MONTHS.items():
        if words.intersection(names):
            return no
    return None


# ---------- الملف ----------


@dataclass(frozen=True)
class Cell:
    value: object = None
    # نص المعادلة إن كانت الخلية معادلة. القيمة ما حفظه Excel لها.
    formula: str = ""


@dataclass(frozen=True)
class Sheet:
    name: str
    rows: list[list[Cell]]
    epoch: datetime.datetime

    def cell(self, row: int, column: int | None) -> Cell:
        """الصف والعمود من 1، كما يراهما المستخدم في Excel."""
        if column is None or not 1 <= row <= len(self.rows):
            return Cell()
        cells = self.rows[row - 1]
        return cells[column - 1] if 1 <= column <= len(cells) else Cell()


def _unreadable() -> AppError:
    message = "تعذرت قراءة الملف. احفظه من Excel بصيغة xlsx ثم ارفعه."
    return AppError("WORKBOOK_UNREADABLE", message, fields={"file": [message]})


def _blank(value) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def read(path: Path) -> list[Sheet]:
    try:
        with zipfile.ZipFile(path) as archive:
            if sum(info.file_size for info in archive.infolist()) > MAX_UNPACKED:
                raise AppError("WORKBOOK_TOO_LARGE", "محتوى الملف أكبر من أن يُقرأ. قسّمه على ملفين.")
        with path.open("rb") as one, path.open("rb") as two:
            values = load_workbook(one, read_only=True, data_only=True)
            formulas = load_workbook(two, read_only=True, data_only=False)
            return [_sheet(values, formulas, name) for name in _names(values)]
    except AppError:
        raise
    except Exception as error:  # openpyxl يرفع أصنافاً شتى على ملف تالف.
        raise _unreadable() from error


def _names(book) -> list[str]:
    return [sheet.title for sheet in book.worksheets]


def _sheet(values, formulas, name: str) -> Sheet:
    left, right = values[name], formulas[name]
    # أبعاد مكتوبة في الملف قد تكذب، فتُقرأ الصفوف كلها.
    left.reset_dimensions()
    right.reset_dimensions()
    rows = []
    pairs = zip(left.iter_rows(values_only=True), right.iter_rows(values_only=True), strict=False)
    for no, (shown, written) in enumerate(pairs, start=1):
        if no > MAX_ROWS:
            raise AppError(
                "WORKBOOK_TOO_LARGE",
                f"في الورقة {name} أكثر من {MAX_ROWS} صف. احذف الصفوف الفارغة أو قسّمها.",
            )
        cells = []
        for value, source in zip(shown[:MAX_COLUMNS], written[:MAX_COLUMNS], strict=False):
            text = getattr(source, "text", source)
            formula = text if isinstance(text, str) and text.startswith("=") else ""
            cells.append(Cell(value=value, formula=formula))
        rows.append(cells)
    while rows and all(_blank(cell.value) and not cell.formula for cell in rows[-1]):
        rows.pop()
    return Sheet(name=name, rows=rows, epoch=values.epoch)


# ---------- المعاينة ----------


def shown(value) -> str:
    """الخلية كما تُعرض في المعاينة وفي `raw_*`."""
    if value is None:
        return ""
    if isinstance(value, datetime.datetime):
        return f"{value:%d/%m/%Y}"
    if isinstance(value, datetime.date):
        return f"{value:%d/%m/%Y}"
    return str(value).strip()


def _suggest(sheet: Sheet) -> dict:
    """أول صف فيه خلية "التاريخ"، والأعمدة بين "البيان" وأول عمود إجمالي."""
    for no, cells in enumerate(sheet.rows, start=1):
        keys = [header_key(shown(cell.value)) for cell in cells]
        if "التاريخ" not in keys and "تاريخ" not in keys:
            continue
        date = next(i for i, key in enumerate(keys) if key in ("التاريخ", "تاريخ"))
        note = next((i for i, key in enumerate(keys) if key in ("البيان", "بيان")), None)
        start = (date if note is None else note) + 1
        items = []
        for index in range(start, len(keys)):
            if _TOTAL.match(keys[index]):
                break
            if keys[index] and index != date:
                items.append(index + 1)
        return {
            "header_row": no,
            "date_column": date + 1,
            "description_column": None if note is None else note + 1,
            "item_columns": items,
        }
    return {"header_row": None, "date_column": None, "description_column": None, "item_columns": []}


def outline(sheets: list[Sheet]) -> list[dict]:
    """ما تعرضه شاشة المعاينة: كل ورقة بشهرها واقتراحها وأول صفوفها."""
    found = []
    for sheet in sheets:
        suggestion = _suggest(sheet)
        head = suggestion["header_row"] or 1
        width = max((len(cells) for cells in sheet.rows), default=0)
        last = min(len(sheet.rows), head + SAMPLE_ROWS)
        found.append(
            {
                "sheet": sheet.name,
                "month": month_of(sheet.name),
                "rows": len(sheet.rows),
                "selected": bool(suggestion["item_columns"]),
                **suggestion,
                "columns": [
                    {"index": index, "letter": get_column_letter(index)}
                    for index in range(1, width + 1)
                ],
                "sample": [
                    {
                        "row": no,
                        "cells": [shown(sheet.cell(no, i).value) for i in range(1, width + 1)],
                    }
                    for no in range(1, last + 1)
                ],
            }
        )
    return found


# ---------- التحليل ----------


@dataclass(frozen=True)
class SheetLayout:
    sheet: str
    header_row: int
    date_column: int
    description_column: int | None
    item_columns: list[int]


@dataclass
class Found:
    """حركة قُرئت من خلية."""

    sheet: str
    row: int
    header: str
    raw_date: str
    date: datetime.date | None
    amount: Decimal
    description: str
    flags: set[str] = field(default_factory=set)


@dataclass
class Parsed:
    year: int
    entries: list[Found]
    sheets: list[dict]


def _number(value) -> Decimal | None:
    if isinstance(value, bool) or not isinstance(value, int | float | Decimal):
        return None
    try:
        return Decimal(str(value)).quantize(CENT)
    except InvalidOperation:
        return None


def _real_date(value, epoch) -> datetime.date | None:
    if isinstance(value, datetime.datetime):
        return value.date()
    if isinstance(value, datetime.date):
        return value
    number = _number(value)
    if number is not None and int(number) in _SERIALS:
        return from_excel(int(number), epoch).date()
    return None


def clean_date(value, month: int | None, epoch) -> tuple[datetime.date | None, set[str]]:
    """تاريخ الخلية وعلاماته. خلية غير فارغة لا تُقرأ: بلا تاريخ، ومشكوك فيها."""
    real = _real_date(value, epoch)
    if real is not None:
        if month is not None and real.day == month and real.month != month:
            return real.replace(month=real.day, day=real.month), {Flag.DATE_SWAPPED}
        return real, set()
    match = _TEXT_DATE.search(value) if isinstance(value, str) else None
    if match:
        day, no, year = (int(part) for part in match.groups())
        try:
            return datetime.date(year, no, day), set()
        except ValueError:
            pass
    return None, {Flag.DATE_SUSPECT}


def _not_a_number(cell: Cell) -> bool:
    """فيها ما ليس رقماً: نص، أو معادلة لم تُحفظ قيمتها. الفارغة والشرطة ليستا كذلك."""
    return bool(cell.formula) or (not _blank(cell.value) and shown(cell.value) not in "-–—")


class _SheetReader:
    def __init__(self, sheet: Sheet, layout: SheetLayout):
        self.sheet = sheet
        self.layout = layout
        self.month = month_of(sheet.name)
        self.entries: list[Found] = []
        self.sums: dict[int, Decimal] = {}
        self.total_rows: list[int] = []
        # ثلاث قيم مستقلة، لا تحل واحدة محل أخرى: المكتوب في خلية الإجمالي، ومجموع خلايا الأعمدة في
        # صفه، ومجموع خانات الإجمالي في صفوف الحركات.
        self.written: Decimal | None = None
        self.written_state = WrittenState.MISSING
        self.written_cell: str | None = None
        self.written_columns: Decimal | None = None
        self.written_rows: Decimal | None = None
        self.rows_unread = False
        self.unread: list[dict] = []
        self.formulas = 0
        self.last_date: datetime.date | None = None
        self.headers = {
            column: shown(sheet.cell(layout.header_row, column).value)[:200]
            for column in layout.item_columns
        }
        # أول عمود إجمالي بعد البنود: مجموع الصف كما كُتب.
        after = max(layout.item_columns)
        width = len(sheet.rows[layout.header_row - 1])
        self.total_column = next(
            (
                column
                for column in range(after + 1, width + 1)
                if _TOTAL.match(header_key(shown(sheet.cell(layout.header_row, column).value)))
            ),
            None,
        )

    def _labels(self, row: int) -> list[str]:
        """نصوص الصف قبل أعمدة البنود."""
        first = min(self.layout.item_columns)
        columns = {*range(1, first), self.layout.date_column, self.layout.description_column or 0}
        values = (self.sheet.cell(row, column).value for column in columns if column)
        return [header_key(value) for value in values if isinstance(value, str)]

    def _is_total(self, row: int, amounts: dict[int, Decimal], bare: bool) -> bool:
        """صف إجمالي: معنون به وبلا تاريخ، أو بلا تاريخ ولا بيان وقيمه جمع ما فوقه."""
        date = self.sheet.cell(row, self.layout.date_column).value
        if _blank(date) or (isinstance(date, str) and _TOTAL.match(header_key(date))):
            if any(_TOTAL.match(label) for label in self._labels(row)):
                return True
        if not bare:
            return False
        if any(
            _SUM.search(self.sheet.cell(row, column).formula) for column in self.layout.item_columns
        ):
            return True
        return len(self.entries) > 1 and all(
            self.sums.get(column) == amount for column, amount in amounts.items()
        )

    def read_row(self, row: int) -> None:
        layout = self.layout
        amounts: dict[int, Decimal] = {}
        unread = []
        formulas = 0
        for column in layout.item_columns:
            cell = self.sheet.cell(row, column)
            amount = _number(cell.value)
            if amount is not None:
                if amount:
                    amounts[column] = amount
                    formulas += bool(cell.formula)
            elif _not_a_number(cell):
                text = shown(cell.value) or "معادلة بلا قيمة محفوظة"
                unread.append({"cell": f"{get_column_letter(column)}{row}", "text": text[:80]})
        raw = self.sheet.cell(row, layout.date_column).value
        text = shown(self.sheet.cell(row, layout.description_column).value)
        if self._is_total(row, amounts, bare=_blank(raw) and not text and bool(amounts)):
            self.total_rows.append(row)
            self._read_written(row)
            self.written_columns = sum(amounts.values(), ZERO) if amounts and not unread else None
            return
        self.unread += unread
        self.formulas += formulas
        flags: set[str] = set()
        date = None
        if not _blank(raw):
            date, flags = clean_date(raw, self.month, self.sheet.epoch)
        if date is not None:
            self.last_date = date
        else:
            date = self.last_date
            flags = flags | ({Flag.DATE_INFERRED} if date else {Flag.DATE_SUSPECT})
        if not amounts:
            return
        if self.month is not None and date is not None and date.month != self.month:
            flags = flags | {Flag.DATE_SUSPECT}
        if not text:
            flags = flags | {Flag.MISSING_DESCRIPTION}
        for column, amount in amounts.items():
            self.sums[column] = self.sums.get(column, ZERO) + amount
            self.entries.append(
                Found(
                    sheet=self.sheet.name,
                    row=row,
                    header=self.headers[column],
                    raw_date=shown(raw)[:64],
                    date=date,
                    amount=amount,
                    description=text,
                    flags=set(flags),
                )
            )
        side = self.sheet.cell(row, self.total_column)
        value = _number(side.value)
        if value is not None:
            self.written_rows = (self.written_rows or ZERO) + value
        elif _not_a_number(side):
            self.rows_unread = True

    def _read_written(self, row: int) -> None:
        """خلية الإجمالي في صف الإجمالي. خلية فارغة أو لا تُقرأ ليست صفراً، فلا تُقارن."""
        self.written, self.written_state, self.written_cell = None, WrittenState.MISSING, None
        if self.total_column is None:
            return
        cell = self.sheet.cell(row, self.total_column)
        self.written = _number(cell.value)
        if self.written is not None:
            self.written_state = WrittenState.READ
        elif _not_a_number(cell):
            self.written_state = WrittenState.UNREADABLE
        else:
            return
        self.written_cell = f"{get_column_letter(self.total_column)}{row}"

    def report(self) -> dict:
        total = sum(self.sums.values(), ZERO)

        def compared(name: str, value: Decimal | None) -> dict:
            """القيمة وفرق مجموع الحركات عنها. ما لا يُقرأ لا فرق له."""
            return {
                f"{name}_total": None if value is None else str(value),
                f"{name}_difference": None if value is None else str(total - value),
            }

        written = compared("written", self.written)
        return {
            "sheet": self.sheet.name,
            "month": self.month,
            "entries": len(self.entries),
            "total": str(total),
            "written_total": written["written_total"],
            "difference": written["written_difference"],
            "written_state": self.written_state.value,
            "written_cell": self.written_cell,
            **compared("columns", self.written_columns),
            **compared("rows", None if self.rows_unread else self.written_rows),
            "total_rows": self.total_rows,
            "formulas": self.formulas,
            "unread_count": len(self.unread),
            "unread": self.unread[:SHOWN_UNREAD],
        }


def _layout_error(sheet: str, message: str) -> AppError:
    return AppError(
        "LAYOUT_INVALID",
        f"الورقة {sheet}: {message}",
        fields={"sheets": [f"{sheet}: {message}"]},
    )


def _checked(sheets: dict[str, Sheet], layout: SheetLayout) -> Sheet:
    sheet = sheets.get(layout.sheet)
    if sheet is None:
        raise _layout_error(layout.sheet, "ليست في الملف.")
    if layout.header_row > len(sheet.rows):
        raise _layout_error(layout.sheet, "صف العناوين بعد آخر صف فيها.")
    items = layout.item_columns
    if len(set(items)) != len(items):
        raise _layout_error(layout.sheet, "عمود بند مكرر.")
    if {layout.date_column, layout.description_column}.intersection(items):
        raise _layout_error(layout.sheet, "عمود التاريخ أو البيان محدَّد عمود بند أيضاً.")
    for column in items:
        if _blank(sheet.cell(layout.header_row, column).value):
            raise _layout_error(
                layout.sheet, f"العمود {get_column_letter(column)} بلا عنوان في صف العناوين."
            )
    return sheet


def parse(sheets: list[Sheet], layouts: list[SheetLayout]) -> Parsed:
    by_name = {sheet.name: sheet for sheet in sheets}
    entries: list[Found] = []
    reports = []
    for layout in layouts:
        reader = _SheetReader(_checked(by_name, layout), layout)
        for row in range(layout.header_row + 1, len(reader.sheet.rows) + 1):
            reader.read_row(row)
        entries += reader.entries
        reports.append(reader.report())
        if len(entries) > MAX_ENTRIES:
            raise AppError(
                "WORKBOOK_TOO_LARGE", f"في الملف أكثر من {MAX_ENTRIES} حركة. قسّمه على ملفين."
            )
    if not entries:
        raise AppError("NO_ENTRIES", "لا مبلغ في الأعمدة المختارة. راجع صف العناوين والأعمدة.")
    years = Counter(
        entry.date.year
        for entry in entries
        if entry.date is not None and Flag.DATE_INFERRED not in entry.flags
    )
    if not years:
        raise AppError("NO_DATES", "لا تاريخ يُقرأ في الأوراق المختارة. راجع عمود التاريخ.")
    # السنة الغالبة على خلايا التاريخ. ما خالفها مشكوك فيه.
    year = max(years, key=lambda no: (years[no], no))
    for entry in entries:
        if entry.date is not None and entry.date.year != year:
            entry.flags.add(Flag.DATE_SUSPECT)
    return Parsed(year=year, entries=entries, sheets=reports)
