"""إدارة الحسابات وبيانات المؤسسة: نطاق مدير النظام (القسم 17.1). لا شيء مالي هنا."""

from django.contrib.auth import update_session_auth_hash
from django.contrib.auth.password_validation import validate_password
from django.contrib.sessions.models import Session
from django.core.exceptions import ValidationError
from django.db import transaction
from django_otp.plugins.otp_totp.models import TOTPDevice

from core import access_service, attachments, audit, authority, notify, push, time
from core.errors import AppError
from core.models import OrgSettings, User
from core.roles import Role


def _check_password(password: str, user: User, field: str = "password") -> None:
    try:
        validate_password(password, user)
    except ValidationError as error:
        raise AppError(
            "WEAK_PASSWORD",
            "كلمة المرور ضعيفة: 12 حرفاً على الأقل، تجمع حروفاً وأرقاماً، وليست شائعة.",
            fields={field: list(error.messages)},
        ) from error


def _end_sessions(user: User) -> None:
    """يُخرج الحساب من كل جلساته، وتتوقف إشعارات أجهزته. الجلسات قليلة (عشرات المستخدمين)، فالمرور عليها مقبول."""
    for session in Session.objects.filter(expire_date__gte=time.now()).iterator():
        if session.get_decoded().get("_auth_user_id") == str(user.pk):
            session.delete()
    push.forget(user)


def _user_state(user: User) -> dict:
    return {
        "username": user.username,
        "full_name": user.full_name,
        "is_active": user.is_active,
        "is_deputy": user.is_deputy,
        "role": user.role,
    }


def _target(user_id: int) -> User:
    user = User.objects.select_for_update().filter(pk=user_id).first()
    if user is None:
        raise AppError("NOT_FOUND", "المستخدم غير موجود.", status_code=404)
    return user


@transaction.atomic
def create_user(
    actor: User,
    *,
    username: str,
    full_name: str,
    password: str,
    is_deputy: bool = False,
    ip: str | None = None,
) -> User:
    """الحساب يُنشأ بلا دور. الدور يُطلب بعدها ولا يسري قبل تأكيد العميد (R32)."""
    authority.require_role(actor, Role.SYS_ADMIN)
    username = username.strip()
    if User.objects.filter(username__iexact=username).exists():
        raise AppError(
            "USERNAME_TAKEN",
            "اسم المستخدم مستعمل. اختر اسماً آخر.",
            fields={"username": ["مستعمل."]},
        )
    candidate = User(username=username, full_name=full_name.strip(), is_deputy=is_deputy)
    _check_password(password, candidate)
    candidate.set_password(password)
    candidate.must_change_password = True
    candidate.save()
    audit.record(
        action="USER_CREATED",
        object_type="User",
        object_id=candidate.pk,
        after=_user_state(candidate),
        user=actor,
        ip=ip,
    )
    return candidate


@transaction.atomic
def set_active(actor: User, user_id: int, active: bool, *, ip: str | None = None) -> User:
    authority.require_role(actor, Role.SYS_ADMIN)
    access_service.lock()
    user = _target(user_id)
    if user.is_active == active:
        return user
    before = _user_state(user)
    if not active:
        if user.pk == actor.pk:
            raise AppError("SELF_DEACTIVATE_FORBIDDEN", "لا تعطّل حسابك بنفسك.")
        if user.role == Role.DEAN and not user.is_deputy:
            raise AppError(
                "DEAN_REVOKE_FORBIDDEN",
                "حساب العميد لا يُعطَّل من هنا: يُستبدل بقرار مجلس الأمناء وتأكيد الوكيل "
                "والمدير المالي.",
            )
        had_role = user.role
        access_service.strip_access(user, actor, ip)
        user.is_active = False
        user.save(update_fields=["is_active"])
        _end_sessions(user)
        if had_role:
            notify.send_to_roles(
                [Role.DEAN],
                kind="USER_DEACTIVATED",
                title="عُطّل حساب وسُحب دوره",
                body=f"{user.full_name}: {Role(had_role).label}",
            )
    else:
        # يعود بلا دور: الدور يُطلب من جديد ويؤكده العميد.
        user.is_active = True
        user.failed_login_count = 0
        user.locked_until = None
        user.save(update_fields=["is_active", "failed_login_count", "locked_until"])
    audit.record(
        action="USER_ACTIVATED" if active else "USER_DEACTIVATED",
        object_type="User",
        object_id=user.pk,
        before=before,
        after=_user_state(user),
        user=actor,
        ip=ip,
    )
    return user


