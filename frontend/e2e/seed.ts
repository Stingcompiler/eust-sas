/** تجهيز بيانات الاختبار من الخلفية نفسها: بنماذجها وخدماتها، لا بتعديل مباشر في القاعدة. */
import { execFileSync } from "node:child_process"
import { join } from "node:path"

export function runPython(script: string, env: Record<string, string> = {}): string {
  return execFileSync("uv", ["run", "python", "manage.py", "shell", "-c", script], {
    cwd: join(import.meta.dirname, "..", "..", "backend"),
    env: { ...process.env, ...env },
    encoding: "utf8",
    stdio: ["ignore", "pipe", "inherit"],
  })
}

/**
 * بعد أن أنشأ معالج الإعداد العميد: يُجهَّز دخوله (كلمة المرور وجهاز التحقق)، ويُضاف أصحاب المناصب
 * اللازمون لاختبارات الإنابة وحدود الاطلاع، كما يتركهم تأكيد العميد.
 */
const STAFF = `
import os
from django.contrib.contenttypes.models import ContentType
from django.core.files.uploadedfile import SimpleUploadedFile
from django_otp.plugins.otp_totp.models import TOTPDevice
from core import access_service, attachments, policy_service, time
from core.models import RequestStatus, RoleAssignment, User
from core.roles import Role
from ledger.models import JournalEntry

password, key = os.environ["E2E_PASSWORD"], os.environ["E2E_TOTP_KEY"]
admin = User.objects.get(username="e2e_sysadmin")
dean = User.objects.get(username="e2e_dean")
dean.set_password(password)
dean.must_change_password = False
dean.save()
TOTPDevice.objects.create(user=dean, name="default", confirmed=True, key=key)

people = {}
for username, role, name, deputy in [
    ("e2e_fm", Role.FINANCE_MANAGER, "المدير المالي للاختبار", False),
    ("e2e_fm_deputy", Role.FINANCE_MANAGER, "نائب المدير المالي", True),
    ("e2e_clerk", Role.EXPENSE_CLERK, "موظف المصروفات للاختبار", False),
]:
    user = User(username=username, full_name=name, is_deputy=deputy)
    user.set_password(password)
    user.save()
    TOTPDevice.objects.create(user=user, name="default", confirmed=True, key=key)
    assignment = access_service.request_role(admin, user_id=user.pk, role=role)
    access_service.confirm_role(dean, assignment.pk)
    people[username] = User.objects.get(pk=user.pk)

# حدث مالي في سجل التدقيق، ومرفق مربوط بجدول مالي.
policy_service.set_go_live_date(people["e2e_fm"], time.today())
upload = SimpleUploadedFile("invoice.pdf", b"%PDF-1.4 e2e", content_type="application/pdf")
attachment = attachments.store(people["e2e_clerk"], upload)
attachment.content_type = ContentType.objects.get_for_model(JournalEntry)
attachment.object_id = 1
attachment.save()
print(attachment.pk)
`

export function seedStaff(): { financialAttachment: number } {
  const output = runPython(STAFF).trim().split("\n")
  return { financialAttachment: Number.parseInt(output[output.length - 1] ?? "", 10) }
}

/**
 * بداية المرحلة 2: الشجرة والقالب مزروعان كما في تركيب جديد، ولا سنة ولا تاريخ بدء.
 * المدير المالي يحمل الصلاحيتين بطلب مدير النظام وتأكيد العميد.
 */
const FINANCE = `
from django.core.management import call_command
from accounts.models import FiscalYear, Period
from core import access_service
from core.models import FinancialPolicy, User
from core.roles import Permission

call_command("seed_deduction_rules")
call_command("seed_payroll_components")
Period.objects.all().delete()
FiscalYear.objects.all().delete()
FinancialPolicy.objects.update(go_live_date=None)
admin, dean = User.objects.get(username="e2e_sysadmin"), User.objects.get(username="e2e_dean")
fm = User.objects.get(username="e2e_fm")
for permission in (Permission.MANAGE_CHART, Permission.SET_FINANCIAL_POLICY):
    grant = access_service.request_permission(admin, user_id=fm.pk, permission=permission)
    access_service.confirm_permission(dean, grant.pk)
`

