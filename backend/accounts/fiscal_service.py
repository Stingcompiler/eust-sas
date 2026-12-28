"""السنوات والفترات (الأقسام 4.2 و15.5 و19.1).

السنة المالية = السنة الميلادية، والفترة = الشهر (القسم 2.1). السنة الأولى من تاريخ بدء التشغيل
الذي يحدده المدير المالي: لا سنة ولا تاريخ مكتوب هنا (D12).
"""

import calendar
import datetime

from django.db import connection, transaction
from django.db.models import ProtectedError

from accounts.models import FiscalYear, Period, PeriodStatus, YearStatus
from core import audit, authority, jobs, policy_service, time
from core.errors import AppError
from core.models import FinancialPolicy, User
from core.roles import Role

_LOCK_KEY = 815_003  # إنشاء السنوات واحداً واحداً: العامل والمدير المالي لا ينشئان السنة معاً.


def _lock() -> None:
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_xact_lock(%s)", [_LOCK_KEY])


def _month_bounds(year: int, month: int) -> tuple[datetime.date, datetime.date]:
    last = calendar.monthrange(year, month)[1]
    return datetime.date(year, month, 1), datetime.date(year, month, last)


def _status_for(period_end: datetime.date, go_live: datetime.date | None) -> str:
    """الفترات السابقة لشهر البدء مقفلة وتبقى مقفلة (القسم 19.1)."""
    before_start = go_live is not None and period_end < go_live.replace(day=1)
    return PeriodStatus.CLOSED if before_start else PeriodStatus.OPEN


def _create(year: int, go_live: datetime.date | None) -> FiscalYear:
    fiscal_year = FiscalYear.objects.create(
        year=year, start_date=datetime.date(year, 1, 1), end_date=datetime.date(year, 12, 31)
    )
    periods = []
    for month in range(1, 13):
        start, end = _month_bounds(year, month)
        periods.append(
            Period(
                fiscal_year=fiscal_year,
                month=month,
                start_date=start,
                end_date=end,
                status=_status_for(end, go_live),
            )
        )
    Period.objects.bulk_create(periods)
    return fiscal_year


def _record_created(fiscal_year: FiscalYear, user=None, acting_for=None, ip=None) -> None:
    audit.record(
        action="FISCAL_YEAR_CREATED",
        object_type="FiscalYear",
        object_id=fiscal_year.pk,
        after={"year": fiscal_year.year},
        user=user,
        acting_for=acting_for,
        ip=ip,
    )


@transaction.atomic
def set_go_live(actor: User, go_live_date: datetime.date, *, ip: str | None = None) -> FiscalYear:
    """الخطوة 1 من القسم المالي: تاريخ البدء، ومنه السنة المالية الأولى وفتراتها.

    قبل أول قيد مرحَّل يُصحَّح التاريخ بحرية. إن تغيّرت السنة الأولى تُبنى السنوات من جديد.
    """
    cap = authority.require_role(actor, Role.FINANCE_MANAGER)
    _lock()
    # يفحص المنفّذ والقفل بأول قيد، ويكتب التاريخ وسجله.
    policy_service.set_go_live_date(actor, go_live_date, ip=ip)
    first = FiscalYear.objects.order_by("year").first()
    if first is not None and first.year == go_live_date.year:
        for period in first.periods.all():
            status = _status_for(period.end_date, go_live_date)
            if period.status != status:
                period.status = status
                period.save(update_fields=["status"])
        return first
    if first is not None:
        try:
            Period.objects.all().delete()
            FiscalYear.objects.all().delete()
        except ProtectedError as error:
            raise AppError(
                "FISCAL_YEAR_IN_USE",
                "السنة المالية الأولى مستعملة في بيانات أخرى، فلا تتغير.",
                status_code=409,
            ) from error
    fiscal_year = _create(go_live_date.year, go_live_date)
    _record_created(fiscal_year, actor, cap.acting_for, ip)
    return fiscal_year


