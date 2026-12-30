"""المرتبات (القسم 4.7): الموظفون والهيكل الراتبي بتاريخه، كشف الشهر وبنوده وفروقه، والسلف وأقساطها.

الكشف سند `PAYROLL`، والسلفة سند `ADVANCE`. تفصيل الكشف لكل موظف هنا (`PayrollItem`)، وسطور السند
مجاميع حساباته. سطر الهيكل لا يُعدَّل ولا يُحذف (R30): يُنهى ويُنشأ غيره، والترحيل 0002 يفرض ذلك.
"""

from django.conf import settings
from django.db import models
from django.db.models import F, Q

from core.models import Timestamped

SALARY = "52101"
PROPOSED_JOBS = "52105"
SALARY_ACCOUNTS = (SALARY, PROPOSED_JOBS)
OVERTIME_ACCOUNT = "52204"
ADVANCES_ACCOUNT = "11301"
OTHER_DEDUCTIONS_ACCOUNT = "21106"


def _month_valid(prefix: str = "") -> Q:
    return Q(**{f"{prefix}month__gte": 1, f"{prefix}month__lte": 12})


class StaffCategory(models.TextChoices):
    """تصنيف العامل (السؤال 293). لكل تصنيف درجاته: وظيفية للموظف، وعلمية لهيئة التدريس."""

    STAFF = "STAFF", "موظف"
    FACULTY = "FACULTY", "هيئة تدريس"


class ComponentKind(models.TextChoices):
    BASIC = "BASIC", "مرتب أساسي"
    ALLOWANCE = "ALLOWANCE", "بدل"
    SOCIAL_ALLOWANCE = "SOCIAL_ALLOWANCE", "علاوة اجتماعية"


class AmountSource(models.TextChoices):
    """من أين مبلغ البند (السؤال 294)."""

    GRADE = "GRADE", "مبلغ لكل درجة"
    POSITION = "POSITION", "حسب الوظيفة الإدارية"
    CASH = "CASH", "محسوب من الراتب الأساسي والحالة الاجتماعية"


class FamilyStatus(models.TextChoices):
    SINGLE = "SINGLE", "غير متزوج"
    MARRIED = "MARRIED", "متزوج"
    PARENT = "PARENT", "متزوج وله أبناء"


class Entitled(models.TextChoices):
    ALL = "ALL", "الكل"
    MARRIED = "MARRIED", "المتزوج"
    PARENT = "PARENT", "من له أبناء"


class SalaryComponent(Timestamped):
    """بند في المرتب. يضيفه المدير المالي ويعدّله (السؤال 294)، ولا يُحذف."""

    code = models.CharField(max_length=32, unique=True)
    name = models.CharField(max_length=200)
    kind = models.CharField(max_length=20, choices=ComponentKind.choices)
    account = models.ForeignKey("accounts.Account", on_delete=models.PROTECT, related_name="+")
    in_insurance_base = models.BooleanField(default=False)
    in_tax_base = models.BooleanField(default=False)
    amount_source = models.CharField(
        max_length=8, choices=AmountSource.choices, default=AmountSource.GRADE
    )
    entitled = models.CharField(max_length=7, choices=Entitled.choices, default=Entitled.ALL)
    # يدخل المرتب الذي يُحسب منه البديل النقدي.
    in_cash_base = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)
    position = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["position", "id"]


class Grade(Timestamped):
    """درجة علمية أو وظيفية (السؤال 293). تُنشأ بلا مبلغ، ومبالغها المعتمدة من الهيكل الراتبي
    (`ScaleDecision`، السؤال 295)."""

    category = models.CharField(max_length=8, choices=StaffCategory.choices)
    name = models.CharField(max_length=100)
    # ترتيبها في تصنيفها، الأعلى أولاً.
    position = models.PositiveSmallIntegerField(default=0)
    is_active = models.BooleanField(default=True)
    # تزيد مع كل حفظ: حفظ من نافذة قديمة يُرفض.
    revision = models.PositiveIntegerField(default=1)

    class Meta:
        # FACULTY قبل STAFF أبجدياً، والموظفون أولاً كما في القائمة.
        ordering = ["-category", "position", "id"]
        constraints = [
            models.UniqueConstraint(fields=["category", "name"], name="grade_name_unique"),
            models.CheckConstraint(condition=~Q(name=""), name="grade_name_present"),
        ]


