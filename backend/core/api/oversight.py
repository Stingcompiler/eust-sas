"""سجل التدقيق بحسب الدور (القسم 17.4، R31، R52)، والمرفقات، والسياسة المالية."""

from decimal import Decimal

from django.http import FileResponse
from drf_spectacular.utils import extend_schema, extend_schema_field
from rest_framework import serializers
from rest_framework.generics import ListAPIView
from rest_framework.parsers import MultiPartParser
from rest_framework.response import Response
from rest_framework.views import APIView

from core import attachments, audit, authority, policy_service
from core.api.access import ERRORS, _valid
from core.api.common import AttachmentRefSerializer, Cursor, NoteSerializer
from core.errors import AppError
from core.models import AuditLog, FinancialPolicy, PolicyChange, RequestStatus
from core.permissions import FinancialWrite
from core.roles import FULL_AUDIT_ROLES, OVERSIGHT_ROLES, Permission, Role

# أحداث نطاق مدير النظام. كل ما عداها يُعامل حدثاً مالياً: تُحجب عنه قيمه.
ADMIN_SCOPE_OBJECTS = frozenset(
    {"User", "RoleAssignment", "PermissionGrant", "Delegation", "OrgSettings", "Backup"}
)


# اسم الحدث بالعربية للعرض. حدث بلا اسم هنا يُعرض برمزه، وكل مرحلة تضيف أسماء أحداثها.
ACTION_LABELS = {
    "ENTRY_POSTED": "ترحيل قيد",
    "REPORT_EXPORTED": "تصدير تقرير",
    "VOUCHER_CREATED": "إنشاء سند",
    "VOUCHER_UPDATED": "تعديل سند",
    "VOUCHER_DELETED": "حذف مسودة سند",
    "VOUCHER_SUBMITTED": "إرسال سند للاعتماد",
    "VOUCHER_APPROVED": "موافقة على سند",
    "VOUCHER_RETURNED": "إرجاع سند",
    "VOUCHER_RECHECK": "إعادة حسبة سند عند الصرف",
    "VOUCHER_YEAR_ROLLED": "انتقال سند إلى السنة الجديدة",
    "VOUCHER_CASH_CHANGED": "تغيير حساب الصرف عند الصرف",
    "VOUCHER_PAID": "صرف سند",
    "VOUCHER_CONFIRMED": "تأكيد سند",
    "VOUCHER_CANCELLED": "إلغاء سند",
    "VOUCHER_ATTACHMENT_ADDED": "إرفاق مستند بسند",
    "VOUCHER_ATTACHMENT_REMOVED": "حذف مرفق من سند",
    "OPENING_SAVED": "حفظ الأرصدة الافتتاحية",
    "OPENING_CORRECTION_SAVED": "حفظ تصحيح الأرصدة الافتتاحية",
    "OPENING_REVERSED": "عكس القيد الافتتاحي بتصحيحه",
    "PAYEE_MERGED": "دمج مستفيد مكرر",
    "LOGIN": "دخول",
    "LOGIN_FAILED": "محاولة دخول فاشلة",
    "ACCOUNT_LOCKED": "قفل الحساب",
    "LOGOUT": "خروج",
    "TOTP_ENABLED": "تفعيل التحقق بخطوتين",
    "TOTP_RESET": "إعادة ضبط التحقق بخطوتين",
    "TOTP_CHANGED": "تغيير تطبيق المصادقة",
    "PASSWORD_CHANGED": "تغيير كلمة المرور",
    "PASSWORD_RESET": "إعادة ضبط كلمة المرور",
    "USER_CREATED": "إنشاء حساب",
    "USER_ACTIVATED": "تفعيل حساب",
    "USER_DEACTIVATED": "تعطيل حساب",
    "USER_UNLOCKED": "فتح قفل حساب",
    "ADMIN_BOOTSTRAPPED": "إنشاء أول مدير نظام",
    "ORG_UPDATED": "تعديل بيانات المؤسسة",
    "ORG_LOGO_UPDATED": "تغيير شعار المؤسسة",
    "ORG_LOGO_REMOVED": "إزالة شعار المؤسسة",
    "BACKUP_REQUESTED": "طلب نسخة احتياطية",
    "BACKUP_DONE": "نسخة احتياطية ناجحة",
    "BACKUP_BEFORE_DEPLOY": "نسخة احتياطية قبل تحديث النظام",
    "BACKUP_FAILED": "فشل نسخة احتياطية",
    "RESTORE_REHEARSED": "تجربة استعادة ناجحة",
    "SYSTEM_UPDATED": "تشغيل بناء جديد",
    "ROLE_REQUESTED": "طلب إسناد دور",
    "ROLE_CONFIRMED": "تأكيد إسناد دور",
    "ROLE_REJECTED": "رفض إسناد دور",
    "ROLE_REVOKED": "سحب دور",
    "DEAN_FIRST_CREATED": "الإنشاء الأول للعميد",
    "DEAN_REPLACEMENT_CONFIRMED": "تأكيد على استبدال العميد",
    "DEAN_REPLACED": "استبدال العميد",
    "DEAN_DEACTIVATED": "تعطيل حساب العميد السابق",
    "PERMISSION_REQUESTED": "طلب منح صلاحية",
    "PERMISSION_CONFIRMED": "تأكيد منح صلاحية",
    "PERMISSION_REJECTED": "رفض منح صلاحية",
    "PERMISSION_REVOKED": "سحب صلاحية",
    "DELEGATION_REQUESTED": "طلب إنابة",
    "DELEGATION_CONFIRMED": "تأكيد إنابة",
    "DELEGATION_REJECTED": "رفض إنابة",
    "DELEGATION_ENDED": "إنهاء إنابة",
    "DELEGATION_EXPIRED": "انتهاء فترة إنابة",
    "DELEGATION_CLOSED": "إغلاق إنابة بسحب الدور",
    "ATTACHMENT_UPLOADED": "رفع مرفق",
    "GO_LIVE_DATE_SET": "تحديد تاريخ بدء التشغيل",
    "FISCAL_YEAR_CREATED": "إنشاء سنة مالية",
    "CHART_SEEDED": "زرع شجرة الحسابات",
    "CHART_REVIEWED": "إقرار مراجعة الشجرة",
    "ACCOUNT_CREATED": "إضافة حساب",
    "ACCOUNT_UPDATED": "تعديل حساب",
    "ACCOUNT_ACTIVATED": "تفعيل حساب في الشجرة",
    "ACCOUNT_DEACTIVATED": "تعطيل حساب في الشجرة",
    "ACCOUNT_DELETED": "حذف حساب",
    "BUDGET_TEMPLATE_SEEDED": "زرع قالب الموازنة",
    "BUDGET_ITEM_CHANGE_REQUESTED": "طلب تعديل قالب الموازنة",
    "BUDGET_ITEM_CHANGE_CONFIRMED": "تأكيد تعديل قالب الموازنة",
    "BUDGET_ITEM_CHANGE_REJECTED": "رفض تعديل قالب الموازنة",
    "POLICY_CHANGE_REQUESTED": "طلب تغيير السياسة المالية",
    "POLICY_CHANGE_CONFIRMED": "تأكيد تغيير السياسة المالية",
    "POLICY_CHANGE_REJECTED": "رفض تغيير السياسة المالية",
    "PAYEE_CREATED": "إضافة مستفيد",
    "PAYEE_UPDATED": "تعديل مستفيد",
    "SALARY_COMPONENTS_SEEDED": "زرع مكوّنات المرتب",
    "EMPLOYEE_CREATED": "تسجيل موظف",
    "EMPLOYEE_UPDATED": "تعديل بيانات موظف",
    "SALARY_ITEM_CREATED": "إضافة بند مرتب",
    "SALARY_ITEM_UPDATED": "تعديل بند مرتب",
    "ADMIN_POSITION_CREATED": "إضافة وظيفة إدارية",
    "ADMIN_POSITION_UPDATED": "تعديل وظيفة إدارية",
    "ALLOWANCES_CHANGED": "قرار بدلات",
    "GRADE_CREATED": "إضافة درجة",
    "GRADE_UPDATED": "تعديل درجة",
    "SCALE_REQUESTED": "إرسال هيكل راتبي للاعتماد",
    "SCALE_APPROVED": "اعتماد هيكل راتبي",
    "SCALE_REQUEST_RETURNED": "إرجاع هيكل راتبي",
    "SCALE_REQUEST_WITHDRAWN": "سحب هيكل راتبي",
    "PAY_REQUESTED": "إرسال مرتبات أسماء للاعتماد",
    "PAY_REQUEST_RETURNED": "إرجاع طلب مرتبات أسماء",
    "PAY_REQUEST_WITHDRAWN": "سحب طلب مرتبات أسماء",
    "STRUCTURE_CHANGED": "تغيير الهيكل الراتبي",
    "PAYROLL_GENERATED": "توليد كشف مرتبات",
    "PAYROLL_REGENERATED": "إعادة توليد كشف مرتبات",
    "PAYROLL_ITEM_EDITED": "تعديل مبلغ في كشف مرتبات",
    "PAYROLL_RUN_UPDATED": "تعديل بيانات كشف مرتبات",
    "PAYROLL_EXPORTED": "تصدير كشف مرتبات",
    "INSURANCE_EXPORTED": "تصدير كشف التأمينات",
    "INSTALLMENT_DEFERRED": "تأجيل قسط سلفة",
    "ABSENCE_RECORDED": "تسجيل غياب",
    "ABSENCE_REMOVED": "حذف سجل غياب",
    "OVERTIME_RECORDED": "تسجيل أمر عمل إضافي",
    "OVERTIME_REMOVED": "حذف أمر عمل إضافي",
    "ADJUSTMENT_RECORDED": "تسجيل خصم أو إضافة",
    "ADJUSTMENT_REMOVED": "حذف خصم أو إضافة",
    "CUSTODIAN_CREATED": "تسجيل أمين عهدة",
    "CUSTODIAN_UPDATED": "تعديل حدود أمين عهدة",
    "CUSTODY_CEILING_CHANGED": "تغيير سقف عهدة بصرف سندها",
    "CUSTODY_COUNTED": "جرد عهدة",
    "CUSTODY_PATH_REQUESTED": "طلب تغيير مسار تسوية العهدة",
    "CUSTODY_PATH_CONFIRMED": "تأكيد مسار تسوية العهدة",
    "CUSTODY_PATH_REJECTED": "رفض مسار تسوية العهدة",
    "DEDUCTION_RULES_SEEDED": "زرع قواعد الاستقطاع",
    "DEDUCTION_RULE_REVISED": "نسخة جديدة من قاعدة استقطاع",
    "DEDUCTION_RULE_WITHDRAWN": "سحب نسخة قادمة من قاعدة استقطاع",
    "DEDUCTIONS_REVIEWED": "إقرار مراجعة قواعد الاستقطاع",
    "BUDGET_CREATED": "إنشاء موازنة",
    "BUDGET_SAVED": "حفظ سقوف الموازنة",
    "BUDGET_SUBMITTED": "إرسال الموازنة للاعتماد",
    "BUDGET_RETURNED": "إرجاع الموازنة",
    "BUDGET_APPROVED": "اعتماد الموازنة",
    "RESERVE_TRANSFER_CREATED": "إنشاء مناقلة من الاحتياط",
    "RESERVE_TRANSFER_CONFIRMED": "تأكيد مناقلة من الاحتياط",
    "RESERVE_TRANSFER_WITHDRAWN": "سحب مناقلة من الاحتياط",
    "RESERVE_TRANSFER_EXECUTED": "تنفيذ مناقلة من الاحتياط",
    "RESERVE_SUPPLEMENT_REQUESTED": "طلب اعتماد إضافي للاحتياط",
    "RESERVE_SUPPLEMENT_CONFIRMED": "تأكيد اعتماد إضافي للاحتياط",
    "RESERVE_SUPPLEMENT_REJECTED": "رفض اعتماد إضافي للاحتياط",
    "VOUCHER_HELD": "تعليق سند لتجاوزه الموازنة",
    "VOUCHER_RELEASED": "فك تعليق سند بعد تغطيته",
    "REVERSAL_REQUESTED": "طلب عكس سند",
    "REVERSAL_FM_APPROVED": "موافقة المدير المالي على عكس",
    "REVERSAL_AUDITOR_APPROVED": "موافقة المراجع الداخلي على عكس",
    "REVERSAL_REJECTED": "رفض طلب عكس",
    "REVERSAL_POSTED": "ترحيل عكس سند",
    "RECONCILIATION_OPENED": "فتح مطابقة بنك",
    "RECONCILIATION_UPDATED": "حفظ مطابقة بنك",
    "RECONCILIATION_APPROVED": "اعتماد مطابقة بنك",
    "RECONCILIATION_REOPENED": "إعادة فتح مطابقة بنك",
    "PERIOD_CLOSED": "إقفال فترة",
    "PERIOD_REOPENED": "إعادة فتح فترة",
    "YEAR_CLOSE_REQUESTED": "طلب إقفال سنة",
    "YEAR_CLOSE_WITHDRAWN": "سحب طلب إقفال سنة",
    "YEAR_CLOSE_REVIEWED": "مراجعة طلب إقفال سنة",
    "YEAR_CLOSE_RETURNED": "إعادة طلب إقفال سنة",
    "YEAR_SOFT_CLOSED": "إقفال سنة مبدئياً",
    "YEAR_CLOSED": "إقفال سنة نهائياً",
    "PREMISES_CREATED": "إضافة محل للإيجار",
    "PREMISES_UPDATED": "تعديل محل للإيجار",
    "LEASE_CREATED": "إدخال عقد إيجار",
    "LEASE_CONFIRMED": "تأكيد عقد إيجار",
    "LEASE_REJECTED": "رفض عقد إيجار",
    "LEASE_WITHDRAWN": "سحب عقد إيجار",
    "LEASE_SUPERSEDED": "حلول عقد إيجار محل سابقه",
    "LEASE_ENDED": "انتهاء عقد إيجار",
    "ASSET_CHANGED": "تعديل بيانات أصل",
    "ASSET_DISPOSED": "استبعاد أصل",
    "ASSET_RETURNED": "إعادة أصل إلى المورّد",
    "ASSET_COST_REDUCED": "تخفيض تكلفة أصل",
    "HISTORY_UPLOADED": "رفع ملف بيانات تاريخية",
    "HISTORY_PARSED": "تحليل ملف بيانات تاريخية",
    "HISTORY_COLUMN_MAPPED": "ربط عمود تاريخي بحساب",
    "HISTORY_ENTRY_EDITED": "تصحيح حركة تاريخية",
    "HISTORY_ENTRIES_RESOLVED": "قبول حركات تاريخية أو استبعادها",
    "HISTORY_PUBLISHED": "نشر بيانات تاريخية للمقارنة",
    "HISTORY_WITHDRAWN": "سحب بيانات تاريخية",
    "OCR_DOCUMENT_LINKED": "إرفاق مستند مقروء بحركة",
}

