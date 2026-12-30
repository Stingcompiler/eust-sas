"use client"

import * as React from "react"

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
import { PageHeader } from "@/components/page"
import { QueryState } from "@/components/query-state"
import { Button } from "@/components/ui/button"
import { Card } from "@/components/ui/card"
import { InlineMessage, StatusBadge } from "@/components/ui/feedback"
import { Checkbox } from "@/components/ui/field"
import {
  changedCells,
  decisionBody,
  DecisionFields,
  decisionGap,
  gradeAmounts,
  gradeCells,
  GradeGrid,
  newDecision,
  written,
  type Cells,
  type Decision,
} from "@/features/payroll/grade-grid"
import { Positions, SalaryItems } from "@/features/payroll/salary-items"
import { CATEGORIES } from "@/features/payroll/shared"
import { employeeCount } from "@/lib/format"
import { useUnsaved } from "@/lib/use-unsaved"

const FORM_ID = "allowances-decision"
const TITLES: Record<StaffCategory, string> = {
  STAFF: "بدلات الدرجات الوظيفية",
  FACULTY: "بدلات الدرجات العلمية",
}

const allowanceItems = (data: Allowances) =>
  data.items.filter(
    (item) => item.kind === "ALLOWANCE" && item.amount_source === "GRADE" && item.is_active
  )

const liveGrades = (data: Allowances, category: StaffCategory) =>
  data.grades.filter((row) => row.category === category && row.is_active)

const cellsOf = (data: Allowances): Cells => ({
  ...gradeCells(data.grades, allowanceItems(data)),
  ...Object.fromEntries(data.positions.map((row) => [`p${row.id}`, written(row.amount)])),
})

/** ما تغيّر وحده. `null` إن كُتب في خانة ما ليس مبلغاً. */
function readCells(data: Allowances, cells: Cells, cash: boolean): AllowanceAmounts | null {
  const changed = changedCells(cellsOf(data), cells)
  if (changed === null) return null
  return {
    grades: gradeAmounts(changed, data.grades, allowanceItems(data)),
    positions: data.positions.flatMap((row) => {
      const amount = changed.get(`p${row.id}`)
      return amount === undefined ? [] : [{ position: row.id, amount }]
    }),
    cash_substitute: cash,
  }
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
  const [draft, setDraft] = React.useState(() => newDecision(start.earliest_month))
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
        ...decisionBody(draft),
      }),
    () => onDone(true)
  )
  const change = (patch: Partial<Decision>) => {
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
        : decisionGap(draft)
  return (
    <>
      {CATEGORIES.map(({ value }) => (
        <GradeGrid
          key={value}
          title={TITLES[value]}
          grades={liveGrades(start, value)}
          items={allowanceItems(start)}
          cells={cells}
          onChange={write}
        />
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
          <DecisionFields
            draft={draft}
            earliest={start.earliest_month}
            monthHint="شهر صُرف كشفه لا يتغير."
            errors={fieldErrors(save.error)}
            onChange={change}
          />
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
            حُفظ قرار البدلات. تجده في قرارات الهيكل الراتبي.
          </InlineMessage>
        ) : null}
        {data.can_edit && data.request_waiting && !editing ? (
          <InlineMessage tone="info">
            طلب مرتبات أسماء ينتظر اعتمادك بالبدلات الحالية. اعتمده أو أرجعه من شاشة العاملين، ثم
            عدّل البدلات.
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
              <GradeGrid
                key={value}
                title={TITLES[value]}
                grades={liveGrades(data, value)}
                items={allowanceItems(data)}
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
