/**
 * مسودة السند كما يكتبها المستخدم، وتحويلها إلى جسم الطلب. لا حساب هنا: كل رقم مشتق من الخادم (R64)،
 * وقواعد السند يفحصها الخادم ويعيدها مع المعاينة. ما يُفحص هنا ما لا يمكن إرساله أصلاً:
 * مبلغ أو تاريخ لا يُقرأ، وحساب كُتب ولم يُختر.
 */
import type { PreviewIssue, Voucher, VoucherType, VoucherWrite } from "@/api/vouchers"
import type { Option } from "@/components/ui/combobox"
import { cardsOf, readCards, type CardDraft } from "@/features/registers/cards"
import {
  asMoney,
  formatDate,
  formatMoney,
  formatRate,
  isZero,
  parseAmount,
  parseDate,
  parseInteger,
  parseRate,
} from "@/lib/format"

export type LineDraft = {
  key: string
  account: Option | null
  accountText: string
  payee: Option | null
  payeeText: string
  amount: string
  /** مبلغ السطر بالعملة الأجنبية، حين يكون حساب النقد بها. قيمته بالجنيه يحسبها الخادم. */
  foreign: string
  debit: string
  credit: string
  description: string
  /** سلفة يسددها سطر قبض (D42)، وأمر إضافي يصرفه سطر صرف. */
  advance: number | null
  order: number | null
  /** عقد الإيجار والشهر المدفوع عنه (41202)، أو عقد التأمين (21102). */
  lease: Option | null
  month: string
  /** بطاقات سطر على حساب أصل ثابت (R40). */
  cards: CardDraft[]
}

export type VoucherDraft = {
  type: VoucherType
  purpose: NonNullable<VoucherWrite["journal_purpose"]>
  description: string
  cash: string
  /** عملة حساب النقد المختار: فارغة للجنيه. ومعها سعر صرف اليوم. */
  currency: string
  rate: string
  /** في العمولة البنكية: مطابقة الشهر الذي ظهرت في كشفه. */
  reconciliation: string
  method: NonNullable<VoucherWrite["payment_method"]>
  reference: string
  party: string
  approvalRef: string
  date: string
  corrects: Option | null
  correctsText: string
  lateEntry: boolean
  lateReason: string
  paperRef: string
  /** في سند السلفة: عدد أقساطها، وأول يوم في شهر أولها. */
  installments: string
  firstMonth: string
  /** في سندي العهدة: الأمين، وغرض الصرف (سقف جديد أو استعاضة لتسوية)، والنقد المُعاد في التسوية. */
  custodian: string
  issueFor: "CEILING" | "REPLENISH"
  ceiling: string
  replenishes: string
  returned: string
  lines: LineDraft[]
}

let lineCount = 0

export function newLine(): LineDraft {
  lineCount += 1
  return {
    key: `line-${lineCount}`,
    account: null,
    accountText: "",
    payee: null,
    payeeText: "",
    amount: "",
    foreign: "",
    debit: "",
    credit: "",
    description: "",
    advance: null,
    order: null,
    lease: null,
    month: "",
    cards: [],
  }
}

export function emptyDraft(type: VoucherType): VoucherDraft {
  return {
    type,
    purpose: "",
    description: "",
    cash: "",
    currency: "",
    rate: "",
    reconciliation: "",
    method: "",
    reference: "",
    party: "",
    approvalRef: "",
    date: "",
    corrects: null,
    correctsText: "",
    lateEntry: false,
    lateReason: "",
    paperRef: "",
    installments: "",
    firstMonth: "",
    custodian: "",
    issueFor: "CEILING",
    ceiling: "",
    replenishes: "",
    returned: "",
    lines: [newLine()],
  }
}

/** جانب بلا مبلغ يُعرض فارغاً، لا صفراً. */
function shownAmount(value: string): string {
  return /[1-9]/.test(value) ? formatMoney(asMoney(value)) : ""
}

/** رقم السند وسنته. قبل الصرف أو التأكيد لا رقم له (R20). */
export function voucherNumber(voucher: {
  number: number | null
  year: number | null
}): string | null {
  return voucher.number === null ? null : `${voucher.number}/${voucher.year}`
}