# نوع السجل باسمه عند القارئ. ما لا اسم له يظهر برمزه.
OBJECT_LABELS = {
    "System": "النظام",
    "AbsenceRecord": "سجل غياب",
    "Account": "حساب في الشجرة",
    "AdvanceInstallment": "قسط سلفة",
    "Attachment": "مرفق",
    "BankReconciliation": "مطابقة بنك",
    "Budget": "موازنة",
    "BudgetItem": "بند موازنة",
    "BudgetItemChange": "تعديل قالب الموازنة",
    "Custodian": "أمين عهدة",
    "CustodyCount": "جرد عهدة",
    "DeductionRule": "قاعدة استقطاع",
    "Delegation": "إنابة",
    "Employee": "موظف",
    "FinancialPolicy": "السياسة المالية",
    "FiscalYear": "سنة مالية",
    "FixedAsset": "أصل ثابت",
    "JournalEntry": "قيد يومية",
    "Grade": "درجة",
    "AdminPosition": "وظيفة إدارية",
    "ScaleDecision": "قرار هيكل راتبي",
    "HistoricalEntry": "حركة تاريخية",
    "ImportBatch": "دفعة بيانات تاريخية",
    "Lease": "عقد إيجار",
    "OrgSettings": "بيانات المؤسسة",
    "OvertimeOrder": "أمر عمل إضافي",
    "Backup": "نسخة احتياطية",
    "PathDecision": "مسار تسوية العهدة",
    "Payee": "مستفيد",
    "PayRequest": "طلب اعتماد مرتبات",
    "PayrollAdjustment": "خصم أو إضافة",
    "PayrollRun": "كشف مرتبات",
    "Period": "فترة",
    "YearClosing": "طلب إقفال سنة",
    "PermissionGrant": "صلاحية",
    "PolicyChange": "تغيير السياسة المالية",
    "Premises": "محل للإيجار",
    "Report": "تقرير",
    "ReserveSupplement": "اعتماد إضافي",
    "ReserveTransfer": "مناقلة",
    "ReversalRequest": "طلب عكس",
    "RoleAssignment": "دور",
    "SalaryComponent": "بند مرتب",
    "StructureChange": "هيكل راتبي",
    "User": "مستخدم",
    "Voucher": "سند",
}


