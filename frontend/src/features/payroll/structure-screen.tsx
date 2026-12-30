"use client"

import * as React from "react"

import { errorMessage, fieldErrors } from "@/api/client"
import {
  payrollApi,
  usePayrollMutation,
  useScaleEffect,
  useStructure,
  useStructureHistory,
  type ScaleAmounts,
  type StaffCategory,
  type Structure,
  type StructureGrade,
} from "@/api/payroll"
import { ActionDialog } from "@/components/action-dialog"
import { Amount, Code, MonthText } from "@/components/amount"
import { PageHeader } from "@/components/page"
import { QueryState } from "@/components/query-state"
import { Button } from "@/components/ui/button"
import { Card } from "@/components/ui/card"
import { EmptyState, InlineMessage } from "@/components/ui/feedback"
import {
  cellKey,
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
import { HistoryCard } from "@/features/payroll/history-card"
import { PendingScale, ScaleEffect, ScaleHistory } from "@/features/payroll/scale-decisions"
import { PayLines, td, tdEnd, th, thEnd } from "@/features/payroll/shared"
import { formatCount } from "@/lib/format"
import { useUnsaved } from "@/lib/use-unsaved"

const FORM_ID = "salary-structure"
const LISTS: { category: StaffCategory; title: string }[] = [
  { category: "FACULTY", title: "الدرجات العلمية" },
  { category: "STAFF", title: "الدرجات الوظيفية" },
]

/** المعطَّلة تبقى ظاهرة ما دام عليها أحد: مبالغها تُصرف. */
const listed = (structure: Structure, category: StaffCategory) =>
  structure.grades.filter((row) => row.category === category && (row.is_active || row.holders > 0))

function GradesTable({ title, grades }: { title: string; grades: StructureGrade[] }) {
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
                <th scope="col" className={th}>
                  الدرجة
                </th>
                {grades[0]?.groups.map((group) => (
                  <th key={group.kind} scope="col" className={thEnd}>
                    {group.label}
                  </th>
                ))}
                <th scope="col" className={thEnd}>
                  المجموع الشهري
                </th>
                <th scope="col" className={thEnd}>
                  العدد
                </th>
              </tr>
            </thead>
            <tbody>
              {grades.map((grade) => (
                <tr
                  key={grade.id}
                  className="border-b border-border transition-colors duration-hover hover:bg-row-hover"
                >
                  <th scope="row" className={`${td} text-start font-regular`}>
                    <span className="font-semibold">{grade.name}</span>
                    {grade.is_active ? null : <span className="text-text-muted"> · معطَّلة</span>}
                    {grade.lines.length === 0 ? (
                      <span className="block text-text-muted">بلا مبالغ بعد</span>
                    ) : (
                      <PayLines lines={grade.lines} />
                    )}
                  </th>
                  {grade.groups.map((group) => (
                    <td key={group.kind} className={tdEnd}>
                      <Amount value={group.amount} />
                    </td>
                  ))}
                  <td className={`${tdEnd} font-semibold`}>
                    <Amount value={grade.total} />
                  </td>
                  <td className={tdEnd}>{formatCount(grade.holders)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Card>
  )
}

/** أثر المبالغ قبل إرسالها، كما يحسبه الخادم. */
function Preview({ body }: { body: ScaleAmounts }) {
  const query = useScaleEffect(JSON.stringify(body))
  if (query.error) {
    return <InlineMessage tone="danger">{errorMessage(query.error)}</InlineMessage>
  }
  if (!query.data) return <p className="text-sm text-text-muted">يُحسب أثر المبالغ…</p>
  return (
    <ScaleEffect
      employees={query.data.employees}
      difference={query.data.difference}
      leftOut={query.data.left_out}
    />
  )
}

/** ما لم يُعتمد من آخر طلب (أُرجع أو سُحب) يبدأ منه التصحيح. */
function unapproved(structure: Structure): Cells {
  const rows = structure.request?.rows ?? []
  return Object.fromEntries(
    rows.flatMap((row) =>
      row.grade === null
        ? []
        : row.cells.map((cell) => [cellKey(row.grade ?? 0, cell.component), written(cell.after)])
    )
  )
}

function Editor({ data, onDone }: { data: Structure; onDone: (sent: boolean) => void }) {
  // ما بُني عليه التعديل: قراءة أحدث لا تبدّل الخانات تحت يد كاتبها، والخادم يرفض البصمة القديمة.
  const [start] = React.useState(data)
  const saved = React.useMemo(() => gradeCells(start.grades, start.items), [start])
  const [cells, setCells] = React.useState<Cells>(() => {
    const last = unapproved(start)
    return Object.fromEntries(Object.entries(saved).map(([key, text]) => [key, last[key] ?? text]))
  })
  const [draft, setDraft] = React.useState(() => newDecision(start.earliest_month))
  const [reviewing, setReviewing] = React.useState(false)
  const changed = changedCells(saved, cells)
  const body = changed && { grades: gradeAmounts(changed, start.grades, start.items) }
  useUnsaved(
    FORM_ID,
    body === null || body.grades.length > 0 || Boolean(draft.ref || draft.note || draft.file)
  )
  const send = usePayrollMutation(
    () =>
      payrollApi.submitScale({
        grades: body?.grades ?? [],
        version: start.version,
        ...decisionBody(draft),
      }),
    () => onDone(true)
  )
  const reason =
    body === null
      ? "في إحدى الخانات ما ليس مبلغاً. اكتب أرقاماً وخانتين على الأكثر."
      : body.grades.length === 0
        ? "لم يتغير مبلغ بعد."
        : decisionGap(draft)
  return (
    <>
      <InlineMessage tone="info">
        هنا الراتب الأساسي والعلاوات في الشهر. البدلات يضعها المدير المالي في شاشة البدلات.
      </InlineMessage>
      {LISTS.map(({ category, title }) => (
        <GradeGrid
          key={category}
          title={title}
          grades={listed(start, category)}
          items={start.items}
          cells={cells}
          onChange={(key, value) => {
            send.reset()
            setCells((old) => ({ ...old, [key]: value }))
          }}
        />
      ))}
      <Card title="قرار الهيكل">
        <div className="flex flex-col gap-4">
          <DecisionFields
            draft={draft}
            earliest={start.earliest_month}
            monthHint="شهر صُرف كشفه لا يتغير."
            errors={fieldErrors(send.error)}
            onChange={(patch: Partial<Decision>) => {
              send.reset()
              setDraft((old) => ({ ...old, ...patch }))
            }}
          />
          <div className="flex flex-wrap justify-end gap-2">
            <Button variant="quiet" onClick={() => onDone(false)}>
              ترك التعديل
            </Button>
            <ActionDialog
              trigger="مراجعة وإرسال"
              triggerVariant="primary"
              title="إرسال الهيكل إلى المدير المالي"
              description={
                <>
                  القرار <Code>{draft.ref.trim()}</Code>، من <MonthText value={draft.from} />. لا
                  يتغير مبلغ درجة ولا مرتب أحد قبل اعتماده.
                </>
              }
              confirmLabel="إرسال للاعتماد"
              mutation={send}
              disabledReason={reason}
              onOpenChange={setReviewing}
            >
              {reviewing && body ? <Preview body={body} /> : null}
            </ActionDialog>
          </div>
        </div>
      </Card>
    </>
  )
}

/** ما جرى للطلب الأخير إن لم يُعتمد: ينتظر، أو أُرجع بسببه، أو سحبه صاحبه. */
function LastRequest({ structure }: { structure: Structure }) {
  const { request } = structure
  if (!request) return null
  if (request.status === "PENDING") return <PendingScale decision={request} structure={structure} />
  if (request.status === "RETURNED") {
    return (
      <InlineMessage tone="warning">
        أرجع {request.decided_by} قرار <Code>{request.decision_ref}</Code>: {request.reason}
        {structure.can_prepare ? ". «تعديل الهيكل» يبدأ من مبالغه." : null}
      </InlineMessage>
    )
  }
  return structure.can_prepare ? (
    <InlineMessage tone="info">
      سُحب قرار <Code>{request.decision_ref}</Code> قبل اعتماده. «تعديل الهيكل» يبدأ من مبالغه.
    </InlineMessage>
  ) : null
}

/**
 * الهيكل الراتبي (الشاشة 6، القالب و، السؤال 295): الدرجات ومبالغها، بلا أسماء. يكتب معدّ الرواتب
 * الراتب الأساسي والعلاوات ويرسلها، ويعتمدها المدير المالي (R30). ومرتب كل اسم في شاشة العاملين.
 */
export function StructureScreen() {
  const query = useStructure()
  const [editing, setEditing] = React.useState(false)
  const [sent, setSent] = React.useState(false)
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
  const waiting = structure.request?.status === "PENDING"
  return (
    <div className="flex flex-1 flex-col">
      <PageHeader
        title="الهيكل الراتبي"
        description={
          <>
            المبلغ الشهري المعتمد لكل درجة. العلاوات لمن يستحقها بحالته الاجتماعية.
            {structure.last_paid_month ? (
              <>
                {" "}
                آخر كشف صُرف <MonthText value={structure.last_paid_month} />.
              </>
            ) : null}
          </>
        }
        actions={
          structure.can_prepare && !editing && !waiting && structure.grades.length > 0 ? (
            <Button
              onClick={() => {
                setSent(false)
                setEditing(true)
              }}
            >
              تعديل الهيكل
            </Button>
          ) : null
        }
      />
      <div className="flex flex-1 flex-col gap-5">
        {sent ? <InlineMessage tone="success">أُرسل الهيكل إلى المدير المالي.</InlineMessage> : null}
        {editing ? (
          <Editor
            data={structure}
            onDone={(done) => {
              setEditing(false)
              setSent(done)
            }}
          />
        ) : (
          <>
            <LastRequest structure={structure} />
            {LISTS.map(({ category, title }) => (
              <GradesTable key={category} title={title} grades={listed(structure, category)} />
            ))}
            <HistoryCard
              title="قرارات الهيكل"
              hint="كل قرار غيّر مبلغ درجة أو بدلاً، من الأحدث."
              useRows={useStructureHistory}
            >
              {(rows) => <ScaleHistory decisions={rows} />}
            </HistoryCard>
          </>
        )}
      </div>
    </div>
  )
}
