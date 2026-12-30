"use client"

import * as React from "react"

import { fieldErrors } from "@/api/client"
import {
  payrollApi,
  usePayrollMutation,
  type PayChange,
  type PayRequest,
  type PeoplePay,
  type PersonPay,
} from "@/api/payroll"
import { ActionDialog } from "@/components/action-dialog"
import { Amount, Code, DateTimeText, MonthText } from "@/components/amount"
import { AttachmentLink } from "@/components/attachment"
import { Card } from "@/components/ui/card"
import { InlineMessage, StatusBadge } from "@/components/ui/feedback"
import { Field, Textarea } from "@/components/ui/field"
import {
  decisionBody,
  DecisionFields,
  decisionGap,
  newDecision,
} from "@/features/payroll/grade-grid"
import { EmployeeName, PayLines, td, tdEnd, th, thEnd } from "@/features/payroll/shared"
import { employeeCount } from "@/lib/format"
import { useUnsaved } from "@/lib/use-unsaved"
import { cn } from "@/lib/utils"

/** مرتب كل موظف قبل وبعد: مجموعات بنوده بمبلغيها إن تغيّرت، ثم المجموع والفرق. */
function PayTable({
  caption,
  rows,
  pick,
}: {
  caption: string
  rows: PayChange[]
  pick?: { chosen: (id: number) => boolean; toggle: (id: number) => void }
}) {
  return (
    <div className="overflow-x-auto">
      <table className="w-full table-wide border-collapse text-sm">
        <caption className="sr-only">{caption}</caption>
        <thead>
          <tr className="bg-surface-alt text-text-muted">
            {pick ? (
              <th scope="col" className={th}>
                <span className="sr-only">يُرسل</span>
              </th>
            ) : null}
            <th scope="col" className={th}>
              الموظف
            </th>
            <th scope="col" className={th}>
              الدرجة
            </th>
            {rows[0]?.groups.map((group) => (
              <th key={group.kind} scope="col" className={thEnd}>
                {group.label}
              </th>
            ))}
            <th scope="col" className={thEnd}>
              المرتب الحالي
            </th>
            <th scope="col" className={thEnd}>
              الجديد
            </th>
            <th scope="col" className={thEnd}>
              الفرق
            </th>
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => (
            <tr key={row.employee.id} className="border-b border-border">
              {pick ? (
                <td className={td}>
                  <input
                    type="checkbox"
                    aria-label={`إرسال ${row.employee.name}`}
                    className="size-icon accent-primary"
                    checked={pick.chosen(row.employee.id)}
                    onChange={() => pick.toggle(row.employee.id)}
                  />
                </td>
              ) : null}
              <th scope="row" className={cn(td, "text-start font-regular")}>
                <EmployeeName employee={row.employee} />
                <PayLines
                  lines={row.lines.map((line) => ({
                    component: line.component,
                    before: line.before,
                    amount: line.after,
                  }))}
                />
              </th>
              <td className={td}>
                <span className="flex flex-col">
                  <span>{row.grade_name}</span>
                  <span className="text-text-muted">
                    {row.admin_position_name ? `${row.admin_position_name} · ` : null}
                    {row.family_status_label}
                  </span>
                </span>
              </td>
              {row.groups.map((group) => (
                <td key={group.kind} className={tdEnd}>
                  <span className="flex flex-col items-end">
                    <Amount value={group.after} />
                    {group.before === group.after ? null : (
                      <span className="text-text-muted">
                        كان <Amount value={group.before} />
                      </span>
                    )}
                  </span>
                </td>
              ))}
              <td className={tdEnd}>
                <Amount value={row.before} tone="secondary" />
              </td>
              <td className={cn(tdEnd, "font-semibold")}>
                <Amount value={row.after} />
              </td>
              <td className={cn(tdEnd, "font-semibold")}>
                <Amount
                  value={row.difference}
                  tone={row.difference.startsWith("-") ? "danger" : undefined}
                />
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

function Return({ request }: { request: PayRequest }) {
  const [reason, setReason] = React.useState("")
  const send = usePayrollMutation(() => payrollApi.returnPay(request.id, reason.trim()))
  return (
    <ActionDialog
      trigger="إرجاع"
      title={`إرجاع قرار ${request.decision_ref}`}
      description="يعود إلى معدّ الرواتب بسببك، ولا يتغير مرتب أحد."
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

/** طلب ينتظر المدير المالي: يراه كاملاً ثم يعتمده أو يُرجعه، ولا يعدّل مبلغاً (R30، السؤال 294). */
function PendingRequest({ request, pay }: { request: PayRequest; pay: PeoplePay }) {
  const approve = usePayrollMutation(() => payrollApi.approvePay(request.id))
  const withdraw = usePayrollMutation(() => payrollApi.withdrawPay(request.id))
  const names = employeeCount(request.people.length)
  return (
    <Card
      title="مرتبات أسماء تنتظر اعتماد المدير المالي"
      actions={
        <div className="flex flex-wrap gap-2">
          {pay.can_decide ? (
            <>
              <Return request={request} />
              <ActionDialog
                trigger="اعتماد"
                triggerVariant="primary"
                title={`اعتماد قرار ${request.decision_ref}`}
                description={
                  <>
                    {names}، من <MonthText value={request.effective_from} />. الفرق الشهري{" "}
                    <Amount value={request.difference} />. يدخل الكشف من شهر سريانه، والقرار المعتمد
                    لا يُعدَّل ولا يُحذف.
                  </>
                }
                confirmLabel="اعتماد المرتبات"
                mutation={approve}
                disabledReason={
                  request.stale ? "تغيّرت الدرجات بعد الإرسال. أرجعه ليُرسل من جديد." : null
                }
              />
            </>
          ) : null}
          {pay.can_prepare ? (
            <ActionDialog
              trigger="سحب الطلب"
              title={`سحب قرار ${request.decision_ref}`}
              description="يُسحب قبل أن يبت فيه المدير المالي، ولا يتغير مرتب أحد. يمكنك إرساله من جديد."
              confirmLabel="سحب الطلب"
              mutation={withdraw}
            />
          ) : null}
        </div>
      }
    >
      <div className="flex flex-col gap-4">
        {request.stale ? (
          <InlineMessage tone="warning">
            تغيّرت درجة أو مبالغها أو بيانات أحد الأسماء بعد الإرسال. لا يُعتمد هذا الطلب، ويُرسل من
            جديد بمبالغه الأخيرة.
          </InlineMessage>
        ) : null}
        <div className="flex flex-wrap items-baseline justify-between gap-2 text-sm">
          <p>
            <span className="font-semibold">
              قرار <Code>{request.decision_ref}</Code> · يسري من{" "}
              <MonthText value={request.effective_from} />
            </span>
            <span className="block text-text-muted">
              أرسله {request.created_by} في <DateTimeText value={request.created_at} />
              {request.note ? <> · {request.note}</> : null}
            </span>
          </p>
          <AttachmentLink attachment={request.attachment} />
        </div>
        <PayTable caption={`مرتبات القرار ${request.decision_ref}`} rows={request.people} />
        <p className="text-sm">
          {names} · الفرق الشهري <Amount value={request.difference} className="font-semibold" />
        </p>
      </div>
    </Card>
  )
}

export function PayRequests({ pay }: { pay: PeoplePay }) {
  return (
    <>
      {pay.requests.map((request) =>
        request.status === "PENDING" ? (
          <PendingRequest key={request.id} request={request} pay={pay} />
        ) : (
          <InlineMessage key={request.id} tone="warning">
            أرجع {request.decided_by} قرار <Code>{request.decision_ref}</Code>: {request.reason}
          </InlineMessage>
        )
      )}
    </>
  )
}

const FORM_ID = "pay-request"

/** من يختلف مرتبه عن درجته: يُرسله معدّ الرواتب بقرار مرفق، لاسم أو لعدة أسماء معاً. */
export function SendPay({ pay, onSent }: { pay: PeoplePay; onSent: () => void }) {
  const { proposals } = pay
  const [left, setLeft] = React.useState<ReadonlySet<number>>(() => new Set())
  const [draft, setDraft] = React.useState(() => newDecision(pay.earliest_month))
  const chosen = proposals.filter((row) => !left.has(row.employee.id))
  const dirty = Boolean(draft.ref || draft.note || draft.file)
  useUnsaved(FORM_ID, dirty)
  const send = usePayrollMutation(
    () =>
      payrollApi.submitPay({
        employees: chosen.map((row) => row.employee.id),
        ...decisionBody(draft),
      }),
    () => {
      setDraft(newDecision(pay.earliest_month))
      setLeft(new Set())
      onSent()
    }
  )
  if (proposals.length === 0) return null
  const reason = chosen.length === 0 ? "اختر اسماً واحداً على الأقل." : decisionGap(draft)
  return (
    <Card title="أسماء لم تُرسل مرتباتها للاعتماد">
      <div className="flex flex-col gap-4">
        <p className="text-sm text-text-secondary">
          مرتب هؤلاء يختلف عما تحدده درجاتهم ووظائفهم وحالاتهم الاجتماعية. أرسلها إلى المدير المالي
          بقرارها، ولا يتغير مرتب أحد قبل اعتماده.
        </p>
        <PayTable
          caption="أسماء لم تُرسل مرتباتها للاعتماد"
          rows={proposals}
          pick={{
            chosen: (id) => !left.has(id),
            toggle: (id) => {
              send.reset()
              setLeft((old) => {
                const next = new Set(old)
                if (!next.delete(id)) next.add(id)
                return next
              })
            },
          }}
        />
        <DecisionFields
          draft={draft}
          earliest={pay.earliest_month}
          monthHint="المرتب السابق يُنهى في آخر يوم قبله، ويبقى في التاريخ."
          errors={fieldErrors(send.error)}
          onChange={(patch) => {
            send.reset()
            setDraft((old) => ({ ...old, ...patch }))
          }}
        />
        <div className="flex justify-end">
          <ActionDialog
            trigger="إرسال للاعتماد"
            triggerVariant="primary"
            title="إرسال المرتبات إلى المدير المالي"
            description={
              <>
                {employeeCount(chosen.length)} بالقرار <Code>{draft.ref.trim()}</Code>، من{" "}
                <MonthText value={draft.from} />. يراها المدير المالي كما هي، فيعتمدها أو يُرجعها.
              </>
            }
            confirmLabel="إرسال المرتبات"
            mutation={send}
            disabledReason={reason}
          />
        </div>
      </div>
    </Card>
  )
}

const STATE_TONE = {
  UNGRADED: "warning",
  EMPTY: "warning",
  PENDING: "info",
  DIFFERS: "warning",
  MATCHED: "success",
} as const

export function PayState({ row }: { row: PersonPay }) {
  return <StatusBadge tone={STATE_TONE[row.state]}>{row.state_label}</StatusBadge>
}
