"""بيانات الاختبار تُبنى عبر الخدمات والنماذج، لا بتعديل مباشر في قاعدة البيانات."""

import calendar
import datetime
from decimal import Decimal

import factory
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client
from django_otp.plugins.otp_totp.models import TOTPDevice

from accounts.models import (
    Account,
    AccountKind,
    AccountType,
    FiscalYear,
    NormalBalance,
    Period,
)
from core import time
from core.models import PermissionGrant, RequestStatus, RoleAssignment, User
from ledger import services
from ledger.services import Line

PASSWORD = "Strong-pass-2468"
PDF_BYTES = b"%PDF-1.4\n%test attachment\n"


class UserFactory(factory.django.DjangoModelFactory):
    class Meta:
        model = User
        skip_postgeneration_save = True

    username = factory.Sequence(lambda n: f"user{n}")
    full_name = factory.Sequence(lambda n: f"مستخدم {n}")
    role = None

    @factory.post_generation
    def password(self, create, extracted, **kwargs):
        self.set_password(extracted or PASSWORD)
        if create:
            self.save(update_fields=["password"])

    @factory.post_generation
    def assignment(self, create, extracted, **kwargs):
        # مستخدم بدور قائم له إسناد ACTIVE، كما تتركه الخدمة بعد تأكيد العميد.
        if create and self.role:
            RoleAssignment.objects.create(
                user=self,
                role=self.role,
                status=RequestStatus.ACTIVE,
                requested_by=self,
                decided_at=time.now(),
            )


def client_for(user: User) -> Client:
    """عميل بدخول مكتمل: كلمة المرور والتحقق بخطوتين."""
    client = Client()
    client.force_login(user)
    device, _ = TOTPDevice.objects.get_or_create(
        user=user, name="default", defaults={"confirmed": True}
    )
    session = client.session
    session["otp_device_id"] = device.persistent_id
    session["last_activity"] = time.now().timestamp()
    session.save()
    return client


def post(client: Client, url: str, body: dict | None = None):
    return client.post(url, body or {}, content_type="application/json")


def pdf(name: str = "decision.pdf", content: bytes = PDF_BYTES) -> SimpleUploadedFile:
    return SimpleUploadedFile(name, content, content_type="application/pdf")


def upload(client: Client, content: bytes = PDF_BYTES, name: str = "decision.pdf") -> int:
    response = client.post("/api/attachments/", {"file": pdf(name, content)})
    assert response.status_code == 201, response.content
    return response.json()["id"]


def grant(user: User, permission: str) -> PermissionGrant:
    """صلاحية مؤكدة كما تتركها الخدمة بعد تأكيد العميد."""
    return PermissionGrant.objects.create(
        user=user,
        permission=permission,
        status=RequestStatus.ACTIVE,
        requested_by=user,
        decided_at=time.now(),
    )


def account(code: str) -> Account:
    return Account.objects.get(code=code)


def line(code_or_account, debit=0, credit=0, **extra) -> Line:
    """سطر قيد من رمز الحساب أو الحساب نفسه. المبلغ نص أو عدد صحيح، لا float."""
    target = code_or_account if isinstance(code_or_account, Account) else account(code_or_account)
    return Line(account=target, debit=Decimal(str(debit)), credit=Decimal(str(credit)), **extra)


def entry(by: User, lines, *, date=None, source="JOURNAL", description="قيد اختبار", **options):
    """قيد عبر post_entry()، المدخل الوحيد. السطر `Line` أو (حساب أو رمزه، مدين، دائن)."""
    rows = [item if isinstance(item, Line) else line(*item) for item in lines]
    return services.post_entry(
        date=date or time.today(),
        description=description,
        source=source,
        lines=rows,
        posted_by=by,
        **options,
    )


def plain_accounts() -> list[Account]:
    """حسابات ترحيل نشطة لا يلزمها مستفيد ولا عملة ولا هي للمرتبات وحدها.

    حساب الاحتياطي 31103 خارجها: لا يتحرك إلا بقيود الاحتياط، ورصيده يطابق متاحه (I4).
    وحسابات الأصول الثابتة كذلك: رصيدها يطابق بطاقاتها (I7)، والقيد المباشر بلا بطاقات.
    """
    return list(
        Account.objects.filter(
            is_postable=True, is_active=True, requires_payee=False, currency="", payroll_only=False
        )
        .exclude(code="31103")
        .exclude(kind=AccountKind.FIXED_ASSET)
        .order_by("code")
    )


def minimal_books(alias: str, year: int) -> tuple[User, Period, Account]:
    """أقل ما يلزم لإدخال قيد خام على اتصال بعينه: مستخدم، وسنة بفترة يناير، وحساب ترحيل.

    لاختبارات الحماية التي تكتب من اتصال المالك، فلا ترى ما زرعه اتصال التشغيل في معاملته.
    """
    user = User.objects.using(alias).create(username=f"books-{alias}", full_name="دفاتر الاختبار")
    fiscal_year = FiscalYear.objects.using(alias).create(
        year=year, start_date=datetime.date(year, 1, 1), end_date=datetime.date(year, 12, 31)
    )
    period = Period.objects.using(alias).create(
        fiscal_year=fiscal_year,
        month=1,
        start_date=datetime.date(year, 1, 1),
        end_date=datetime.date(year, 1, calendar.monthrange(year, 1)[1]),
    )
    parent = None
    for level, code in enumerate(("9", "99", "999", "99901"), start=1):
        parent = Account.objects.using(alias).create(
            code=code,
            name=f"حساب اختبار {code}",
            parent=parent,
            level=level,
            type=AccountType.ASSET,
            normal_balance=NormalBalance.DEBIT,
            is_postable=level == 4,
        )
    return user, period, parent
