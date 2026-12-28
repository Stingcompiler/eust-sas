"""قارئ الملف (القسم 19.2)، بلا قاعدة بيانات."""

import datetime
from decimal import Decimal

import pytest

from core.errors import AppError
from importer import workbook
from importer.models import Flag
from importer.workbook import SheetLayout
from tests.importer import helpers

D = Decimal


def read(tmp_path, sheets) -> list[workbook.Sheet]:
    path = tmp_path / "book.xlsx"
    path.write_bytes(helpers.book(sheets))
    return workbook.read(path)


def layout(sheet="مارس", head=2, date=2, note=3, items=(4, 5)) -> SheetLayout:
    return SheetLayout(sheet, head, date, note, list(items))


def parse(tmp_path, sheets, *layouts):
    return workbook.parse(read(tmp_path, sheets), list(layouts))


def test_acceptance_dates(tmp_path):
    """قبول المرحلة 13: مقلوب، ونص، و`10//5/<سنة>`، وخلية فارغة."""
    year = helpers.last_year()
    found = parse(tmp_path, {"مارس": helpers.march()}, layout())
    by_text = {row.description: row for row in found.entries}

    def of(text):
        return by_text[text].date, by_text[text].flags

    assert found.year == year
    assert of("أوراق طباعة") == (datetime.date(year, 3, 5), set())
    assert of("أحبار") == (datetime.date(year, 3, 7), {Flag.DATE_SWAPPED})
    assert of("طلاء") == (datetime.date(year, 3, 12), set())
    # اليوم أولاً: العاشر من مايو، وليس شهر الورقة.
    assert of("أقفال") == (datetime.date(year, 5, 10), {Flag.DATE_SUSPECT})
    # الفارغ يأخذ تاريخ أقرب صف قبله، ومعه شكه: ليس من شهر الورقة.
    assert of("مفاتيح") == (
        datetime.date(year, 5, 10),
        {Flag.DATE_INFERRED, Flag.DATE_SUSPECT},
    )
    assert of("") == (datetime.date(year, 3, 20), {Flag.MISSING_DESCRIPTION})


def test_every_nonzero_number_is_an_entry_and_the_total_row_is_not(tmp_path):
    found = parse(tmp_path, {"مارس": helpers.march()}, layout())
    assert [row.amount for row in found.entries] == [
        D("1000.00"),
        D("250.50"),
        D("4000.00"),
        D("75.00"),
        D("25.00"),
        D("300.00"),
    ]
    report = found.sheets[0]
    assert report["entries"] == 6 and report["total"] == "5650.50"
    assert report["written_total"] == "5650.50" and report["difference"] == "0.00"
    assert report["total_rows"] == [9]


def test_written_total_that_disagrees_is_reported(tmp_path):
    rows = helpers.march()
    rows[-1] = [None, "الإجمالي", None, 1550.5, 4000, 5550.5]
    report = parse(tmp_path, {"مارس": rows}, layout()).sheets[0]
    assert report["total"] == "5650.50"
    assert report["written_total"] == "5550.50" and report["difference"] == "100.00"


def _totals(tmp_path, *cells) -> dict:
    """ورقة مارس وحركاتها 5,650.50، وصف إجمالي خلاياه: قرطاسية، صيانة، الإجمالي."""
    rows = [*helpers.march()[:-1], [None, "الإجمالي", None, *cells]]
    return parse(tmp_path, {"مارس": rows}, layout()).sheets[0]


def test_written_total_is_never_replaced_by_the_sum_of_the_columns(tmp_path):
    """المراجعة 09: عمودان مجموعهما صحيح، والإجمالي المكتوب ينقص 100. الفرق يظهر."""
    report = _totals(tmp_path, 1550.5, 4100, 5550.5)
    assert (report["total"], report["written_total"]) == ("5650.50", "5550.50")
    assert (report["difference"], report["written_state"]) == ("100.00", "READ")
    assert report["written_cell"] == "F9"
    # مجموع الأعمدة قيمة ثالثة بمصدرها، لا بديل عن المكتوب.
    assert (report["columns_total"], report["columns_difference"]) == ("5650.50", "0.00")
    # خانات الإجمالي في الصفوف قيمة رابعة.
    assert (report["rows_total"], report["rows_difference"]) == ("5650.50", "0.00")


def test_written_total_equal_or_larger(tmp_path):
    assert _totals(tmp_path, 1550.5, 4100, 5650.5)["difference"] == "0.00"
    assert _totals(tmp_path, 1550.5, 4100, 5700.5)["difference"] == "-50.00"
    # صفر مكتوب رقم يُقارن، لا خلية ناقصة.
    zero = _totals(tmp_path, 1550.5, 4100, 0)
    assert (zero["written_state"], zero["difference"]) == ("READ", "5650.50")


@pytest.mark.parametrize(
    ("cell", "state"),
    [(None, "MISSING"), ("-", "MISSING"), ("=SUM(F3:F8)", "UNREADABLE"), ("راجع", "UNREADABLE")],
)
def test_a_total_that_cannot_be_compared_is_not_a_match(tmp_path, cell, state):
    report = _totals(tmp_path, 1550.5, 4100, cell)
    assert (report["written_total"], report["difference"]) == (None, None)
    assert (report["written_state"], report["columns_total"]) == (state, "5650.50")


def test_column_totals_with_an_unreadable_cell_are_not_summed(tmp_path):
    report = _totals(tmp_path, "=SUM(D3:D8)", 4100, 5650.5)
    assert (report["columns_total"], report["columns_difference"]) == (None, None)
    assert report["difference"] == "0.00"