def _notify_sensitive_reset(user: User, title: str) -> None:
    """إعادة ضبط دخول حساب توقيع تفتح باب انتحاله، فيُشعَر صاحبه والعميد والمراجع الداخلي."""
    notify.send([user], kind="ACCOUNT_RESET", title=title, body="إن لم تطلب ذلك فأبلغ العميد.")
    notify.send_to_roles(
        [Role.DEAN, Role.INTERNAL_AUDITOR],
        kind="ACCOUNT_RESET",
        title=title,
        body=f"الحساب: {user.full_name}. نفّذه مدير النظام.",
    )


@transaction.atomic
def unlock(actor: User, user_id: int, *, ip: str | None = None) -> User:
    authority.require_role(actor, Role.SYS_ADMIN)
    user = _target(user_id)
    user.failed_login_count = 0
    user.locked_until = None
    user.save(update_fields=["failed_login_count", "locked_until"])
    audit.record(action="USER_UNLOCKED", object_type="User", object_id=user.pk, user=actor, ip=ip)
    return user


@transaction.atomic
def reset_password(actor: User, user_id: int, password: str, *, ip: str | None = None) -> User:
    authority.require_role(actor, Role.SYS_ADMIN)
    user = _target(user_id)
    if user.pk == actor.pk:
        raise AppError("SELF_RESET_FORBIDDEN", "غيّر كلمة مرورك من شاشة تغيير كلمة المرور.")
    _check_password(password, user)
    user.set_password(password)
    user.must_change_password = True
    user.failed_login_count = 0
    user.locked_until = None
    user.save(
        update_fields=["password", "must_change_password", "failed_login_count", "locked_until"]
    )
    _end_sessions(user)
    audit.record(action="PASSWORD_RESET", object_type="User", object_id=user.pk, user=actor, ip=ip)
    _notify_sensitive_reset(user, "أعيد ضبط كلمة مرور حساب")
    return user


@transaction.atomic
def reset_totp(actor: User, user_id: int, *, ip: str | None = None) -> User:
    authority.require_role(actor, Role.SYS_ADMIN)
    user = _target(user_id)
    if user.pk == actor.pk:
        raise AppError("SELF_RESET_FORBIDDEN", "اطلب إعادة ضبط التحقق من مدير نظام آخر.")
    TOTPDevice.objects.filter(user=user).delete()
    _end_sessions(user)
    audit.record(action="TOTP_RESET", object_type="User", object_id=user.pk, user=actor, ip=ip)
    _notify_sensitive_reset(user, "أعيد ضبط التحقق بخطوتين لحساب")
    return user


def change_own_password(request, current: str, new: str) -> None:
    user = request.user
    if not user.check_password(current):
        raise AppError(
            "INVALID_CREDENTIALS",
            "كلمة المرور الحالية غير صحيحة.",
            fields={"current_password": ["غير صحيحة."]},
        )
    if current == new:
        raise AppError(
            "WEAK_PASSWORD",
            "اختر كلمة مرور تختلف عن الحالية.",
            fields={"new_password": ["مطابقة للحالية."]},
        )
    _check_password(new, user, "new_password")
    with transaction.atomic():
        user.set_password(new)
        user.must_change_password = False
        user.save(update_fields=["password", "must_change_password"])
        audit.record(
            action="PASSWORD_CHANGED",
            object_type="User",
            object_id=user.pk,
            user=user,
            ip=audit.client_ip(request),
        )
    update_session_auth_hash(request, user)


