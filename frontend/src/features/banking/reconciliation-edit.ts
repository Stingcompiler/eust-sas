/**
 * ما في نموذج المطابقة، والفرق بينه وبين ما في الخادم حين تتغيّر المطابقة أثناء التعديل (القسم 8.3).
 * مقارنة نصوص لا حساب (R64).
 */
import type { AttachmentRef } from "@/api/access"
import type { Reconciliation, ReconciliationLine } from "@/api/banking"
import type { Difference, Shown } from "@/features/vouchers/draft-diff"
import { asMoney, formatMoney, parseAmount } from "@/lib/format"

export type Edit = {
  /** المطابقة كما كانت حين بدأ التعديل: بنسختها يُحفظ، وبها يُعرف ما غُيّر هنا وما عُرض. */
  base: Reconciliation
  balance: string
  file: AttachmentRef | null
  cleared: ReadonlySet<number>
}

export const editOf = (rec: Reconciliation): Edit => ({
  base: rec,
  balance: rec.statement_balance === null ? "" : formatMoney(asMoney(rec.statement_balance)),
  file: rec.statement_file,
  cleared: new Set(rec.lines.filter((line) => line.cleared).map((line) => line.id)),
})

/** حساب مكشوف في الكشف رصيده سالب، فتُقرأ إشارته من النص كما كُتبت. */
export function readBalance(text: string): { value: string | null; bad: boolean } {
  const typed = text.trim()
  const amount = parseAmount(typed.replace(/^-/, ""))
  return {
    value: amount && typed.startsWith("-") ? `-${amount}` : amount,
    bad: typed !== "" && amount === null,
  }
}

const says = (value: string): Shown => ({ kind: "text", value })
const markOf = (cleared: boolean) => says(cleared ? "ظهر في الكشف" : "لم يظهر في الكشف")
/** إزالة الملف ليست تغييراً: الخادم يبقي ملفه حتى يُرفع بديله. */
const newFile = (edit: Edit) =>
  edit.file && edit.file.id !== edit.base.statement_file?.id ? edit.file : null
const nameOf = (line: ReconciliationLine) =>
  `\u2066${line.entry_number}/${line.entry_year}\u2069 ${line.description}`

/** سطر لم يكن معروضاً حين بدأ التعديل ولم يُعلَّم هنا بعد: لا قول لصاحب النموذج فيه. */
const unseen = (edit: Edit) => {
  const known = new Set(edit.base.lines.map((line) => line.id))
  return (line: ReconciliationLine) => !known.has(line.id) && !edit.cleared.has(line.id)
}

export function editDifferences(edit: Edit, now: Reconciliation): Difference[] {
  const found: Difference[] = []
  const { value, bad } = readBalance(edit.balance)
  if (bad || value !== now.statement_balance)
    found.push({
      key: "balance",
      label: "رصيد الكشف",
      mine: bad ? says(edit.balance.trim()) : value === null ? null : { kind: "money", value },
      theirs:
        now.statement_balance === null ? null : { kind: "money", value: now.statement_balance },
    })
  const file = newFile(edit)
  if ((file ?? edit.base.statement_file)?.id !== now.statement_file?.id)
    found.push({
      key: "file",
      label: "ملف الكشف",
      mine: says(file ? file.original_name : "لم تغيّره هنا"),
      theirs: now.statement_file && says(now.statement_file.original_name),
    })
  const isUnseen = unseen(edit)
  for (const line of now.lines) {
    const fresh = isUnseen(line)
    const mine = edit.cleared.has(line.id)
    if (fresh || mine !== line.cleared)
      found.push({
        key: `line-${line.id}`,
        label: `القيد ${nameOf(line)}`,
        mine: fresh ? says("لم يكن معروضاً") : markOf(mine),
        theirs: markOf(line.cleared),
      })
  }
  const kept = new Set(now.lines.map((line) => line.id))
  for (const line of edit.base.lines)
    if (!kept.has(line.id) && edit.cleared.has(line.id))
      found.push({
        key: `line-${line.id}`,
        label: `القيد ${nameOf(line)}`,
        mine: markOf(true),
        theirs: says("لم يعد من سطور هذه المطابقة"),
      })
  return found
}

/**
 * ما كُتب هنا على المطابقة كما هي الآن. ما لم يُكتب هنا يؤخذ من الخادم: علامة سطر لم يُعرض، وملف لم
 * يُغيَّر. وسطر خرج من المطابقة تسقط علامته: لا يقبله الخادم ولا يظهر ليُفك.
 */
export function editOnto(edit: Edit, now: Reconciliation): Edit {
  const isUnseen = unseen(edit)
  return {
    base: now,
    balance: edit.balance,
    file: newFile(edit) ?? now.statement_file,
    cleared: new Set(
      now.lines
        .filter((line) => (isUnseen(line) ? line.cleared : edit.cleared.has(line.id)))
        .map((line) => line.id)
    ),
  }
}
