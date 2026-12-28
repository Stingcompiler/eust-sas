/**
 * الفرق بين ما في النموذج وما في الخادم حين تُحفظ المسودة نفسها من نافذة أخرى (القسم 8.3).
 * مقارنة نصوص لا حساب (R64). ما لا يُقرأ منفرداً (بطاقات، سلفة) يُقال إنه مختلف بلا قيمتين.
 */
import type { Voucher, VoucherOptions } from "@/api/vouchers"
import type { LineDraft, Snapshot, VoucherDraft } from "@/features/vouchers/draft"
import { isZero } from "@/lib/format"

export type Shown = { kind: "text" | "money" | "code" | "date" | "month"; value: string }
export type Difference = {
  key: string
  label: string
  /** null: فارغ. */
  mine: Shown | null
  theirs: Shown | null
  /** فرق بلا قيمة تُعرض. */
  opaque?: boolean
}

export type Compared = { draft: VoucherDraft; shot: Snapshot }
type Names = Pick<VoucherOptions, "cash_accounts" | "payment_methods" | "purposes">

const squeeze = (text: string) => text.trim().replace(/\s+/g, " ")

const text = (value: string | null | undefined): Shown | null =>
  value && squeeze(value) ? { kind: "text", value: squeeze(value) } : null
const as =
  (kind: "code" | "date" | "month") =>
  (value: string | number | null | undefined): Shown | null =>
    value === null || value === undefined || value === "" ? null : { kind, value: String(value) }
/** صفر وفراغ سواء: كلاهما بلا مبلغ. */
export const money = (value: string | null | undefined): Shown | null =>
  value && !isZero(value) ? { kind: "money", value } : null
export const named = (option: { code?: string; name: string } | null | undefined): Shown | null =>
  option ? text(option.code ? `\u2066${option.code}\u2069 ${option.name}` : option.name) : null

