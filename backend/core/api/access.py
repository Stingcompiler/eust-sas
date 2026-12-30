"""المستخدمون، الأدوار، الصلاحيات، بيانات المؤسسة، ومعالج الإعداد لمدير النظام (القسمان 17 و19.1)."""

from django.db import transaction
from django.db.models import Count
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.generics import ListAPIView
from rest_framework.parsers import MultiPartParser
from rest_framework.response import Response
from rest_framework.views import APIView

from core import (
    access_service,
    audit,
    authority,
    delegation_service,
    policy_service,
    system_status,
    time,
    user_service,
)
from core.api.common import AttachmentRefSerializer, Cursor, NoteSerializer, PersonSerializer
from core.api.schemas import ErrorSerializer
from core.errors import AppError
from core.models import (
    Delegation,
    DelegationStatus,
    OcrProviderName,
    OrgSettings,
    PermissionGrant,
    PolicyChange,
    RequestStatus,
    RoleAssignment,
    User,
)
from core.roles import PERMISSION_ALLOWED_ROLES, SINGLE_ROLES, Permission, Role
from core.totp import has_confirmed_device
from custody.models import PathDecision
from ocr import providers

ERRORS = {400: ErrorSerializer, 403: ErrorSerializer, 404: ErrorSerializer, 409: ErrorSerializer}


def require_access_reader(user) -> None:
    """المستخدمون والأدوار والصلاحيات لمدير النظام وحده (17.1، السؤال 290).

    من يؤكد يقرأ طلبه في `ConfirmationsView`، ومن يراجع يقرأ سجل التدقيق.
    """
    if authority.reading_role(user) != Role.SYS_ADMIN:
        raise AppError("PERMISSION_DENIED", "ليست لديك صلاحية لهذه الشاشة.", status_code=403)


def require_admin(user) -> None:
    authority.require_role(user, Role.SYS_ADMIN)


def _valid(serializer_class, request) -> dict:
    data = serializer_class(data=request.data)
    data.is_valid(raise_exception=True)
    return data.validated_data


# ---------- القوائم الثابتة للنماذج ----------


class RoleOptionSerializer(serializers.Serializer):
    value = serializers.ChoiceField(choices=Role.choices)
    label = serializers.CharField()
    single = serializers.BooleanField()
    # يشغله أصيل، أو طلبه قائم. وكذلك لحساب نائبه.
    taken = serializers.BooleanField()
    deputy_taken = serializers.BooleanField()


class PermissionOptionSerializer(serializers.Serializer):
    value = serializers.ChoiceField(choices=Permission.choices)
    label = serializers.CharField()
    allowed_roles = serializers.ListField(child=serializers.ChoiceField(choices=Role.choices))
    # من لديه الصلاحية أو طلبها قائم له.
    held_by = serializers.ListField(child=serializers.IntegerField())


class AccessCatalogSerializer(serializers.Serializer):
    roles = RoleOptionSerializer(many=True)
    permissions = PermissionOptionSerializer(many=True)


class AccessCatalogView(APIView):
    @extend_schema(operation_id="access_catalog", responses={200: AccessCatalogSerializer})
    def get(self, request):
        require_access_reader(request.user)
        taken = access_service.taken_roles(deputy=False)
        deputy_taken = access_service.taken_roles(deputy=True)
        holders = access_service.permission_holders()
        return Response(
            {
                "roles": [
                    {
                        "value": r.value,
                        "label": r.label,
                        "single": r in SINGLE_ROLES,
                        "taken": r in taken,
                        "deputy_taken": r in deputy_taken,
                    }
                    for r in Role
                ],
                "permissions": [
                    {
                        "value": p.value,
                        "label": p.label,
                        "allowed_roles": sorted(PERMISSION_ALLOWED_ROLES[p]),
                        "held_by": holders.get(p, []),
                    }
                    for p in Permission
                ],
            }
        )


# ---------- المستخدمون ----------


