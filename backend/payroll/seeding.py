"""زرع مكوّنات المرتب (القسم 4.7): أسماء وحسابات وأوعية، بلا مبلغ. الإعادة بلا ضرر."""

from django.db import transaction

from accounts.models import Account
from core import audit
from payroll.models import SALARY, ComponentKind, SalaryComponent

# (الرمز، الاسم، النوع، الحساب، في وعاء التأمين، في وعاء الضريبة)
COMPONENTS = (
    ("BASIC", "مرتب", ComponentKind.BASIC, SALARY, True, True),
    ("ALLOWANCE", "بدل", ComponentKind.ALLOWANCE, "52102", False, False),
    ("SOCIAL_ALLOWANCE", "علاوة اجتماعية", ComponentKind.SOCIAL_ALLOWANCE, "52103", False, False),
)


@transaction.atomic
def seed_components() -> int:
    existing = set(SalaryComponent.objects.values_list("code", flat=True))
    missing = [
        (position, row) for position, row in enumerate(COMPONENTS, 1) if row[0] not in existing
    ]
    accounts = {a.code: a for a in Account.objects.filter(code__in=[row[3] for _, row in missing])}
    for position, (code, name, kind, account, insurance, tax) in missing:
        SalaryComponent.objects.create(
            code=code,
            name=name,
            kind=kind,
            account=accounts[account],
            in_insurance_base=insurance,
            in_tax_base=tax,
            position=position,
        )
    if missing:
        audit.record(
            action="SALARY_COMPONENTS_SEEDED",
            object_type="SalaryComponent",
            after={"created": len(missing)},
        )
    return len(missing)
