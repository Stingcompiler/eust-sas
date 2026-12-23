"""قواعد الفحص الإلزامية التي لا يعبّر عنها ruff وحده (TOOLING 2.1).

- R62: `.now().date()` و `.today()` على الساعة خارج core/time.py. (`date.today` و`datetime.now`
  و`timezone.localdate` و`timezone.now` يمنعها ruff نفسه بـ TID251.)
- المبالغ: لا `float(...)` ولا `FloatField` في كود التطبيق.
- القيود: لا `JournalEntry.objects.create` ولا `JournalLine.objects.create` ولا `bulk_create` خارج ledger/services.py.

الاستعمال: python -m tools.lint_rules [ملفات أو مجلدات]  — يخرج برمز 1 عند أي مخالفة.
"""

import ast
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SKIP_DIRS = {".venv", "migrations", "__pycache__", "tests", "tools"}
TIME_MODULE = Path("core/time.py")
LEDGER_SERVICES = Path("ledger/services.py")
LEDGER_MODELS = {"JournalEntry", "JournalLine"}


@dataclass(frozen=True)
class Finding:
    path: str
    line: int
    rule: str
    message: str

    def __str__(self) -> str:
        return f"{self.path}:{self.line}: {self.rule} {self.message}"


def _attr_chain(node: ast.AST) -> list[str]:
    parts: list[str] = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
    return list(reversed(parts))


class _Visitor(ast.NodeVisitor):
    def __init__(self, rel: Path):
        self.rel = rel
        self.findings: list[Finding] = []

    def _add(self, node: ast.AST, rule: str, message: str) -> None:
        self.findings.append(Finding(str(self.rel), getattr(node, "lineno", 0), rule, message))

    def visit_Call(self, node: ast.Call) -> None:
        func = node.func
        if self.rel != TIME_MODULE and isinstance(func, ast.Attribute):
            # x.now().date() — تاريخ بتوقيت غير المؤسسة.
            inner = func.value
            if (
                func.attr == "date"
                and isinstance(inner, ast.Call)
                and isinstance(inner.func, ast.Attribute)
                and inner.func.attr == "now"
            ):
                self._add(
                    node, "R62", "تاريخ اليوم من core.time.today() وحدها، لا من now().date()."
                )
            if func.attr == "today" and _attr_chain(func)[:-1] in (
                ["date"],
                ["datetime"],
                ["datetime", "date"],
                ["datetime", "datetime"],
            ):
                self._add(node, "R62", "تاريخ اليوم من core.time.today() وحدها.")
        if isinstance(func, ast.Name) and func.id == "float":
            self._add(node, "MONEY", "لا float في الخلفية: المبالغ Decimal.")
        if isinstance(func, ast.Attribute) and func.attr in {
            "create",
            "bulk_create",
            "get_or_create",
            "update_or_create",
        }:
            chain = _attr_chain(func)
            if (
                len(chain) >= 3
                and chain[-2] == "objects"
                and chain[-3] in LEDGER_MODELS
                and self.rel != LEDGER_SERVICES
            ):
                self._add(node, "LEDGER", "القيود تُكتب من ledger.services.post_entry() وحدها.")
        self.generic_visit(node)

    def visit_Attribute(self, node: ast.Attribute) -> None:
        if node.attr == "FloatField":
            self._add(node, "MONEY", "لا FloatField: المبالغ DecimalField.")
        self.generic_visit(node)


def check_source(source: str, rel: Path) -> list[Finding]:
    visitor = _Visitor(rel)
    visitor.visit(ast.parse(source, filename=str(rel)))
    return visitor.findings


def _iter_files(targets: list[Path]):
    for target in targets:
        if target.is_file():
            yield target
            continue
        for path in sorted(target.rglob("*.py")):
            if not SKIP_DIRS.intersection(path.relative_to(target).parts):
                yield path


def main(argv: list[str]) -> int:
    targets = [Path(arg).resolve() for arg in argv] or [ROOT]
    findings: list[Finding] = []
    for path in _iter_files(targets):
        rel = path.relative_to(ROOT) if path.is_relative_to(ROOT) else path
        findings.extend(check_source(path.read_text(encoding="utf-8"), rel))
    for finding in findings:
        print(finding)
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
