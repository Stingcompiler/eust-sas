"""بنود المرتب المرنة على قاعدة مزروعة من قبل (السؤال 294): البنود الثلاثة بصفاتها الجديدة، وبقيتها.

القاعدة الجديدة فارغة هنا، ويزرعها `seed_payroll_components`. لا يمس مرتب أحد ولا كشفاً مرحَّلاً.
"""

from django.db import migrations

BASIC, ALLOWANCE, SOCIAL = "BASIC", "ALLOWANCE", "SOCIAL_ALLOWANCE"
ACCOUNTS = {BASIC: "52101", ALLOWANCE: "52102", SOCIAL: "52103"}

# (الرمز، الاسم، النوع، الترتيب، يدخل البديل النقدي، من يستحقه، من أين مبلغه، مفعَّل)
ITEMS = (
    ("COST_OF_LIVING", "غلاء معيشة", BASIC, 11, True, "ALL", "GRADE", True),
    ("HOUSING", "بدل سكن", BASIC, 12, True, "ALL", "GRADE", True),
    ("TRANSPORT", "بدل ترحيل", BASIC, 13, True, "ALL", "GRADE", True),
    ("MINIMUM", "الحد الأدنى", BASIC, 14, False, "ALL", "GRADE", True),
    ("REPRESENTATION", "بدل تمثيل", BASIC, 15, False, "ALL", "GRADE", True),
    ("CLOTHING", "بدل لبس", BASIC, 16, False, "ALL", "GRADE", True),
    ("CHILDREN", "علاوة أبناء", SOCIAL, 51, False, "PARENT", "GRADE", True),
    ("WORK_NATURE", "طبيعة عمل", ALLOWANCE, 101, False, "ALL", "GRADE", True),
    ("WORK_NATURE_SUPPORT", "دعم طبيعة عمل", ALLOWANCE, 102, False, "ALL", "GRADE", True),
    ("PRIVATE_EDUCATION", "علاوة التعليم الأهلي", ALLOWANCE, 103, False, "ALL", "GRADE", True),
    ("COMMUNICATION", "بدل اتصالات", ALLOWANCE, 104, False, "ALL", "GRADE", True),
    ("RESEARCH", "بحث وكتب", ALLOWANCE, 105, False, "ALL", "GRADE", True),
    ("POSTGRADUATE", "دراسات عليا", ALLOWANCE, 106, False, "ALL", "GRADE", True),
    ("APPLIED_WORK", "عمل تطبيقي", ALLOWANCE, 107, False, "ALL", "GRADE", True),
    ("EXECUTIVE_WORK", "عمل تنفيذي", ALLOWANCE, 108, False, "ALL", "GRADE", True),
    ("ADMIN_BURDEN", "أعباء إدارية", ALLOWANCE, 190, False, "ALL", "POSITION", True),
    ("CASH_SUBSTITUTE", "بديل نقدي", ALLOWANCE, 191, False, "ALL", "CASH", False),
)


def forward(apps, schema_editor):
    db = schema_editor.connection.alias
    items = apps.get_model("payroll", "SalaryComponent").objects.using(db)
    if not items.exists():
        return
    items.filter(code="BASIC").update(position=10, in_cash_base=True)
    items.filter(code="SOCIAL_ALLOWANCE").update(
        position=50, entitled="MARRIED", in_insurance_base=True, in_tax_base=True
    )
    items.filter(code="ALLOWANCE").update(position=100)
    accounts = {
        row.code: row
        for row in apps.get_model("accounts", "Account")
        .objects.using(db)
        .filter(code__in=ACCOUNTS.values())
    }
    for code, name, kind, position, cash_base, entitled, source, active in ITEMS:
        based = kind != ALLOWANCE
        items.create(
            code=code,
            name=name,
            kind=kind,
            account=accounts[ACCOUNTS[kind]],
            position=position,
            in_cash_base=cash_base,
            in_insurance_base=based,
            in_tax_base=based,
            entitled=entitled,
            amount_source=source,
            is_active=active,
        )


class Migration(migrations.Migration):
    dependencies = [("payroll", "0005_flexible_items_and_allowances")]

    operations = [migrations.RunPython(forward, migrations.RunPython.noop)]