class GradeAmount(models.Model):
    grade = models.ForeignKey(Grade, on_delete=models.CASCADE, related_name="amounts")
    component = models.ForeignKey(SalaryComponent, on_delete=models.PROTECT, related_name="amounts")
    amount = models.DecimalField(max_digits=18, decimal_places=2)

    class Meta:
        ordering = ["component__position", "id"]
        constraints = [
            models.UniqueConstraint(fields=["grade", "component"], name="gradeamount_unique"),
            models.CheckConstraint(condition=Q(amount__gt=0), name="gradeamount_positive"),
        ]


class AdminPosition(Timestamped):
    """وظيفة إدارية لها بدل أعباء (السؤال 294): عميد، رئيس قسم. المبلغ بقرار البدلات."""

    name = models.CharField(max_length=100, unique=True)
    amount = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    position = models.PositiveSmallIntegerField(default=0)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["position", "id"]
        constraints = [
            models.CheckConstraint(condition=~Q(name=""), name="adminposition_name_present"),
            models.CheckConstraint(
                condition=Q(amount__gte=0), name="adminposition_amount_not_negative"
            ),
        ]


class Employee(Timestamped):
    payee = models.OneToOneField(
        "accounts.Payee", on_delete=models.PROTECT, related_name="employee"
    )
    staff_no = models.CharField(max_length=32, unique=True)
    # فارغان لمن سُجّل قبل التصنيف (السؤال 293). مرتبه الساري يبقى حتى يُصنَّف ويُعتمد.
    category = models.CharField(max_length=8, choices=StaffCategory.choices, blank=True, default="")
    grade = models.ForeignKey(
        Grade, null=True, blank=True, on_delete=models.PROTECT, related_name="employees"
    )
    # ما كُتب نصاً حراً قبل التصنيف. يُمحى عند اختيار درجة من القائمة.
    old_grade = models.CharField(max_length=100, blank=True, default="")
    family_status = models.CharField(
        max_length=7, choices=FamilyStatus.choices, default=FamilyStatus.SINGLE
    )
    admin_position = models.ForeignKey(
        AdminPosition, null=True, blank=True, on_delete=models.PROTECT, related_name="employees"
    )
    hire_date = models.DateField()
    is_active = models.BooleanField(default=True)
    # حساب المكوّن الأساسي: 52101، أو 52105 للمعيَّن على وظيفة مقترحة (البند 1-04).
    salary_account = models.ForeignKey(
        "accounts.Account", on_delete=models.PROTECT, related_name="+"
    )

    class Meta:
        ordering = ["staff_no"]
        constraints = [
            models.CheckConstraint(condition=~Q(staff_no=""), name="employee_staff_no_present"),
            models.CheckConstraint(
                condition=Q(category="", grade__isnull=True)
                | ~Q(category="") & Q(grade__isnull=False),
                name="employee_grade_with_category",
            ),
        ]

    @property
    def name(self) -> str:
        return self.payee.name

    @property
    def grade_name(self) -> str:
        return self.grade.name if self.grade is not None else self.old_grade


class StructureChange(Timestamped):
    """قرار يعدّل الهيكل (R30) بمرفقه وتاريخ سريانه: يعتمده المدير المالي وحده (`created_by`)."""

    decision_ref = models.CharField(max_length=200)
    attachment = models.OneToOneField("core.Attachment", on_delete=models.PROTECT, related_name="+")
    # أول الشهر دائماً: لا يُجزَّأ مرتب شهر بين هيكلين.
    effective_from = models.DateField()
    note = models.CharField(max_length=500, blank=True, default="")
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )

    # قرار بدلات من المدير المالي مباشرة، بلا طلب من معدّ الرواتب (السؤال 294).
    allowances_only = models.BooleanField(default=False)

    class Meta:
        ordering = ["-id"]
        constraints = [
            models.CheckConstraint(
                condition=Q(effective_from__day=1), name="structurechange_first_of_month"
            )
        ]