@transaction.atomic
def create_next_year(actor: User, *, ip: str | None = None) -> FiscalYear:
    """السنة الجديدة مسبقاً من المدير المالي (القسم 15.5)."""
    cap = authority.require_role(actor, Role.FINANCE_MANAGER)
    _lock()
    last = FiscalYear.objects.order_by("-year").first()
    if last is None:
        raise AppError(
            "GO_LIVE_NOT_SET", "حدد تاريخ بدء التشغيل أولاً: منه تُنشأ السنة المالية الأولى."
        )
    if last.year > time.today().year:
        raise AppError(
            "NEXT_YEAR_EXISTS", "السنة المالية القادمة منشأة. لا تُنشأ سنة بعدها قبل أن تبدأ."
        )
    fiscal_year = _create(last.year + 1, None)
    _record_created(fiscal_year, actor, cap.acting_for, ip)
    return fiscal_year


@jobs.daily
@transaction.atomic
def ensure_current_year() -> int:
    """تنشئ السنة في يومها الأول إن لم توجد (القسم 15.5). لا تنشئ شيئاً قبل إعداد السنة الأولى."""
    _lock()
    last = FiscalYear.objects.order_by("-year").first()
    if last is None:
        return 0
    created = 0
    # عامل توقف أكثر من سنة لا يترك سنة ناقصة في الوسط.
    for year in range(last.year + 1, time.today().year + 1):
        _record_created(_create(year, None))
        created += 1
    return created


@transaction.atomic
def set_period_status(actor: User, period_id: int, *, close: bool, ip: str | None = None) -> Period:
    """R11: المدير المالي يقفل الفترة الشهرية ويعيد فتحها، وكلاهما في سجل التدقيق.

    فترة في سنة `CLOSED` لا تُفتح. والفترات السابقة لشهر بدء التشغيل مقفلة وتبقى مقفلة.
    """
    cap = authority.require_role(actor, Role.FINANCE_MANAGER)
    # قفل الكتابة المالية أولاً: الترحيل يقرأ حالة الفترة تحته، فلا تتغير وهو يكتب.
    audit.lock()
    period = (
        Period.objects.select_for_update(of=("self",))
        .select_related("fiscal_year")
        .filter(pk=period_id)
        .first()
    )
    if period is None:
        raise AppError("NOT_FOUND", "الفترة غير موجودة.", status_code=404)
    year = period.fiscal_year
    label = f"شهر {period.month} من سنة {year.year}"
    if year.status == YearStatus.CLOSED:
        raise AppError(
            "YEAR_CLOSED", f"السنة {year.year} مقفلة نهائياً، ففتراتها لا تتغير.", status_code=409
        )
    target = PeriodStatus.CLOSED if close else PeriodStatus.OPEN
    if period.status == target:
        raise AppError(
            "PERIOD_STATE",
            f"فترة {label} {'مقفلة' if close else 'مفتوحة'} من قبل.",
            status_code=409,
        )
    go_live = go_live_date()
    if not close and go_live is not None and period.end_date < go_live.replace(day=1):
        raise AppError(
            "PERIOD_BEFORE_GO_LIVE",
            "فترة سابقة لبدء التشغيل: أرصدتها في القيد الافتتاحي، فلا تُفتح.",
            status_code=409,
        )
    before = {"status": period.status}
    period.status = target
    period.save(update_fields=["status", "updated_at"])
    audit.record(
        action="PERIOD_CLOSED" if close else "PERIOD_REOPENED",
        object_type="Period",
        object_id=period.pk,
        before=before,
        after={"status": period.status, "year": year.year, "month": period.month},
        user=actor,
        acting_for=cap.acting_for,
        ip=ip,
    )
    return period


def open_years():
    return FiscalYear.objects.exclude(status=YearStatus.CLOSED).order_by("year")


def go_live_date() -> datetime.date | None:
    return FinancialPolicy.load().go_live_date


def before_go_live(date: datetime.date) -> AppError | None:
    """القسم 19.1 و D6: يوم بدء التشغيل حد يومي. ما سبقه في الأرصدة الافتتاحية، وقيد بتاريخه
    يكرر حركة دخلت فيها. الفترة تُقفل بالشهر، فشهر البدء مفتوح من أوله: الحد هنا لا فيها.
    """
    start = go_live_date()
    if start is None or date >= start:
        return None
    return AppError(
        "DATE_BEFORE_GO_LIVE",
        f"التاريخ يسبق يوم بدء التشغيل {start:%d/%m/%Y}. ما سبقه دخل في الأرصدة الافتتاحية، "
        "فلا يُسجَّل بسند.",
        fields={"effective_date": ["يسبق يوم بدء التشغيل."]},
        details={"go_live_date": start.isoformat()},
    )