export function originalOption(voucher: {
  id: number
  number: number | null
  year: number | null
  type_label: string
  description: string
}): Option {
  return {
    id: voucher.id,
    code: voucherNumber(voucher) ?? undefined,
    name: `${voucher.type_label}: ${voucher.description}`,
  }
}

export function draftOf(voucher: Voucher): VoucherDraft {
  const currency = voucher.cash_account?.currency ?? ""
  const lines = voucher.lines
    .filter((line) => line.kind === "NORMAL")
    .map((line) => ({
      ...newLine(),
      account: holdsForeign(voucher.type, currency)
        ? null
        : { id: line.account.id, code: line.account.code, name: line.account.name },
      payee: line.payee,
      amount: shownAmount(line.amount),
      foreign: line.fc_amount ? shownAmount(line.fc_amount) : "",
      debit: shownAmount(line.debit),
      credit: shownAmount(line.credit),
      description: line.description,
      advance: line.staff_advance,
      order: line.overtime_order,
      lease: line.lease
        ? { id: line.lease.id, name: `${line.lease.tenant}، ${line.lease.premises}` }
        : null,
      month: line.rent_month ?? "",
      cards: cardsOf(line.assets),
    }))
  return {
    type: voucher.type,
    purpose: voucher.journal_purpose,
    description: voucher.description,
    cash: voucher.cash_account ? String(voucher.cash_account.id) : "",
    currency,
    rate: voucher.fx_rate ? formatRate(voucher.fx_rate) : "",
    reconciliation: voucher.reconciliation ? String(voucher.reconciliation.id) : "",
    method: voucher.payment_method,
    reference: voucher.reference_no,
    party: voucher.party,
    approvalRef: voucher.approval_ref,
    date: voucher.effective_date ? formatDate(voucher.effective_date) : "",
    corrects: voucher.corrects_voucher ? originalOption(voucher.corrects_voucher) : null,
    correctsText: "",
    lateEntry: voucher.late_entry,
    lateReason: voucher.late_entry_reason,
    paperRef: voucher.paper_ref,
    installments: voucher.advance_installments ? String(voucher.advance_installments) : "",
    firstMonth: voucher.advance_first_month ?? "",
    custodian: voucher.custodian ? String(voucher.custodian.id) : "",
    issueFor: voucher.replenishes ? "REPLENISH" : "CEILING",
    ceiling: voucher.new_custody_ceiling ? shownAmount(voucher.new_custody_ceiling) : "",
    replenishes: voucher.replenishes ? String(voucher.replenishes.id) : "",
    returned: shownAmount(voucher.cash_returned),
    lines: lines.length > 0 ? lines : [newLine()],
  }
}

export type Snapshot = {
  body: VoucherWrite
  /** مفاتيح السطور المرسلة بترتيبها: رقم السطر في رد الخادم موضعه هنا، زائد واحد. */
  rows: string[]
  /** ما لا يمكن إرساله، بمفتاح الحقل. */
  errors: Record<string, string>
  /** بصمة ما كُتب: تختلف عن المحفوظ فالنموذج فيه تغيير. */
  signature: string
}

const AMOUNT_HINT = "اكتب مبلغاً بأرقام وخانتين على الأكثر."

/** حسابات سطورها تُربط بسجل في المرتبات، كما يفحصها الخادم (القسم 10). */
export const ADVANCES_ACCOUNT = "11301"
const OVERTIME_ACCOUNT = "52204"

/** قبض يسدد سلفة، أو قيد إعدام لها (القسم 14.4): كلاهما على سلفة بعينها. */
export const linksAdvance = (type: VoucherType, line: LineDraft): boolean =>
  (type === "RECEIPT" || type === "JOURNAL") && line.account?.code === ADVANCES_ACCOUNT
export const paysOvertime = (type: VoucherType, line: LineDraft): boolean =>
  type === "PAYMENT" && line.account?.code === OVERTIME_ACCOUNT

const RENT_ACCOUNT = "41202"
const DEPOSITS_ACCOUNT = "21102"

/** قبض إيجار: عقده وشهره إلزاميان. والأمانات: عقدها إن كانت تأمين مستأجر (القسم 16.1). */
export const paysRent = (type: VoucherType, line: LineDraft): boolean =>
  type === "RECEIPT" && line.account?.code === RENT_ACCOUNT