class StructureLine(models.Model):
    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="structure")
    component = models.ForeignKey(SalaryComponent, on_delete=models.PROTECT, related_name="+")
    amount = models.DecimalField(max_digits=18, decimal_places=2)
    effective_from = models.DateField()
    # آخر يوم يسري فيه. فارغ: سارٍ. سابق لبدايته: صُحّح قبل أن يسري (قرار لاحق بالتاريخ نفسه).
    effective_to = models.DateField(null=True, blank=True)
    change = models.ForeignKey(StructureChange, on_delete=models.PROTECT, related_name="lines")
    # القرار الذي أنهاه، ليُعرض ما كان وما صار.
    ended_by = models.ForeignKey(
        StructureChange, null=True, blank=True, on_delete=models.PROTECT, related_name="ended_lines"
    )

    class Meta:
        ordering = ["employee_id", "component__position", "effective_from", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["employee", "component"],
                condition=Q(effective_to__isnull=True),
                name="structureline_single_open",
            ),
            models.CheckConstraint(condition=Q(amount__gt=0), name="structureline_amount_positive"),
            models.CheckConstraint(
                condition=Q(effective_to__isnull=True, ended_by__isnull=True)
                | Q(effective_to__isnull=False, ended_by__isnull=False),
                name="structureline_ended_by_a_change",
            ),
        ]


class PayRequestStatus(models.TextChoices):
    PENDING = "PENDING", "بانتظار المدير المالي"
    APPROVED = "APPROVED", "معتمد"
    RETURNED = "RETURNED", "مُرجع"
    WITHDRAWN = "WITHDRAWN", "مسحوب"


class PayRequest(Timestamped):
    """مرتبات أعدّها معدّ الرواتب من درجات أصحابها، ولا تسري حتى يعتمدها المدير المالي (السؤال 294)."""

    decision_ref = models.CharField(max_length=200)
    attachment = models.OneToOneField("core.Attachment", on_delete=models.PROTECT, related_name="+")
    effective_from = models.DateField()
    note = models.CharField(max_length=500, blank=True, default="")
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    status = models.CharField(
        max_length=10, choices=PayRequestStatus.choices, default=PayRequestStatus.PENDING
    )
    decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    decided_at = models.DateTimeField(null=True, blank=True)
    # سبب الإرجاع.
    reason = models.CharField(max_length=500, blank=True, default="")
    # القرار الذي سرى باعتماده.
    change = models.OneToOneField(
        StructureChange, null=True, blank=True, on_delete=models.PROTECT, related_name="request"
    )

    class Meta:
        ordering = ["-id"]
        constraints = [
            models.CheckConstraint(
                condition=Q(effective_from__day=1), name="payrequest_first_of_month"
            ),
            models.CheckConstraint(
                condition=Q(status="APPROVED", change__isnull=False)
                | ~Q(status="APPROVED") & Q(change__isnull=True),
                name="payrequest_approved_has_change",
            ),
        ]


class PayRequestLine(models.Model):
    """ما سيراه المدير المالي ويعتمده: كل مكوّن لموظف، وما كان وما يصير، ودرجته لحظة الإرسال."""

    request = models.ForeignKey(PayRequest, on_delete=models.CASCADE, related_name="lines")
    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="+")
    grade = models.ForeignKey(Grade, on_delete=models.PROTECT, related_name="+")
    component = models.ForeignKey(SalaryComponent, on_delete=models.PROTECT, related_name="+")
    before = models.DecimalField(max_digits=18, decimal_places=2)
    after = models.DecimalField(max_digits=18, decimal_places=2)

    class Meta:
        ordering = ["employee__staff_no", "component__position", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["request", "employee", "component"], name="payrequestline_unique"
            ),
            models.CheckConstraint(
                condition=Q(before__gte=0, after__gte=0) & ~Q(before=0, after=0),
                name="payrequestline_amounts_valid",
            ),
        ]


class StructureSource(models.TextChoices):
    """من أين جاء قرار غيّر مرتبات (`StructureChange`)."""

    PEOPLE = "PEOPLE", "مرتبات أسماء"
    SCALE = "SCALE", "الهيكل الراتبي"
    ALLOWANCES = "ALLOWANCES", "البدلات"


class ScaleKind(models.TextChoices):
    PAY = "PAY", "الراتب الأساسي والعلاوات"
    ALLOWANCES = "ALLOWANCES", "البدلات"


