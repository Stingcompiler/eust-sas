"""نماذج الأساسيات (القسم 4.1)."""

from decimal import Decimal

from django.contrib.auth.base_user import AbstractBaseUser, BaseUserManager
from django.contrib.contenttypes.models import ContentType
from django.db import models
from django.db.models import Q

from core import time
from core.roles import SINGLE_ROLES, Permission, Role


class Timestamped(models.Model):
    created_at = models.DateTimeField(default=time.now, editable=False)
    updated_at = models.DateTimeField(default=time.now)

    class Meta:
        abstract = True

    def save(self, *args, **kwargs):
        self.updated_at = time.now()
        update_fields = kwargs.get("update_fields")
        if update_fields is not None:
            kwargs["update_fields"] = {*update_fields, "updated_at"}
        super().save(*args, **kwargs)


class UiWeight(models.TextChoices):
    """وزن خط الواجهة لصاحب الحساب وحده (السؤال 265)."""

    NORMAL = "NORMAL", "عادي"
    MEDIUM = "MEDIUM", "متوسط"
    HEAVY = "HEAVY", "عريض"


class UiTheme(models.TextChoices):
    SYSTEM = "SYSTEM", "إعداد الجهاز"
    LIGHT = "LIGHT", "فاتح"
    DARK = "DARK", "داكن"


class UserManager(BaseUserManager):
    use_in_migrations = True

    def create_user(self, username: str, password: str | None = None, **fields):
        if not username:
            raise ValueError("اسم المستخدم إلزامي.")
        user = self.model(username=username, **fields)
        user.set_password(password)
        user.save(using=self._db)
        return user


class User(Timestamped, AbstractBaseUser):
    username = models.CharField(max_length=150, unique=True)
    full_name = models.CharField(max_length=200)
    # بلا دور حتى يُسند ويؤكده العميد (المرحلة 1).
    role = models.CharField(max_length=32, choices=Role.choices, null=True, blank=True)  # noqa: DJ001
    is_active = models.BooleanField(default=True)
    is_deputy = models.BooleanField(default=False)
    must_change_password = models.BooleanField(default=False)
    reserve_committee_member = models.BooleanField(default=False)
    # تفضيل عرض شخصي: لا يُكتب في سجل التدقيق (R15، D50).
    ui_theme = models.CharField(max_length=8, choices=UiTheme.choices, default=UiTheme.SYSTEM)
    ui_weight = models.CharField(max_length=8, choices=UiWeight.choices, default=UiWeight.NORMAL)
    # القفل بعد 5 محاولات فاشلة (القسم 3.2).
    failed_login_count = models.PositiveSmallIntegerField(default=0)
    locked_until = models.DateTimeField(null=True, blank=True)

    USERNAME_FIELD = "username"
    REQUIRED_FIELDS = ["full_name"]

    objects = UserManager()

    class Meta:
        db_table = "core_user"
        constraints = [
            # R33: لكل دور فردي مستخدم نشط واحد غير نائب.
            models.UniqueConstraint(
                fields=["role"],
                condition=Q(is_active=True, is_deputy=False, role__in=sorted(SINGLE_ROLES)),
                name="user_one_principal_per_single_role",
            ),
            # D24: ولكل منصب حساب نائب واحد.
            models.UniqueConstraint(
                fields=["role"],
                condition=Q(is_active=True, is_deputy=True, role__isnull=False),
                name="user_one_deputy_per_role",
            ),
            models.CheckConstraint(
                condition=Q(is_deputy=False)
                | Q(role__isnull=True)
                | Q(role__in=sorted(SINGLE_ROLES)),
                name="user_deputy_only_for_single_role",
            ),
        ]

    def __str__(self) -> str:
        return self.username

    # لوحة Django admin لمدير النظام وحده (R31). لا صلاحيات Django أخرى في النظام.
    @property
    def is_staff(self) -> bool:
        return bool(self.is_active and self.role == Role.SYS_ADMIN)

    def has_perm(self, perm, obj=None) -> bool:
        return self.is_staff

    def has_module_perms(self, app_label) -> bool:
        return self.is_staff