class AuditLogSerializer(serializers.ModelSerializer):
    user = serializers.CharField(source="user.full_name", allow_null=True)
    action_label = serializers.SerializerMethodField()
    acting_for = serializers.IntegerField(source="acting_for_id", allow_null=True)
    object_label = serializers.SerializerMethodField()
    object_id = serializers.CharField()
    before = serializers.SerializerMethodField()
    after = serializers.SerializerMethodField()
    redacted = serializers.SerializerMethodField()

    class Meta:
        model = AuditLog
        fields = [
            "id",
            "at",
            "user",
            "acting_for",
            "action",
            "action_label",
            "object_type",
            "object_label",
            "object_id",
            "before",
            "after",
            "redacted",
        ]

    def get_action_label(self, log) -> str:
        return ACTION_LABELS.get(log.action, log.action)

    def get_object_label(self, log) -> str:
        return OBJECT_LABELS.get(log.object_type, log.object_type)

    def _hidden(self, log) -> bool:
        return self.context["redact_financial"] and log.object_type not in ADMIN_SCOPE_OBJECTS

    def get_before(self, log) -> dict | None:
        return None if self._hidden(log) else log.before

    def get_after(self, log) -> dict | None:
        return None if self._hidden(log) else log.after

    def get_redacted(self, log) -> bool:
        return self._hidden(log)


