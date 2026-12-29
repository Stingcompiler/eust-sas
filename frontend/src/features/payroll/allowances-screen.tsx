"use client"

import * as React from "react"

import type { AttachmentRef } from "@/api/access"
import { errorMessage, fieldErrors } from "@/api/client"
import {
  payrollApi,
  useAllowanceEffect,
  useAllowances,
  usePayrollMutation,
  type AllowanceAmounts,
  type Allowances,
  type StaffCategory,
} from "@/api/payroll"
import { ActionDialog } from "@/components/action-dialog"
import { Amount, Code, MonthText } from "@/components/amount"
import { AttachmentInput } from "@/components/attachment"
import { PageHeader } from "@/components/page"
import { QueryState } from "@/components/query-state"
import { AmountInput, MonthSelect } from "@/components/typed-inputs"
import { Button } from "@/components/ui/button"
import { Card } from "@/components/ui/card"
import { EmptyState, InlineMessage, StatusBadge } from "@/components/ui/feedback"
import { Checkbox, Field, Input, Textarea } from "@/components/ui/field"
import { Positions, SalaryItems } from "@/features/payroll/salary-items"
import { CATEGORIES, td, tdEnd, th, thEnd } from "@/features/payroll/shared"
import { asMoney, employeeCount, formatMoney, isZero, parseAmount } from "@/lib/format"
import { useUnsaved } from "@/lib/use-unsaved"

const FORM_ID = "allowances-decision"
const TITLES: Record<StaffCategory, string> = {
  STAFF: "بدلات الدرجات الوظيفية",
  FACULTY: "بدلات الدرجات العلمية",
}

const cellKey = (grade: number, item: number) => `g${grade}:${item}`
const written = (value: string | undefined) =>
  value === undefined || isZero(value) ? "" : formatMoney(asMoney(value))

const allowanceItems = (data: Allowances) =>
  data.items.filter(
    (item) => item.kind === "ALLOWANCE" && item.amount_source === "GRADE" && item.is_active
  )

const savedAmount = (grade: Allowances["grades"][number], item: number) =>
  grade.amounts.find((row) => row.component === item)?.amount

/** ما في الخانات عند بدء التعديل: الصفر خانة فارغة. */
function cellsOf(data: Allowances): Record<string, string> {
  const items = allowanceItems(data)
  return Object.fromEntries([
    ...data.grades.flatMap((grade) =>
      items.map((item) => [cellKey(grade.id, item.id), written(savedAmount(grade, item.id))])
    ),
    ...data.positions.map((row) => [`p${row.id}`, written(row.amount)]),
  ])
}

/** ما تغيّر وحده. `null` إن كُتب في خانة ما ليس مبلغاً. */
function readCells(
  data: Allowances,
  cells: Record<string, string>,
  cash: boolean
): AllowanceAmounts | null {
  const start = cellsOf(data)
  const amounts = new Map<string, string>()
  for (const [key, text] of Object.entries(cells)) {
    const amount = text.trim() ? parseAmount(text) : asMoney("0.00")
    if (amount === null) return null
    if (written(amount) !== start[key]) amounts.set(key, amount)
  }
  return {
    grades: data.grades.flatMap((grade) =>
      allowanceItems(data).flatMap((item) => {
        const amount = amounts.get(cellKey(grade.id, item.id))
        return amount === undefined ? [] : [{ grade: grade.id, component: item.id, amount }]
      })
    ),
    positions: data.positions.flatMap((row) => {
      const amount = amounts.get(`p${row.id}`)
      return amount === undefined ? [] : [{ position: row.id, amount }]
    }),
    cash_substitute: cash,
  }
}

