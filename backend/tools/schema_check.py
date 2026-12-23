"""المخطط المولَّد يطابق ما في المستودع (ARCHITECTURE 3).

تغيير حقل في الـ API دون `make schema` يُفشل الفحص المستمر.
الاستعمال: python -m tools.schema_check  — يخرج برمز 1 إن اختلف المخطط.
"""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCHEMA_FILE = ROOT / "openapi.json"


def generate() -> dict:
    import os

    import django

    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
    django.setup()
    from drf_spectacular.generators import SchemaGenerator

    return SchemaGenerator().get_schema(request=None, public=True)


def render(schema: dict) -> str:
    return json.dumps(schema, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def write() -> None:
    SCHEMA_FILE.write_text(render(generate()), encoding="utf-8")


def matches(schema: dict | None = None) -> bool:
    current = render(schema if schema is not None else generate())
    return SCHEMA_FILE.exists() and SCHEMA_FILE.read_text(encoding="utf-8") == current


def main(argv: list[str]) -> int:
    if argv and argv[0] == "--write":
        write()
        return 0
    if matches():
        print("المخطط مطابق لما في المستودع.")
        return 0
    print("المخطط المولَّد يختلف عمّا في المستودع. شغّل `make schema` وأضف الناتج.", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
