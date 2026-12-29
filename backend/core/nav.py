"""قائمة التنقل تأتي من الخادم بحسب المستخدم (DESIGN_SYSTEM 6.1).

لا يُعرض بند لا يستطيع المستخدم فتحه، ولا بند لشاشة لم تُبنَ بعد.
كل مرحلة تضيف بنود شاشاتها هنا بشروط أدوارها. إخفاء البند ليس حماية: الصلاحية تُفحص في الـ API.
"""

from core import authority
from core.roles import (
    FINANCIAL_ROLES,
    FULL_AUDIT_ROLES,
    OVERSIGHT_ROLES,
    SINGLE_ROLES,
    Permission,
    Role,
)

_CONFIRMERS = frozenset({Role.DEAN, Role.VICE_DEAN, Role.FINANCE_MANAGER})
_BANK_PREPARERS = frozenset({Role.EXPENSE_CLERK, Role.TREASURER})


def _always(user, cap, reading) -> bool:
    return True


def _admin(user, cap, reading) -> bool:
    return cap.role == Role.SYS_ADMIN


def _confirms(user, cap, reading) -> bool:
    return cap.role in _CONFIRMERS


def _delegation_party(user, cap, reading) -> bool:
    return user.role in SINGLE_ROLES or cap.role == Role.SYS_ADMIN


def _audit(user, cap, reading) -> bool:
    return reading == Role.SYS_ADMIN or reading in FULL_AUDIT_ROLES


def _oversees(user, cap, reading) -> bool:
    return reading in OVERSIGHT_ROLES


def _aggregates(user, cap, reading) -> bool:
    """الموازنة والتقارير أرقام إجمالية: أدوار الإشراف والمشاهد (السؤال 118)."""
    return authority.can_read_aggregates(user)


def _statements(user, cap, reading) -> bool:
    """من يفتح كشف حساب: من يفتح السندات، وأمين الخزينة لحسابات النقد والعهد."""
    return reading == Role.TREASURER or authority.can_read_documents(user)


def _reports(user, cap, reading) -> bool:
    """كل دور مالي له تقرير واحد على الأقل، والمشاهد للإجمالي. القائمة نفسها بحدود كل تقرير."""
    return reading in FINANCIAL_ROLES or reading == Role.VIEWER


def _finance_manager(user, cap, reading) -> bool:
    return cap.role == Role.FINANCE_MANAGER


def _financial(user, cap, reading) -> bool:
    return reading in FINANCIAL_ROLES


def _documents(user, cap, reading) -> bool:
    """من يفتح قائمة السندات: الأدوار المالية، والمشاهد بصلاحية التفاصيل (القسم 17.4)."""
    return reading in FINANCIAL_ROLES or authority.can_read_documents(user)


def _payroll(user, cap, reading) -> bool:
    """الكشف: من يقرأ المرتبات، وأمين الخزينة لأنه محطة صرفه."""
    return authority.can_open_payroll(user)


def _custody(user, cap, reading) -> bool:
    return authority.can_read_custody(user)


def _payroll_records(user, cap, reading) -> bool:
    return authority.can_read_payroll(user)


def _banking(user, cap, reading) -> bool:
    """كما في banking.reading.can_read: من يفتح السندات، ومن يُعدّ المطابقة."""
    return reading in _BANK_PREPARERS or authority.can_read_documents(user)


def _currency(user, cap, reading) -> bool:
    return reading in _BANK_PREPARERS or authority.can_read_aggregates(user)


def _receivables(user, cap, reading) -> bool:
    return (
        reading in (Role.EXPENSE_CLERK, Role.REVENUE_CLERK)
        or authority.can_read_documents(user)
        or authority.can_read_payroll(user)
    )


def _dues(user, cap, reading) -> bool:
    return reading == Role.EXPENSE_CLERK or authority.can_read_aggregates(user)


def _leases(user, cap, reading) -> bool:
    """كما في registers.reading."""
    return reading == Role.REVENUE_CLERK or authority.can_read_documents(user)


def _assets(user, cap, reading) -> bool:
    return reading == Role.EXPENSE_CLERK or authority.can_read_documents(user)


def _closing(user, cap, reading) -> bool:
    """كما في closing.present.can_read."""
    return authority.can_read_documents(user)


def _history(user, cap, reading) -> bool:
    """كما في importer.reading.can_read."""
    return authority.can_read_documents(user) or (
        Permission.RUN_IMPORT in authority.effective_permissions(user)
    )


