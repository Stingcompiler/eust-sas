"""سجل التدقيق تقرير يُقرأ ويُطبع (القسم 18): كل حدث يكتبه النظام له اسم عربي."""

import ast
from pathlib import Path

from core.api.oversight import ACTION_LABELS, OBJECT_LABELS
from payroll.models import MonthRecord

ROOT = Path(__file__).resolve().parents[2]
RECORDERS = {"record", "_record", "_audit", "record_change"}


def _written() -> set[str]:
    """الأسماء المكتوبة نصاً في نداءات التسجيل، أو قيمة افتراضية لمعامل `action`."""
    found = set()
    for path in ROOT.rglob("*.py"):
        parts = path.relative_to(ROOT).parts
        if parts[0] in {"tests", ".venv"} or "migrations" in parts:
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf8"))):
            values = []
            if isinstance(node, ast.Call):
                name = getattr(node.func, "attr", getattr(node.func, "id", ""))
                if name in RECORDERS:
                    values = [word.value for word in node.keywords if word.arg == "action"]
                    values = values or node.args[:1]
            elif isinstance(node, ast.FunctionDef):
                pairs = zip(node.args.kwonlyargs, node.args.kw_defaults, strict=True)
                values = [value for arg, value in pairs if arg.arg == "action" and value]
            for value in values:
                found |= {
                    item.value
                    for item in ast.walk(value)
                    if isinstance(item, ast.Constant)
                    and isinstance(item.value, str)
                    and item.value.isupper()
                    and not item.value.startswith("_")
                }
    return found


def test_every_audited_action_has_an_arabic_name():
    written = _written()
    assert {"VOUCHER_CREATED", "BUDGET_APPROVED", "ASSET_CHANGED", "ASSET_RETURNED"} <= written
    assert sorted(written - set(ACTION_LABELS)) == []


def _object_types() -> set[str]:
    """أنواع السجلات المكتوبة نصاً، ومعها ما يُكتب باسم نموذجه: سجلات الشهر والحركة التاريخية."""
    found = {model.__name__ for model in MonthRecord.__subclasses__()} | {"HistoricalEntry"}
    for path in ROOT.rglob("*.py"):
        parts = path.relative_to(ROOT).parts
        if parts[0] in {"tests", ".venv"} or "migrations" in parts:
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf8"))):
            if isinstance(node, ast.keyword) and node.arg == "object_type":
                if isinstance(node.value, ast.Constant):
                    found.add(node.value.value)
    return found


def test_every_audited_record_type_has_an_arabic_name():
    types = _object_types()
    assert {"Voucher", "YearClosing", "AbsenceRecord", "OvertimeOrder"} <= types
    assert sorted(types - set(OBJECT_LABELS)) == []
