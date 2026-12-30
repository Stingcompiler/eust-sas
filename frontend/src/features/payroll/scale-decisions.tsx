"use client"

import * as React from "react"

import { fieldErrors } from "@/api/client"
import { payrollApi, usePayrollMutation, type ScaleDecision, type Structure } from "@/api/payroll"
import { ActionDialog } from "@/components/action-dialog"
import { Amount, Code, DateTimeText, MonthText } from "@/components/amount"
import { AttachmentLink } from "@/components/attachment"
import { Card } from "@/components/ui/card"
import { InlineMessage } from "@/components/ui/feedback"
import { Field, Textarea } from "@/components/ui/field"
import { td, tdEnd, th, thEnd } from "@/features/payroll/shared"
import { employeeCount } from "@/lib/format"
import { cn } from "@/lib/utils"

/** مبالغ القرار: ما يصير لكل درجة، وما كان إن تغيّر. ما لم يمسّه القرار شَرطة. */
function ScaleTable({ decision }: { decision: ScaleDecision }) {
  return (
    <div className="overflow-x-auto">
      <table className="w-full table-wide border-collapse text-sm">
        <caption className="sr-only">مبالغ القرار {decision.decision_ref}</caption>
        <thead>
          <tr className="bg-surface-alt text-text-muted">
            <th scope="col" className={cn(th, "sticky start-0 bg-surface-alt")}>
              الدرجة
            </th>
            {decision.items.map((item) => (
              <th key={item.id} scope="col" className={thEnd}>
                {item.name}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {decision.rows.map((row) => (
            <tr key={`${row.category_label}-${row.name}`} className="border-b border-border">
              <th
                scope="row"
                className={cn(td, "sticky start-0 bg-surface text-start font-regular")}
              >
                <span className="block font-semibold whitespace-nowrap">{row.name}</span>
                <span className="text-text-muted">{row.category_label}</span>
              </th>
              {decision.items.map((item) => {
                const cell = row.cells.find((found) => found.component === item.id)
                return (
                  <td key={item.id} className={tdEnd}>
                    {cell ? (
                      <span className="flex flex-col items-end">
                        <Amount value={cell.after} className="font-semibold" />
                        <span className="text-text-muted">
                          كان <Amount value={cell.before} />
                        </span>
                      </span>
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
  )
}

/** أثره على من مرتبه معتمد على هذه الدرجات: عددهم والفرق، بلا أسماء (السؤال 295). */
export function ScaleEffect({
  employees,
  difference,
  leftOut,
}: {
  employees: number
  difference: string
  leftOut: number
}) {
  return (
    <div className="flex flex-col gap-3 text-sm">
      <p>
        {employees === 0 ? (
          "لا يتغير مرتب أحد الآن: لا أحد على هذه الدرجات له مرتب معتمد."
        ) : (
          <>
            يتغير مرتب {employeeCount(employees)}. الفرق الشهري{" "}
            <Amount value={difference} className="font-semibold" />.
          </>
        )}
      </p>
      {leftOut > 0 ? (
        <InlineMessage tone="warning">
          لا يمس {employeeCount(leftOut)} حتى يُعتمد مرتبهم من شاشة العاملين.
        </InlineMessage>
      ) : null}
    </div>
  )
}

function Heading({ decision }: { decision: ScaleDecision }) {
  return (
    <div className="flex flex-wrap items-baseline justify-between gap-2 text-sm">
      <p>
        <span className="font-semibold">
          {decision.kind === "ALLOWANCES" ? "قرار بدلات" : "قرار"}{" "}
          <Code>{decision.decision_ref}</Code> · يسري من{" "}
          <MonthText value={decision.effective_from} />
        </span>
        <span className="block text-text-muted">
          {decision.kind === "ALLOWANCES" ? "حفظه" : "أرسله"} {decision.created_by} في{" "}
          <DateTimeText value={decision.created_at} />
          {decision.kind === "PAY" && decision.decided_at ? (
            <>
              ، واعتمده {decision.decided_by} في <DateTimeText value={decision.decided_at} />
            </>
          ) : null}
          {decision.note ? <> · {decision.note}</> : null}
        </span>
      </p>
      <AttachmentLink attachment={decision.attachment} />
    </div>
  )
}

function Return({ decision }: { decision: ScaleDecision }) {
  const [reason, setReason] = React.useState("")
  const send = usePayrollMutation(() => payrollApi.returnScale(decision.id, reason.trim()))
  return (
    <ActionDialog
      trigger="إرجاع"
      title={`إرجاع قرار ${decision.decision_ref}`}
      description="يعود إلى معدّ الرواتب بسببك، ولا يتغير مبلغ درجة."
      confirmLabel="إرجاع الطلب"
      mutation={send}
      canSubmit={reason.trim() !== ""}
    >
      <Field label="سبب الإرجاع" error={fieldErrors(send.error).reason?.[0]}>
        {(props) => (
          <Textarea
            {...props}
            rows={2}
            maxLength={500}
            value={reason}
            onChange={(event) => setReason(event.target.value)}
          />
        )}
      </Field>
    </ActionDialog>
  )
}

/** هيكل ينتظر المدير المالي: يراه كاملاً ثم يعتمده أو يُرجعه، ولا يعدّل مبلغاً (R30). */
export function PendingScale({
  decision,
  structure,
}: {
  decision: ScaleDecision
  structure: Structure
}) {
  const approve = usePayrollMutation(() => payrollApi.approveScale(decision.id))
  const withdraw = usePayrollMutation(() => payrollApi.withdrawScale(decision.id))
  const effect = (
    <ScaleEffect
      employees={decision.employees}
      difference={decision.difference}
      leftOut={decision.left_out}
    />
  )
  return (
    <Card
      title="هيكل ينتظر اعتماد المدير المالي"
      actions={
        <div className="flex flex-wrap gap-2">
          {structure.can_decide ? (
            <>
              <Return decision={decision} />
              <ActionDialog
                trigger="اعتماد"
                triggerVariant="primary"
                title={`اعتماد قرار ${decision.decision_ref}`}
                description={
                  <>
                    تصير مبالغه مبالغ الدرجات من <MonthText value={decision.effective_from} />،
                    والقرار المعتمد لا يُعدَّل ولا يُحذف.
                  </>
                }
                confirmLabel="اعتماد الهيكل"
                mutation={approve}
                disabledReason={
                  decision.stale ? "تغيّر الهيكل بعد الإرسال. أرجعه ليُرسل من جديد." : null
                }
              >
                {effect}
              </ActionDialog>
            </>
          ) : null}
          {structure.can_prepare ? (
            <ActionDialog
              trigger="سحب الطلب"
              title={`سحب قرار ${decision.decision_ref}`}
              description="يُسحب قبل أن يبت فيه المدير المالي. مبالغه تبقى لك لتصحّحها وترسلها من جديد."
              confirmLabel="سحب الطلب"
              mutation={withdraw}
            />
          ) : null}
        </div>
      }
    >
      <div className="flex flex-col gap-4">
        {decision.stale ? (
          <InlineMessage tone="warning">
            تغيّر الهيكل المعتمد أو عُطّل بند بعد الإرسال. لا يُعتمد هذا الطلب، ويُرسل من جديد.
          </InlineMessage>
        ) : null}
        <Heading decision={decision} />
        <ScaleTable decision={decision} />
        {effect}
      </div>
    </Card>
  )
}

/** تاريخ الهيكل قراراً قراراً: مبالغ الدرجات، وقرارات البدلات. */
export function ScaleHistory({ decisions }: { decisions: ScaleDecision[] }) {
  return (
    <ul className="flex flex-col divide-y divide-border">
      {decisions.map((decision) => (
        <li key={decision.id} className="flex flex-col gap-3 py-4">
          <Heading decision={decision} />
          {decision.cash_substitute === null ? null : (
            <p className="text-sm">
              {decision.cash_substitute
                ? "بدأ به صرف البديل النقدي."
                : "توقف به صرف البديل النقدي."}
            </p>
          )}
          <p className="text-sm text-text-secondary">
            {decision.employees === 0 ? (
              "لم يتغير به مرتب أحد."
            ) : (
              <>
                تغيّر به مرتب {employeeCount(decision.employees)}. الفرق الشهري{" "}
                <Amount value={decision.difference} />.
              </>
            )}
          </p>
          {decision.rows.length > 0 ? (
            <details className="text-sm">
              <summary className="mb-2 w-fit cursor-pointer text-primary-strong underline underline-offset-2">
                المبالغ
              </summary>
              <ScaleTable decision={decision} />
            </details>
          ) : null}
        </li>
      ))}
    </ul>
  )
}
