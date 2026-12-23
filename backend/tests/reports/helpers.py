"""قراءة التقارير من الـ API كما تقرؤها الشاشة: القيم نصوص، والروابط من الخادم."""

import io
from urllib.parse import parse_qsl, urlsplit

from openpyxl import load_workbook

from tests.factories import client_for


def get(user, key: str, **params):
    return client_for(user).get(f"/api/reports/view/{key}/", params)


def view(user, key: str, **params) -> dict:
    response = get(user, key, **params)
    assert response.status_code == 200, response.content.decode()
    return response.json()


def follow(user, href: str) -> dict:
    """يفتح رابط رقم كما تفتحه الشاشة."""
    parts = urlsplit(href)
    assert parts.path == "/reports/view/", href
    query = dict(parse_qsl(parts.query))
    return view(user, query.pop("report"), **query)


def table(report: dict, key: str | None = None) -> dict:
    if key is None:
        return report["tables"][0]
    return next(item for item in report["tables"] if item["key"] == key)


def as_dict(columns: list[dict], row: dict) -> dict:
    pairs = zip(columns, row["cells"], strict=True)
    return {column["key"]: cell["value"] for column, cell in pairs}


def rows(found: dict) -> list[dict]:
    return [as_dict(found["columns"], row) for row in found["rows"]]


def footer(found: dict) -> dict:
    return as_dict(found["columns"], found["footer"])


def named(found: dict, name: str, column: str = "name") -> dict:
    """الصف الذي اسمه أو رمزه كذا."""
    matches = [row for row in rows(found) if name in (row.get(column), row.get("code"))]
    assert matches, (name, [row.get(column) for row in rows(found)])
    return matches[0]


def href(found: dict, name: str, column: str) -> str | None:
    index = next(i for i, item in enumerate(found["columns"]) if item["key"] == column)
    for row, values in zip(found["rows"], rows(found), strict=True):
        if name in values.values():
            return row["cells"][index]["href"]
    raise AssertionError(name)


def hrefs(report: dict) -> list[str]:
    found = [
        cell["href"] for item in report["tables"] for row in item["rows"] for cell in row["cells"]
    ]
    found += [tile["href"] for tile in report["tiles"]]
    return [link for link in found if link]


def tiles(report: dict) -> dict:
    return {tile["label"]: tile["value"] for tile in report["tiles"]}


def download(user, key: str, **params):
    return client_for(user).get(f"/api/reports/export/{key}/", params)


def book(user, key: str, **params):
    response = download(user, key, **params)
    assert response.status_code == 200, response.content.decode()
    return load_workbook(io.BytesIO(response.content))