class OcrProviderName(models.TextChoices):
    VISION_API = "vision_api", "خدمة سحابية"
    TESSERACT = "tesseract", "برنامج محلي على الخادم (Tesseract)"
    MANUAL = "manual", "يدوي: الصورة بجانب النموذج"


class OrgSettings(Timestamped):
    """سجل واحد (D8). لا شيء مكتوب ثابتاً باسم المؤسسة."""

    name = models.CharField(max_length=200, blank=True, default="")
    # بصمة ملف الشعار في مخزن المرفقات. يُقرأ من `logo_url` لا من ملف في جذر الويب.
    logo = models.CharField(max_length=300, blank=True, default="")
    base_currency_label = models.CharField(max_length=40, blank=True, default="")
    # قارئ المستندات (القسم 19.3). فارغ = تلقائي: السحابي حين تُضبط مفاتيحه، وإلا يدوي.
    ocr_provider = models.CharField(
        max_length=32, choices=OcrProviderName.choices, blank=True, default=""
    )

    class Meta:
        constraints = [
            models.CheckConstraint(condition=models.Q(id=1), name="orgsettings_singleton")
        ]

    @classmethod
    def load(cls) -> OrgSettings:
        obj, _ = cls.objects.get_or_create(id=1)
        return obj

    @property
    def logo_url(self) -> str:
        """فارغ: لا شعار. البصمة في الرابط، فلا يبقى الشعار السابق على شاشة مفتوحة."""
        return f"/api/org/logo/?v={self.logo[:12]}" if self.logo else ""