class UserSerializer(serializers.ModelSerializer):
    role_label = serializers.CharField(source="get_role_display", allow_null=True)
    locked = serializers.SerializerMethodField()
    totp_enabled = serializers.SerializerMethodField()
    pending_role = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields = [
            "id",
            "username",
            "full_name",
            "role",
            "role_label",
            "is_active",
            "is_deputy",
            "must_change_password",
            "locked",
            "totp_enabled",
            "pending_role",
        ]
        read_only_fields = fields

    def get_locked(self, user) -> bool:
        return user.locked_until is not None and user.locked_until > time.now()

    def get_totp_enabled(self, user) -> bool:
        return has_confirmed_device(user)

    def get_pending_role(self, user) -> str | None:
        for assignment in user.role_assignments.all():
            if assignment.status == RequestStatus.PENDING_DEAN:
                return Role(assignment.role).label
        return None


class UserCreateSerializer(serializers.Serializer):
    username = serializers.RegexField(
        r"^[A-Za-z0-9._-]{3,150}$",
        error_messages={"invalid": "حروف لاتينية وأرقام ونقطة وشرطة، ثلاثة على الأقل."},
    )
    full_name = serializers.CharField(max_length=200)
    password = serializers.CharField(max_length=256, trim_whitespace=False)
    is_deputy = serializers.BooleanField(required=False, default=False)


class PasswordResetSerializer(serializers.Serializer):
    password = serializers.CharField(max_length=256, trim_whitespace=False)


class UsersView(ListAPIView):
    serializer_class = UserSerializer
    pagination_class = Cursor

    def get_queryset(self):
        require_access_reader(self.request.user)
        return User.objects.prefetch_related("role_assignments")

    @extend_schema(operation_id="users_list")
    def get(self, request, *args, **kwargs):
        return super().get(request, *args, **kwargs)

    @extend_schema(
        operation_id="users_create",
        request=UserCreateSerializer,
        responses={201: UserSerializer, **ERRORS},
    )
    def post(self, request):
        data = _valid(UserCreateSerializer, request)
        user = user_service.create_user(request.user, ip=audit.client_ip(request), **data)
        return Response(UserSerializer(user).data, status=201)


class UserActionView(APIView):
    """إجراء واحد على حساب: activate | deactivate | unlock | reset-totp."""

    @extend_schema(
        operation_id="users_action",
        request=None,
        responses={200: UserSerializer, **ERRORS},
    )
    def post(self, request, pk: int, action: str):
        ip = audit.client_ip(request)
        actor = request.user
        if action == "activate":
            user = user_service.set_active(actor, pk, True, ip=ip)
        elif action == "deactivate":
            user = user_service.set_active(actor, pk, False, ip=ip)
        elif action == "unlock":
            user = user_service.unlock(actor, pk, ip=ip)
        elif action == "reset-totp":
            user = user_service.reset_totp(actor, pk, ip=ip)
        else:
            raise AppError("NOT_FOUND", "المطلوب غير موجود.", status_code=404)
        return Response(UserSerializer(user).data)


class UserPasswordResetView(APIView):
    @extend_schema(
        operation_id="users_reset_password",
        request=PasswordResetSerializer,
        responses={200: UserSerializer, **ERRORS},
    )
    def post(self, request, pk: int):
        data = _valid(PasswordResetSerializer, request)
        user = user_service.reset_password(
            request.user, pk, data["password"], ip=audit.client_ip(request)
        )
        return Response(UserSerializer(user).data)


# ---------- بيانات المؤسسة ومعالج الإعداد ----------


class OrgSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=200)
    base_currency_label = serializers.CharField(max_length=40)
    # فارغ = تلقائي. ما لم يُضبط على الخادم يعمل بدله اليدوي.
    ocr_provider = serializers.ChoiceField(
        choices=OcrProviderName.choices, allow_blank=True, required=False
    )