export function seedFinance(): void {
  runPython(FINANCE)
}

/**
 * بداية المرحلة 4: بقية أصحاب المناصب في مسار السند ومحاسب الإيرادات، كما يتركهم تأكيد العميد.
 * ومعهم موازنة السنة معتمدة بسقوف واسعة واحتياط صفر: لا سند يُحجز أو يُصرف بلا موازنة (R45).
 */
const ROUTE = `
import os
from decimal import Decimal
from django.core.files.uploadedfile import SimpleUploadedFile
from django_otp.plugins.otp_totp.models import TOTPDevice
from budgets import budget_service
from budgets.models import Budget, BudgetItem
from core import access_service, attachments, time
from core.models import User
from core.roles import Role

password, key = os.environ["E2E_PASSWORD"], os.environ["E2E_TOTP_KEY"]
admin, dean = User.objects.get(username="e2e_sysadmin"), User.objects.get(username="e2e_dean")
for username, role, name in [
    ("e2e_vice", Role.VICE_DEAN, "الوكيل للاختبار"),
    ("e2e_auditor", Role.INTERNAL_AUDITOR, "المراجع الداخلي للاختبار"),
    ("e2e_treasurer", Role.TREASURER, "أمين الخزينة للاختبار"),
    ("e2e_revenue", Role.REVENUE_CLERK, "محاسب الإيرادات للاختبار"),
    ("e2e_payclerk", Role.PAYROLL_CLERK, "معدّ الرواتب للاختبار"),
]:
    # يُعاد التجهيز بعد فشل اختبار، فلا يُنشأ الحساب مرتين.
    if User.objects.filter(username=username).exists():
        continue
    user = User(username=username, full_name=name)
    user.set_password(password)
    user.save()
    TOTPDevice.objects.create(user=user, name="default", confirmed=True, key=key)
    assignment = access_service.request_role(admin, user_id=user.pk, role=role)
    access_service.confirm_role(dean, assignment.pk)

# الوكيل يُدخل الموازنة بوثيقتها والعميد يؤكدها، بالخدمات نفسها.
year = time.today().year
if not Budget.objects.filter(fiscal_year__year=year).exists():
    vice = User.objects.get(username="e2e_vice")
    budget_service.create_budget(vice, year)
    upload = SimpleUploadedFile("budget.pdf", b"%PDF-1.4 e2e budget", content_type="application/pdf")
    lines = [
        {"item": item.pk, "ceiling": Decimal("0") if item.is_reserve else Decimal("900000000")}
        for item in BudgetItem.objects.filter(is_active=True)
    ]
    budget_service.save_budget(vice, year, lines=lines, document_id=attachments.store(vice, upload).pk)
    budget_service.submit_budget(vice, year)
    budget_service.decide_budget(dean, year, confirm=True)
`

export function seedRoute(): void {
  runPython(ROUTE)
}

/** سند صرف أعدّه موظف المصروفات وأرسله، ووقّعت عليه أول `signatures` محطات بعده. */
const VOUCHER = `
import json, os
from decimal import Decimal
from django.core.files.uploadedfile import SimpleUploadedFile
from accounts.models import Account, Payee
from core import attachments
from core.models import User
from core.text import normalize_arabic
from vouchers import services
from vouchers.models import VoucherType

who = {u.username: u for u in User.objects.all()}
clerk = who["e2e_clerk"]
signers = ["e2e_vice", "e2e_dean", "e2e_vice", "e2e_fm", "e2e_auditor"]
code = lambda value: Account.objects.get(code=value).pk

def payee(name):
    if not name:
        return None
    found = Payee.objects.filter(name=name).first()
    return (found or Payee.objects.create(name=name, search_name=normalize_arabic(name), kind="PART_TIME")).pk

ids = []
for text in json.loads(os.environ["E2E_VOUCHERS"]):
    voucher = services.create_voucher(clerk, {
        "type": VoucherType.PAYMENT,
        "description": text,
        "cash_account": code("11104"),
        "payment_method": "CHEQUE",
        "lines": [
            {
                "account": code(line["account"]),
                "amount": Decimal(line["amount"]),
                "payee": payee(line.get("payee")),
            }
            for line in json.loads(os.environ["E2E_LINES"])
        ],
    })
    upload = SimpleUploadedFile("invoice.pdf", b"%PDF-1.4 e2e " + text.encode(), content_type="application/pdf")
    services.add_attachment(clerk, voucher.pk, attachments.store(clerk, upload).pk)
    if os.environ["E2E_SUBMIT"] == "1":
        voucher = services.submit(clerk, voucher.pk)
        for name in signers[: int(os.environ["E2E_SIGNATURES"])]:
            voucher = services.approve(who[name], voucher.pk, version=voucher.version)
    ids.append(voucher.pk)
print(json.dumps(ids))
`

