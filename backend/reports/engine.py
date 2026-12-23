"""محرّك التقارير (القسم 18): تعريف واحد لكل تقرير، تأتي منه الشاشة والطباعة و Excel.

التقرير دالة تعيد `Report`: مربعات ملخص، وجداول بأعمدتها وصفوفها، وإيضاحات. ولأن التصدير يُكتب من
البنية نفسها التي عادت إلى الشاشة، لا يصدر عمود لا يراه المستخدم (القسم 17.4).

كل خلية قد تحمل رابطاً إلى مكوّناتها. الرابط يُبنى هنا بحدود القارئ: من لا يفتح المكوّن لا يصله رابطه،
والتقرير الذي يفتحه الرابط يفحص الصلاحية بنفسه.
"""

import datetime
from collections.abc import Callable
from dataclasses import dataclass, field
from decimal import Decimal
from urllib.parse import urlencode

from accounts.models import Account, FiscalYear
from core import authority, time
from core.errors import AppError
from core.models import User
from core.roles import Role
from ledger import reading
from ledger.models import EntrySource
from vouchers import reading as voucher_reading
from vouchers.models import Voucher, VoucherType

ZERO = Decimal("0.00")
VIEW_PATH = "/reports/view/"


class Kind:
    TEXT = "text"
    CODE = "code"
    MONEY = "money"
    COUNT = "count"
    RATE = "rate"
    PERCENT = "percent"
    DATE = "date"
    MONTH = "month"
    DATETIME = "datetime"
    STATUS = "status"

    choices = [
        (TEXT, "نص"),
        (CODE, "رمز"),
        (MONEY, "مبلغ"),
        (COUNT, "عدد"),
        (RATE, "سعر صرف"),
        (PERCENT, "نسبة"),
        (DATE, "تاريخ"),
        (MONTH, "شهر"),
        (DATETIME, "وقت"),
        (STATUS, "حالة"),
    ]


class Style:
    """وزن الصف: عنوان مجموعة بمجموعها، ومجموع فرعي، ومجموع القائمة."""

    PLAIN = ""
    GROUP = "group"
    SUBTOTAL = "subtotal"
    TOTAL = "total"

    choices = [(PLAIN, "عادي"), (GROUP, "مجموعة"), (SUBTOTAL, "مجموع فرعي"), (TOTAL, "مجموع")]


class Tone:
    NONE = ""
    DANGER = "danger"
    WARNING = "warning"
    SUCCESS = "success"

    choices = [(NONE, "عادي"), (DANGER, "خطأ"), (WARNING, "تنبيه"), (SUCCESS, "سليم")]


@dataclass(frozen=True)
class Column:
    key: str
    label: str
    kind: str = Kind.TEXT


@dataclass(frozen=True)
class Cell:
    value: object = None
    href: str | None = None
    tone: str = Tone.NONE


@dataclass(frozen=True)
class Row:
    cells: list[Cell]
    style: str = Style.PLAIN
    indent: int = 0


@dataclass
class Table:
    key: str
    title: str
    columns: list[Column]
    rows: list[Row] = field(default_factory=list)
    footer: Row | None = None
    # ما يُعرض حين لا صفوف.
    empty: str = "لا حركات في هذا المدى."

    def _row(self, values, style, indent, links, tones) -> Row:
        links, tones = links or {}, tones or {}
        unknown = {*values, *links, *tones} - {column.key for column in self.columns}
        if unknown:
            raise KeyError(f"أعمدة غير معرَّفة في الجدول {self.key}: {sorted(unknown)}")
        return Row(
            cells=[
                Cell(
                    value=values.get(column.key),
                    href=links.get(column.key),
                    tone=tones.get(column.key, Tone.NONE),
                )
                for column in self.columns
            ],
            style=style,
            indent=indent,
        )

    def add(self, values: dict, *, style=Style.PLAIN, indent=0, links=None, tones=None) -> None:
        self.rows.append(self._row(values, style, indent, links, tones))

    def total(self, values: dict, *, links=None, tones=None) -> None:
        self.footer = self._row(values, Style.TOTAL, 0, links, tones)


@dataclass(frozen=True)
class Tile:
    label: str
    value: object
    kind: str = Kind.MONEY
    hint: str = ""
    tone: str = Tone.NONE
    href: str | None = None


@dataclass
class Report:
    # المدى أو التاريخ أو ما يحدد التقرير، تحت العنوان وفي ترويسة الورقة واسم الورقة في Excel.
    subtitle: str = ""
    tiles: list[Tile] = field(default_factory=list)
    tables: list[Table] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    # ما ينقص ليُحسب التقرير: يُعرض بدل الجداول.
    prompt: str = ""


# ---------- المعاملات ----------


@dataclass(frozen=True)
class Option:
    value: str
    label: str
    code: str = ""