class OcrOptionSerializer(serializers.Serializer):
    value = serializers.ChoiceField(choices=OcrProviderName.choices)
    label = serializers.CharField()
    configured = serializers.BooleanField()


class OrgDetailSerializer(OrgSerializer):
    logo = serializers.CharField(allow_blank=True)
    ocr_provider = serializers.ChoiceField(choices=OcrProviderName.choices, allow_blank=True)
    ocr_active = serializers.ChoiceField(choices=OcrProviderName.choices)
    ocr_options = OcrOptionSerializer(many=True)


def _org_detail(org: OrgSettings) -> dict:
    data = {
        "name": org.name,
        "base_currency_label": org.base_currency_label,
        "ocr_provider": org.ocr_provider,
        "logo": org.logo_url,
        "ocr_active": providers.active(),
        "ocr_options": providers.options(),
    }
    return OrgDetailSerializer(data).data


class OrgView(APIView):
    @extend_schema(operation_id="org_get", responses={200: OrgDetailSerializer})
    def get(self, request):
        require_admin(request.user)
        return Response(_org_detail(OrgSettings.load()))

    @extend_schema(
        operation_id="org_update",
        request=OrgSerializer,
        responses={200: OrgDetailSerializer, **ERRORS},
    )
    def put(self, request):
        data = _valid(OrgSerializer, request)
        org = user_service.update_org(request.user, ip=audit.client_ip(request), **data)
        return Response(_org_detail(org))


class LogoUploadSerializer(serializers.Serializer):
    file = serializers.FileField()


class OrgLogoView(APIView):
    """شعار المؤسسة: يرفعه مدير النظام ويستبدله ويزيله."""

    parser_classes = [MultiPartParser]

    @extend_schema(
        operation_id="org_logo_update",
        request={"multipart/form-data": LogoUploadSerializer},
        responses={200: OrgDetailSerializer, **ERRORS},
    )
    def post(self, request):
        require_admin(request.user)
        data = _valid(LogoUploadSerializer, request)
        org = user_service.set_logo(request.user, data["file"], ip=audit.client_ip(request))
        return Response(_org_detail(org))

    @extend_schema(
        operation_id="org_logo_remove", request=None, responses={200: OrgDetailSerializer, **ERRORS}
    )
    def delete(self, request):
        org = user_service.set_logo(request.user, None, ip=audit.client_ip(request))
        return Response(_org_detail(org))


class SetupStatusSerializer(serializers.Serializer):
    org_named = serializers.BooleanField()
    dean_created = serializers.BooleanField()
    users = serializers.IntegerField()
    roles_requested = serializers.IntegerField()
    roles_pending = serializers.IntegerField()
    roles_done = serializers.BooleanField()
    # الصلاحيات التي يحتاجها القسم المالي ولا تأتي مع الدور.
    permissions_missing = serializers.ListField(child=serializers.CharField())
    permissions_pending = serializers.IntegerField()
    permissions_done = serializers.BooleanField()


class SetupStatusView(APIView):
    """قسم مدير النظام من معالج الإعداد (القسم 19.1). كل خطوة تُتخطّى وتُكمل لاحقاً."""

    @extend_schema(operation_id="setup_status", responses={200: SetupStatusSerializer})
    def get(self, request):
        require_admin(request.user)
        return Response(SetupStatusSerializer(system_status.admin_setup()).data)


class FirstDeanSerializer(serializers.Serializer):
    username = UserCreateSerializer().fields["username"]
    full_name = serializers.CharField(max_length=200)
    password = serializers.CharField(max_length=256, trim_whitespace=False)
    attachment = serializers.IntegerField()


