"""إعدادات Django. القيم من متغيرات البيئة (ARCHITECTURE 10)."""

from datetime import timedelta
from pathlib import Path

from config import env

BASE_DIR = Path(__file__).resolve().parent.parent

DEBUG = env.get_bool("DJANGO_DEBUG", False)
SECRET_KEY = env.get("SECRET_KEY")
ALLOWED_HOSTS = env.get_list("ALLOWED_HOSTS", "localhost,127.0.0.1")
CSRF_TRUSTED_ORIGINS = env.get_list("CSRF_TRUSTED_ORIGINS", "")

# رقم البناء الواحد للواجهة والخلفية (ARCHITECTURE 12.5).
BUILD_ID = env.get("BUILD_ID", "dev")

# منطقة المؤسسة الزمنية (D46، R62). ليست إعداداً في الواجهة.
ORG_TIME_ZONE = env.get("ORG_TIME_ZONE", "Africa/Khartoum")

FILES_DIR = Path(env.get("FILES_DIR", str(BASE_DIR / ".files")))
MAX_UPLOAD_MB = int(env.get("MAX_UPLOAD_MB", "10"))

# قارئ المستندات (القسم 19.3). لا اسم نموذج في الكود: العنوان والنموذج والمفتاح من البيئة.
OCR_PROVIDER = env.get("OCR_PROVIDER", "").strip()
OCR_API_URL = env.get("OCR_API_URL", "").strip()
OCR_API_KEY = env.get("OCR_API_KEY", "").strip()
OCR_MODEL = env.get("OCR_MODEL", "").strip()

# النسخ الاحتياطي (القسم 3.2): مخزن مشفَّر على الخادم، ونسخة منه في وجهة خارجه. بلا مفتاح لا نسخ.
BACKUP_DIR = Path(env.get("BACKUP_DIR", str(BASE_DIR / ".backups")))
BACKUP_KEY = env.get("BACKUP_KEY", "").strip()
BACKUP_TARGET = env.get("BACKUP_TARGET", "").strip()

# إشعارات الجهاز (core/push.py): مفتاح خاص 32 بايت بصيغة base64url. بلا مفتاح لا إشعارات خارج النظام.
# خدمات الدفع تطلب عنواناً يعرّف المرسل: عنوان الموقع نفسه، لا بريد أحد.
PUSH_KEY = env.get("PUSH_KEY", "").strip()
PUSH_CONTACT = next(
    (o for o in CSRF_TRUSTED_ORIGINS if o.startswith("https://")), "https://localhost"
)

# لوحة Django admin: مسار غير افتراضي تحت /api/ (القسم 3.2، R31).
ADMIN_PATH = env.get("ADMIN_PATH", "sys-panel").strip("/") + "/"

INSTALLED_APPS = [
    "django.contrib.contenttypes",
    "django.contrib.auth",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.admin.apps.SimpleAdminConfig",
    "rest_framework",
    "drf_spectacular",
    "django_otp",
    "django_otp.plugins.otp_totp",
    "core",
    "budgets",
    "accounts",
    "ledger",
    "deductions",
    "vouchers",
    "workflow",
    "payroll",
    "custody",
    "banking",
    "registers",
    "closing",
    "ocr",
    "importer",
    "reports",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "core.middleware.RequestLogMiddleware",
    "core.middleware.ApiHeadersMiddleware",
    "core.middleware.OrgTimeZoneMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django_otp.middleware.OTPMiddleware",
    "core.middleware.IdleTimeoutMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"
# القوالب للوحة Django admin وحدها. الواجهة تصدير ثابت.
TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ]
        },
    }
]

# دوران في PostgreSQL (D45، R63): التطبيق يتصل بـ app_rw، والترحيلات والاستعادة بـ app_owner.
# في الإنتاج لا يصل عنوان المالك إلى الخلفية ولا العامل، بل إلى خدمة الترحيل وحدها (compose.yml).
DATABASES = {"default": env.database(env.get("DATABASE_URL"))}
if owner_url := env.get("DATABASE_OWNER_URL", ""):
    DATABASES["owner"] = env.database(owner_url)
DATABASE_ROUTERS = ["config.db_router.OwnerMigratesRouter"]
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.db.DatabaseCache",
        "LOCATION": "core_cache",
    }
}