class AuditLogView(ListAPIView):
    """العميد والمراجع الداخلي: السجل كاملاً. مدير النظام: الحدث المالي بنوعه ووقته وفاعله، بلا قيم."""

    serializer_class = AuditLogSerializer
    pagination_class = Cursor

    def _role(self):
        role = authority.reading_role(self.request.user)
        if role != Role.SYS_ADMIN and role not in FULL_AUDIT_ROLES:
            raise AppError("PERMISSION_DENIED", "ليست لديك صلاحية لسجل التدقيق.", status_code=403)
        return role

    def get_queryset(self):
        self._role()
        rows = AuditLog.objects.select_related("user")
        object_type = self.request.query_params.get("object_type")
        if object_type:
            rows = rows.filter(object_type=object_type)
        return rows

    def get_serializer_context(self):
        context = super().get_serializer_context()
        context["redact_financial"] = self._role() == Role.SYS_ADMIN
        return context

    @extend_schema(operation_id="audit_list")
    def get(self, request, *args, **kwargs):
        return super().get(request, *args, **kwargs)


# ---------- المرفقات ----------


class UploadSerializer(serializers.Serializer):
    file = serializers.FileField()


class AttachmentUploadView(APIView):
    parser_classes = [MultiPartParser]

    @extend_schema(
        operation_id="attachments_upload",
        request={"multipart/form-data": UploadSerializer},
        responses={201: AttachmentRefSerializer, **ERRORS},
    )
    def post(self, request):
        data = _valid(UploadSerializer, request)
        attachment = attachments.store(request.user, data["file"], ip=audit.client_ip(request))
        return Response(AttachmentRefSerializer(attachment).data, status=201)


