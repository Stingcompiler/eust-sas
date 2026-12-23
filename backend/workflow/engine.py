"""محرك المسارات: من ينفّذ المحطة (R10)، فصل المهام (R9)، وتسجيل الخطوة بموقّعها الفعلي.

لا يعرف نوع السند ولا حسبته: يأخذ السند ومحطته ويقرر من يوقّع، ويكتب `ApprovalStep`.
الانتقال بين الحالات والترحيل في `vouchers.services`.
"""

from core import authority, notify, time
from core.authority import Capacity
from core.errors import AppError
from core.models import User
from workflow.models import ApprovalStep
from workflow.paths import SAME_SIGNER, STATION_ROLE, Action, Station


def roles_stations(role: str | None) -> list[str]:
    """المحطات التي ينفّذها صاحب هذا الدور."""
    return [station for station, holder in STATION_ROLE.items() if holder == role]


def signer(user: User, station: str) -> Capacity:
    """R10: المحطة لصاحب دورها وحده، أو نائبه ضمن إنابة مفعَّلة اليوم. الأصيل المُناب عنه لا يوقّع."""
    return authority.require_role(user, STATION_ROLE[station])


def check_segregation(voucher, user: User, station: str) -> None:
    """R9: لا ينفّذ مستخدم محطتين في نسخة واحدة، والمُعدّ لا يعتمد سنده.

    الاستثناء الوحيد محطتا الوكيل. الفحص على الشخص لا على الدور: من تغيّر دوره بعد توقيعه،
    أو ناب عن غيره، لا يوقّع مرة ثانية في النسخة نفسها.
    """
    if voucher.created_by_id == user.pk:
        raise AppError(
            "SEGREGATION_PREPARER",
            "أنت مُعدّ هذا السند، فلا تنفّذ محطة في مساره.",
            status_code=403,
        )
    earlier = (
        ApprovalStep.objects.filter(voucher=voucher, version=voucher.version, actor=user)
        .exclude(station=station)
        .values_list("station", flat=True)
    )
    for done in earlier:
        if {done, station} == SAME_SIGNER:
            continue
        raise AppError(
            "SEGREGATION_REPEATED",
            f"وقّعت هذه النسخة في محطة «{Station(done).label}»، فلا توقّعها في محطة أخرى.",
            status_code=403,
            details={"station": done},
        )


def record(
    voucher,
    *,
    station: str,
    actor: User,
    cap: Capacity,
    action: str,
    reason: str = "",
    fiscal_year=None,
    budget_distribution=None,
    paper_signed_on=None,
) -> ApprovalStep:
    return ApprovalStep.objects.create(
        voucher=voucher,
        version=voucher.version,
        station=station,
        actor=actor,
        acting_for=cap.delegation,
        action=action,
        fiscal_year=fiscal_year,
        budget_distribution=budget_distribution,
        reason=reason,
        paper_signed_on=paper_signed_on,
        at=time.now(),
    )


def following(route: list[str], station: str) -> str | None:
    """المحطة التالية في مسار النسخة، أو None إن كانت هذه آخرها."""
    index = route.index(station)
    return route[index + 1] if index + 1 < len(route) else None


def last_signature_date(voucher):
    """تاريخ آخر موافقة على النسخة الحالية، بتوقيت المؤسسة.

    إعادة فحص المراجع بعد تغيّر السنة (`RECHECK`، القسم 15.5) موافقة على النسخة مثل غيرها.
    """
    step = (
        ApprovalStep.objects.filter(
            voucher=voucher,
            version=voucher.version,
            action__in=(Action.APPROVE, Action.SUBMIT, Action.RECHECK),
        )
        .order_by("-id")
        .first()
    )
    return step.at.astimezone(time.org_tz()).date() if step else None


def last_paper_signature(voucher):
    """آخر توقيع على الورق في النسخة الحالية لسند أُدخل متأخراً (القسم 8.5)."""
    return (
        ApprovalStep.objects.filter(
            voucher=voucher, version=voucher.version, paper_signed_on__isnull=False
        )
        .order_by("-paper_signed_on")
        .values_list("paper_signed_on", flat=True)
        .first()
    )


def notify_arrival(voucher, station: str, *, title: str) -> None:
    notify.send(
        authority.holders(STATION_ROLE[station]),
        kind="VOUCHER_ARRIVED",
        title=title,
        body=voucher.description,
        link=f"/vouchers/view/?id={voucher.pk}",
    )


def notify_preparer(voucher, *, kind: str, title: str, body: str = "") -> None:
    notify.send(
        [voucher.created_by],
        kind=kind,
        title=title,
        body=body or voucher.description,
        link=f"/vouchers/view/?id={voucher.pk}",
    )
