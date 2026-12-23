"""الوقت في النظام (D46، R62).

"اليوم" يحدد السنة المالية والفترة وسريان القواعد والإنابة، والخادم خارج البلد،
فيُحسب بمنطقة المؤسسة الزمنية لا بتوقيت الخادم ولا بساعة جهاز المستخدم.
هذا الملف وحده يقرأ الساعة. الفحص يمنع ذلك في أي مكان آخر.
"""

import datetime
from zoneinfo import ZoneInfo

from django.conf import settings
from django.utils import timezone


def org_tz() -> ZoneInfo:
    return ZoneInfo(settings.ORG_TIME_ZONE)


def now() -> datetime.datetime:
    """اللحظة الحالية، واعية بالمنطقة (UTC). للتخزين والمقارنة."""
    return timezone.now()


def local_now() -> datetime.datetime:
    """اللحظة الحالية بمنطقة المؤسسة."""
    return now().astimezone(org_tz())


def today() -> datetime.date:
    """تاريخ اليوم بمنطقة المؤسسة."""
    return local_now().date()


def start_of_day(day: datetime.date) -> datetime.datetime:
    """أول لحظة من اليوم بمنطقة المؤسسة: لمقارنة وقت مخزَّن بتاريخ."""
    return datetime.datetime.combine(day, datetime.time.min, tzinfo=org_tz())


def activate_org_zone() -> None:
    """الأوقات في ردود الـ API تُكتب بمنطقة المؤسسة، فتعرضها الواجهة كما هي دون ساعة الجهاز."""
    timezone.activate(org_tz())