export type SeedLine = { account: string; amount: string; payee?: string }

const PURCHASE_LINE: SeedLine = { account: "54202", amount: "125000" }

export function seedVouchers(
  descriptions: string[],
  {
    signatures = 0,
    submit = true,
    lines = [PURCHASE_LINE],
  }: { signatures?: number; submit?: boolean; lines?: SeedLine[] } = {}
): number[] {
  const output = runPython(VOUCHER, {
    E2E_VOUCHERS: JSON.stringify(descriptions),
    E2E_SIGNATURES: String(signatures),
    E2E_SUBMIT: submit ? "1" : "0",
    E2E_LINES: JSON.stringify(lines),
  })
  return JSON.parse(output.trim().split("\n").at(-1) ?? "[]") as number[]
}

/** خطوات السند في القاعدة، ليُثبت أن الإجراء نُفِّذ مرة واحدة. */
export function stepsOf(id: number): string[] {
  const output = runPython(
    `
import os
from vouchers.models import Voucher
print("|".join(Voucher.objects.get(pk=int(os.environ["E2E_ID"])).steps.order_by("id").values_list("station", flat=True)))
`,
    { E2E_ID: String(id) }
  )
  return (output.trim().split("\n").at(-1) ?? "").split("|")
}

/** موافقة من جلسة أخرى، ليتغير السند بعد أن قرأته الشاشة. */
export function approveElsewhere(username: string, id: number): void {
  runPython(
    `
import os
from core.models import User
from vouchers import services
from vouchers.models import Voucher
voucher = Voucher.objects.get(pk=int(os.environ["E2E_ID"]))
services.approve(User.objects.get(username=os.environ["E2E_USER"]), voucher.pk, version=voucher.version)
`,
    { E2E_ID: String(id), E2E_USER: username }
  )
}

/** بداية المرحلة 5: المدير المالي يحمل صلاحية ضبط القواعد بطلب مدير النظام وتأكيد العميد. */
export function seedDeductions(): void {
  runPython(`
from core import access_service, authority
from core.models import User
from core.roles import Permission

fm = User.objects.get(username="e2e_fm")
if Permission.SET_DEDUCTION_RULES not in authority.effective_permissions(fm):
    grant = access_service.request_permission(
        User.objects.get(username="e2e_sysadmin"), user_id=fm.pk, permission=Permission.SET_DEDUCTION_RULES
    )
    access_service.confirm_permission(User.objects.get(username="e2e_dean"), grant.pk)
`)
}

/** أمين الخزينة يحاول الصرف في اليوم التالي، حين تسري النسخة الجديدة. يعيد حالة السند بعدها. */
export function payTomorrow(id: number): string {
  const output = runPython(
    `
import datetime, os
from core import time
from core.models import User
from vouchers import services
from vouchers.models import Voucher

tomorrow = time.today() + datetime.timedelta(days=1)
time.today = lambda: tomorrow
voucher = Voucher.objects.get(pk=int(os.environ["E2E_ID"]))
paid = services.pay(User.objects.get(username="e2e_treasurer"), voucher.pk, version=voucher.version)
print(f"{paid.status}|{paid.current_station}|{paid.version}")
`,
    { E2E_ID: String(id) }
  )
  return output.trim().split("\n").at(-1) ?? ""
}