function GradeAllowances({
  data,
  category,
  cells,
  onChange,
}: {
  data: Allowances
  category: StaffCategory
  cells: Record<string, string> | null
  onChange: (key: string, value: string) => void
}) {
  const items = allowanceItems(data)
  const grades = data.grades.filter((row) => row.category === category && row.is_active)
  return (
    <Card title={TITLES[category]}>
      {grades.length === 0 ? (
        <EmptyState title="لا درجات بعد">يُنشئها معدّ الرواتب في شاشة الدرجات.</EmptyState>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full table-wide border-collapse text-sm">
            <caption className="sr-only">{TITLES[category]}</caption>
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

function CashSubstitute({
  open,
  onChange,
}: {
  open: boolean
  onChange: ((open: boolean) => void) | null
}) {
  return (
    <Card
      title="البديل النقدي"
      actions={
        onChange ? null : (
          <StatusBadge tone={open ? "success" : "neutral"}>{open ? "يُصرف" : "لا يُصرف"}</StatusBadge>
        )
      }
    >
      <div className="flex flex-col gap-3 text-sm">
        <p className="text-text-secondary">
          يُحسب من بنود الراتب الأساسي الداخلة فيه: مرتب شهر في السنة لغير المتزوج، وشهرين للمتزوج،
          وثلاثة لمن له أبناء. ويُصرف كل شهر جزء من اثني عشر.
        </p>
        {onChange ? (
          <Checkbox
            label="يُصرف البديل النقدي كل شهر"
            checked={open}
            onChange={(event) => onChange(event.target.checked)}
          />
        ) : null}
      </div>
    </Card>
  )
}

/** أثر القرار قبل تسجيله، كما يحسبه الخادم. */
function Effect({ body }: { body: AllowanceAmounts }) {
  const query = useAllowanceEffect(JSON.stringify(body))
  if (query.error) {
    return <InlineMessage tone="danger">{errorMessage(query.error)}</InlineMessage>
  }
  if (!query.data) return <p className="text-sm text-text-muted">يُحسب أثر القرار…</p>
  const { employees, difference, left_out: leftOut } = query.data
  return (
    <div className="flex flex-col gap-3 text-sm">
      <p>
        {employees === 0 ? (
          "لا يتغير مرتب أحد الآن: لا أحد على هذه الدرجات أو الوظائف له مرتب معتمد."
        ) : (
          <>
            يتغير مرتب {employeeCount(employees)}. الفرق الشهري{" "}
            <Amount value={difference} className="font-semibold" />.
          </>
        )}
      </p>
      {leftOut.length > 0 ? (
        <InlineMessage tone="warning">
          لا يمس القرار هؤلاء حتى يُعتمد مرتبهم، لأن له تغييراً لم يُرسل بعد:{" "}
          {leftOut.map((row) => row.name).join("، ")}.
        </InlineMessage>
      ) : null}
    </div>
  )
}

function Editor({ data, onDone }: { data: Allowances; onDone: (saved: boolean) => void }) {
  // ما بُني عليه التعديل: قراءة أحدث لا تبدّل الخانات تحت يد كاتبها، والخادم يرفض البصمة القديمة.
  const [start] = React.useState(data)
  const [cells, setCells] = React.useState(() => cellsOf(start))
  const [cash, setCash] = React.useState(start.cash_substitute)
  const [reviewing, setReviewing] = React.useState(false)
  const [draft, setDraft] = React.useState({
    ref: "",
    note: "",
    from: start.earliest_month,
    file: null as AttachmentRef | null,
  })
  const body = readCells(start, cells, cash)
  const changed =
    body !== null &&
    (body.grades.length > 0 || body.positions.length > 0 || cash !== start.cash_substitute)
  useUnsaved(FORM_ID, changed || body === null || Boolean(draft.ref || draft.note || draft.file))
  const save = usePayrollMutation(
    () =>
      payrollApi.changeAllowances({
        ...(body ?? { grades: [], positions: [], cash_substitute: cash }),
        version: start.version,
        decision_ref: draft.ref.trim(),
        effective_from: draft.from,
        note: draft.note.trim(),
        attachment: draft.file?.id ?? null,
      }),
    () => onDone(true)
  )
  const errors = fieldErrors(save.error)
  const change = (patch: Partial<typeof draft>) => {
    save.reset()
    setDraft((old) => ({ ...old, ...patch }))
  }
  const write = (key: string, value: string) => {
    save.reset()
    setCells((old) => ({ ...old, [key]: value }))
  }
  const reason =
    body === null
      ? "في إحدى الخانات ما ليس مبلغاً. اكتب أرقاماً وخانتين على الأكثر."
      : !changed
        ? "لم يتغير مبلغ بعد."
        : !draft.ref.trim()
          ? "اكتب رقم القرار."
          : !draft.file
            ? "أرفق القرار."
            : null
  return (
    <>
      {CATEGORIES.map(({ value }) => (
        <GradeAllowances key={value} data={start} category={value} cells={cells} onChange={write} />
      ))}
      <Positions data={start} amounts={cells} onChange={write} />
      <CashSubstitute
        open={cash}
        onChange={(open) => {
          save.reset()
          setCash(open)
        }}
      />
      <Card title="قرار البدلات">
        <div className="flex flex-col gap-4">
          <div className="grid gap-4 md:grid-cols-2">
            <Field label="رقم القرار" error={errors.decision_ref?.[0]}>
              {(props) => (
                <Input
                  {...props}
                  dir="auto"
                  maxLength={200}
                  value={draft.ref}
                  onChange={(event) => change({ ref: event.target.value })}
                />
              )}
            </Field>
            <Field
              label="يسري من شهر"
              error={errors.effective_from?.[0]}
              hint="شهر صُرف كشفه لا يتغير."
            >
              {(props) => (
                <MonthSelect
                  {...props}
                  from={start.earliest_month}
                  count={13}
                  placeholder={null}
                  value={draft.from}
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
                  value={draft.note}
                  onChange={(event) => change({ note: event.target.value })}
                />
              )}
            </Field>
            <AttachmentInput
              label="مستند القرار"
              value={draft.file}
              onChange={(file) => change({ file })}
              error={errors.attachment?.[0]}
            />
          </div>
          <div className="flex flex-wrap justify-end gap-2">
            <Button variant="quiet" onClick={() => onDone(false)}>
              ترك التعديل
            </Button>
            <ActionDialog
              trigger="مراجعة وحفظ"
              triggerVariant="primary"
              title="حفظ قرار البدلات"
              description={
                <>
                  القرار <Code>{draft.ref.trim()}</Code>، من <MonthText value={draft.from} />. يظهر
                  للعميد والوكيل والمراجع الداخلي مع الكشف، ولا يُعدَّل بعد حفظه.
                </>
              }
              confirmLabel="حفظ القرار"
              mutation={save}
              disabledReason={reason}
              onOpenChange={setReviewing}
            >
              {reviewing && body ? <Effect body={body} /> : null}
            </ActionDialog>
          </div>
        </div>
      </Card>
    </>
  )
}

/** البنود والبدلات والوظائف الإدارية (السؤال 294، القالب و): يضعها المدير المالي، ويقرؤها من يقرأ المرتبات. */
export function AllowancesScreen() {
  const query = useAllowances()
  const [editing, setEditing] = React.useState(false)
  const [saved, setSaved] = React.useState(false)
  const { data } = query
  if (!data) {
    return (
      <>
        <PageHeader title="البدلات والبنود" />
        <Card>
          <QueryState query={query} />
        </Card>
      </>
    )
  }
  return (
    <div className="flex flex-1 flex-col">
      <PageHeader
        title="البدلات والبنود"
        description="بدل كل درجة ووظيفة بقرار من المدير المالي، ويسري من أول شهر لم يُصرف."
        actions={
          data.can_edit && !editing ? (
            <Button
              onClick={() => {
                setSaved(false)
                setEditing(true)
              }}
              disabled={data.request_waiting}
            >
              تعديل البدلات
            </Button>
          ) : null
        }
      />
      <div className="flex flex-1 flex-col gap-5">
        {saved ? (
          <InlineMessage tone="success">
            حُفظ قرار البدلات. تجده في تغييرات الهيكل الراتبي.
          </InlineMessage>
        ) : null}
        {data.can_edit && data.request_waiting && !editing ? (
          <InlineMessage tone="info">
            طلب مرتبات ينتظر اعتمادك بالبدلات الحالية. اعتمده أو أرجعه من الهيكل الراتبي، ثم عدّل
            البدلات.
          </InlineMessage>
        ) : null}
        {editing ? (
          <Editor
            data={data}
            onDone={(done) => {
              setEditing(false)
              setSaved(done)
            }}
          />
        ) : (
          <>
            {CATEGORIES.map(({ value }) => (
              <GradeAllowances
                key={value}
                data={data}
                category={value}
                cells={null}
                onChange={() => undefined}
              />
            ))}
            <Positions data={data} amounts={null} onChange={() => undefined} />
            <CashSubstitute open={data.cash_substitute} onChange={null} />
          </>
        )}
        <SalaryItems data={data} locked={editing} />
      </div>
    </div>
  )
}