AUTH_USER_MODEL = "core.User"
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
        "OPTIONS": {"min_length": 12},
    },
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
    {"NAME": "core.passwords.MixedCharactersValidator"},
]

# الأمان (القسم 3.2): قفل بعد 5 محاولات، خمول 30 دقيقة.
LOGIN_MAX_FAILURES = 5
LOGIN_LOCK_DURATION = timedelta(minutes=int(env.get("LOGIN_LOCK_MINUTES", "30")))
IDLE_TIMEOUT = timedelta(minutes=30)
SESSION_COOKIE_AGE = 60 * 60 * 12
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
SESSION_COOKIE_SECURE = not DEBUG and env.get_bool("SECURE_COOKIES", True)
CSRF_COOKIE_SAMESITE = "Lax"
CSRF_COOKIE_SECURE = SESSION_COOKIE_SECURE
CSRF_COOKIE_HTTPONLY = False  # الواجهة تقرؤه لتضعه في الترويسة.
SECURE_CONTENT_TYPE_NOSNIFF = True
X_FRAME_OPTIONS = "DENY"
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")

# اسما التطبيق، كما في بناء الواجهة. فارغ = الافتراضي.
PWA_NAME = env.get("PWA_NAME") or "النظام المالي"
PWA_SHORT_NAME = env.get("PWA_SHORT_NAME") or "المالية"
OTP_TOTP_ISSUER = PWA_SHORT_NAME

LANGUAGE_CODE = "ar"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True

STATIC_URL = f"/api/{ADMIN_PATH}static/"

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": ["core.authentication.SessionAuth"],
    "DEFAULT_PERMISSION_CLASSES": ["core.permissions.IsFullyAuthenticated"],
    "DEFAULT_RENDERER_CLASSES": ["rest_framework.renderers.JSONRenderer"],
    "DEFAULT_PARSER_CLASSES": ["rest_framework.parsers.JSONParser"],
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
    "EXCEPTION_HANDLER": "core.errors.exception_handler",
    "DEFAULT_THROTTLE_RATES": {"login": env.get("LOGIN_RATE", "20/min")},
    "COERCE_DECIMAL_TO_STRING": True,
    # R14: التاريخ في الـ API بصيغة واحدة، YYYY-MM-DD. لا صيغة أخرى يُخمَّن معناها.
    "DATE_INPUT_FORMATS": ["%Y-%m-%d"],
    "UNAUTHENTICATED_USER": "django.contrib.auth.models.AnonymousUser",
}