class ScaleDecision(Timestamped):
    """قرار في الهيكل الراتبي بالدرجات، بلا أسماء (السؤال 295).

    الراتب الأساسي والعلاوات يرسلها معدّ الرواتب ويعتمدها المدير المالي. والبدلات بقراره مباشرة،
    فتُسجَّل معتمدة. `change` ما سرى به على من مرتبه معتمد على الدرجة.
    """

    kind = models.CharField(max_length=10, choices=ScaleKind.choices)
    decision_ref = models.CharField(max_length=200)
    attachment = models.OneToOneField("core.Attachment", on_delete=models.PROTECT, related_name="+")
    effective_from = models.DateField()
    note = models.CharField(max_length=500, blank=True, default="")
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    status = models.CharField(
        max_length=10, choices=PayRequestStatus.choices, default=PayRequestStatus.PENDING
    )
    decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    decided_at = models.DateTimeField(null=True, blank=True)
    # سبب الإرجاع.
    reason = models.CharField(max_length=500, blank=True, default="")
    # فتح به صرف البديل النقدي أو أوقفه. فارغ: لم يمسّه.
    cash_substitute = models.BooleanField(null=True, blank=True)
    change = models.OneToOneField(
        StructureChange, null=True, blank=True, on_delete=models.PROTECT, related_name="scale"
    )

    class Meta:
        ordering = ["-id"]
        constraints = [
            models.CheckConstraint(
                condition=Q(effective_from__day=1), name="scaledecision_first_of_month"
            ),
            models.CheckConstraint(
                condition=Q(status="APPROVED", change__isnull=False)
                | ~Q(status="APPROVED") & Q(change__isnull=True),
                name="scaledecision_approved_has_change",
            ),
            models.UniqueConstraint(
                fields=["status"], condition=Q(status="PENDING"), name="scaledecision_one_pending"
            ),
        ]


class ScaleLine(models.Model):
    """بند في درجة، أو أعباء وظيفة: ما كان وما يصير."""

    decision = models.ForeignKey(ScaleDecision, on_delete=models.CASCADE, related_name="lines")
    grade = models.ForeignKey(
        Grade, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    admin_position = models.ForeignKey(
        AdminPosition, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    component = models.ForeignKey(SalaryComponent, on_delete=models.PROTECT, related_name="+")
    before = models.DecimalField(max_digits=18, decimal_places=2)
    after = models.DecimalField(max_digits=18, decimal_places=2)

    class Meta:
        ordering = ["-grade__category", "grade__position", "admin_position__position", "id"]
        constraints = [
            models.CheckConstraint(
                condition=Q(grade__isnull=False, admin_position__isnull=True)
                | Q(grade__isnull=True, admin_position__isnull=False),
                name="scaleline_grade_or_position",
            ),
            models.CheckConstraint(
                condition=Q(before__gte=0, after__gte=0) & ~Q(before=F("after")),
                name="scaleline_amounts_valid",
            ),
        ]


# ---------- كشف الشهر ----------


class PayrollRun(Timestamped):
    voucher = models.OneToOneField(
        "vouchers.Voucher", on_delete=models.CASCADE, related_name="payroll_run"
    )
    year = models.PositiveSmallIntegerField()
    month = models.PositiveSmallIntegerField()
    # كشف واحد قائم لكل شهر. الملغى سنده يتحرر شهره.
    is_open = models.BooleanField(default=True)
    # بصمة ما وُلّد منه (الهيكل والسجلات والأقساط والسياسة). اختلافها عن الحاضر: كشف قديم.
    sources_sha256 = models.CharField(max_length=64)
    generated_at = models.DateTimeField()
    # اليوم الذي حُسبت استقطاعاته بقواعده.
    computed_on = models.DateField()

    class Meta:
        ordering = ["-year", "-month", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["year", "month"], condition=Q(is_open=True), name="payrollrun_one_per_month"
            ),
            models.CheckConstraint(condition=_month_valid(), name="payrollrun_month_valid"),
        ]

    @property
    def period(self) -> tuple[int, int]:
        return self.year, self.month


class PayrollLine(models.Model):
    run = models.ForeignKey(PayrollRun, on_delete=models.CASCADE, related_name="lines")
    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="+")
    # تصنيفه ودرجته يوم توليد الكشف: ترقية لاحقة لا تغيّر كشفاً سابقاً.
    category = models.CharField(max_length=8, choices=StaffCategory.choices, blank=True, default="")
    grade_name = models.CharField(max_length=100, blank=True, default="")
    structure_total = models.DecimalField(max_digits=18, decimal_places=2)
    gross = models.DecimalField(max_digits=18, decimal_places=2)
    deductions = models.DecimalField(max_digits=18, decimal_places=2)
    # قد يكون سالباً في المسودة. الإرسال يرفضه (R54).
    net = models.DecimalField(max_digits=18, decimal_places=2)
    # عكس الكشف لموظف بعينه (القسم 14.3): مرة واحدة، استُرد صافيه أو حُمّل ذمة عليه.
    recovery = models.CharField(
        max_length=10,
        choices=[("NONE", "لم يُسترد"), ("RECOVERED", "استُرد"), ("RECEIVABLE", "حُمّل ذمة")],
        default="NONE",
    )

    class Meta:
        ordering = ["employee__staff_no", "id"]
        constraints = [
            models.UniqueConstraint(fields=["run", "employee"], name="payrollline_unique"),
            models.CheckConstraint(
                condition=Q(net=F("gross") - F("deductions")), name="payrollline_net_consistent"
            ),
        ]