class FirstDeanView(APIView):
    """الإنشاء الأول للعميد: بقرار مرفق من مجلس الأمناء، ويسري دون تأكيد (D38)."""

    @extend_schema(
        operation_id="setup_first_dean",
        request=FirstDeanSerializer,
        responses={201: UserSerializer, **ERRORS},
    )
    def post(self, request):
        data = _valid(FirstDeanSerializer, request)
        ip = audit.client_ip(request)
        with transaction.atomic():
            require_admin(request.user)
            access_service.lock()
            if access_service.ever_had_dean():
                raise AppError(
                    "DEAN_EXISTS",
                    "للنظام عميد. تغييره استبدال بتأكيد الوكيل والمدير المالي.",
                    status_code=409,
                )
            user = user_service.create_user(
                request.user,
                username=data["username"],
                full_name=data["full_name"],
                password=data["password"],
                ip=ip,
            )
            access_service.request_role(
                request.user,
                user_id=user.pk,
                role=Role.DEAN,
                attachment_id=data["attachment"],
                note="الإنشاء الأول للعميد.",
                ip=ip,
            )
        user.refresh_from_db()
        return Response(UserSerializer(user).data, status=201)


# ---------- إسناد الأدوار ----------


class ConfirmationMarkSerializer(serializers.Serializer):
    role = serializers.ChoiceField(choices=Role.choices)
    user = serializers.CharField(source="user.full_name")
    confirmed_at = serializers.DateTimeField()


class RoleAssignmentSerializer(serializers.ModelSerializer):
    user = PersonSerializer()
    role_label = serializers.CharField(source="get_role_display")
    status_label = serializers.CharField(source="get_status_display")
    requested_by = serializers.CharField(source="requested_by.full_name")
    decided_by = serializers.CharField(source="decided_by.full_name", allow_null=True)
    attachment = AttachmentRefSerializer(allow_null=True)
    confirmations = ConfirmationMarkSerializer(many=True)
    dean_replacement = serializers.BooleanField(source="replaces_dean")

    class Meta:
        model = RoleAssignment
        fields = [
            "id",
            "user",
            "role",
            "role_label",
            "status",
            "status_label",
            "requested_by",
            "decided_by",
            "decided_at",
            "attachment",
            "note",
            "confirmations",
            "dean_replacement",
            "created_at",
        ]
        read_only_fields = fields


class RoleRequestSerializer(serializers.Serializer):
    user = serializers.IntegerField()
    role = serializers.ChoiceField(choices=Role.choices)
    attachment = serializers.IntegerField(required=False, allow_null=True, default=None)
    note = serializers.CharField(max_length=500, allow_blank=True, required=False, default="")


def _assignments():
    return RoleAssignment.objects.select_related(
        "user", "requested_by", "decided_by", "attachment"
    ).prefetch_related("confirmations__user")


class RoleAssignmentsView(ListAPIView):
    serializer_class = RoleAssignmentSerializer
    pagination_class = Cursor

    def get_queryset(self):
        require_access_reader(self.request.user)
        return _assignments()

    @extend_schema(operation_id="role_assignments_list")
    def get(self, request, *args, **kwargs):
        return super().get(request, *args, **kwargs)

    @extend_schema(
        operation_id="role_assignments_request",
        request=RoleRequestSerializer,
        responses={201: RoleAssignmentSerializer, **ERRORS},
    )
    def post(self, request):
        data = _valid(RoleRequestSerializer, request)
        assignment = access_service.request_role(
            request.user,
            user_id=data["user"],
            role=data["role"],
            attachment_id=data["attachment"],
            note=data["note"],
            ip=audit.client_ip(request),
        )
        return Response(
            RoleAssignmentSerializer(_assignments().get(pk=assignment.pk)).data, status=201
        )


class RoleAssignmentActionView(APIView):
    """confirm | reject | revoke. الخدمة تفحص من ينفّذ: العميد يؤكد، ومدير النظام يسحب."""

    @extend_schema(
        operation_id="role_assignments_action",
        request=NoteSerializer,
        responses={200: RoleAssignmentSerializer, **ERRORS},
    )
    def post(self, request, pk: int, action: str):
        data = _valid(NoteSerializer, request)
        ip = audit.client_ip(request)
        if action == "confirm":
            access_service.confirm_role(request.user, pk, ip=ip)
        elif action == "reject":
            access_service.reject_role(request.user, pk, note=data["note"], ip=ip)
        elif action == "revoke":
            access_service.revoke_role(request.user, pk, ip=ip)
        else:
            raise AppError("NOT_FOUND", "المطلوب غير موجود.", status_code=404)
        return Response(RoleAssignmentSerializer(_assignments().get(pk=pk)).data)