export const holdsDeposit = (type: VoucherType, line: LineDraft): boolean =>
  (type === "RECEIPT" || type === "PAYMENT") && line.account?.code === DEPOSITS_ACCOUNT

/** سطر واحد: المبلغ إلى حساب يستلمه. */
export const isTransfer = (type: VoucherType): boolean =>
  type === "TRANSFER" || type === "FC_CONVERSION"

/** ما وقع على الورق ثم أُدخل بتاريخه: الصرف (القسم 8.5) وتحويل العملة (السؤال 226). */
export const takesLateEntry = (type: VoucherType): boolean =>
  type === "PAYMENT" || type === "FC_CONVERSION"

/** قبض بالعملة الأجنبية: دائنه 21201 دائماً ويكتبه الخادم، فلا حساب لسطره (القسم 13.2). */
export const holdsForeign = (type: VoucherType, currency: string): boolean =>
  type === "RECEIPT" && currency !== ""

/** سند السلفة والعمولة سطر واحد على حساب واحد، فيأخذه السطر حين يبدأ المستخدم كتابته. */
export function withOnlyAccount(draft: VoucherDraft, account: Option | undefined): VoucherDraft {
  if ((draft.type !== "ADVANCE" && draft.type !== "BANK_CHARGE") || !account) return draft
  return {
    ...draft,
    lines: draft.lines.map((line) =>
      line.account || !(line.payee || line.payeeText || line.amount.trim())
        ? line
        : { ...line, account: { id: account.id, code: account.code, name: account.name } }
    ),
  }
}

/** سند صرف العهدة سطر واحد على حساب الأمين وباسمه، فيتبع السطر الأمين المختار. */
export function withCustodian(
  draft: VoucherDraft,
  custodian: { id: number; name: string; payee: number; account: Option } | null
): Partial<VoucherDraft> {
  const chosen = { custodian: custodian ? String(custodian.id) : "", replenishes: "" }
  if (draft.type !== "CUSTODY_ISSUE") return chosen
  return {
    ...chosen,
    lines: draft.lines.slice(0, 1).map((line) => ({
      ...line,
      account: custodian ? custodian.account : null,
      payee: custodian ? { id: custodian.payee, name: custodian.name } : null,
    })),
  }
}

/** التاريخ يكتبه المُعدّ كما في مستنده (القبض والعمولة والقيد). في غيرها يحدده أمين الخزينة. */
export function datedByPreparer(type: VoucherType): boolean {
  return type === "RECEIPT" || type === "JOURNAL" || type === "BANK_CHARGE"
}

