/**
 * مسودة إدخال الموازنة: ما غيّره المستخدم فوق ما في الخادم. لا يُرسل إلا ما تغيّر، فلا يُكتب
 * فوق قيمة حفظها غيره. المبالغ نصوص، ولا مجموع يُحسب هنا (R64).
 */
import type { AttachmentRef } from "@/api/access"
import type { Budget, BudgetLine, BudgetWrite, RevenueWrite } from "@/api/budget"
import type { Option } from "@/components/ui/combobox"
import { asMoney, formatMoney, isZero, parseAmount, parseRate } from "@/lib/format"

export const LINE_FIELDS = ["ceiling", "pre_golive_actual", "pre_golive_transfer"] as const
export type LineField = (typeof LINE_FIELDS)[number]

export type RevenueRow = {
  key: string
  account: Option | null
  accountText: string
  amount: string
  fcAmount: string
  rate: string
  /** مبلغ العملة الأجنبية كما حسبه الخادم في آخر حفظ. يُفرَّغ متى تغيّر ما حُسب منه. */
  computed: string
}

export type BudgetEdits = {
  /** النص المكتوب بمفتاح `البند.الحقل`. */
  lines: Record<string, string>
  /** null: كما في الخادم. */
  revenue: RevenueRow[] | null
  /** undefined: كما في الخادم. */
  document?: AttachmentRef | null
}

export const NO_EDITS: BudgetEdits = { lines: {}, revenue: null }

export const lineKey = (item: number, field: LineField) => `${item}.${field}`

/** الصفر يُعرض حقلاً فارغاً: تسعة وخمسون بنداً أغلبها لم يُدخل بعد. */
const shown = (value: string) => (isZero(value) ? "" : formatMoney(asMoney(value)))

export const lineText = (edits: BudgetEdits, line: BudgetLine, field: LineField) =>
  edits.lines[lineKey(line.item.id, field)] ?? shown(line[field])

let rowCount = 0
export function newRevenueRow(patch: Partial<RevenueRow> = {}): RevenueRow {
  rowCount += 1
  return {
    key: `revenue-${rowCount}`,
    account: null,
    accountText: "",
    amount: "",
    fcAmount: "",
    rate: "",
    computed: "",
    ...patch,
  }
}

const plainRate = (rate: string) => rate.replace(/(\.\d*?)0+$/, "$1").replace(/\.$/, "")

export function revenueRows(budget: Budget): RevenueRow[] {
  return budget.revenue.map((row) => ({
    key: `account-${row.account.id}`,
    account: row.account,
    accountText: "",
    amount: row.fc_amount === null ? formatMoney(asMoney(row.amount)) : "",
    fcAmount: row.fc_amount === null ? "" : formatMoney(asMoney(row.fc_amount)),
    rate: row.fx_rate === null ? "" : plainRate(row.fx_rate),
    computed: row.fc_amount === null ? "" : formatMoney(asMoney(row.amount)),
  }))
}

function readRevenue(rows: RevenueRow[]) {
  const errors: Record<string, string> = {}
  const keys: string[] = []
  const body: RevenueWrite[] = []
  const seen = new Set<number>()
  for (const row of rows) {
    const foreign = Boolean(row.fcAmount || row.rate)
    if (!row.account) {
      if (row.accountText || row.amount || foreign) errors[row.key] = "اختر الحساب من القائمة."
      continue
    }
    if (seen.has(row.account.id)) errors[row.key] = "الحساب مكرر."
    seen.add(row.account.id)
    keys.push(row.key)
    if (foreign) {
      const fc = parseAmount(row.fcAmount)
      const rate = parseRate(row.rate)
      if (!fc || !rate) errors[row.key] ??= "اكتب مبلغ العملة وسعر الصرف معاً."
      body.push({ account: row.account.id, fc_amount: fc, fx_rate: rate ? plainRate(rate) : null })
    } else {
      const amount = parseAmount(row.amount)
      if (!amount) errors[row.key] ??= "اكتب التقدير بأرقام وخانتين على الأكثر."
      body.push({ account: row.account.id, amount })
    }
  }
  return { body, keys, errors }
}

export type BudgetSnapshot = {
  body: BudgetWrite
  /** مفتاح كل صف مرسل بترتيبه، لوضع خطأ الخادم `lines.3` بجانب صفه. */
  lineItems: number[]
  revenueKeys: string[]
  errors: Record<string, string>
  dirty: boolean
}

export function readEdits(budget: Budget, edits: BudgetEdits): BudgetSnapshot {
  const errors: Record<string, string> = {}
  const body: BudgetWrite = {}
  const lines: NonNullable<BudgetWrite["lines"]> = []
  let dirty = false

  for (const line of budget.chapters.flatMap((c) => c.sections.flatMap((s) => s.lines))) {
    let changed = false
    const values = { ceiling: "", pre_golive_actual: "", pre_golive_transfer: "" }
    for (const field of LINE_FIELDS) {
      const text = edits.lines[lineKey(line.item.id, field)]
      values[field] = line[field]
      if (text === undefined) continue
      const amount = text.trim() ? parseAmount(text) : "0.00"
      if (amount === null) {
        errors[lineKey(line.item.id, field)] = "اكتب المبلغ بأرقام وخانتين على الأكثر."
        changed = true
      } else if (amount !== line[field]) {
        values[field] = amount
        changed = true
      }
    }
    if (changed) lines.push({ item: line.item.id, ...values })
  }
  if (lines.length > 0) {
    body.lines = lines
    dirty = true
  }

  let revenueKeys: string[] = []
  if (edits.revenue) {
    const next = readRevenue(edits.revenue)
    const saved = readRevenue(revenueRows(budget))
    Object.assign(errors, next.errors)
    if (
      Object.keys(next.errors).length > 0 ||
      JSON.stringify(next.body) !== JSON.stringify(saved.body)
    ) {
      body.revenue = next.body
      revenueKeys = next.keys
      dirty = true
    }
  }

  if (edits.document && edits.document.id !== budget.document?.id) {
    body.document = edits.document.id
    dirty = true
  }

  return { body, lineItems: lines.map((line) => line.item), revenueKeys, errors, dirty }
}

/** خطأ الخادم بمفتاح صفه: `lines.2` إلى البند، و`revenue.1` إلى صف التقدير. */
export function rowErrors(fields: Record<string, string[]>, sent: BudgetSnapshot | undefined) {
  const errors: Record<string, string> = {}
  for (const [field, messages] of Object.entries(fields)) {
    const match = /^(lines|revenue)\.(\d+)/.exec(field)
    const message = messages[0]
    if (!match || !message || !sent) continue
    const rows = match[1] === "lines" ? sent.lineItems.map((id) => `item-${id}`) : sent.revenueKeys
    // الخادم يعدّ الصفوف من واحد.
    const key = rows.find((_, index) => String(index + 1) === match[2])
    if (key) errors[key] = message
  }
  return errors
}