def test_sheet_without_a_total_row_or_column(tmp_path):
    report = parse(tmp_path, {"مارس": helpers.march()[:-1]}, layout()).sheets[0]
    assert (report["written_state"], report["difference"]) == ("MISSING", None)
    assert (report["rows_total"], report["rows_difference"]) == ("5650.50", "0.00")
    rows = [row[:5] for row in helpers.march()[:-1]]
    report = parse(tmp_path, {"مارس": rows}, layout()).sheets[0]
    assert (report["written_state"], report["rows_total"], report["difference"]) == (
        "MISSING",
        None,
        None,
    )


def test_unlabelled_running_total_is_not_an_entry(tmp_path):
    rows = helpers.march()[:-1] + [[None, None, None, 1550.5, 4100]]
    found = parse(tmp_path, {"مارس": rows}, layout())
    assert len(found.entries) == 6 and found.sheets[0]["total_rows"] == [9]


def test_an_expense_whose_text_mentions_a_total_is_kept(tmp_path):
    """بيان يبدأ بكلمة "إجمالي" وله تاريخ: مصروف، لا صف مجموع."""
    rows = [*helpers.march()[:-1], [7, helpers.day(3, 25), "إجمالي فاتورة المورد", 90, None, 90]]
    found = parse(tmp_path, {"مارس": rows}, layout())
    assert found.entries[-1].amount == D("90.00")


def test_text_in_an_item_cell_is_reported_not_dropped(tmp_path):
    rows = helpers.march()
    rows[2][4] = "١٥٠ جنيه"
    report = parse(tmp_path, {"مارس": rows}, layout()).sheets[0]
    assert report["unread_count"] == 1
    assert report["unread"] == [{"cell": "E3", "text": "١٥٠ جنيه"}]


def test_a_formula_without_a_saved_value_is_reported(tmp_path):
    rows = helpers.march()
    rows[2][4] = "=D3*2"
    report = parse(tmp_path, {"مارس": rows}, layout()).sheets[0]
    assert report["unread"] == [{"cell": "E3", "text": "معادلة بلا قيمة محفوظة"}]


def test_no_date_before_an_empty_cell(tmp_path):
    rows = [["التاريخ", "البيان", "بند"], [None, "أول", 5], [helpers.day(3, 2), "ثان", 6]]
    found = parse(tmp_path, {"مارس": rows}, layout(head=1, date=1, note=2, items=(3,)))
    assert found.entries[0].date is None
    assert found.entries[0].flags == {Flag.DATE_SUSPECT}


def test_impossible_text_date_uses_the_row_above(tmp_path):
    rows = [
        ["التاريخ", "البيان", "بند"],
        [helpers.day(3, 2), "أول", 5],
        [f"31/2/{helpers.last_year()}", "ثان", 6],
    ]
    found = parse(tmp_path, {"مارس": rows}, layout(head=1, date=1, note=2, items=(3,)))
    assert found.entries[1].date == datetime.date(helpers.last_year(), 3, 2)
    assert found.entries[1].flags == {Flag.DATE_SUSPECT, Flag.DATE_INFERRED}


def test_year_comes_from_the_dates_and_the_odd_one_is_suspect(tmp_path):
    year = helpers.last_year()
    rows = [
        ["التاريخ", "البيان", "بند"],
        [helpers.day(3, 2), "أول", 5],
        [helpers.day(3, 4), "ثان", 5.25],
        [helpers.day(3, 6, year - 9), "سنة أخرى", 6],
    ]
    found = parse(tmp_path, {"مارس": rows}, layout(head=1, date=1, note=2, items=(3,)))
    assert found.year == year
    assert [Flag.DATE_SUSPECT in row.flags for row in found.entries] == [False, False, True]


def test_sheet_without_a_month_name_swaps_nothing(tmp_path):
    rows = [["التاريخ", "البيان", "بند"], [helpers.day(7, 3), "أول", 5]]
    found = parse(tmp_path, {"ورقة": rows}, layout("ورقة", 1, 1, 2, (3,)))
    assert found.entries[0].date == datetime.date(helpers.last_year(), 7, 3)
    assert found.entries[0].flags == set()


@pytest.mark.parametrize(
    ("name", "month"),
    [("يناير", 1), ("مصروفات أبريل", 4), ("شهر ديسمبر 2", 12), ("Sept", 9), ("ملخص", None)],
)
def test_month_from_sheet_name(name, month):
    assert workbook.month_of(name) == month


def test_header_key_ignores_spelling_variants():
    assert workbook.header_key(" صيانة   المباني :") == workbook.header_key("صيانه المبانى")
    assert workbook.header_key("مكافآت الأساتذة") == workbook.header_key("مكافات الاساتذه")
    assert workbook.header_key("شؤون") == workbook.header_key("شوون")


def test_suggestion(tmp_path):
    outline = workbook.outline(read(tmp_path, {"مارس": helpers.march(), "ملخص": [["نص"]]}))
    first, second = outline
    assert first["selected"] and first["month"] == 3 and first["header_row"] == 2
    assert (first["date_column"], first["description_column"]) == (2, 3)
    assert first["item_columns"] == [4, 5]
    assert not second["selected"] and second["header_row"] is None


@pytest.mark.parametrize(
    "bad",
    [
        layout("غير موجودة"),
        layout(head=99),
        layout(items=(4, 4)),
        layout(items=(2, 4)),
        layout(items=(4, 9)),
    ],
)
def test_bad_layout(tmp_path, bad):
    with pytest.raises(AppError) as error:
        parse(tmp_path, {"مارس": helpers.march()}, bad)
    assert error.value.app_code == "LAYOUT_INVALID"


def test_not_a_workbook(tmp_path):
    path = tmp_path / "x.xlsx"
    path.write_bytes(b"PK\x03\x04 not really")
    with pytest.raises(AppError) as error:
        workbook.read(path)
    assert error.value.app_code == "WORKBOOK_UNREADABLE"