export function snapshotOf(draft: VoucherDraft): Snapshot {
  const errors: Record<string, string> = {}
  const rows: string[] = []
  const lines: NonNullable<VoucherWrite["lines"]> = []
  const journal = draft.type === "JOURNAL"
  const issue = draft.type === "CUSTODY_ISSUE"
  const settlement = draft.type === "CUSTODY_SETTLEMENT"
  const charge = draft.type === "BANK_CHARGE"
  const foreign = draft.currency !== ""
  const holding = holdsForeign(draft.type, draft.currency)

  function own(field: string, text: string): string | null {
    if (!text.trim()) return null
    const amount = parseAmount(text)
    if (!amount) errors[field] = AMOUNT_HINT
    return amount
  }

  function money(line: LineDraft, field: "amount" | "foreign" | "debit" | "credit"): string | null {
    const text = line[field]
    if (!text.trim()) return null
    const amount = parseAmount(text)
    if (!amount) errors[`${line.key}.${field === "foreign" ? "fc_amount" : field}`] = AMOUNT_HINT
    return amount
  }

  for (const line of draft.lines) {
    const amounts = journal
      ? { debit: money(line, "debit"), credit: money(line, "credit") }
      : foreign
        ? { fc_amount: money(line, "foreign") }
        : { amount: money(line, "amount") }
    const started = Boolean(
      line.payee ||
      line.payeeText ||
      (journal ? line.debit || line.credit : foreign ? line.foreign : line.amount).trim()
    )
    if (line.payeeText) errors[`${line.key}.payee`] = "اختر المستفيد من القائمة، أو أضفه."
    if (holding) {
      if (!started) continue
    } else if (!line.account) {
      if (issue) {
        if (started) errors.custodian = "اختر أمين العهدة."
      } else if (line.accountText) errors[`${line.key}.account`] = "اختر الحساب من القائمة."
      else if (started) errors[`${line.key}.account`] = "اختر حساب السطر."
      continue
    }
    const cards = readCards(line.cards)
    if (cards.error) errors[`${line.key}.assets`] = cards.error
    const rent = paysRent(draft.type, line)
    rows.push(line.key)
    lines.push({
      account: holding ? null : (line.account?.id ?? null),
      ...amounts,
      payee: line.payee?.id ?? null,
      description: line.description,
      staff_advance: linksAdvance(draft.type, line) ? line.advance : null,
      overtime_order: paysOvertime(draft.type, line) ? line.order : null,
      lease: rent || holdsDeposit(draft.type, line) ? (line.lease?.id ?? null) : null,
      rent_month: rent && line.month ? line.month : null,
      assets: cards.body,
    })
  }

  let date: string | null = null
  if (datedByPreparer(draft.type) && draft.date.trim()) {
    date = parseDate(draft.date)
    if (!date) errors.effective_date = "اكتب التاريخ بصيغة يوم/شهر/سنة."
  }
  const correction = journal && draft.purpose === "CASH_CORRECTION"
  if (correction && draft.correctsText) errors.corrects_voucher = "اختر السند الأصلي من القائمة."
  const late = takesLateEntry(draft.type) && draft.lateEntry
  const advance = draft.type === "ADVANCE"
  const installments = parseInteger(draft.installments)
  if (advance && draft.installments.trim() && !installments) {
    errors.advance_installments = "اكتب عدد الأقساط رقماً صحيحاً."
  }

  const rate = parseRate(draft.rate)
  if (foreign && draft.rate.trim() && !rate) {
    errors.fx_rate = "اكتب السعر رقماً بست خانات عشرية على الأكثر."
  }

  const returned = settlement ? own("cash_returned", draft.returned) : null
  // حساب النقد في التسوية لما أُعيد وحده، فلا يُرسل بلا نقد مُعاد.
  const cash = settlement && (returned === null || isZero(returned)) ? "" : draft.cash
  const body: VoucherWrite = {
    type: draft.type,
    description: draft.description.trim(),
    cash_account: journal ? null : parseInteger(cash),
    fx_rate: foreign ? rate : null,
    reconciliation: charge ? parseInteger(draft.reconciliation) : null,
    payment_method: journal || settlement || charge || isTransfer(draft.type) ? "" : draft.method,
    reference_no: draft.reference.trim(),
    party: draft.party.trim(),
    approval_ref: draft.approvalRef.trim(),
    effective_date: date,
    journal_purpose: journal ? draft.purpose : "",
    corrects_voucher: correction ? (draft.corrects?.id ?? null) : null,
    late_entry: late,
    late_entry_reason: late ? draft.lateReason.trim() : "",
    paper_ref: late ? draft.paperRef.trim() : "",
    advance_installments: advance ? installments : null,
    advance_first_month: advance && draft.firstMonth ? draft.firstMonth : null,
    custodian: issue || settlement ? parseInteger(draft.custodian) : null,
    new_custody_ceiling:
      issue && draft.issueFor === "CEILING" ? own("new_custody_ceiling", draft.ceiling) : null,
    replenishes: issue && draft.issueFor === "REPLENISH" ? parseInteger(draft.replenishes) : null,
    cash_returned: returned,
    lines,
  }
  return { body, rows, errors, signature: JSON.stringify([body, errors]) }
}

/** مفتاح الحقل في الشاشة لحقل ذكره الخادم: `lines.2.payee` أو السطر 2 وحقله. */
export function fieldKey(field: string, line: number | null, rows: string[]): string {
  const match = /^lines\.(\d+)\.(\w+)$/.exec(field)
  const no = match ? parseInteger(match[1] ?? "") : line
  const name = match ? (match[2] ?? "") : field
  if (no === null) return field
  const row = rows[no - 1]
  return row ? `${row}.${name}` : "lines"
}

/** أول ملاحظة لكل حقل، بمفتاحه في الشاشة. */
export function issuesByField(
  issues: PreviewIssue[],
  rows: string[]
): Record<string, PreviewIssue> {
  const found: Record<string, PreviewIssue> = {}
  for (const issue of issues) found[fieldKey(issue.field, issue.line, rows)] ??= issue
  return found
}