# ---------- منح الصلاحيات ----------


class PermissionGrantSerializer(serializers.ModelSerializer):
    user = PersonSerializer()
    permission_label = serializers.CharField(source="get_permission_display")
    status_label = serializers.CharField(source="get_status_display")
    requested_by = serializers.CharField(source="requested_by.full_name")
    decided_by = serializers.CharField(source="decided_by.full_name", allow_null=True)

    class Meta:
        model = PermissionGrant
        fields = [
            "id",
            "user",
            "permission",
            "permission_label",
            "status",
            "status_label",
            "requested_by",
            "decided_by",
            "decided_at",
            "note",
            "created_at",
        ]
        read_only_fields = fields


class PermissionRequestSerializer(serializers.Serializer):
    user = serializers.IntegerField()
    permission = serializers.ChoiceField(choices=Permission.choices)
    note = serializers.CharField(max_length=500, allow_blank=True, required=False, default="")


def _grants():
    return PermissionGrant.objects.select_related("user", "requested_by", "decided_by")


class PermissionGrantsView(ListAPIView):
    serializer_class = PermissionGrantSerializer
    pagination_class = Cursor

    def get_queryset(self):
        require_access_reader(self.request.user)
        return _grants()

    @extend_schema(operation_id="permission_grants_list")
    def get(self, request, *args, **kwargs):
        return super().get(request, *args, **kwargs)

    @extend_schema(
        operation_id="permission_grants_request",
        request=PermissionRequestSerializer,
        responses={201: PermissionGrantSerializer, **ERRORS},
    )
    def post(self, request):
        data = _valid(PermissionRequestSerializer, request)
        grant = access_service.request_permission(
            request.user,
            user_id=data["user"],
            permission=data["permission"],
            note=data["note"],
            ip=audit.client_ip(request),
        )
        return Response(PermissionGrantSerializer(_grants().get(pk=grant.pk)).data, status=201)


class PermissionGrantActionView(APIView):
    @extend_schema(
        operation_id="permission_grants_action",
        request=NoteSerializer,
        responses={200: PermissionGrantSerializer, **ERRORS},
    )
    def post(self, request, pk: int, action: str):
        data = _valid(NoteSerializer, request)
        ip = audit.client_ip(request)
        if action == "confirm":
            access_service.confirm_permission(request.user, pk, ip=ip)
        elif action == "reject":
            access_service.reject_permission(request.user, pk, note=data["note"], ip=ip)
        elif action == "revoke":
            access_service.revoke_permission(request.user, pk, ip=ip)
        else:
            raise AppError("NOT_FOUND", "المطلوب غير موجود.", status_code=404)
        return Response(PermissionGrantSerializer(_grants().get(pk=pk)).data)


# ---------- ما ينتظر تأكيدي ----------


CONFIRMATION_KINDS = [
    ("ROLE", "دور"),
    ("PERMISSION", "صلاحية"),
    ("DELEGATION", "إنابة"),
    ("BUDGET_ITEM", "بند موازنة"),
    ("POLICY", "السياسة المالية"),
    ("CUSTODY_PATH", "مسار تسوية العهدة"),
    # يُفتح في شاشة الهيكل بمبالغه، ولا يُبت فيه من هنا.
    ("SCALE_REQUEST", "الهيكل الراتبي"),
    ("PAY_REQUEST", "مرتبات أسماء"),
]


