"use client"

import * as React from "react"

import type { AttachmentRef } from "@/api/access"
import { errorMessage, fieldErrors } from "@/api/client"
import {
  payrollApi,
  usePayrollMutation,
  useStructure,
  useStructureHistory,
  type Structure,
  type StructureRow,
} from "@/api/payroll"
import { ActionDialog } from "@/components/action-dialog"
import { Amount, Code, MonthText } from "@/components/amount"
import { AttachmentInput } from "@/components/attachment"
import { rowsOf } from "@/components/data-table"
import { ActionBar, PageHeader } from "@/components/page"
import { QueryState } from "@/components/query-state"
import { AmountInput, MonthSelect } from "@/components/typed-inputs"
import { Button } from "@/components/ui/button"
import { Card } from "@/components/ui/card"
import { EmptyState, InlineMessage } from "@/components/ui/feedback"
import { Field, Input, Textarea } from "@/components/ui/field"
import { EmployeeName, StructureChanges, td, tdEnd, th, thEnd } from "@/features/payroll/shared"
import { asMoney, formatMoney, parseAmount } from "@/lib/format"
import { useUnsaved } from "@/lib/use-unsaved"

const FORM_ID = "salary-structure"

/** ما كُتب في خلايا الجدول: مفتاحه الموظف والمكوّن. ما لم يُكتب يبقى كما هو في الخادم. */
type Edits = Record<string, string>
const cellKey = (employee: number, component: number) => `${employee}-${component}`

const savedAmount = (row: StructureRow, component: number): string | null =>
  row.lines.find((line) => line.component.id === component)?.amount ?? null

/** السطور التي تغيّرت وحدها تدخل القرار. خلية أُفرغت تُنهي مكوّنها. */
function readEdits(structure: Structure, edits: Edits) {
  const lines: { employee: number; component: number; amount: string }[] = []
  const errors: Record<string, string> = {}
  for (const row of structure.rows) {
    for (const component of structure.components) {
      const key = cellKey(row.employee.id, component.id)
      const text = edits[key]
      if (text === undefined) continue
      const amount = text.trim() ? parseAmount(text) : "0.00"
      if (!amount) {
        errors[key] = "اكتب مبلغاً بأرقام وخانتين على الأكثر."
        continue
      }
      if (amount === (savedAmount(row, component.id) ?? "0.00")) continue
      lines.push({ employee: row.employee.id, component: component.id, amount })
    }
  }
  return { lines, errors }
}

function StructureTable({
  structure,
  edits,
  errors,
  onEdit,
}: {
  structure: Structure
  /** null: عرض بلا تعديل. */
  edits: Edits | null
  errors: Record<string, string>
  onEdit: (key: string, text: string) => void
}) {
  if (structure.rows.length === 0) {
    return <EmptyState title="لا موظفين نشطين بعد">يسجّلهم معدّ الرواتب في شاشة الموظفين.</EmptyState>
  }
  return (
    <div className="overflow-x-auto">
      <table className="w-full table-wide border-collapse text-sm">
        <caption className="sr-only">الهيكل الراتبي بالموظفين</caption>
        <thead>
          <tr className="bg-surface-alt text-text-muted">
            <th scope="col" className={th}>
              الموظف
            </th>
            <th scope="col" className={th}>
              الدرجة
            </th>
            {structure.components.map((component) => (
              <th key={component.id} scope="col" className={thEnd}>
                {component.name}
              </th>
            ))}
            <th scope="col" className={thEnd}>
              المجموع الشهري
            </th>
          </tr>
        </thead>
        <tbody>
          {structure.rows.map((row) => (
            <tr
              key={row.employee.id}
              className="border-b border-border transition-colors duration-hover hover:bg-row-hover"
            >
              <th scope="row" className={`${td} font-regular text-start`}>
                <EmployeeName employee={row.employee} />
              </th>
              <td className={td}>
                {row.grade} <Code className="text-text-muted">{row.salary_account}</Code>
              </td>
              {structure.components.map((component) => {
                const key = cellKey(row.employee.id, component.id)
                const saved = savedAmount(row, component.id)
                if (!edits) {
                  return (
                    <td key={component.id} className={tdEnd}>
                      {saved ? (
                        <Amount value={saved} />
                      ) : (
                        <span className="text-text-muted">—</span>
                      )}
                    </td>
                  )
                }
                const problem = errors[key]
                return (
                  <td key={component.id} className="px-3 py-1 text-end align-top">
                    <div className="ms-auto w-amount">
                      <AmountInput
                        aria-label={`${component.name}، ${row.employee.name}`}
                        aria-invalid={problem ? true : undefined}
                        aria-describedby={problem ? `problem-${key}` : undefined}
                        value={edits[key] ?? (saved ? formatMoney(asMoney(saved)) : "")}
                        onChange={(text) => onEdit(key, text)}
                      />
                    </div>
                    {problem ? (
                      <p
                        id={`problem-${key}`}
                        className="mt-1 text-sm text-danger dark:text-danger-strong"
                      >
                        {problem}
                      </p>
                    ) : null}
                  </td>
                )
              })}
              <td className={`${tdEnd} font-semibold`}>
                <Amount value={row.total} />
              </td>
            </tr>
          ))}
        </tbody>
        <tfoot>
          <tr className="border-t-2 border-border-strong font-bold">
            <th
              scope="row"
              colSpan={2 + structure.components.length}
              className={`${td} text-start font-bold`}
            >
              مجموع الهيكل الشهري{edits ? " قبل هذا القرار" : ""}
            </th>
            <td className={tdEnd}>
              <Amount value={structure.total} />
            </td>
          </tr>
        </tfoot>
      </table>
    </div>
  )
}

