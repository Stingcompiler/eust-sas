/** تجهيز المرحلة 13: صلاحية الاستيراد، وملف سنة سابقة مصنوع هنا، ومزوّد قراءة وهمي. */
import { runPython } from "./seed"

const PRIOR = `
import base64, datetime, io, json
from openpyxl import Workbook
from core import access_service, time
from core.models import User
from core.roles import Permission

admin, dean = User.objects.get(username="e2e_sysadmin"), User.objects.get(username="e2e_dean")
clerk = User.objects.get(username="e2e_clerk")
if not clerk.permission_grants.filter(permission=Permission.RUN_IMPORT).exists():
    row = access_service.request_permission(admin, user_id=clerk.pk, permission=Permission.RUN_IMPORT)
    access_service.confirm_permission(dean, row.pk)

year = time.today().year - 1
day = lambda month, no: datetime.datetime(year, month, no)
head = ["م", "التاريخ", "البيان", "أدوات مكتبية", "صيانة  المباني", "الإجمالي"]
sheets = {
    "مارس": [
        ["كشف مصروفات الشهر"],
        head,
        [1, day(3, 5), "أوراق طباعة", 1000, None, 1000],
        [2, day(7, 3), "أحبار", 250.5, None, 250.5],
        [3, f"12/3/{year}", "طلاء", None, 4000, 4000],
        [4, f"10//5/{year}", "أقفال", None, 75, 75],
        [5, None, "مفاتيح", None, 25, 25],
        [6, day(3, 20), None, 300, None, 300],
        [None, "الإجمالي", None, 1550.5, 4100, 5650.5],
    ],
    "أبريل": [
        head,
        [1, day(4, 2), "ملفات", 500, None, 500],
        [2, day(4, 9), "سباكة", None, "كما سبق", None],
        # ما قُرئ 500: الإجمالي المكتوب يزيد 100، ومجموع العمود ينقص 50 (المراجعة 09).
        [None, "الإجمالي", None, 450, None, 600],
    ],
    "ملاحظات": [["تُراجع مع أمين الخزينة"]],
}
book = Workbook()
book.remove(book.active)
for name, rows in sheets.items():
    sheet = book.create_sheet(name)
    for values in rows:
        sheet.append(values)
out = io.BytesIO()
book.save(out)
print(json.dumps({"year": year, "file": base64.b64encode(out.getvalue()).decode()}))
`

export function seedPrior(): { year: number; file: Buffer } {
  const line = runPython(PRIOR).trim().split("\n").at(-1) ?? "{}"
  const { year, file } = JSON.parse(line) as { year: number; file: string }
  return { year, file: Buffer.from(file, "base64") }
}

/** ما لا يجوز أن تمسه البيانات التاريخية: عدد القيود ومجموع سطورها (R50). */
export function ledgerMark(): string {
  return (
    runPython(`
from django.db.models import Count, Sum
from ledger.models import JournalLine
print(JournalLine.objects.aggregate(n=Count("id"), e=Count("entry", distinct=True), d=Sum("debit"), c=Sum("credit")))
`)
      .trim()
      .split("\n")
      .at(-1) ?? ""
  )
}

/** ما يفعله عامل الخلفية حين يصل إلى المهمة، بمزوّد وهمي يعيد هذه الحقول. */
export function readQueued(fields: Record<string, [value: string, confidence: string]>): void {
  runPython(
    `
import json, os
from decimal import Decimal
from core import jobs
from ocr import providers

class Fake:
    @staticmethod
    def configured():
        return True

    def extract(self, file_path):
        found = json.loads(os.environ["E2E_FIELDS"])
        return providers.OcrResult(
            raw_text="نص المستند",
            fields={key: providers.Suggested(value, Decimal(sure)) for key, (value, sure) in found.items()},
        )

providers.PROVIDERS["vision_api"] = Fake
while jobs.run_once():
    pass
`,
    { E2E_FIELDS: JSON.stringify(fields) }
  )
}