def _org_values(org: OrgSettings) -> dict:
    return {
        "name": org.name,
        "base_currency_label": org.base_currency_label,
        "ocr_provider": org.ocr_provider,
    }


# الشاشة تصغّره قبل رفعه، وهو يُحمَّل مع كل فتح للنظام.
MAX_LOGO_BYTES = 1024 * 1024


@transaction.atomic
def set_logo(actor: User, upload, *, ip: str | None = None) -> OrgSettings:
    """شعار المؤسسة (D8). `upload` فارغ = إزالته. الملف السابق يبقى في مخزن المرفقات."""
    authority.require_role(actor, Role.SYS_ADMIN)
    OrgSettings.load()
    org = OrgSettings.objects.select_for_update().get(pk=1)
    sha = ""
    if upload is not None:
        if upload.size > MAX_LOGO_BYTES:
            raise AppError(
                "LOGO_TOO_LARGE",
                "ملف الشعار أكبر من ميغابايت واحد. صغّر الصورة ثم ارفعها.",
                fields={"file": ["الملف أكبر من الحد."]},
            )
        head = upload.read(16)
        upload.seek(0)
        if attachments.image_type(head) is None:
            raise AppError(
                "LOGO_TYPE_NOT_ALLOWED",
                "الشعار صورة PNG أو JPEG.",
                fields={"file": ["نوع غير مقبول."]},
            )
        attachment = attachments.store(actor, upload, ip=ip)
        attachments.link(attachment, org)
        sha = attachment.sha256
    if sha == org.logo:
        return org
    before, org.logo = org.logo, sha
    org.save(update_fields=["logo"])
    audit.record(
        action="ORG_LOGO_UPDATED" if sha else "ORG_LOGO_REMOVED",
        object_type="OrgSettings",
        object_id=org.pk,
        before={"logo": before},
        after={"logo": sha},
        user=actor,
        ip=ip,
    )
    return org


@transaction.atomic
def update_org(
    actor: User,
    *,
    name: str,
    base_currency_label: str,
    ocr_provider: str | None = None,
    ip: str | None = None,
) -> OrgSettings:
    """`ocr_provider` فارغ نصاً = تلقائي، وغيابه = كما هو."""
    authority.require_role(actor, Role.SYS_ADMIN)
    OrgSettings.load()
    org = OrgSettings.objects.select_for_update().get(pk=1)
    before = _org_values(org)
    org.name = name.strip()
    org.base_currency_label = base_currency_label.strip()
    if ocr_provider is not None:
        org.ocr_provider = ocr_provider
    org.save(update_fields=["name", "base_currency_label", "ocr_provider"])
    audit.record(
        action="ORG_UPDATED",
        object_type="OrgSettings",
        object_id=org.pk,
        before=before,
        after=_org_values(org),
        user=actor,
        ip=ip,
    )
    return org


@transaction.atomic
def bootstrap_admin(*, username: str, full_name: str, password: str) -> User:
    """أول مدير نظام، من سطر الأوامر على الخادم وحده، ومرة واحدة."""
    from core.models import RequestStatus, RoleAssignment

    access_service.lock()
    if User.objects.filter(role=Role.SYS_ADMIN, is_active=True).exists():
        raise AppError("ADMIN_EXISTS", "للنظام مدير نشط. الحسابات الأخرى تُنشأ من الواجهة.")
    user = User(username=username.strip(), full_name=full_name.strip(), role=Role.SYS_ADMIN)
    _check_password(password, user)
    user.set_password(password)
    user.must_change_password = True
    user.save()
    assignment = RoleAssignment.objects.create(
        user=user,
        role=Role.SYS_ADMIN,
        status=RequestStatus.ACTIVE,
        requested_by=user,
        decided_at=time.now(),
        note="أول مدير نظام، من سطر الأوامر.",
    )
    audit.record(
        action="ADMIN_BOOTSTRAPPED",
        object_type="RoleAssignment",
        object_id=assignment.pk,
        after={"user": user.pk, "role": Role.SYS_ADMIN},
    )
    return user