/** نسخة من قاعدة بمبلغ مقطوع تسري غداً، إن لم تكن لها نسخة قادمة. */
export function reviseTomorrow(code: string, amount: string): void {
  runPython(
    `
import datetime, os
from decimal import Decimal
from core import time
from core.models import User
from deductions import rule_service
from deductions.models import DeductionRule

last = DeductionRule.objects.get(code=os.environ["E2E_RULE"], effective_to=None)
tomorrow = time.today() + datetime.timedelta(days=1)
if last.effective_from is None or last.effective_from < tomorrow:
    rule_service.revise(
        User.objects.get(username="e2e_fm"),
        last.code,
        based_on=last.pk,
        effective_from=tomorrow,
        is_active=True,
        amount=Decimal(os.environ["E2E_AMOUNT"]),
    )
`,
    { E2E_RULE: code, E2E_AMOUNT: amount }
  )
}

/** سنة قادمة مفتوحة بلا موازنة، بخدمة السنوات نفسها. */
export function seedNextYear(): void {
  runPython(`
from accounts import fiscal_service
from accounts.models import FiscalYear
from core import time
from core.models import User

if not FiscalYear.objects.filter(year=time.today().year + 1).exists():
    fiscal_service.create_next_year(User.objects.get(username="e2e_fm"))
`)
}

/** الموظف هاشم الأمين بدرجته، سجّله معدّ الرواتب. ومع `structure` مرتبه معتمد من المدير المالي: 40,000. */
export function seedEmployee({ structure = false } = {}): void {
  runPython(
    `
import os
from decimal import Decimal
from django.core.files.uploadedfile import SimpleUploadedFile
from core import attachments, time
from core.models import User
from payroll import grades, pay_requests, scale, staff
from payroll.models import Employee, Grade, SalaryComponent, StructureLine

who = {u.username: u for u in User.objects.all()}
clerk = who["e2e_payclerk"]

def decision(ref):
    upload = SimpleUploadedFile("decision.pdf", b"%PDF-1.4 e2e " + ref.encode(), content_type="application/pdf")
    return {
        "effective_from": time.today().replace(day=1),
        "decision_ref": ref,
        "attachment_id": attachments.store(clerk, upload).pk,
    }

grade = Grade.objects.filter(name="السابعة").first()
if grade is None:
    grade = grades.save_grade(clerk, category="STAFF", name="السابعة", position=7)
    basic = SalaryComponent.objects.get(code="BASIC").pk
    request = scale.submit(
        clerk,
        grades=[{"grade": grade.pk, "component": basic, "amount": Decimal("40000")}],
        seen=scale.version(allowances=False),
        **decision("هـ/0"),
    )
    scale.approve(who["e2e_fm"], request.pk)
hashim = Employee.objects.filter(staff_no="E2E-1").first() or staff.create_employee(
    clerk,
    staff_no="E2E-1",
    name="هاشم الأمين",
    category="STAFF",
    grade=grade.pk,
    hire_date=time.today().replace(month=1, day=1),
)
if os.environ["E2E_STRUCTURE"] == "1" and not StructureLine.objects.filter(employee=hashim).exists():
    request = pay_requests.submit(clerk, employees=[hashim.pk], **decision("ق/1"))
    pay_requests.approve(who["e2e_fm"], request.pk)
`,
    { E2E_STRUCTURE: structure ? "1" : "0" }
  )
}

/** يوقّع السند من جلسات أخرى حتى يصل إلى المحطة المطلوبة. */
export function approveUntil(id: number, station: string): void {
  runPython(
    `
import os
from core.models import User
from vouchers import services
from vouchers.models import Voucher

signer = {
    "VICE_DEAN_1": "e2e_vice", "DEAN": "e2e_dean", "VICE_DEAN_2": "e2e_vice",
    "FINANCE_MANAGER": "e2e_fm", "INTERNAL_AUDITOR": "e2e_auditor",
}
voucher = Voucher.objects.get(pk=int(os.environ["E2E_ID"]))
while voucher.current_station != os.environ["E2E_STATION"]:
    who = User.objects.get(username=signer[voucher.current_station])
    voucher = services.approve(who, voucher.pk, version=voucher.version)
`,
    { E2E_ID: String(id), E2E_STATION: station }
  )
}

