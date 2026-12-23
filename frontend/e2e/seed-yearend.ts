/**
 * سنة انتهت ولم تُقفل: لا تُبنى فوق بيانات الاختبارات الأخرى، لأن بدء تشغيلها في السنة الجارية.
 * فتُنشأ قاعدة هذا التشغيل من جديد (اسمها ينتهي بـ _e2e، ولا يقبل المُنشئ غيره)، ويُبنى عليها
 * السيناريو المرجعي في ديسمبر الماضي بخدمات النظام وبأدوات اختبارات الخلفية نفسها.
 */
import { execFileSync } from "node:child_process"
import { join } from "node:path"

import { runPython } from "./seed"

const PEOPLE = `
import os
from types import SimpleNamespace
from core.models import User

names = {
    "admin": "y_admin", "dean": "y_dean", "vice": "y_vice", "fm": "y_fm", "auditor": "y_auditor",
    "treasurer": "y_treasurer", "clerk": "y_clerk", "revenue": "y_revenue", "payroll": "y_payroll",
    "viewer": "y_viewer",
}
`
const LOAD = `
people = SimpleNamespace(**{key: User.objects.get(username=name) for key, name in names.items()})
`

const YEAR = `${PEOPLE}
import json
from decimal import Decimal
from django.core.management import call_command
from django_otp.plugins.otp_totp.models import TOTPDevice
from freezegun import freeze_time
from core import time
from core.roles import Role
from tests import scenario
from tests.banking.test_fc import fc_conversion, fc_receipt
from tests.budgets.helpers import approved_budget
from tests.closing import helpers
from tests.custody.helpers import custodian, issue
from tests.factories import UserFactory
from tests.vouchers import flow
from tests.vouchers.conftest import Clock
from vouchers import rollover

roles = {
    "admin": (Role.SYS_ADMIN, "مدير النظام"), "dean": (Role.DEAN, "عميد السنة"),
    "vice": (Role.VICE_DEAN, "وكيل السنة"), "fm": (Role.FINANCE_MANAGER, "مدير مالي السنة"),
    "auditor": (Role.INTERNAL_AUDITOR, "مراجع السنة"), "treasurer": (Role.TREASURER, "أمين خزينة السنة"),
    "clerk": (Role.EXPENSE_CLERK, "موظف مصروفات السنة"), "revenue": (Role.REVENUE_CLERK, "محاسب إيرادات السنة"),
    "payroll": (Role.PAYROLL_CLERK, "معدّ رواتب السنة"), "viewer": (Role.VIEWER, "مشاهد السنة"),
}
for key, (role, name) in roles.items():
    user = UserFactory(username=names[key], role=role, full_name=name, password=os.environ["E2E_PASSWORD"])
    TOTPDevice.objects.create(user=user, name="default", confirmed=True, key=os.environ["E2E_TOTP_KEY"])
${LOAD}
call_command("seed_deduction_rules", verbosity=0)
call_command("seed_payroll_components", verbosity=0)
today = time.today()
with freeze_time(helpers.noon(today.replace(year=today.year - 1, month=12, day=15))) as frozen:
    people.clock = Clock(frozen)
    scenario.go_live(people)
    scenario.opening_entry(people)
    approved_budget(people, reserve=750000)
    scenario.step_a(people)
    scenario.step_b(people)
    scenario.step_d(people)
    # مطابقة ديسمبر مفسَّرة ولم تُعتمد: هي ما يمنع الإقفال أول الأمر.
    scenario.step_e(people)
    fc_receipt(people, 1000, 570)
    # بقي 400 دولار: تحويلها وقع على الورق ولم يُسجَّل قبل نهاية السنة (السؤال 226).
    fc_conversion(people, 600, 570)
    keeper = custodian(people, "أمين العهدة", limit=400000)
    issue(people, keeper, 250000, ceiling=400000, cash="11101", payment_method="CASH")
    lines = [flow.row("54201", 90000)]
    waiting = flow.submitted_payment(people.clerk, lines, cash="11101", method="CASH", description="مطبوعات لم تُصرف قبل نهاية السنة")
    flow.advance(people, waiting)
    ended = helpers.into_next_year(people)
    approved_budget(people)
    rollover.roll_over()
print(json.dumps({"year": ended.year, "waiting": waiting.pk}))
`

export function seedEndedYear(): { year: number; waiting: number } {
  const owner = process.env.DATABASE_OWNER_URL
  if (!owner) throw new Error("DATABASE_OWNER_URL غير مضبوط: شغّل الاختبارات بأمر make e2e")
  const backend = {
    cwd: join(import.meta.dirname, "..", "..", "backend"),
    stdio: ["ignore", "ignore", "inherit"] as ("ignore" | "inherit")[],
  }
  execFileSync("uv", ["run", "python", "-m", "tools.e2e_db", owner], backend)
  execFileSync("uv", ["run", "python", "manage.py", "migrate", "--noinput"], backend)
  const output = runPython(YEAR)
  return JSON.parse(output.trim().split("\n").at(-1) ?? "{}") as { year: number; waiting: number }
}

/** سياسة الكلية تقبل ما وقع على الورق ثم أُدخل (القسم 8.5). */
export function allowPaperEntry(): void {
  runPython(`
from core.models import FinancialPolicy, OfflinePaymentPolicy

FinancialPolicy.objects.update(offline_payment_policy=OfflinePaymentPolicy.PAPER_THEN_ENTER)
`)
}

/** أصحاب المحطات يؤكدون توقيعاتهم الورقية بتاريخها، حتى يصل السند أمين الخزينة. */
export function signOnPaper(voucher: number, date: string): void {
  runPython(
    `${PEOPLE}${LOAD}
import datetime
from tests.vouchers import flow
from vouchers.models import Voucher

flow.advance(
    people,
    Voucher.objects.get(pk=int(os.environ["E2E_VOUCHER"])),
    paper_signed_on=datetime.date.fromisoformat(os.environ["E2E_DATE"]),
)
`,
    { E2E_VOUCHER: String(voucher), E2E_DATE: date }
  )
}

/** المدير المالي يعتمد مطابقة ديسمبر من جلسة أخرى، فيزول المانع. */
export function approveDecember(): void {
  runPython(`${PEOPLE}${LOAD}
from banking import services as banking
from banking.models import BankReconciliation

for row in BankReconciliation.objects.exclude(status="APPROVED"):
    banking.approve(people.fm, row.pk, version=row.version)
`)
}

/** قيد تسوية نهاية السنة على إيراد، بعد الإقفال المبدئي: يتبعه إقفال تكميلي (R38). */
export function adjustEndedYear(year: number, amount: string): void {
  runPython(
    `${PEOPLE}${LOAD}
import datetime
from tests.closing import helpers
from tests.vouchers.flow import row

amount = int(os.environ["E2E_AMOUNT"])
helpers.adjustment(
    people,
    [row("11101", debit=amount), row("41101", credit=amount)],
    on=datetime.date(int(os.environ["E2E_YEAR"]), 12, 31),
)
`,
    { E2E_YEAR: String(year), E2E_AMOUNT: amount }
  )
}