class AuditLog(Timestamped):
    """للإضافة فقط (R15، R63). كل سجل يحمل بصمة السابق."""

    user = models.ForeignKey(
        User, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    # الإنابة التي نُفّذ الإجراء ضمنها (R34).
    acting_for = models.ForeignKey(
        "core.Delegation", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    action = models.CharField(max_length=64)
    object_type = models.CharField(max_length=64)
    object_id = models.CharField(max_length=64, blank=True, default="")
    before = models.JSONField(null=True, blank=True)
    after = models.JSONField(null=True, blank=True)
    at = models.DateTimeField()
    ip = models.GenericIPAddressField(null=True, blank=True)
    prev_hash = models.CharField(max_length=64)
    hash = models.CharField(max_length=64, unique=True)

    class Meta:
        indexes = [models.Index(fields=["object_type", "object_id"])]


class InvariantRun(models.Model):
    """نتيجة آخر فحص ليلي لثوابت القسم 22.1، تقرؤها لوحة التحكم. سجل واحد يُستبدل."""

    checked_at = models.DateTimeField()
    # [{invariant, subject, message}]. فارغة: كل الثوابت سليمة.
    broken = models.JSONField(default=list)


class CustodySettlementPath(models.TextChoices):
    MEDIUM = "MEDIUM", "المسار المتوسط"
    FULL = "FULL", "المسار الكامل"


class InsuranceBase(models.TextChoices):
    STRUCTURE = "STRUCTURE", "الهيكل الراتبي"
    ACTUAL = "ACTUAL", "المستحق الفعلي"


class OvertimeMode(models.TextChoices):
    IN_PAYROLL = "IN_PAYROLL", "ضمن كشف المرتبات"
    SEPARATE_VOUCHER = "SEPARATE_VOUCHER", "بسند مستقل"


class OfflinePaymentPolicy(models.TextChoices):
    STOP = "STOP", "يتوقف الصرف"
    PAPER_THEN_ENTER = "PAPER_THEN_ENTER", "ورقياً ثم يُدخل"


class FinancialPolicy(Timestamped):
    """سجل واحد. جدول مالي: لا يعدّله مدير النظام (R31).

    يتغير بطلب مؤكَّد من العميد (PolicyChange)، عدا تاريخ بدء التشغيل ومسار تسوية العهدة.
    """

    go_live_date = models.DateField(null=True, blank=True)
    # إقرار مراجعة الشجرة في معالج الإعداد (الخطوة 2 من القسم 19.1).
    chart_reviewed_at = models.DateTimeField(null=True, blank=True)
    # إقرار مراجعة قواعد الاستقطاع والشرائح (الخطوة 4).
    deductions_reviewed_at = models.DateTimeField(null=True, blank=True)
    budget_warning_threshold = models.DecimalField(
        max_digits=4, decimal_places=2, default=Decimal("0.80")
    )
    # حساب نقدي مستقل لمال الاحتياط. فارغ: المال ضمن الحسابات الجارية.
    reserve_cash_account = models.ForeignKey(
        "accounts.Account", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    reserve_transfer_member_confirmation = models.BooleanField(default=False)
    custody_settlement_path = models.CharField(
        max_length=8, choices=CustodySettlementPath.choices, default=CustodySettlementPath.MEDIUM
    )
    insurance_base_on_absence = models.CharField(
        max_length=12, choices=InsuranceBase.choices, default=InsuranceBase.STRUCTURE
    )
    advance_stamp = models.BooleanField(default=False)
    advance_max_months = models.PositiveSmallIntegerField(null=True, blank=True)
    overtime_mode = models.CharField(
        max_length=20, choices=OvertimeMode.choices, default=OvertimeMode.IN_PAYROLL
    )
    offline_payment_policy = models.CharField(
        max_length=20, choices=OfflinePaymentPolicy.choices, default=OfflinePaymentPolicy.STOP
    )

    class Meta:
        constraints = [models.CheckConstraint(condition=Q(id=1), name="financialpolicy_singleton")]

    @classmethod
    def load(cls) -> FinancialPolicy:
        obj, _ = cls.objects.get_or_create(id=1)
        return obj


class Attachment(Timestamped):
    """ملف محفوظ خارج جذر الويب باسم بصمته (ARCHITECTURE 7). يُخدَم من /files/<id>/ بفحص الصلاحية.

    الربط بسند يُضاف في المرحلة 4. قبلها: كائن عام، أو غير مربوط حتى يُحفظ الطلب الذي رُفع له.
    """

    content_type = models.ForeignKey(
        ContentType, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    object_id = models.BigIntegerField(null=True, blank=True)
    sha256 = models.CharField(max_length=64)
    original_name = models.CharField(max_length=255)
    mime = models.CharField(max_length=100)
    size = models.PositiveIntegerField()
    uploaded_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")

    class Meta:
        indexes = [models.Index(fields=["content_type", "object_id"])]


class RequestStatus(models.TextChoices):
    PENDING_DEAN = "PENDING_DEAN", "بانتظار التأكيد"
    ACTIVE = "ACTIVE", "سارٍ"
    REJECTED = "REJECTED", "مرفوض"
    REVOKED = "REVOKED", "مسحوب"


class PolicyChange(Timestamped):
    """طلب تغيير السياسة المالية من حامل SET_FINANCIAL_POLICY، ولا يسري إلا بتأكيد العميد.

    الصفوف هي تاريخ السياسة: كل تغيير بقيمه قبل وبعد ومن طلبه ومن أكده (القسم 4.1).
    """

    # {الحقل: {"before": ..., "after": ...}}
    changes = models.JSONField()
    status = models.CharField(
        max_length=16, choices=RequestStatus.choices, default=RequestStatus.PENDING_DEAN
    )
    note = models.TextField(blank=True, default="")
    requested_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    decided_by = models.ForeignKey(
        User, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    decided_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            # طلب واحد معلَّق: القيمة السابقة التي رآها العميد هي القائمة عند التأكيد.
            models.UniqueConstraint(
                fields=["status"],
                condition=Q(status="PENDING_DEAN"),
                name="policychange_one_pending",
            )
        ]


class RoleAssignment(Timestamped):
    """إسناد دور. لا يسري إلا بعد ACTIVE (R32). استبدال العميد بتأكيدين (D38)."""

    user = models.ForeignKey(User, on_delete=models.PROTECT, related_name="role_assignments")
    role = models.CharField(max_length=32, choices=Role.choices)
    status = models.CharField(
        max_length=16, choices=RequestStatus.choices, default=RequestStatus.PENDING_DEAN
    )
    requested_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    decided_by = models.ForeignKey(
        User, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    decided_at = models.DateTimeField(null=True, blank=True)
    attachment = models.ForeignKey(
        Attachment, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    note = models.TextField(blank=True, default="")
    # استبدال العميد: يسري بتأكيد الوكيل والمدير المالي معاً لا بتأكيد العميد (D38).
    replaces_dean = models.BooleanField(default=False)

    class Meta:
        constraints = [
            # طلب واحد حيّ لكل مستخدم: لا دور ثانٍ لمستخدم واحد.
            models.UniqueConstraint(
                fields=["user"],
                condition=Q(status__in=["PENDING_DEAN", "ACTIVE"]),
                name="roleassignment_one_live_per_user",
            ),
        ]
        indexes = [models.Index(fields=["status", "id"])]


class RoleAssignmentConfirmation(Timestamped):
    """تأكيد على استبدال العميد: واحد من الوكيل وواحد من المدير المالي (D38)."""

    assignment = models.ForeignKey(
        RoleAssignment, on_delete=models.PROTECT, related_name="confirmations"
    )
    user = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    # المنصب الذي أُكِّد به: الأصيل أو نائبه ضمن إنابة مفعَّلة.
    role = models.CharField(max_length=32, choices=Role.choices)
    acting_for = models.ForeignKey(
        "core.Delegation", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    confirmed_at = models.DateTimeField()

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["assignment", "role"], name="roleconfirmation_one_per_role"
            )
        ]


class PermissionGrant(Timestamped):
    user = models.ForeignKey(User, on_delete=models.PROTECT, related_name="permission_grants")
    permission = models.CharField(max_length=32, choices=Permission.choices)
    status = models.CharField(
        max_length=16, choices=RequestStatus.choices, default=RequestStatus.PENDING_DEAN
    )
    requested_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    decided_by = models.ForeignKey(
        User, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    decided_at = models.DateTimeField(null=True, blank=True)
    note = models.TextField(blank=True, default="")

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["user", "permission"],
                condition=Q(status__in=["PENDING_DEAN", "ACTIVE"]),
                name="permissiongrant_one_live_per_user",
            ),
        ]
        indexes = [models.Index(fields=["status", "id"])]


class DelegationStatus(models.TextChoices):
    REQUESTED = "REQUESTED", "بانتظار التأكيد"
    ACTIVE = "ACTIVE", "مفعَّلة"
    ENDED = "ENDED", "منتهية"
    REJECTED = "REJECTED", "مرفوضة"


class Delegation(Timestamped):
    """الإنابة (D24، R34). تسري في أيام فترتها وهي ACTIVE، بتاريخ اليوم من core.time."""

    role = models.CharField(max_length=32, choices=Role.choices)
    principal = models.ForeignKey(User, on_delete=models.PROTECT, related_name="delegations_given")
    deputy = models.ForeignKey(User, on_delete=models.PROTECT, related_name="delegations_held")
    start_date = models.DateField()
    end_date = models.DateField()
    reason = models.TextField()
    attachment = models.ForeignKey(
        Attachment, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    status = models.CharField(
        max_length=12, choices=DelegationStatus.choices, default=DelegationStatus.REQUESTED
    )
    requested_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    confirmed_by = models.ForeignKey(
        User, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    confirmed_at = models.DateTimeField(null=True, blank=True)
    ended_by = models.ForeignKey(
        User, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    ended_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(end_date__gte=models.F("start_date")), name="delegation_period_valid"
            ),
        ]
        indexes = [models.Index(fields=["status", "start_date", "end_date"])]


class Notification(Timestamped):
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="notifications")
    kind = models.CharField(max_length=64)
    title = models.CharField(max_length=200)
    body = models.TextField(blank=True, default="")
    link = models.CharField(max_length=300, blank=True, default="")
    read_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        indexes = [models.Index(fields=["user", "read_at"])]


class PushSubscription(Timestamped):
    """جهاز فعّل صاحبه إشعاراته: عنوان خدمة الدفع ومفتاحا التشفير كما أعطاها المتصفح."""

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="push_subscriptions")
    endpoint = models.CharField(max_length=1000, unique=True)
    p256dh = models.CharField(max_length=100)
    auth = models.CharField(max_length=40)


class JobStatus(models.TextChoices):
    QUEUED = "QUEUED"
    RUNNING = "RUNNING"
    DONE = "DONE"
    FAILED = "FAILED"


class Job(Timestamped):
    """مهمة خلفية. العامل يسحب بـ select_for_update(skip_locked=True)."""

    kind = models.CharField(max_length=64)
    payload = models.JSONField(default=dict, blank=True)
    status = models.CharField(max_length=8, choices=JobStatus.choices, default=JobStatus.QUEUED)
    attempts = models.PositiveIntegerField(default=0)
    max_attempts = models.PositiveIntegerField(default=5)
    error = models.TextField(blank=True, default="")
    locked_at = models.DateTimeField(null=True, blank=True)
    run_after = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        indexes = [models.Index(fields=["status", "id"])]


class BackupStatus(models.TextChoices):
    RUNNING = "RUNNING", "قيد التنفيذ"
    DONE = "DONE", "ناجحة"
    FAILED = "FAILED", "فشلت"


class BackupRun(Timestamped):
    """نسخة احتياطية واحدة (القسم 3.2). `DONE` تعني أنها على الخادم وفي الوجهة الخارجية إن ضُبطت."""

    status = models.CharField(
        max_length=8, choices=BackupStatus.choices, default=BackupStatus.RUNNING
    )
    # فارغ: النسخة اليومية من العامل.
    requested_by = models.ForeignKey(
        User, on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    # اللحظة التي تمثلها النسخة: ما كُتب بعدها ليس فيها.
    taken_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    snapshot = models.CharField(max_length=64, blank=True, default="")
    external_at = models.DateTimeField(null=True, blank=True)
    database_bytes = models.PositiveBigIntegerField(null=True, blank=True)
    files_count = models.PositiveIntegerField(null=True, blank=True)
    error = models.TextField(blank=True, default="")

    class Meta:
        ordering = ["-id"]


class WorkerHeartbeat(Timestamped):
    """آخر نبضة لكل عامل، يقرؤها /api/healthz/."""

    name = models.CharField(max_length=64, unique=True)
    beat_at = models.DateTimeField()


class IdempotencyKey(Timestamped):
    """مفتاح عدم التكرار لإجراء مالي (ARCHITECTURE 3.4): الطلب المُعاد بمفتاحه يعيد رده الأول.

    الصف يُكتب في معاملة الإجراء نفسها: إجراء تراجع لا يترك مفتاحاً، فيُعاد تنفيذه لا رده.
    """

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="+")
    key = models.CharField(max_length=80)
    # بصمة الطلب: المفتاح لإجرائه وحده، ولا يُستعمل لطلب آخر.
    fingerprint = models.CharField(max_length=64)
    status_code = models.PositiveSmallIntegerField(null=True, blank=True)
    body = models.JSONField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["user", "key"], name="idempotencykey_user_key_unique")
        ]