/** طريقة صرف العمل الإضافي في السياسة المالية (القسم 10.2). */
export function setOvertimeMode(mode: "IN_PAYROLL" | "SEPARATE_VOUCHER"): void {
  runPython(
    `
import os
from core.models import FinancialPolicy
FinancialPolicy.objects.update(overtime_mode=os.environ["E2E_MODE"])
`,
    { E2E_MODE: mode }
  )
}

/** بداية المرحلة 8: المدير المالي يحمل صلاحية حدود العهد، وفي السجل موظف يصير أمين عهدة. */
export function seedCustody(): void {
  runPython(`
from accounts.models import Payee
from core import access_service, authority
from core.models import User
from core.roles import Permission

fm = User.objects.get(username="e2e_fm")
if Permission.MANAGE_CUSTODY_LIMITS not in authority.effective_permissions(fm):
    grant = access_service.request_permission(
        User.objects.get(username="e2e_sysadmin"), user_id=fm.pk, permission=Permission.MANAGE_CUSTODY_LIMITS
    )
    access_service.confirm_permission(User.objects.get(username="e2e_dean"), grant.pk)
if not Payee.objects.filter(name="عبدالله الطاهر").exists():
    Payee.objects.create(
        name="عبدالله الطاهر", search_name="عبدالله الطاهر", kind="STAFF", staff_no="E2E-8"
    )
`)
}

/** يُصرف السند من أمين الخزينة، بعد محطاته كلها. */
export function payAll(ids: number[]): void {
  runPython(
    `
import json, os
from core.models import User
from vouchers import services
from vouchers.models import Voucher

for pk in json.loads(os.environ["E2E_IDS"]):
    voucher = Voucher.objects.get(pk=pk)
    services.pay(User.objects.get(username="e2e_treasurer"), pk, version=voucher.version)
`,
    { E2E_IDS: JSON.stringify(ids) }
  )
}

/** يؤكد السند صاحب آخر محطة فيه (القبض والعمولة والقيد)، من جلسة أخرى. */
export function confirmElsewhere(id: number): void {
  runPython(
    `
import os
from core.models import User
from vouchers import services
from vouchers.models import Voucher

signer = {
    "VICE_DEAN_1": "e2e_vice", "DEAN": "e2e_dean", "VICE_DEAN_2": "e2e_vice",
    "FINANCE_MANAGER": "e2e_fm", "INTERNAL_AUDITOR": "e2e_auditor", "TREASURER": "e2e_treasurer",
}
voucher = Voucher.objects.get(pk=int(os.environ["E2E_ID"]))
services.confirm(User.objects.get(username=signer[voucher.current_station]), voucher.pk, version=voucher.version)
`,
    { E2E_ID: String(id) }
  )
}

/**
 * بداية المرحلة 9: إيداع في بنك 11104 في آخر الشهر المنتهي، فيصير شهراً مطلوب المطابقة.
 * يعيد الشهر وسنته كما تعرضهما الشاشة.
 */