class FileView(APIView):
    """`/files/<id>/`: لا رابط مباشر، والصلاحية تُفحص في كل طلب (R52)."""

    @extend_schema(exclude=True)
    def get(self, request, pk: int):
        attachment, path = attachments.open_for(request.user, pk)
        response = FileResponse(path.open("rb"), content_type=attachment.mime)
        response["Content-Length"] = attachment.size
        response["X-Content-Type-Options"] = "nosniff"
        response["Content-Security-Policy"] = "default-src 'none'; sandbox"
        response["Content-Disposition"] = f'inline; filename="attachment-{attachment.pk}"'
        return response


# ---------- السياسة المالية ----------


class PolicyChangeSerializer(serializers.ModelSerializer):
    status_label = serializers.CharField(source="get_status_display")
    lines = serializers.SerializerMethodField()
    requested_by = serializers.CharField(source="requested_by.full_name")
    decided_by = serializers.CharField(source="decided_by.full_name", allow_null=True)

    class Meta:
        model = PolicyChange
        fields = [
            "id",
            "status",
            "status_label",
            "lines",
            "note",
            "requested_by",
            "created_at",
            "decided_by",
            "decided_at",
        ]
        read_only_fields = fields

    def get_lines(self, change) -> list[str]:
        return policy_service.describe(change)