const NO_DECISION = {
  ref: "",
  from: "",
  note: "",
  file: null as AttachmentRef | null,
}

/** قرار تعديل الهيكل (R30): الوكيل وحده، بمستند، ويسري من أول شهر لم يُصرف كشفه. */
function DecisionForm({ structure, onClose }: { structure: Structure; onClose: () => void }) {
  const [edits, setEdits] = React.useState<Edits>({})
  const [decision, setDecision] = React.useState({
    ...NO_DECISION,
    from: structure.earliest_month,
  })
  const read = readEdits(structure, edits)
  const dirty = Boolean(Object.keys(edits).length || decision.ref || decision.note || decision.file)
  useUnsaved(FORM_ID, dirty)
  const save = usePayrollMutation(
    () =>
      payrollApi.changeStructure({
        decision_ref: decision.ref.trim(),
        effective_from: decision.from,
        note: decision.note.trim(),
        attachment: decision.file?.id ?? null,
        lines: read.lines,
      }),
    onClose
  )
  const errors = fieldErrors(save.error)
  const change = (patch: Partial<typeof decision>) => {
    save.reset()
    setDecision((old) => ({ ...old, ...patch }))
  }
  const reason =
    Object.values(read.errors)[0] ??
    (read.lines.length === 0
      ? "غيّر مبلغاً واحداً على الأقل."
      : !decision.ref.trim()
        ? "اكتب رقم القرار."
        : !decision.file
          ? "أرفق القرار."
          : null)
  return (
    <>
      <Card title="القرار">
        <div className="grid gap-4 md:grid-cols-2">
          <Field label="رقم القرار" error={errors.decision_ref?.[0]}>
            {(props) => (
              <Input
                {...props}
                dir="auto"
                maxLength={200}
                value={decision.ref}
                onChange={(event) => change({ ref: event.target.value })}
              />
            )}
          </Field>
          <Field
            label="يسري من شهر"
            error={errors.effective_from?.[0]}
            hint="السطر السابق يُنهى في آخر يوم قبله، ويبقى في التاريخ."
          >
            {(props) => (
              <MonthSelect
                {...props}
                from={structure.earliest_month}
                count={13}
                placeholder={null}
                value={decision.from}
                onChange={(from) => change({ from })}
              />
            )}
          </Field>
          <Field label="ملاحظة (اختياري)" error={errors.note?.[0]}>
            {(props) => (
              <Textarea
                {...props}
                rows={2}
                maxLength={500}
                value={decision.note}
                onChange={(event) => change({ note: event.target.value })}
              />
            )}
          </Field>
          <AttachmentInput
            label="مستند القرار"
            value={decision.file}
            onChange={(file) => change({ file })}
            error={errors.attachment?.[0]}
          />
        </div>
      </Card>
      <Card title="المبالغ الشهرية">
        <p className="pb-3 text-sm text-text-muted">
          غيّر ما يشمله القرار وحده. المبلغ الفارغ يُنهي المكوّن.
        </p>
        <StructureTable
          structure={structure}
          edits={edits}
          errors={read.errors}
          onEdit={(key, text) => {
            save.reset()
            setEdits((old) => ({ ...old, [key]: text }))
          }}
        />
      </Card>
      <ActionBar
        status={
          save.error ? (
            <InlineMessage tone="danger">{errorMessage(save.error)}</InlineMessage>
          ) : dirty ? (
            <p>القرار لم يُسجَّل بعد.</p>
          ) : null
        }
      >
        <Button variant="secondary" disabled={save.isPending} onClick={onClose}>
          إلغاء
        </Button>
        <ActionDialog
          trigger="تسجيل القرار"
          triggerVariant="primary"
          title="تسجيل قرار الهيكل"
          description={
            <>
              يتغير الهيكل من <MonthText value={decision.from} /> بالقرار{" "}
              <Code>{decision.ref.trim()}</Code>، ويصير كل كشف لم يُصرف لهذا الشهر أو بعده قديماً.
              القرار المسجَّل لا يُعدَّل ولا يُحذف.
            </>
          }
          confirmLabel="تسجيل القرار"
          mutation={save}
          disabledReason={reason}
        />
      </ActionBar>
    </>
  )
}

