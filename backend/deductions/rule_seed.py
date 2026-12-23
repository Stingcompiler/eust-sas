"""القواعد المزروعة (القسم 9.1) بالقيم المقررة في D19 و D20.

القيم هنا بذرة لأول نسخة وحدها: بعد الزرع هي بيانات، والحسبة تقرأ الجدول ولا تقرأ هذا الملف (D18).
"""

from dataclasses import dataclass

from deductions.models import BaseComponent, BorneBy, Calc, Per, Target

INSURANCE, TAX, STAMP, OTHER = "21103", "21104", "21105", "21106"
INSURANCE_EXPENSE, STAMP_EXPENSE = "52104", "54210"

INCOME_TAX = "INCOME_TAX"
# تفعيلها من `FinancialPolicy.advance_stamp` لا من القاعدة (القسم 9.2).
STAMP_ADVANCE = "STAMP_ADVANCE"


@dataclass(frozen=True, kw_only=True)
class SeedRule:
    code: str
    name: str
    applies_to: str
    calc: str
    borne_by: str
    liability: str
    per: str
    expense: str = ""
    # نص يصير Decimal عند الزرع.
    rate: str | None = None
    amount: str | None = None
    base: str = ""
    active: bool = True


def _stamp(code: str, name: str, target: str, borne_by: str, per: str) -> SeedRule:
    return SeedRule(
        code=code,
        name=name,
        applies_to=target,
        calc=Calc.FIXED,
        amount="1",
        borne_by=borne_by,
        liability=STAMP,
        expense=STAMP_EXPENSE if borne_by == BorneBy.COLLEGE else "",
        per=per,
    )


RULES = (
    SeedRule(
        code="SOC_INS_EMPLOYEE",
        name="التأمين الاجتماعي: حصة الموظف",
        applies_to=Target.PAYROLL,
        calc=Calc.PERCENT,
        rate="8",
        base=BaseComponent.INSURANCE_BASE,
        borne_by=BorneBy.PAYEE,
        liability=INSURANCE,
        per=Per.EMPLOYEE,
    ),
    SeedRule(
        code="SOC_INS_COLLEGE",
        name="التأمين الاجتماعي: حصة الكلية",
        applies_to=Target.PAYROLL,
        calc=Calc.PERCENT,
        rate="17",
        base=BaseComponent.INSURANCE_BASE,
        borne_by=BorneBy.COLLEGE,
        liability=INSURANCE,
        expense=INSURANCE_EXPENSE,
        per=Per.EMPLOYEE,
    ),
    SeedRule(
        code=INCOME_TAX,
        name="ضريبة الدخل الشخصي",
        applies_to=Target.PAYROLL,
        calc=Calc.BRACKETS,
        base=BaseComponent.TAX_BASE,
        borne_by=BorneBy.PAYEE,
        liability=TAX,
        per=Per.EMPLOYEE,
        active=False,
    ),
    _stamp("STAMP_SALARY", "دمغة المرتب", Target.PAYROLL, BorneBy.PAYEE, Per.EMPLOYEE),
    _stamp("STAMP_PERSONAL", "دمغة المدفوعات للأفراد", Target.PERSONAL, BorneBy.PAYEE, Per.PAYEE),
    _stamp("STAMP_PURCHASE", "دمغة المشتريات", Target.PURCHASE, BorneBy.COLLEGE, Per.VOUCHER),
    _stamp("STAMP_FEE_REFUND", "دمغة استرداد الرسوم", Target.FEE_REFUND, BorneBy.PAYEE, Per.PAYEE),
    _stamp(
        "STAMP_CUSTODY_SETTLEMENT",
        "دمغة تسوية العهدة",
        Target.CUSTODY_SETTLEMENT,
        BorneBy.COLLEGE,
        Per.VOUCHER,
    ),
    _stamp(STAMP_ADVANCE, "دمغة السلفة", Target.ADVANCE, BorneBy.PAYEE, Per.VOUCHER),
    SeedRule(
        code="INCENTIVE_WITHHOLDING",
        name="خصم الحوافز",
        applies_to=Target.PERSONAL,
        calc=Calc.PERCENT,
        rate="5",
        borne_by=BorneBy.PAYEE,
        liability=OTHER,
        per=Per.PAYEE,
        active=False,
    ),
)
# ترتيب العرض والحسبة: كما في جدول القسم 9.1.
ORDER = {rule.code: index for index, rule in enumerate(RULES)}