class FinancialPolicySerializer(serializers.ModelSerializer):
    go_live_locked = serializers.SerializerMethodField()
    can_request = serializers.SerializerMethodField()
    pending = serializers.SerializerMethodField()
    history = serializers.SerializerMethodField()

    class Meta:
        model = FinancialPolicy
        fields = [
            "go_live_date",
            "go_live_locked",
            *policy_service.EDITABLE,
            "custody_settlement_path",
            "can_request",
            "pending",
            "history",
        ]
        read_only_fields = fields

    def get_go_live_locked(self, policy) -> bool:
        from ledger.models import JournalEntry

        return JournalEntry.objects.exists()

    def get_can_request(self, policy) -> bool:
        user = self.context["user"]
        return Permission.SET_FINANCIAL_POLICY in authority.effective_permissions(user)

    def _changes(self):
        return PolicyChange.objects.select_related("requested_by", "decided_by").order_by("-id")

    @extend_schema_field(PolicyChangeSerializer(allow_null=True))
    def get_pending(self, policy):
        change = self._changes().filter(status=RequestStatus.PENDING_DEAN).first()
        return PolicyChangeSerializer(change).data if change else None

    @extend_schema_field(PolicyChangeSerializer(many=True))
    def get_history(self, policy):
        rows = self._changes().exclude(status=RequestStatus.PENDING_DEAN)[:20]
        return PolicyChangeSerializer(rows, many=True).data


class GoLiveSerializer(serializers.Serializer):
    go_live_date = serializers.DateField()


class PolicyChangeRequestSerializer(serializers.ModelSerializer):
    note = serializers.CharField(max_length=500, allow_blank=True, required=False, default="")
    reserve_cash_account = serializers.IntegerField(allow_null=True, required=False)
    budget_warning_threshold = serializers.DecimalField(
        max_digits=4, decimal_places=2, min_value=Decimal("0.01"), max_value=1, required=False
    )
    advance_max_months = serializers.IntegerField(
        min_value=1, max_value=120, allow_null=True, required=False
    )

    class Meta:
        model = FinancialPolicy
        fields = [*policy_service.EDITABLE, "note"]


def _policy_response(request, policy=None) -> Response:
    policy = policy or FinancialPolicy.load()
    return Response(FinancialPolicySerializer(policy, context={"user": request.user}).data)


class FinancialPolicyView(APIView):
    """جدول مالي: لا يراه ولا يكتبه مدير النظام (R31)."""

    financial = True
    permission_classes = [FinancialWrite]

    @extend_schema(operation_id="financial_policy_get", responses={200: FinancialPolicySerializer})
    def get(self, request):
        if authority.reading_role(request.user) not in OVERSIGHT_ROLES:
            raise AppError("PERMISSION_DENIED", "ليست لديك صلاحية لهذه الشاشة.", status_code=403)
        return _policy_response(request)

    @extend_schema(
        operation_id="financial_policy_set_go_live",
        request=GoLiveSerializer,
        responses={200: FinancialPolicySerializer, **ERRORS},
    )
    def put(self, request):
        """تاريخ بدء التشغيل، ومنه السنة المالية الأولى وفتراتها (القسم 19.1)."""
        from accounts import fiscal_service

        data = _valid(GoLiveSerializer, request)
        fiscal_service.set_go_live(request.user, data["go_live_date"], ip=audit.client_ip(request))
        return _policy_response(request)


class PolicyChangesView(APIView):
    financial = True
    permission_classes = [FinancialWrite]

    @extend_schema(
        operation_id="financial_policy_request_change",
        request=PolicyChangeRequestSerializer,
        responses={201: FinancialPolicySerializer, **ERRORS},
    )
    def post(self, request):
        data = PolicyChangeRequestSerializer(data=request.data, partial=True)
        data.is_valid(raise_exception=True)
        values = dict(data.validated_data)
        note = values.pop("note", "")
        policy_service.request_change(request.user, values, note=note, ip=audit.client_ip(request))
        response = _policy_response(request)
        response.status_code = 201
        return response


class PolicyChangeActionView(APIView):
    """confirm | reject: للعميد."""

    financial = True
    permission_classes = [FinancialWrite]

    @extend_schema(
        operation_id="financial_policy_change_action",
        request=NoteSerializer,
        responses={200: PolicyChangeSerializer, **ERRORS},
    )
    def post(self, request, pk: int, action: str):
        data = _valid(NoteSerializer, request)
        if action not in ("confirm", "reject"):
            raise AppError("NOT_FOUND", "المطلوب غير موجود.", status_code=404)
        change = policy_service.decide_change(
            request.user,
            pk,
            confirm=action == "confirm",
            note=data["note"],
            ip=audit.client_ip(request),
        )
        return Response(PolicyChangeSerializer(change).data)