class ParamKind:
    DATE = "date"
    CHOICE = "choice"
    # قائمة طويلة يُبحث فيها: حساب، مستفيد.
    PICK = "pick"
    TEXT = "text"

    choices = [(DATE, "تاريخ"), (CHOICE, "اختيار"), (PICK, "منتقٍ"), (TEXT, "نص")]


@dataclass(frozen=True, kw_only=True)
class Param:
    key: str
    label: str
    kind: str
    # من (المستخدم، ما قُرئ قبله) إلى القيمة أو خياراتها.
    default: Callable[[User, dict], object] | None = None
    options: Callable[[User, dict], list[Option]] | None = None
    # اسم "الكل" حين يكون الاختيار غير لازم.
    blank: str = ""
    # يأتي من رابط تتبّع، ولا يُعرض حقلاً.
    hidden: bool = False


def _invalid(param: Param, message: str) -> AppError:
    return AppError("VALIDATION_ERROR", message, fields={param.key: [message]})


def _parse(param: Param, raw: str, options: list[Option]) -> object:
    if param.kind == ParamKind.DATE:
        try:
            return datetime.date.fromisoformat(raw)
        except ValueError:
            raise _invalid(param, f"{param.label}: التاريخ غير صالح.") from None
    if param.kind in (ParamKind.CHOICE, ParamKind.PICK) and param.options is not None:
        if raw not in {option.value for option in options}:
            raise _invalid(param, f"{param.label}: القيمة ليست من الخيارات المتاحة لك.")
    if len(raw) > 200:
        raise _invalid(param, f"{param.label}: النص أطول من اللازم.")
    return raw


@dataclass(frozen=True)
class Field:
    """معامل بقيمته وخياراته لهذا القارئ."""

    param: Param
    value: object
    options: list[Option]


@dataclass(frozen=True, kw_only=True)
class Spec:
    key: str
    title: str
    group: str
    description: str
    readers: Callable[[User], bool]
    build: Callable[[User, dict], Report]
    params: tuple[Param, ...] = ()
    # يُفتح من رقم في تقرير آخر، ولا يظهر في القائمة.
    hidden: bool = False
    # جدول بأعمدة مبالغ كثيرة يُطبع بالعرض.
    wide: bool = False


GROUPS = [
    ("statements", "القوائم المالية"),
    ("books", "الدفاتر"),
    ("budget", "الموازنة والمصروفات"),
    ("treasury", "البنوك والعهد"),
    ("people", "المرتبات والمستحقات"),
    ("records", "السجلات والرقابة"),
]
REPORTS: dict[str, Spec] = {}


def report(key: str, **options):
    def register(func: Callable[[User, dict], Report]):
        if key in REPORTS:
            raise ValueError(f"تقريران بالمفتاح {key}.")
        REPORTS[key] = Spec(key=key, build=func, **options)
        return func

    return register


def catalog(user: User) -> list[dict]:
    """التقارير التي يفتحها المستخدم بمجموعاتها. ما لا يفتحه لا يظهر اسمه."""
    groups = []
    for key, label in GROUPS:
        rows = [
            {"key": spec.key, "title": spec.title, "description": spec.description}
            for spec in REPORTS.values()
            if spec.group == key and not spec.hidden and spec.readers(user)
        ]
        if rows:
            groups.append({"key": key, "label": label, "reports": rows})
    return groups


def _fields(user: User, spec: Spec, query: dict) -> list[Field]:
    values: dict[str, object] = {}
    found = []
    for param in spec.params:
        options = param.options(user, values) if param.options is not None else []
        raw = str(query.get(param.key) or "").strip()
        if raw:
            value = _parse(param, raw, options)
        else:
            value = param.default(user, values) if param.default is not None else None
        values[param.key] = value
        found.append(Field(param=param, value=value, options=options))
    start, end = values.get("date_from"), values.get("date_to")
    if start is not None and end is not None and start > end:
        raise AppError(
            "VALIDATION_ERROR",
            "بداية المدى بعد نهايته.",
            fields={"date_from": ["بداية المدى بعد نهايته."]},
        )
    return found


@dataclass(frozen=True)
class Result:
    spec: Spec
    fields: list[Field]
    report: Report


def run(user: User, key: str, query: dict) -> Result:
    spec = REPORTS.get(key)
    if spec is None:
        raise AppError("NOT_FOUND", "التقرير غير موجود.", status_code=404)
    if not spec.readers(user):
        raise AppError("PERMISSION_DENIED", "ليست لديك صلاحية لهذا التقرير.", status_code=403)
    fields = _fields(user, spec, query)
    body = spec.build(user, {item.param.key: item.value for item in fields})
    return Result(spec=spec, fields=fields, report=body)


# ---------- الروابط بحدود القارئ (القسم 17.4) ----------


def link(key: str, **params) -> str:
    shown = {
        name: value.isoformat() if isinstance(value, datetime.date) else str(value)
        for name, value in params.items()
        if value not in (None, "")
    }
    return f"{VIEW_PATH}?{urlencode({'report': key, **shown})}"