function History() {
  const [open, setOpen] = React.useState(false)
  const query = useStructureHistory(open)
  const rows = rowsOf(query)
  return (
    <Card
      title="كل القرارات"
      actions={
        <Button variant="quiet" aria-expanded={open} onClick={() => setOpen(!open)}>
          {open ? "إخفاء" : "عرض"}
        </Button>
      }
    >
      {!open ? (
        <p className="text-sm text-text-muted">تاريخ الهيكل قراراً قراراً، من الأحدث.</p>
      ) : !query.data ? (
        <QueryState query={query} />
      ) : rows.length === 0 ? (
        <EmptyState title="لا قرارات بعد" />
      ) : (
        <div className="flex flex-col gap-3">
          <StructureChanges changes={rows} />
          {query.hasNextPage ? (
            <Button
              variant="secondary"
              className="self-center"
              loading={query.isFetchingNextPage}
              onClick={() => void query.fetchNextPage()}
            >
              عرض المزيد
            </Button>
          ) : null}
        </div>
      )}
    </Card>
  )
}

/** الهيكل الراتبي (الشاشة 6، القالب و): الساري هذا الشهر، وما تغيّر منذ آخر كشف، وتاريخه كله. */
export function StructureScreen() {
  const query = useStructure()
  const [editing, setEditing] = React.useState(false)
  const structure = query.data
  if (!structure) {
    return (
      <>
        <PageHeader title="الهيكل الراتبي" />
        <Card>
          <QueryState query={query} />
        </Card>
      </>
    )
  }
  return (
    <div className="flex flex-1 flex-col">
      <PageHeader
        title="الهيكل الراتبي"
        description={
          <>
            الساري في <MonthText value={structure.month} />
            {structure.last_paid_month ? (
              <>
                {" "}
                · آخر كشف صُرف <MonthText value={structure.last_paid_month} />
              </>
            ) : null}
          </>
        }
        actions={
          structure.can_change && !editing && structure.rows.length > 0 ? (
            <Button onClick={() => setEditing(true)}>قرار تعديل</Button>
          ) : null
        }
      />
      <div className="flex flex-1 flex-col gap-5">
        {editing ? (
          <DecisionForm structure={structure} onClose={() => setEditing(false)} />
        ) : (
          <>
            <Card title="المكوّنات الشهرية">
              <StructureTable structure={structure} edits={null} errors={{}} onEdit={() => {}} />
            </Card>
            <Card title="تغييرات الهيكل منذ آخر كشف">
              {structure.changes.length > 0 ? (
                <StructureChanges changes={structure.changes} />
              ) : (
                <p className="text-sm text-text-muted">لم يتغير الهيكل منذ آخر كشف صُرف.</p>
              )}
            </Card>
            <History />
          </>
        )}
      </div>
    </div>
  )
}