# (المجموعة، الاسم، [(المفتاح، الاسم، المسار، الأيقونة، شرط الظهور)])
_CATALOG = [
    (
        "daily",
        "العمل اليومي",
        [
            ("dashboard", "لوحة التحكم", "/", "layout-dashboard", _always),
            ("inbox", "صندوق الوارد", "/inbox/", "inbox", _financial),
            ("vouchers", "السندات", "/vouchers/", "file-text", _documents),
            ("payroll", "كشف المرتبات", "/payroll/", "banknote", _payroll),
            (
                "payroll-records",
                "الغياب والإضافي والتسويات",
                "/payroll/records/",
                "calendar-clock",
                _payroll_records,
            ),
            ("advances", "السلف", "/payroll/advances/", "hand-coins", _payroll_records),
            ("custody", "العهد", "/custody/", "wallet-cards", _custody),
            (
                "confirmations",
                "طلبات تنتظر تأكيدي",
                "/confirmations/",
                "clipboard-check",
                _confirms,
            ),
            ("delegations", "الإنابة", "/delegations/", "repeat", _delegation_party),
        ],
    ),
    (
        "finance",
        "المالية",
        [
            ("reports", "التقارير", "/reports/", "file-chart-column", _reports),
            ("ledger", "دفتر الأستاذ", "/ledger/", "book-open-text", _statements),
            ("budget", "الموازنة", "/budget/", "chart-pie", _aggregates),
            ("reserve", "الاحتياط", "/budget/reserve/", "piggy-bank", _aggregates),
            (
                "budget-report",
                "تقرير أداء الموازنة",
                "/budget/report/",
                "chart-column",
                _aggregates,
            ),
            (
                "overruns",
                "التجاوزات بعد الصرف",
                "/budget/overruns/",
                "triangle-alert",
                _aggregates,
            ),
            ("banking", "مطابقة البنك", "/banking/", "landmark", _banking),
            ("currency", "العملة الأجنبية", "/currency/", "circle-dollar-sign", _currency),
            ("reversals", "العكس بعد الصرف", "/reversals/", "undo-2", _documents),
            (
                "receivables",
                "الذمم المدينة",
                "/receivables/",
                "user-round-minus",
                _receivables,
            ),
            (
                "deductions-due",
                "الاستقطاعات غير المورَّدة",
                "/deductions/due/",
                "send-to-back",
                _dues,
            ),
        ],
    ),
    (
        "records",
        "السجلات",
        [
            ("payees", "المستفيدون", "/payees/", "users", _financial),
            ("leases", "عقود الإيجار", "/leases/", "building-2", _leases),
            ("assets", "الأصول الثابتة", "/assets/", "monitor", _assets),
            ("staff-grades", "الدرجات", "/payroll/grades/", "award", _payroll_records),
            (
                "allowances",
                "البدلات والبنود",
                "/payroll/allowances/",
                "sliders-horizontal",
                _payroll_records,
            ),
            ("employees", "العاملون", "/payroll/employees/", "id-card", _payroll_records),
            (
                "salary-structure",
                "الهيكل الراتبي",
                "/payroll/structure/",
                "layers",
                _payroll,
            ),
        ],
    ),
    (
        "financial-setup",
        "الإعداد المالي",
        [
            (
                "financial-setup",
                "معالج الإعداد المالي",
                "/setup/",
                "list-checks",
                _finance_manager,
            ),
            ("accounts", "شجرة الحسابات", "/accounts/", "list-tree", _oversees),
            ("budget-items", "بنود الموازنة", "/budget-items/", "wallet", _oversees),
            ("deductions", "قواعد الاستقطاع", "/deductions/", "percent", _oversees),
            ("years", "السنوات والفترات", "/years/", "calendar-range", _oversees),
            ("closing", "الإقفال السنوي", "/closing/", "lock-keyhole", _closing),
            ("history", "البيانات التاريخية", "/history/", "history", _history),
            (
                "financial-policy",
                "السياسة المالية",
                "/financial-policy/",
                "scale",
                _oversees,
            ),
        ],
    ),
    (
        "admin",
        "الإدارة",
        [
            ("setup", "معالج الإعداد", "/admin/setup/", "list-checks", _admin),
            ("users", "المستخدمون", "/admin/users/", "users", _admin),
            ("access", "الأدوار والصلاحيات", "/admin/access/", "key-round", _admin),
            ("settings", "الإعدادات", "/admin/settings/", "settings", _admin),
            ("backups", "النسخ الاحتياطي", "/admin/backups/", "database-backup", _admin),
        ],
    ),
    (
        "oversight",
        "الرقابة",
        [
            ("audit", "سجل التدقيق", "/audit/", "scroll-text", _audit),
        ],
    ),
]


def nav_for(user, cap=None) -> list[dict]:
    cap = cap if cap is not None else authority.capacity(user)
    reading = authority.reading_role(user)
    if user.must_change_password:
        return []
    groups = []
    for key, label, items in _CATALOG:
        visible = [
            {"key": k, "label": lbl, "href": href, "icon": icon}
            for k, lbl, href, icon, allowed in items
            if allowed(user, cap, reading)
        ]
        if visible:
            groups.append({"key": key, "label": label, "items": visible})
    return groups