class Drill:
    """ما يفتحه هذا القارئ من مكوّنات رقم. يُنشأ مرة لكل تقرير."""

    def __init__(self, user: User):
        self.user = user
        self.documents = authority.can_read_documents(user)
        self.payroll = authority.can_read_payroll(user)
        self.treasurer = authority.reading_role(user) == Role.TREASURER

    def statement(self, account: Account, date_from, date_to, payee=None) -> str | None:
        treasury = self.treasurer and account.kind in reading.TREASURY_KINDS
        if not (self.documents or treasury) or (account.payroll_only and not self.payroll):
            return None
        return link(
            "statement", account=account.pk, date_from=date_from, date_to=date_to, payee=payee
        )

    def movement(self, **filters) -> str | None:
        return link("movement", **filters) if self.documents else None

    def historical(self, **filters) -> str | None:
        """مكوّنات عمود السنة السابقة: صفوف الملف المستورد."""
        return link("historical", **filters) if self.documents else None

    def entry(self, entry_id: int) -> str | None:
        return link("entry", entry=entry_id) if self.documents else None

    def vouchers(self, ids) -> dict[int, str]:
        """رابط كل سند يفتحه القارئ من هذه السندات."""
        wanted = {pk for pk in ids if pk is not None}
        rows = voucher_reading.visible(self.user).filter(pk__in=wanted)
        return {pk: voucher_href(pk) for pk in rows.values_list("pk", flat=True)}

    def file(self, attachment) -> str | None:
        return f"/files/{attachment.pk}/" if attachment is not None and self.documents else None


def voucher_href(pk: int) -> str:
    return f"/vouchers/view/?id={pk}"


# ---------- أسماء مشتركة ----------

_SOURCES = {
    **dict(VoucherType.choices),
    EntrySource.FC_RECOGNITION: "إيراد عملة مرحّل",
    EntrySource.OPENING: "رصيد افتتاحي",
    EntrySource.CLOSING: "إقفال السنة",
    EntrySource.REVERSAL: "عكس",
    EntrySource.RESERVE_EARMARK: "تخصيص الاحتياط",
    EntrySource.RESERVE_RELEASE: "صرف من الاحتياط",
}


def source_label(source: str) -> str:
    return _SOURCES.get(source, source)


def voucher_name(voucher: Voucher | None) -> str:
    """نوع السند ورقمه في سنته. ما لم يُرحَّل بلا رقم."""
    if voucher is None:
        return ""
    if voucher.number is None:
        return voucher.get_type_display()
    return f"{voucher.get_type_display()} {voucher.number}/{voucher.fiscal_year.year}"


def shown(day: datetime.date) -> str:
    return f"{day:%d/%m/%Y}"


def span(p: dict) -> str:
    return f"من {shown(p['date_from'])} إلى {shown(p['date_to'])}"


# ---------- معاملات متكررة ----------


def year_start(user: User, values: dict) -> datetime.date:
    """أول سنة اليوم. السنة المالية هي الميلادية (القسم 2.1)."""
    return time.today().replace(month=1, day=1)


def month_start(user: User, values: dict) -> datetime.date:
    return time.today().replace(day=1)


def today(user: User, values: dict) -> datetime.date:
    return time.today()


def dates(start: Callable = year_start) -> tuple[Param, Param]:
    return (
        Param(key="date_from", label="من تاريخ", kind=ParamKind.DATE, default=start),
        Param(key="date_to", label="إلى تاريخ", kind=ParamKind.DATE, default=today),
    )


AS_OF = Param(key="as_of", label="حتى تاريخ", kind=ParamKind.DATE, default=today)


def choice(key: str, label: str, *options: tuple[str, str], hidden: bool = False) -> Param:
    """اختيار ثابت، أوله الافتراضي."""
    rows = [Option(value=value, label=name) for value, name in options]
    return Param(
        key=key,
        label=label,
        kind=ParamKind.CHOICE,
        default=lambda user, values: rows[0].value,
        options=lambda user, values: rows,
        hidden=hidden,
    )


def hidden(key: str, label: str) -> Param:
    return Param(key=key, label=label, kind=ParamKind.TEXT, hidden=True)


def _years(user: User, values: dict) -> list[Option]:
    rows = FiscalYear.objects.order_by("-year").values_list("year", flat=True)
    return [Option(value=str(year), label=str(year)) for year in rows]


def _this_year(user: User, values: dict) -> str | None:
    found = [option.value for option in _years(user, values)]
    current = str(time.today().year)
    return current if current in found else (found[0] if found else None)


YEAR = Param(key="year", label="السنة", kind=ParamKind.CHOICE, default=_this_year, options=_years)


def number(value: str | None, message: str = "الرقم غير صالح.") -> int | None:
    """رقم سجل من معامل مخفي."""
    if value in (None, ""):
        return None
    if not str(value).isdecimal():
        raise AppError("VALIDATION_ERROR", message)
    return int(value)