class ConfirmationItemSerializer(serializers.Serializer):
    kind = serializers.ChoiceField(choices=CONFIRMATION_KINDS)
    id = serializers.IntegerField()
    title = serializers.CharField()
    subject = serializers.CharField()
    detail = serializers.CharField()
    requested_by = serializers.CharField()
    created_at = serializers.DateTimeField()
    attachment = AttachmentRefSerializer(allow_null=True)
    # تأكيدي سُجّل وينتظر تأكيد المنصب الآخر (استبدال العميد).
    awaiting_other = serializers.BooleanField()


class ConfirmationsSerializer(serializers.Serializer):
    # سبب تعطل الإجراءات: إنابة سارية أو نائب خامل. فارغ حين يستطيع التأكيد.
    blocked_reason = serializers.CharField(allow_null=True)
    items = ConfirmationItemSerializer(many=True)


def _blocked_reason(user, cap) -> str | None:
    if cap.suspended_by is not None:
        return "توقيعك معطَّل خلال الإنابة المفعَّلة. أنهِ الإنابة ليعود توقيعك."
    if cap.role is None and user.is_deputy:
        return "حساب النائب لا ينفّذ إجراءً إلا ضمن إنابة مفعَّلة في تاريخ اليوم."
    return None


def _financial_requests() -> list[dict]:
    """تعديل قالب الموازنة وتغيير السياسة المالية: يؤكدهما العميد (القسم 17.1)."""
    from budgets.models import BudgetItemChange

    items = []
    changes = BudgetItemChange.objects.select_related("item", "section__chapter", "requested_by")
    for c in changes.filter(status=RequestStatus.PENDING_DEAN):
        code = f"{c.item.code} " if c.item else ""
        items.append(
            {
                "kind": "BUDGET_ITEM",
                "id": c.pk,
                "title": "قالب الموازنة",
                "subject": f"{c.get_action_display()}: {code}{c.name}",
                "detail": f"{c.section.chapter.name} — {c.section.name}",
                "requested_by": c.requested_by.full_name,
                "created_at": c.created_at,
                "attachment": None,
                "awaiting_other": False,
            }
        )
    for p in PolicyChange.objects.select_related("requested_by").filter(
        status=RequestStatus.PENDING_DEAN
    ):
        items.append(
            {
                "kind": "POLICY",
                "id": p.pk,
                "title": "السياسة المالية",
                "subject": "تغيير السياسة المالية",
                "detail": "، ".join(policy_service.describe(p)),
                "requested_by": p.requested_by.full_name,
                "created_at": p.created_at,
                "attachment": None,
                "awaiting_other": False,
            }
        )
    for d in PathDecision.objects.select_related("decided_by").filter(
        status=RequestStatus.PENDING_DEAN
    ):
        items.append(
            {
                "kind": "CUSTODY_PATH",
                "id": d.pk,
                "title": "مسار تسوية العهدة",
                "subject": d.get_chosen_path_display(),
                "detail": "للتسويات والاستعاضات التي تُرسل بعد تأكيدك."
                + (f" {d.note}" if d.note else ""),
                "requested_by": d.decided_by.full_name,
                "created_at": d.created_at,
                "attachment": None,
                "awaiting_other": False,
            }
        )
    return items


def _pay_requests() -> list[dict]:
    """ما أرسله معدّ الرواتب ويعتمده المدير المالي (R30): هيكل الدرجات، ثم مرتبات الأسماء."""
    from payroll.models import PayRequest, PayRequestStatus, ScaleDecision

    def item(kind: str, title: str, row, count: str) -> dict:
        return {
            "kind": kind,
            "id": row.pk,
            "title": title,
            "subject": f"قرار {row.decision_ref}",
            "detail": f"{count}. يسري من {row.effective_from:%m/%Y}.",
            "requested_by": row.created_by.full_name,
            "created_at": row.created_at,
            "attachment": row.attachment,
            "awaiting_other": False,
        }

    waiting = {"status": PayRequestStatus.PENDING}
    scales = ScaleDecision.objects.select_related("created_by", "attachment").annotate(
        grades=Count("lines__grade", distinct=True)
    )
    people = PayRequest.objects.select_related("created_by", "attachment").annotate(
        people=Count("lines__employee", distinct=True)
    )
    return [
        item("SCALE_REQUEST", "الهيكل الراتبي", row, f"عدد الدرجات: {row.grades}")
        for row in scales.filter(**waiting)
    ] + [
        item("PAY_REQUEST", "مرتبات أسماء", row, f"عدد الأسماء: {row.people}")
        for row in people.filter(**waiting)
    ]


