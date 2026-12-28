"""ثوابت القسم 22.1 (R61). كل ثابت يُضاف في المرحلة التي تبني مكوّنه.

المرحلة 0: I3 (سلسلة التدقيق). المرحلة 3: I1 و I2 في `ledger/invariants.py`. I4 و I5 في 6، I6 في 7،
I8 في 4 و 8، I9 و I10 في 9، I7 في 10.

الفحص بأمر واحد (`check_invariants`)، وينفّذه العامل كل ليلة: انكسار ثابت يُشعَر به المدير المالي
والمراجع الداخلي.
"""

from collections.abc import Callable
from dataclasses import asdict, dataclass

from core import jobs, notify, time
from core.audit import verify_chain
from core.models import InvariantRun
from core.roles import Role


@dataclass(frozen=True)
class Violation:
    invariant: str
    subject: str
    message: str


Check = Callable[[str], list[Violation]]
CHECKS: dict[str, Check] = {}


def invariant(code: str) -> Callable[[Check], Check]:
    def register(func: Check) -> Check:
        first = CHECKS.get(code)
        # ثابت يفحصه أكثر من تطبيق: كل فحص يضيف ما وجده إلى ما قبله.
        CHECKS[code] = func if first is None else lambda using: first(using) + func(using)
        return func

    return register


@invariant("I3")
def audit_chain_intact(using: str) -> list[Violation]:
    return [Violation("I3", f"AuditLog#{b.log_id}", b.reason) for b in verify_chain(using)]


def check_all(using: str = "default") -> list[Violation]:
    violations: list[Violation] = []
    for code in sorted(CHECKS):
        violations.extend(CHECKS[code](using))
    return violations


@jobs.daily
def nightly_check() -> list[Violation]:
    """R61: الفحص الليلي. ما انكسر يصل المدير المالي والمراجع الداخلي في إشعاراتهما."""
    violations = check_all()
    # تقرؤه لوحة التحكم: الفحص نفسه يمر على كل القيود، فلا يُعاد مع كل فتح.
    InvariantRun.objects.update_or_create(
        pk=1, defaults={"checked_at": time.now(), "broken": [asdict(item) for item in violations]}
    )
    if violations:
        shown = [f"{item.invariant} {item.subject}: {item.message}" for item in violations[:10]]
        if len(violations) > len(shown):
            shown.append(f"و{len(violations) - len(shown)} غيرها.")
        notify.send_to_roles(
            [Role.FINANCE_MANAGER, Role.INTERNAL_AUDITOR],
            kind="INVARIANT_BROKEN",
            title=f"فحص الثوابت الليلي: {len(violations)} ثابت مكسور",
            body="\n".join(shown),
        )
    return violations