export function differencesOf(
  mine: Compared,
  theirs: Compared,
  names: Names | undefined
): Difference[] {
  const found: Difference[] = []
  const compare = (key: string, label: string, a: Shown | null, b: Shown | null) => {
    if (a?.value !== b?.value) found.push({ key, label, mine: a, theirs: b })
  }
  /** `a` و`b` ما يُقارن، ولا يُعرض. */
  const compareOpaque = (key: string, label: string, a: unknown, b: unknown) => {
    if (JSON.stringify(a ?? null) !== JSON.stringify(b ?? null))
      found.push({ key, label, mine: null, theirs: null, opaque: true })
  }
  const [a, b] = [mine.shot.body, theirs.shot.body]
  const labelOf = (rows: { value: string; label: string }[] | undefined, value?: string) =>
    value ? text(rows?.find((row) => row.value === value)?.label ?? value) : null
  const cash = (id: number | null | undefined) => {
    if (!id) return null
    return named(names?.cash_accounts.find((row) => row.id === id) ?? { name: String(id) })
  }

  compare("description", "البيان", text(a.description), text(b.description))
  compare(
    "journal_purpose",
    "غرض القيد",
    labelOf(names?.purposes, a.journal_purpose),
    labelOf(names?.purposes, b.journal_purpose)
  )
  compare("cash_account", "حساب النقد", cash(a.cash_account), cash(b.cash_account))
  compare(
    "payment_method",
    "الطريقة",
    labelOf(names?.payment_methods, a.payment_method),
    labelOf(names?.payment_methods, b.payment_method)
  )
  compare("effective_date", "التاريخ", as("date")(a.effective_date), as("date")(b.effective_date))
  compare("fx_rate", "سعر الصرف", as("code")(a.fx_rate), as("code")(b.fx_rate))
  compare("reference_no", "مرجع المستند", text(a.reference_no), text(b.reference_no))
  compare("party", "الجهة", text(a.party), text(b.party))
  compare("approval_ref", "رقم التصديق الورقي", text(a.approval_ref), text(b.approval_ref))
  compare(
    "corrects_voucher",
    "السند الأصلي",
    a.corrects_voucher ? named(mine.draft.corrects) : null,
    b.corrects_voucher ? named(theirs.draft.corrects) : null
  )
  const late = (value: boolean | undefined) => text(value ? "نعم" : "لا")
  compare("late_entry", "إدخال متأخر", late(a.late_entry), late(b.late_entry))
  compare(
    "late_entry_reason",
    "سبب الإدخال المتأخر",
    text(a.late_entry_reason),
    text(b.late_entry_reason)
  )
  compare("paper_ref", "مرجع المستند الورقي", text(a.paper_ref), text(b.paper_ref))
  compare(
    "advance_installments",
    "عدد الأقساط",
    as("code")(a.advance_installments),
    as("code")(b.advance_installments)
  )
  compare(
    "advance_first_month",
    "شهر أول قسط",
    as("month")(a.advance_first_month),
    as("month")(b.advance_first_month)
  )
  compareOpaque("custodian", "أمين العهدة", a.custodian, b.custodian)
  compare(
    "new_custody_ceiling",
    "سقف العهدة",
    money(a.new_custody_ceiling),
    money(b.new_custody_ceiling)
  )
  compareOpaque("replenishes", "التسوية المستعاضة", a.replenishes, b.replenishes)
  compareOpaque("reconciliation", "المطابقة", a.reconciliation, b.reconciliation)
  compare("cash_returned", "النقد المُعاد", money(a.cash_returned), money(b.cash_returned))

  const lineOf = ({ draft, shot }: Compared, index: number) => {
    const row: LineDraft | undefined = draft.lines.find((line) => line.key === shot.rows[index])
    return { row, body: shot.body.lines?.[index] }
  }
  const count = Math.max(a.lines?.length ?? 0, b.lines?.length ?? 0)
  for (let index = 0; index < count; index += 1) {
    const [x, y] = [lineOf(mine, index), lineOf(theirs, index)]
    const field = (name: string, label: string) =>
      [`line-${index}-${name}`, `السطر ${index + 1}: ${label}`] as const
    compare(...field("account", "الحساب"), named(x.row?.account), named(y.row?.account))
    compare(...field("payee", "المستفيد"), named(x.row?.payee), named(y.row?.payee))
    compare(...field("amount", "المبلغ"), money(x.body?.amount), money(y.body?.amount))
    compare(...field("fc", "المبلغ بالعملة"), money(x.body?.fc_amount), money(y.body?.fc_amount))
    compare(...field("debit", "مدين"), money(x.body?.debit), money(y.body?.debit))
    compare(...field("credit", "دائن"), money(x.body?.credit), money(y.body?.credit))
    compare(...field("text", "البيان"), text(x.body?.description), text(y.body?.description))
    compare(...field("lease", "العقد"), named(x.row?.lease), named(y.row?.lease))
    compare(
      ...field("month", "الشهر"),
      as("month")(x.body?.rent_month),
      as("month")(y.body?.rent_month)
    )
    const [advance, order] = [x.body?.staff_advance, x.body?.overtime_order]
    compareOpaque(...field("advance", "السلفة"), advance, y.body?.staff_advance)
    compareOpaque(...field("order", "الأمر الإضافي"), order, y.body?.overtime_order)
    compareOpaque(...field("assets", "الأصول"), x.body?.assets ?? [], y.body?.assets ?? [])
  }
  return found
}

/** مرفقات أُضيفت أو أُزيلت من نافذة أخرى منذ آخر ما قبلته هذه الشاشة. */
export function attachmentChanges(before: Voucher, now: Voucher) {
  const live = (voucher: Voucher) => voucher.attachments.filter((file) => !file.removed)
  const has = (voucher: Voucher, id: number) => live(voucher).some((file) => file.id === id)
  return {
    added: live(now).filter((file) => !has(before, file.id)),
    removed: live(before).filter((file) => !has(now, file.id)),
  }
}
