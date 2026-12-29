from django.db import models


class Role(models.TextChoices):
    """الأدوار (القسم 4.1)."""

    SYS_ADMIN = "SYS_ADMIN", "مدير النظام"
    DEAN = "DEAN", "العميد"
    VICE_DEAN = "VICE_DEAN", "الوكيل"
    FINANCE_MANAGER = "FINANCE_MANAGER", "المدير المالي"
    INTERNAL_AUDITOR = "INTERNAL_AUDITOR", "المراجع الداخلي"
    TREASURER = "TREASURER", "أمين الخزينة"
    EXPENSE_CLERK = "EXPENSE_CLERK", "موظف المصروفات"
    PAYROLL_CLERK = "PAYROLL_CLERK", "معدّ الرواتب"
    REVENUE_CLERK = "REVENUE_CLERK", "موظف الإيرادات"
    VIEWER = "VIEWER", "قراءة فقط"


# الأدوار الفردية: مستخدم نشط واحد غير نائب، ونائب واحد (D24، R33).
SINGLE_ROLES = frozenset(
    {Role.DEAN, Role.VICE_DEAN, Role.FINANCE_MANAGER, Role.INTERNAL_AUDITOR, Role.TREASURER}
)

# الأدوار التي تحمل قدرة مالية. مدير النظام لا يُسند إليه أي منها (R31، D25).
FINANCIAL_ROLES = frozenset(set(Role) - {Role.SYS_ADMIN, Role.VIEWER})

# أدوار الإشراف: تقرأ التقارير الإجمالية والسندات بحكم أدوارها (القسم 17.4).
OVERSIGHT_ROLES = frozenset(
    {Role.DEAN, Role.VICE_DEAN, Role.FINANCE_MANAGER, Role.INTERNAL_AUDITOR}
)

# سجل التدقيق كاملاً (القسم 17.4).
FULL_AUDIT_ROLES = frozenset({Role.DEAN, Role.INTERNAL_AUDITOR})

# التحقق بخطوتين إلزامي لهذه الأدوار ولنوابهم (القسم 3.2)، واختياري للبقية.
TOTP_REQUIRED_ROLES = frozenset(
    {
        Role.SYS_ADMIN,
        Role.DEAN,
        Role.VICE_DEAN,
        Role.FINANCE_MANAGER,
        Role.INTERNAL_AUDITOR,
        Role.TREASURER,
    }
)


def totp_required(user) -> bool:
    return bool(user.is_deputy or user.role in TOTP_REQUIRED_ROLES)


class Permission(models.TextChoices):
    """الصلاحيات القابلة للمنح (القسم 4.1)."""

    SET_DEDUCTION_RULES = "SET_DEDUCTION_RULES", "ضبط قواعد الاستقطاع ونسبها"
    SET_FINANCIAL_POLICY = "SET_FINANCIAL_POLICY", "تعديل السياسة المالية"
    MANAGE_CHART = "MANAGE_CHART", "تعديل شجرة الحسابات وربطها بالبنود"
    MANAGE_CUSTODY_LIMITS = "MANAGE_CUSTODY_LIMITS", "سقف عملية العهدة وبنودها"
    MANAGE_LEASES = "MANAGE_LEASES", "إدخال عقود الإيجار"
    RUN_IMPORT = "RUN_IMPORT", "رفع البيانات التاريخية ومراجعتها"
    VIEW_DETAILS = "VIEW_DETAILS", "فتح السندات ومرفقاتها من التقارير"
    VIEW_PAYROLL = "VIEW_PAYROLL", "تفاصيل مرتبات الأفراد والمدفوعات بالأسماء"


# الأدوار المسموح منح كل صلاحية لها. المنح لغيرها يُرفض تلقائياً، و SYS_ADMIN في لا صف (R32، R31).
PERMISSION_ALLOWED_ROLES: dict[str, frozenset[str]] = {
    Permission.SET_DEDUCTION_RULES: frozenset(
        {Role.FINANCE_MANAGER, Role.VICE_DEAN, Role.INTERNAL_AUDITOR}
    ),
    Permission.SET_FINANCIAL_POLICY: frozenset({Role.FINANCE_MANAGER, Role.VICE_DEAN}),
    Permission.MANAGE_CHART: frozenset({Role.FINANCE_MANAGER}),
    Permission.MANAGE_CUSTODY_LIMITS: frozenset({Role.FINANCE_MANAGER, Role.VICE_DEAN}),
    Permission.MANAGE_LEASES: frozenset({Role.REVENUE_CLERK}),
    Permission.RUN_IMPORT: frozenset({Role.EXPENSE_CLERK, Role.FINANCE_MANAGER}),
    Permission.VIEW_DETAILS: frozenset({Role.VIEWER}),
    Permission.VIEW_PAYROLL: frozenset({Role.VIEWER}),
}
