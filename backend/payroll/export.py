"""تصدير الكشف وكشف التأمينات إلى Excel: ما على الشاشة وحده، وكل تصدير في سجل التدقيق (17.4)."""

import io

from django.db import transaction
from openpyxl import Workbook
from openpyxl.styles import Font
from openpyxl.utils import get_column_letter

from core import audit
from core.models import User
from payroll import months, present
from payroll.models import PayrollRun

MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
_MONEY = "#,##0.00"


def _book(title: str, headers: list[str], rows: list[list], totals: list) -> bytes:
    book = Workbook()
    sheet = book.active
    sheet.title = title[:31].replace("/", "-")
    sheet.sheet_view.rightToLeft = True
    sheet.append(headers)
    for row in [*rows, totals]:
        sheet.append(row)
    for cells in sheet.iter_rows():
        for cell in cells:
            if isinstance(cell.value, str):
                # اسم يبدأ بـ "=" يبقى نصاً ولا يصير معادلة.
                cell.data_type = "s"
    for cells in (sheet[1], sheet[sheet.max_row]):
        for cell in cells:
            cell.font = Font(bold=True)
    for index, _ in enumerate(headers, start=1):
        letter = get_column_letter(index)
        sheet.column_dimensions[letter].width = 28 if index == 2 else 16
        if index > 2:
            for cell in sheet[letter][1:]:
                cell.number_format = _MONEY
    sheet.freeze_panes = "C2"
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def _record(action: str, run: PayrollRun, user: User, ip: str | None) -> None:
    audit.record(
        action=action,
        object_type="PayrollRun",
        object_id=run.pk,
        after={"month": months.label(run.period), "version": run.voucher.version},
        user=user,
        ip=ip,
    )


def _amounts(rows: list[dict], columns: list[dict]) -> list:
    by_key = {row["key"]: row["amount"] for row in rows}
    return [by_key.get(column["key"], present.ZERO) for column in columns]


@transaction.atomic
def payroll_book(user: User, run: PayrollRun, *, ip: str | None = None) -> bytes:
    body = present.run_detail(user, run)
    earnings, deductions = body["earning_columns"], body["deduction_columns"]
    headers = ["الرقم الوظيفي", "الموظف", "التصنيف", "الدرجة"]
    headers += [*(c["label"] for c in earnings), "الإجمالي"]
    headers += [*(c["label"] for c in deductions), "مجموع الخصوم", "الصافي"]
    people = [
        [
            person["employee"]["staff_no"],
            person["employee"]["name"],
            person["category_label"],
            person["grade_name"],
            *_amounts(person["earnings_by_component"], earnings),
            person["gross"],
            *_amounts(person["deductions_by_kind"], deductions),
            person["deductions"],
            person["net"],
        ]
        for person in body["employees"]
    ]

    def total(label: str, part: dict) -> list:
        totals = part["totals"]
        return [
            "",
            label,
            "",
            "",
            *_amounts(part["earning_columns"], earnings),
            totals["gross"],
            *_amounts(part["deduction_columns"], deductions),
            totals["deductions"],
            totals["net"],
        ]

    groups, rows, start = body["groups"], [], 0
    for group in groups:
        rows += people[start : start + group["employees"]]
        start += group["employees"]
        if len(groups) > 1:
            rows.append(total(group["total_label"], group))
    last = total("الإجمالي", body)
    content = _book(f"مرتبات {body['label']}", headers, rows, last)
    _record("PAYROLL_EXPORTED", run, user, ip)
    return content


@transaction.atomic
def insurance_book(user: User, run: PayrollRun, *, ip: str | None = None) -> bytes:
    body = present.insurance(run)
    headers = ["الرقم الوظيفي", "الموظف", "وعاء التأمين", "حصة الموظف", "حصة الكلية", "المجموع"]
    keys = ("base", "employee_share", "college_share", "total")
    rows = [
        [row["employee"]["staff_no"], row["employee"]["name"], *(row[key] for key in keys)]
        for row in body["rows"]
    ]
    last = ["", "الإجمالي", *(body["totals"][key] for key in keys)]
    content = _book(f"تأمينات {body['label']}", headers, rows, last)
    _record("INSURANCE_EXPORTED", run, user, ip)
    return content
