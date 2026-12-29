"""زرع بنود المرتب (القسم 4.7): أسماء وحسابات وأوعية، بلا مبلغ. الإعادة بلا ضرر."""

from django.db import transaction

from accounts.models import Account
from core import audit
from payroll.models import SALARY, AmountSource, ComponentKind, Entitled, SalaryComponent

_BASIC = {
    "kind": ComponentKind.BASIC,
    "account": SALARY,
    "in_insurance_base": True,
    "in_tax_base": True,
}
_CASH_BASE = {**_BASIC, "in_cash_base": True}
_SOCIAL = {**_BASIC, "kind": ComponentKind.SOCIAL_ALLOWANCE, "account": "52103"}
_ALLOWANCE = {"kind": ComponentKind.ALLOWANCE, "account": "52102"}

# (الرمز، الاسم، ترتيبه، صفاته). التأمين والضريبة على بنود الراتب الأساسي وعلاواته (السؤال 294)،
# ويغيّرها المدير المالي. الترتيب بنوعه: الأساسي من 10، والعلاوات من 50، والبدلات من 100.
COMPONENTS = (
    ("BASIC", "مرتب", 10, _CASH_BASE),
    ("COST_OF_LIVING", "غلاء معيشة", 11, _CASH_BASE),
    ("HOUSING", "بدل سكن", 12, _CASH_BASE),
    ("TRANSPORT", "بدل ترحيل", 13, _CASH_BASE),
    ("MINIMUM", "الحد الأدنى", 14, _BASIC),
    ("REPRESENTATION", "بدل تمثيل", 15, _BASIC),
    ("CLOTHING", "بدل لبس", 16, _BASIC),
    ("SOCIAL_ALLOWANCE", "علاوة اجتماعية", 50, {**_SOCIAL, "entitled": Entitled.MARRIED}),
    ("CHILDREN", "علاوة أبناء", 51, {**_SOCIAL, "entitled": Entitled.PARENT}),
    ("ALLOWANCE", "بدل", 100, _ALLOWANCE),
    ("WORK_NATURE", "طبيعة عمل", 101, _ALLOWANCE),
    ("WORK_NATURE_SUPPORT", "دعم طبيعة عمل", 102, _ALLOWANCE),
    ("PRIVATE_EDUCATION", "علاوة التعليم الأهلي", 103, _ALLOWANCE),
    ("COMMUNICATION", "بدل اتصالات", 104, _ALLOWANCE),
    ("RESEARCH", "بحث وكتب", 105, _ALLOWANCE),
    ("POSTGRADUATE", "دراسات عليا", 106, _ALLOWANCE),
    ("APPLIED_WORK", "عمل تطبيقي", 107, _ALLOWANCE),
    ("EXECUTIVE_WORK", "عمل تنفيذي", 108, _ALLOWANCE),
    (
        "ADMIN_BURDEN",
        "أعباء إدارية",
        190,
        {**_ALLOWANCE, "amount_source": AmountSource.POSITION},
    ),
    # يُفتح بقرار البدلات: فتحه يضيف مبلغاً لكل عامل.
    (
        "CASH_SUBSTITUTE",
        "بديل نقدي",
        191,
        {**_ALLOWANCE, "amount_source": AmountSource.CASH, "is_active": False},
    ),
)


@transaction.atomic
def seed_components() -> int:
    existing = set(SalaryComponent.objects.values_list("code", flat=True))
    missing = [row for row in COMPONENTS if row[0] not in existing]
    accounts = {a.code: a for a in Account.objects.filter(payroll_only=True)}
    for code, name, position, fields in missing:
        # بند أضافه المدير المالي بالاسم نفسه يبقى، ولا يُكرَّر.
        if SalaryComponent.objects.filter(name=name).exists():
            continue
        SalaryComponent.objects.create(
            code=code,
            name=name,
            position=position,
            **{**fields, "account": accounts[fields["account"]]},
        )
    if missing:
        audit.record(
            action="SALARY_COMPONENTS_SEEDED",
            object_type="SalaryComponent",
            after={"created": len(missing)},
        )
    return len(missing)