class ItemKind(models.TextChoices):
    EARNING = "EARNING", "استحقاق"
    DEDUCTION = "DEDUCTION", "خصم"
    EMPLOYER = "EMPLOYER", "حصة الكلية"


class SourceType(models.TextChoices):
    """السجل الذي جاء منه بند الكشف أو فرقه (القسم 10.3)."""

    STRUCTURE = "STRUCTURE", "الهيكل الراتبي"
    ABSENCE = "ABSENCE", "سجل غياب"
    OVERTIME = "OVERTIME", "أمر عمل إضافي"
    ADJUSTMENT = "ADJUSTMENT", "إضافة أو خصم"
    INSTALLMENT = "INSTALLMENT", "قسط سلفة"
    RULE = "RULE", "قاعدة استقطاع"


class PayrollItem(models.Model):
    line = models.ForeignKey(PayrollLine, on_delete=models.CASCADE, related_name="items")
    kind = models.CharField(max_length=12, choices=ItemKind.choices)
    component = models.ForeignKey(
        SalaryComponent, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    rule = models.ForeignKey(
        "deductions.DeductionRule",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
    )
    # الحساب الذي يقع عليه: مصروف للاستحقاق وحصة الكلية، والتزام أو سلف للخصم.
    account = models.ForeignKey("accounts.Account", on_delete=models.PROTECT, related_name="+")
    # الغياب استحقاق سالب على مكوّنه، فينقص مصروف المرتبات.
    amount = models.DecimalField(max_digits=18, decimal_places=2)
    # وعاء القاعدة، لكشف التأمينات (R28).
    base = models.DecimalField(max_digits=18, decimal_places=2, null=True, blank=True)
    reason = models.CharField(max_length=300, blank=True, default="")
    source_type = models.CharField(max_length=12, choices=SourceType.choices)
    source_id = models.BigIntegerField()
    # المبلغ قبل أن يعدّله المُعدّ بيده. الفرق بلا سجل فرق غير مفسَّر (R29).
    original_amount = models.DecimalField(max_digits=18, decimal_places=2, null=True, blank=True)

    class Meta:
        ordering = ["id"]
        constraints = [
            models.CheckConstraint(
                condition=Q(amount__gt=0)
                | Q(kind="EARNING", source_type="ABSENCE", amount__lt=0)
                | Q(kind="EARNING", amount=0, original_amount__isnull=False),
                name="payrollitem_amount_valid",
            ),
            # القسم 4.7: لكل خصم سببه.
            models.CheckConstraint(
                condition=~Q(kind="DEDUCTION") | ~Q(reason=""), name="payrollitem_reason_required"
            ),
            models.CheckConstraint(
                condition=Q(source_type="RULE", rule__isnull=False)
                | ~Q(source_type="RULE") & Q(rule__isnull=True),
                name="payrollitem_rule_source",
            ),
        ]


class VarianceLevel(models.TextChoices):
    GROSS = "GROSS", "الإجمالي مقابل الهيكل"
    NET = "NET", "الصافي مقابل الإجمالي"


class VarianceKind(models.TextChoices):
    ABSENCE = "ABSENCE", "غياب"
    OVERTIME = "OVERTIME", "عمل إضافي"
    ADDITION = "ADDITION", "إضافة"
    STATUTORY = "STATUTORY", "استقطاع نظامي"
    ADVANCE_INSTALLMENT = "ADVANCE_INSTALLMENT", "قسط سلفة"
    DEDUCTION = "DEDUCTION", "خصم آخر"
    UNEXPLAINED = "UNEXPLAINED", "غير مفسَّر"


class PayrollVariance(models.Model):
    line = models.ForeignKey(PayrollLine, on_delete=models.CASCADE, related_name="variances")
    level = models.CharField(max_length=8, choices=VarianceLevel.choices)
    kind = models.CharField(max_length=24, choices=VarianceKind.choices)
    # بإشارته: ما زاد موجب وما نقص سالب.
    amount = models.DecimalField(max_digits=18, decimal_places=2)
    # فارغان لغير المفسَّر: لا سجل له.
    source_type = models.CharField(
        max_length=12, choices=SourceType.choices, blank=True, default=""
    )
    source_id = models.BigIntegerField(null=True, blank=True)

    class Meta:
        ordering = ["id"]
        constraints = [
            models.CheckConstraint(
                condition=Q(kind="UNEXPLAINED", source_type="", source_id__isnull=True)
                | ~Q(kind="UNEXPLAINED") & ~Q(source_type="") & Q(source_id__isnull=False),
                name="payrollvariance_explained_has_source",
            ),
            models.CheckConstraint(
                condition=Q(kind="UNEXPLAINED")
                | Q(level="GROSS", kind__in=["ABSENCE", "OVERTIME", "ADDITION"])
                | Q(level="NET", kind__in=["STATUTORY", "ADVANCE_INSTALLMENT", "DEDUCTION"]),
                name="payrollvariance_kind_of_level",
            ),
        ]


# ---------- السلف ----------


class AdvanceStatus(models.TextChoices):
    ACTIVE = "ACTIVE", "قائمة"
    SETTLED = "SETTLED", "مسدَّدة"
    WRITTEN_OFF = "WRITTEN_OFF", "معدومة"


class StaffAdvance(Timestamped):
    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="advances")
    amount = models.DecimalField(max_digits=18, decimal_places=2)
    installments = models.PositiveSmallIntegerField()
    first_month = models.DateField()
    voucher = models.OneToOneField(
        "vouchers.Voucher",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="advance",
    )
    status = models.CharField(
        max_length=12, choices=AdvanceStatus.choices, default=AdvanceStatus.ACTIVE
    )
    # سلفة قائمة قبل بدء التشغيل: بلا سند صرف، ورصيدها من قيد الافتتاح.
    opening = models.BooleanField(default=False)

    class Meta:
        ordering = ["-id"]
        constraints = [
            models.CheckConstraint(
                condition=Q(opening=True, voucher__isnull=True)
                | Q(opening=False, voucher__isnull=False),
                name="staffadvance_voucher_unless_opening",
            ),
            models.CheckConstraint(
                condition=Q(amount__gt=0, installments__gte=1, first_month__day=1),
                name="staffadvance_terms_valid",
            ),
        ]