export function seedBankMonth(
  amount: string,
  description = "رسوم دراسية مودعة"
): { month: number; year: number } {
  const output = runPython(
    `
import datetime, json, os
from decimal import Decimal
from django.core.files.uploadedfile import SimpleUploadedFile
from accounts.models import Account
from core import attachments, time
from core.models import User
from vouchers import services
from vouchers.models import Voucher, VoucherType

last = time.today().replace(day=1) - datetime.timedelta(days=1)
code = lambda value: Account.objects.get(code=value).pk
revenue, fm = User.objects.get(username="e2e_revenue"), User.objects.get(username="e2e_fm")
description = os.environ["E2E_DESCRIPTION"]
# يُعاد التجهيز بعد فشل اختبار، فلا يُودَع المبلغ مرتين.
if not Voucher.objects.filter(description=description).exists():
    voucher = services.create_voucher(revenue, {
        "type": VoucherType.RECEIPT, "description": description, "cash_account": code("11104"),
        "payment_method": "TRANSFER", "effective_date": last,
        "lines": [{"account": code("41101"), "amount": Decimal(os.environ["E2E_AMOUNT"])}],
    })
    content = f"%PDF-1.4 e2e deposit {description}".encode()
    upload = SimpleUploadedFile("deposit.pdf", content, content_type="application/pdf")
    services.add_attachment(revenue, voucher.pk, attachments.store(revenue, upload).pk)
    voucher = services.submit(revenue, voucher.pk)
    services.confirm(fm, voucher.pk, version=voucher.version)
print(json.dumps({"month": last.month, "year": last.year}))
`,
    { E2E_AMOUNT: amount, E2E_DESCRIPTION: description }
  )
  return JSON.parse(output.trim().split("\n").at(-1) ?? "{}") as { month: number; year: number }
}

/** عمولة أكبر من بندها في الشهر الجاري: خُصمت فعلاً فتُرحَّل، ويظهر العجز (القسم 14.1). */
export function seedOverrun(amount: string): void {
  runPython(
    `
import os
from decimal import Decimal
from django.core.files.uploadedfile import SimpleUploadedFile
from accounts.models import Account
from banking import services as banking
from core import attachments, time
from core.models import User
from vouchers import services
from vouchers.models import VoucherType

today = time.today()
bank = Account.objects.get(code="11104")
clerk, fm = User.objects.get(username="e2e_clerk"), User.objects.get(username="e2e_fm")
rec = banking.open_reconciliation(clerk, account_id=bank.pk, year=today.year, month=today.month)
voucher = services.create_voucher(clerk, {
    "type": VoucherType.BANK_CHARGE, "description": "عمولة تحويل خارجي", "cash_account": bank.pk,
    "effective_date": today, "reconciliation": rec.pk,
    "lines": [{"account": Account.objects.get(code="54208").pk, "amount": Decimal(os.environ["E2E_AMOUNT"])}],
})
upload = SimpleUploadedFile("charge.pdf", b"%PDF-1.4 e2e big charge", content_type="application/pdf")
services.add_attachment(clerk, voucher.pk, attachments.store(clerk, upload).pk)
voucher = services.submit(clerk, voucher.pk)
services.confirm(fm, voucher.pk, version=voucher.version)
`,
    { E2E_AMOUNT: amount }
  )
}

/**
 * بداية المرحلة 10: محاسب الإيرادات يحمل صلاحية إدخال العقود. يعيد أول شهر وآخر يوم لعقد ستة أشهر آخرها الشهر الجاري.
 */
export function seedLeases(): { start: string; end: string; months: string[] } {
  const output = runPython(`
import calendar, datetime, json
from core import access_service, authority, time
from core.models import User
from core.roles import Permission

revenue = User.objects.get(username="e2e_revenue")
if Permission.MANAGE_LEASES not in authority.effective_permissions(revenue):
    grant = access_service.request_permission(
        User.objects.get(username="e2e_sysadmin"), user_id=revenue.pk, permission=Permission.MANAGE_LEASES
    )
    access_service.confirm_permission(User.objects.get(username="e2e_dean"), grant.pk)
today = time.today()
index = today.year * 12 + today.month - 1
months = [datetime.date((index - n) // 12, (index - n) % 12 + 1, 1) for n in range(5, -1, -1)]
end = today.replace(day=calendar.monthrange(today.year, today.month)[1])
print(json.dumps({"start": months[0].isoformat(), "end": end.isoformat(), "months": [m.isoformat() for m in months]}))
`)
  return JSON.parse(output.trim().split("\n").at(-1) ?? "{}") as {
    start: string
    end: string
    months: string[]
  }
}