SPECTACULAR_SETTINGS = {
    "TITLE": "Expense System API",
    "VERSION": "0.1.0",
    "SERVE_INCLUDE_SCHEMA": False,
    "COMPONENT_SPLIT_REQUEST": True,
    "ENUM_NAME_OVERRIDES": {
        "RoleEnum": "core.roles.Role",
        "PermissionEnum": "core.roles.Permission",
        "RequestStatusEnum": "core.models.RequestStatus",
        "DelegationStatusEnum": "core.models.DelegationStatus",
        "YearStatusEnum": "accounts.models.YearStatus",
        "PeriodStatusEnum": "accounts.models.PeriodStatus",
        "AccountKindEnum": "accounts.models.AccountKind",
        "PaymentClassEnum": "accounts.models.PaymentClass",
        "PayeeKindEnum": "accounts.models.PayeeKind",
        "ConfirmationKindEnum": "core.api.access.CONFIRMATION_KINDS",
        # أسماء سبقت المرحلة 4 وتبقى كما هي لأنواع الواجهة.
        "TypeEnum": "accounts.models.AccountType",
        "NormalBalanceEnum": "accounts.models.NormalBalance",
        "ActionEnum": "budgets.models.ItemChangeAction",
        "SourceEnum": "ledger.models.EntrySource",
        "SideEnum": "core.api.schemas.DELEGATION_SIDES",
        "VoucherTypeEnum": "vouchers.models.VoucherType",
        "VoucherStatusEnum": "vouchers.models.VoucherStatus",
        "JournalPurposeEnum": "vouchers.models.JournalPurpose",
        "PaymentMethodEnum": "vouchers.models.PaymentMethod",
        "LineKindEnum": "vouchers.models.LineKind",
        "VoucherActionEnum": "vouchers.api.VOUCHER_ACTIONS",
        "RouteStateEnum": "vouchers.api.ROUTE_STATES",
        "StationEnum": "workflow.paths.Station",
        "PathEnum": "workflow.paths.Path",
        "StepActionEnum": "workflow.paths.Action",
        "BudgetStatusEnum": "budgets.models.BudgetStatus",
        "TransferStatusEnum": "budgets.models.TransferStatus",
        "SupplementStatusEnum": "budgets.models.SupplementStatus",
        "BudgetItemStatusEnum": "budgets.reporting.ItemStatus.choices",
        "BudgetPendingKindEnum": "budgets.reporting.PendingKind.choices",
        "BudgetPendingActionEnum": "budgets.budget_api.PENDING_ACTIONS",
        "SalaryComponentKindEnum": "payroll.models.ComponentKind",
        "SalaryAmountSourceEnum": "payroll.models.AmountSource",
        "SalaryEntitledEnum": "payroll.models.Entitled",
        "SalaryStatusEnum": "payroll.models.PayRequestStatus",
        "ScaleKindEnum": "payroll.models.ScaleKind",
        "StructureSourceEnum": "payroll.models.StructureSource",
        "FamilyStatusEnum": "payroll.models.FamilyStatus",
        "PayrollItemKindEnum": "payroll.models.ItemKind",
        "PayrollSourceEnum": "payroll.models.SourceType",
        "VarianceLevelEnum": "payroll.models.VarianceLevel",
        "VarianceKindEnum": "payroll.models.VarianceKind",
        "AdvanceStatusEnum": "payroll.models.AdvanceStatus",
        "InstallmentStatusEnum": "payroll.models.InstallmentStatus",
        "OvertimeStatusEnum": "payroll.models.OvertimeStatus",
        "AdjustmentKindEnum": "payroll.models.AdjustmentKind",
        "CustodySettlementPathEnum": "core.models.CustodySettlementPath",
        "CustodyAgeEnum": "custody.standing.AGE_CHOICES",
        "ClosingStageEnum": "closing.models.ClosingStage",
        "ClosingStatusEnum": "closing.models.ClosingStatus",
        "ClosingEntryKindEnum": "closing.models.ClosingEntryKind",
        "ClosingActionEnum": "closing.api.CLOSING_ACTIONS",
        "ReversalStatusEnum": "vouchers.models.ReversalStatus",
        "ReversalCaseEnum": "vouchers.models.ReversalCase",
        "ReversalScopeEnum": "vouchers.models.ReversalScope",
        "ReversalActionEnum": "vouchers.reversal_api.REVERSAL_ACTIONS",
        "RecoveryEnum": "vouchers.models.Recovery",
        "ReconciliationStatusEnum": "banking.models.ReconciliationStatus",
        "BankMonthStatusEnum": "banking.services.MonthStatus.choices",
        "ReconciliationActionEnum": "banking.api.RECONCILIATION_ACTIONS",
        "LeaseStatusEnum": "registers.models.LeaseStatus",
        "LeaseActionEnum": "registers.api.LEASE_ACTIONS",
        "AssetStatusEnum": "registers.models.AssetStatus",
        "AssetActionEnum": "registers.api.ASSET_ACTIONS",
        "AssetRecoveryKindEnum": "registers.models.RecoveryKind",
        "BackupStatusEnum": "core.models.BackupStatus",
        "OcrProviderEnum": "core.models.OcrProviderName",
        "OcrStatusEnum": "ocr.models.OcrStatus",
        "HistoryBatchStatusEnum": "importer.models.BatchStatus",
        "HistoryEntryStatusEnum": "importer.models.EntryStatus",
        "HistoryFlagEnum": "importer.models.Flag",
        "HistoryActionEnum": "importer.api.HISTORY_ACTIONS",
        "HistoryResolutionEnum": "importer.api.RESOLUTIONS",
        "ReportValueKindEnum": "reports.engine.Kind.choices",
        "ReportParamKindEnum": "reports.engine.ParamKind.choices",
    },
}

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {"json": {"()": "core.logging.JsonFormatter"}},
    "handlers": {"stdout": {"class": "logging.StreamHandler", "formatter": "json"}},
    "root": {"handlers": ["stdout"], "level": env.get("LOG_LEVEL", "INFO")},
    "loggers": {"django.server": {"handlers": [], "propagate": False}},
}