class ConfirmationsView(APIView):
    """ما يقف عند منصبي اليوم. صندوق الوارد الكامل للسندات في المرحلة 4."""

    @extend_schema(operation_id="confirmations_list", responses={200: ConfirmationsSerializer})
    def get(self, request):
        user = request.user
        cap = authority.capacity(user)
        # الأصيل المعطَّل يرى ما ينتظر منصبه ولا ينفّذه.
        role = cap.role or (user.role if cap.suspended_by is not None else None)
        items: list[dict] = []
        if role == Role.DEAN:
            for a in _assignments().filter(status=RequestStatus.PENDING_DEAN):
                if access_service.is_dean_replacement(a):
                    continue
                items.append(
                    {
                        "kind": "ROLE",
                        "id": a.pk,
                        "title": "إسناد دور",
                        "subject": a.user.full_name,
                        "detail": f"{a.get_role_display()}{' (نائب)' if a.user.is_deputy else ''}",
                        "requested_by": a.requested_by.full_name,
                        "created_at": a.created_at,
                        "attachment": a.attachment,
                        "awaiting_other": False,
                    }
                )
            for g in _grants().filter(status=RequestStatus.PENDING_DEAN):
                items.append(
                    {
                        "kind": "PERMISSION",
                        "id": g.pk,
                        "title": "منح صلاحية",
                        "subject": g.user.full_name,
                        "detail": g.get_permission_display(),
                        "requested_by": g.requested_by.full_name,
                        "created_at": g.created_at,
                        "attachment": None,
                        "awaiting_other": False,
                    }
                )
            items.extend(_financial_requests())
        if role == Role.FINANCE_MANAGER:
            items.extend(_pay_requests())
        if role in access_service.DEAN_REPLACEMENT_CONFIRMERS:
            for a in _assignments().filter(status=RequestStatus.PENDING_DEAN, role=Role.DEAN):
                if not access_service.is_dean_replacement(a):
                    continue
                mine = any(c.role == role for c in a.confirmations.all())
                items.append(
                    {
                        "kind": "ROLE",
                        "id": a.pk,
                        "title": "استبدال العميد",
                        "subject": a.user.full_name,
                        "detail": "يسري بتأكيد الوكيل والمدير المالي معاً.",
                        "requested_by": a.requested_by.full_name,
                        "created_at": a.created_at,
                        "attachment": a.attachment,
                        "awaiting_other": mine,
                    }
                )
        if role in (Role.DEAN, Role.VICE_DEAN):
            pending = Delegation.objects.select_related(
                "principal", "deputy", "requested_by", "attachment"
            ).filter(status=DelegationStatus.REQUESTED)
            for d in pending:
                if delegation_service.confirmer_role(d) != role:
                    continue
                items.append(
                    {
                        "kind": "DELEGATION",
                        "id": d.pk,
                        "title": "إنابة",
                        "subject": d.principal.full_name,
                        "detail": f"ينيب {d.deputy.full_name}: {d.reason}",
                        "requested_by": d.requested_by.full_name,
                        "created_at": d.created_at,
                        "attachment": d.attachment,
                        "awaiting_other": False,
                    }
                )
        items.sort(key=lambda item: item["created_at"])
        return Response(
            ConfirmationsSerializer(
                {"blocked_reason": _blocked_reason(user, cap), "items": items}
            ).data
        )
