"use client"

import type { AttachmentRef } from "@/api/access"
import type { SalaryComponent, StaffCategory } from "@/api/payroll"
import { Amount } from "@/components/amount"
import { AttachmentInput } from "@/components/attachment"
import { AmountInput, MonthSelect } from "@/components/typed-inputs"
import { Card } from "@/components/ui/card"
import { EmptyState } from "@/components/ui/feedback"
import { Field, Input, Textarea } from "@/components/ui/field"
import { td, tdEnd, th, thEnd } from "@/features/payroll/shared"
import { asMoney, formatMoney, isZero, parseAmount } from "@/lib/format"

/** درجة بمبالغها المعتمدة، كما ترسلها شاشتا الهيكل والبدلات. */
export type GradeRow = {
  id: number
  category: StaffCategory
  name: string
  is_active: boolean
  amounts: { component: number; amount: string }[]
}

export type Cells = Record<string, string>

export const cellKey = (grade: number, item: number) => `g${grade}:${item}`

/** المبلغ في خانته: الصفر خانة فارغة. */
export const written = (value: string | undefined) =>
  value === undefined || isZero(value) ? "" : formatMoney(asMoney(value))

const savedAmount = (grade: GradeRow, item: number) =>
  grade.amounts.find((row) => row.component === item)?.amount

/** ما في خانات الدرجات عند بدء التعديل. */
export const gradeCells = (grades: GradeRow[], items: SalaryComponent[]): Cells =>
  Object.fromEntries(
    grades.flatMap((grade) =>
      items.map((item) => [cellKey(grade.id, item.id), written(savedAmount(grade, item.id))])
    )
  )

/** ما اختلف عن `start` من الخانات، والفارغة صفر. `null` إن كُتب في خانة ما ليس مبلغاً. */
export function changedCells(start: Cells, cells: Cells): Map<string, string> | null {
  const amounts = new Map<string, string>()
  for (const [key, text] of Object.entries(cells)) {
    const amount = text.trim() ? parseAmount(text) : asMoney("0.00")
    if (amount === null) return null
    if (written(amount) !== start[key]) amounts.set(key, amount)
  }
  return amounts
}

/** خانات الدرجات المتغيرة كما يقبلها الخادم. */
export const gradeAmounts = (
  changed: Map<string, string>,
  grades: GradeRow[],
  items: SalaryComponent[]
) =>
  grades.flatMap((grade) =>
    items.flatMap((item) => {
      const amount = changed.get(cellKey(grade.id, item.id))
      return amount === undefined ? [] : [{ grade: grade.id, component: item.id, amount }]
    })
  )

/** درجات تصنيف واحد في صفوف، وبنودها في أعمدة: للقراءة، أو للكتابة إن مُرّرت `cells`. */
export function GradeGrid({
  title,
  grades,
  items,
  cells,
  onChange,
}: {
  title: string
  grades: GradeRow[]
  items: SalaryComponent[]
  cells: Cells | null
  onChange: (key: string, value: string) => void
}) {
  return (
    <Card title={title}>
      {grades.length === 0 ? (
        <EmptyState title="لا درجات بعد">يُنشئها معدّ الرواتب في شاشة الدرجات.</EmptyState>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full table-wide border-collapse text-sm">
            <caption className="sr-only">{title}</caption>
            <thead>
              <tr className="bg-surface-alt text-text-muted">
                {/* ثابت عند التمرير: لا يُكتب مبلغ على درجة لا يُرى اسمها. */}
                <th scope="col" className={`${th} sticky start-0 bg-surface-alt`}>
                  الدرجة
                </th>
                {items.map((item) => (
                  <th key={item.id} scope="col" className={thEnd}>
                    {item.name}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {grades.map((grade) => (
                <tr key={grade.id} className="border-b border-border">
                  <th
                    scope="row"
                    className={`${td} sticky start-0 bg-surface text-start font-semibold whitespace-nowrap`}
                  >
                    {grade.name}
                  </th>
                  {items.map((item) => {
                    const key = cellKey(grade.id, item.id)
                    const amount = savedAmount(grade, item.id)
                    return (
                      <td key={item.id} className={cells ? "min-w-amount px-1 py-1" : tdEnd}>
                        {cells ? (
                          <AmountInput
                            aria-label={`${item.name}، ${grade.name}`}
                            aria-invalid={Boolean(cells[key]?.trim() && !parseAmount(cells[key]))}
                            value={cells[key] ?? ""}
                            onChange={(value) => onChange(key, value)}
                          />
                        ) : amount ? (
                          <Amount value={amount} />
                        ) : (
                          <span className="text-text-muted">—</span>
                        )}
                      </td>
                    )
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Card>
  )
}

/** ما يُكتب مع كل قرار يغيّر مرتبات: رقمه، وشهر سريانه، ومستنده. */
export type Decision = { ref: string; note: string; from: string; file: AttachmentRef | null }

export const newDecision = (from: string): Decision => ({ ref: "", note: "", from, file: null })

export const decisionBody = (draft: Decision) => ({
  decision_ref: draft.ref.trim(),
  effective_from: draft.from,
  note: draft.note.trim(),
  attachment: draft.file?.id ?? null,
})

/** ما ينقص القرار قبل حفظه. */
export const decisionGap = (draft: Decision) =>
  !draft.ref.trim() ? "اكتب رقم القرار." : !draft.file ? "أرفق القرار." : null

export function DecisionFields({
  draft,
  earliest,
  monthHint,
  errors,
  onChange,
}: {
  draft: Decision
  earliest: string
  monthHint: string
  errors: Record<string, string[]>
  onChange: (patch: Partial<Decision>) => void
}) {
  return (
    <div className="grid gap-4 md:grid-cols-2">
      <Field label="رقم القرار" error={errors.decision_ref?.[0]}>
        {(props) => (
          <Input
            {...props}
            dir="auto"
            maxLength={200}
            value={draft.ref}
            onChange={(event) => onChange({ ref: event.target.value })}
          />
        )}
      </Field>
      <Field label="يسري من شهر" error={errors.effective_from?.[0]} hint={monthHint}>
        {(props) => (
          <MonthSelect
            {...props}
            from={earliest}
            count={13}
            placeholder={null}
            value={draft.from}
            onChange={(from) => onChange({ from })}
          />
        )}
      </Field>
      <Field label="ملاحظة (اختياري)" error={errors.note?.[0]}>
        {(props) => (
          <Textarea
            {...props}
            rows={2}
            maxLength={500}
            value={draft.note}
            onChange={(event) => onChange({ note: event.target.value })}
          />
        )}
      </Field>
      <AttachmentInput
        label="مستند القرار"
        value={draft.file}
        onChange={(file) => onChange({ file })}
        error={errors.attachment?.[0]}
      />
    </div>
  )
}
