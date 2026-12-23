"""أعمال العقود اليومية (القسم 16.1): إنهاء ما انتهت مدته، وإشعارا قرب النهاية وتأخر الشهر.

كل عمل يُعاد دون ضرر: الإشعار يُحفظ في `LeaseNotice` فلا يتكرر.
"""

from django.db import transaction

from core import audit, jobs, notify, time
from core.roles import Role
from registers import leases
from registers.lease_services import LINK, _record, _settle_status
from registers.models import Lease, LeaseNotice, LeaseStatus

# القسم 16.1: قبل نهاية العقد بـ 30 يوماً، وعند تأخر شهر عن موعده بأكثر من 15 يوماً.
ENDING_DAYS = 30
LATE_DAYS = 15
_TOLD = (Role.FINANCE_MANAGER, Role.REVENUE_CLERK)


def _tell(lease: Lease, kind: str, *, title: str, body: str, month=None) -> None:
    with transaction.atomic():
        _, fresh = LeaseNotice.objects.get_or_create(lease=lease, kind=kind, rent_month=month)
        if fresh:
            notify.send_to_roles(
                _TOLD, kind=f"LEASE_{kind}", title=title, body=body, link=LINK.format(lease.pk)
            )


def end_leases() -> None:
    today = time.today()
    for pk in Lease.objects.filter(status=LeaseStatus.ACTIVE).values_list("pk", flat=True):
        with transaction.atomic():
            audit.lock()
            lease = Lease.objects.select_for_update().get(pk=pk)
            if lease.status != LeaseStatus.ACTIVE or lease.last_day >= today:
                continue
            _settle_status(lease)
            lease.save()
            _record("LEASE_ENDED", lease, None, None, None)


@jobs.daily
def daily_leases() -> None:
    today = time.today()
    for lease in leases.rows().filter(status__in=leases.COLLECTABLE):
        left = (lease.end_date - today).days
        # عقد أُلغي بعقد بعده لا يُنبَّه إلى نهايته.
        if lease.ended_on is None and 0 <= left <= ENDING_DAYS:
            _tell(
                lease,
                LeaseNotice.Kind.ENDING,
                title=f"عقد إيجار يقارب نهايته: {lease}",
                body=f"ينتهي في {lease.end_date:%d/%m/%Y}.",
            )
        for row in leases.months(lease, today):
            if row.overdue and row.age(today) > LATE_DAYS:
                _tell(
                    lease,
                    LeaseNotice.Kind.LATE,
                    title=f"إيجار متأخر: {lease}",
                    body=f"شهر {row.month:%m/%Y} استحق في {row.due_on:%d/%m/%Y} "
                    f"والباقي منه {row.overdue:,.2f}.",
                    month=row.month,
                )
    end_leases()