/** إيجار شهور دُفعت بسندات قبض مرحَّلة، من جلسة أخرى. */
export function payRent(lease: number, months: string[]): void {
  runPython(
    `
import datetime, json, os
from django.core.files.uploadedfile import SimpleUploadedFile
from accounts.models import Account
from core import attachments, time
from core.models import User
from registers.models import Lease
from vouchers import services
from vouchers.models import VoucherType

code = lambda value: Account.objects.get(code=value).pk
revenue, fm = User.objects.get(username="e2e_revenue"), User.objects.get(username="e2e_fm")
lease = Lease.objects.get(pk=int(os.environ["E2E_ID"]))
for month in json.loads(os.environ["E2E_MONTHS"]):
    voucher = services.create_voucher(revenue, {
        "type": VoucherType.RECEIPT, "description": f"إيجار {month}", "cash_account": code("11101"),
        "payment_method": "CASH", "effective_date": time.today(),
        "lines": [{
            "account": code("41202"), "amount": lease.monthly_rent, "payee": lease.tenant_id,
            "lease": lease.pk, "rent_month": datetime.date.fromisoformat(month),
        }],
    })
    upload = SimpleUploadedFile("rent.pdf", b"%PDF-1.4 e2e rent " + month.encode(), content_type="application/pdf")
    services.add_attachment(revenue, voucher.pk, attachments.store(revenue, upload).pk)
    voucher = services.submit(revenue, voucher.pk)
    services.confirm(User.objects.get(username={
        "FINANCE_MANAGER": "e2e_fm", "TREASURER": "e2e_treasurer", "INTERNAL_AUDITOR": "e2e_auditor",
    }[voucher.current_station]), voucher.pk, version=voucher.version)
`,
    { E2E_ID: String(lease), E2E_MONTHS: JSON.stringify(months) }
  )
}

/** بطاقة تكلفتها غير ما في الدفتر، كما يتركها تعديل مباشر في القاعدة: فرق يظهر في لوحة التحكم. */
export function shiftAssetCost(by: string): void {
  runPython(
    `
import os
from decimal import Decimal
from registers.models import OUT_OF_BOOKS, FixedAsset
card = FixedAsset.objects.exclude(status__in=OUT_OF_BOOKS).order_by("pk").first()
extra = Decimal(os.environ["E2E_COST"])
FixedAsset.objects.filter(pk=card.pk).update(cost=card.cost + extra)
`,
    { E2E_COST: by }
  )
}

/** سند صُرف على الورق ثم أُدخل متأخراً (القسم 8.5): السياسة تسمح به، وهو عند محطته الأولى. */
export function seedLateVoucher(description: string, paperRef: string): number {
  const output = runPython(
    `
import os
from decimal import Decimal
from django.core.files.uploadedfile import SimpleUploadedFile
from accounts.models import Account
from core import attachments
from core.models import FinancialPolicy, OfflinePaymentPolicy, User
from vouchers import services
from vouchers.models import VoucherType

FinancialPolicy.objects.update(offline_payment_policy=OfflinePaymentPolicy.PAPER_THEN_ENTER)
clerk = User.objects.get(username="e2e_clerk")
voucher = services.create_voucher(clerk, {
    "type": VoucherType.PAYMENT,
    "description": os.environ["E2E_TEXT"],
    "cash_account": Account.objects.get(code="11104").pk,
    "payment_method": "CHEQUE",
    "late_entry": True,
    "late_entry_reason": "انقطع الاتصال يوم الصرف",
    "paper_ref": os.environ["E2E_REF"],
    "lines": [{"account": Account.objects.get(code="54202").pk, "amount": Decimal("45000")}],
})
upload = SimpleUploadedFile("paper.pdf", b"%PDF-1.4 e2e paper", content_type="application/pdf")
services.add_attachment(clerk, voucher.pk, attachments.store(clerk, upload).pk)
print(services.submit(clerk, voucher.pk).pk)
`,
    { E2E_TEXT: description, E2E_REF: paperRef }
  )
  return Number.parseInt(output.trim().split("\n").at(-1) ?? "", 10)
}
