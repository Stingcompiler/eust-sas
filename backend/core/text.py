"""تطبيع الحروف العربية للبحث وكشف المتشابه (القسم 20). لا يُعرض الناتج ولا يحل محل الاسم."""

import re

_MAP = str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "ٱ": "ا", "ة": "ه", "ى": "ي", "ـ": None})
_MARKS = re.compile(r"[\u064b-\u065f\u0670]")
_SPACES = re.compile(r"\s+")


def normalize_arabic(value: str) -> str:
    text = _MARKS.sub("", value).translate(_MAP).casefold()
    return _SPACES.sub(" ", text).strip()