class InstallmentStatus(models.TextChoices):
    DUE = "DUE", "مستحق"
    DEDUCTED = "DEDUCTED", "خُصم"
    DEFERRED = "DEFERRED", "مؤجَّل"
    REPAID = "REPAID", "سُدّد مباشرة"
    CANCELLED = "CANCELLED", "ملغى بإعدام"


# ما لم يُخصم بعد: مجموعه رصيد السلفة، ومجموعها للموظف رصيده في 11301 (I6).
OUTSTANDING = (InstallmentStatus.DUE, InstallmentStatus.DEFERRED)


class AdvanceInstallment(Timestamped):
    advance = models.ForeignKey(StaffAdvance, on_delete=models.PROTECT, related_name="schedule")
    number = models.PositiveSmallIntegerField()
    year = models.PositiveSmallIntegerField()
    month = models.PositiveSmallIntegerField()
    # ينقص بسداد مباشر يغطي بعضه. والأصلي يبقى.
    amount = models.DecimalField(max_digits=18, decimal_places=2)
    original_amount = models.DecimalField(max_digits=18, decimal_places=2)
    status = models.CharField(
        max_length=12, choices=InstallmentStatus.choices, default=InstallmentStatus.DUE
    )
    payroll_item = models.OneToOneField(
        PayrollItem, null=True, blank=True, on_delete=models.PROTECT, related_name="installment"
    )
    deferred_year = models.PositiveSmallIntegerField(null=True, blank=True)
    deferred_month = models.PositiveSmallIntegerField(null=True, blank=True)
    defer_reason = models.CharField(max_length=300, blank=True, default="")
    defer_attachment = models.ForeignKey(
        "core.Attachment", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )

    class Meta:
        ordering = ["advance_id", "number"]
        constraints = [
            models.UniqueConstraint(fields=["advance", "number"], name="installment_unique"),
            models.CheckConstraint(
                condition=_month_valid()
                & (Q(deferred_month__isnull=True) | _month_valid("deferred_")),
                name="installment_month_valid",
            ),
            models.CheckConstraint(
                condition=Q(amount__gte=0, original_amount__gt=0)
                & Q(amount__lte=F("original_amount")),
                name="installment_amount_valid",
            ),
            models.CheckConstraint(
                condition=~Q(status__in=["DUE", "DEFERRED", "DEDUCTED"]) | Q(amount__gt=0),
                name="installment_outstanding_positive",
            ),
            models.CheckConstraint(
                condition=Q(status="DEDUCTED", payroll_item__isnull=False)
                | ~Q(status="DEDUCTED") & Q(payroll_item__isnull=True),
                name="installment_deducted_by_item",
            ),
            models.CheckConstraint(
                condition=~Q(status="DEFERRED")
                | Q(
                    deferred_year__isnull=False,
                    deferred_month__isnull=False,
                    defer_attachment__isnull=False,
                )
                & ~Q(defer_reason=""),
                name="installment_deferral_documented",
            ),
        ]

    @property
    def period(self) -> tuple[int, int]:
        """الشهر الذي يُخصم فيه الآن: المؤجَّل إليه إن أُجّل."""
        if self.deferred_year is not None:
            return self.deferred_year, self.deferred_month
        return self.year, self.month


class OpeningAdvance(models.Model):
    """جدول سلفة قائمة كما أُدخل في معالج الإعداد، قبل تأكيد القيد الافتتاحي (القسم 10.4).

    عند ترحيل القيد يصير `StaffAdvance` بـ `opening = true` وأقساطه.
    """

    voucher = models.ForeignKey(
        "vouchers.Voucher", on_delete=models.CASCADE, related_name="opening_advances"
    )
    payee = models.ForeignKey("accounts.Payee", on_delete=models.PROTECT, related_name="+")
    # [{"month": "YYYY-MM-01", "amount": "0.00"}] بترتيب الشهور.
    schedule = models.JSONField()

    class Meta:
        ordering = ["id"]


# ---------- سجلات الشهر ----------


class MonthRecord(Timestamped):
    """سجل يخص موظفاً في شهر، بمرفقه (القسم 10.2)."""

    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="+")
    year = models.PositiveSmallIntegerField()
    month = models.PositiveSmallIntegerField()
    amount = models.DecimalField(max_digits=18, decimal_places=2)
    attachment = models.OneToOneField("core.Attachment", on_delete=models.PROTECT, related_name="+")
    entered_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )

    class Meta:
        abstract = True
        ordering = ["-year", "-month", "employee__staff_no", "id"]
        constraints = [
            models.CheckConstraint(
                condition=_month_valid() & Q(amount__gt=0), name="%(class)s_values_valid"
            )
        ]

    @property
    def period(self) -> tuple[int, int]:
        return self.year, self.month


class AbsenceRecord(MonthRecord):
    days = models.PositiveSmallIntegerField()

    class Meta(MonthRecord.Meta):
        abstract = False


class OvertimeStatus(models.TextChoices):
    OPEN = "OPEN", "لم يُصرف"
    PAID = "PAID", "صُرف"


class OvertimeOrder(MonthRecord):
    order_ref = models.CharField(max_length=200)
    status = models.CharField(
        max_length=8, choices=OvertimeStatus.choices, default=OvertimeStatus.OPEN
    )

    class Meta(MonthRecord.Meta):
        abstract = False


class AdjustmentKind(models.TextChoices):
    DEDUCTION = "DEDUCTION", "خصم"
    ADDITION = "ADDITION", "إضافة"


class PayrollAdjustment(MonthRecord):
    kind = models.CharField(max_length=12, choices=AdjustmentKind.choices)
    reason = models.CharField(max_length=300)

    class Meta(MonthRecord.Meta):
        abstract = False
