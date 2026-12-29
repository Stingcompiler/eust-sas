"use client"

import * as React from "react"

import type { AttachmentRef } from "@/api/access"
import { fieldErrors } from "@/api/client"
import {
  payrollApi,
  usePayrollMutation,
  type PayChange,
  type PayRequest,
  type Structure,
} from "@/api/payroll"
import { ActionDialog } from "@/components/action-dialog"
import { Amount, Code, DateTimeText, MonthText } from "@/components/amount"
import { AttachmentInput, AttachmentLink } from "@/components/attachment"
import { MonthSelect } from "@/components/typed-inputs"
import { Card } from "@/components/ui/card"
import { InlineMessage, StatusBadge } from "@/components/ui/feedback"
import { Field, Input, Textarea } from "@/components/ui/field"
import { EmployeeName, td, tdEnd, th, thEnd } from "@/features/payroll/shared"
import { employeeCount } from "@/lib/format"
import { useUnsaved } from "@/lib/use-unsaved"
import { cn } from "@/lib/utils"

type Components = Structure["components"]

/** مرتب كل موظف قبل وبعد: ما تغيّر من مكوّناته يظهر بمبلغيه، ثم المجموع والفرق. */
function PayTable({
  caption,
  rows,
  components,
  pick,
}: {
  caption: string
  rows: PayChange[]
  components: Components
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
            {components.map((component) => (
              <th key={component.id} scope="col" className={thEnd}>
                {component.name}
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
              </th>
              <td className={td}>
                <span className="flex flex-col">
                  <span>{row.grade_name}</span>
                  <span className="text-text-muted">{row.category_label}</span>
                </span>
              </td>
              {components.map((component) => {
                const part = row.lines.find((line) => line.component.id === component.id)
                return (
                  <td key={component.id} className={tdEnd}>
                    {part ? (
                      <span className="flex flex-col items-end">
                        <Amount value={part.after} />
                        {part.before === part.after ? null : (
                          <span className="text-text-muted">
                            كان <Amount value={part.before} />
                          </span>
                        )}
                      </span>
                    ) : (
                      <span className="text-text-muted">—</span>
                    )}
                  </td>
                )
              })}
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

/** طلب ينتظر الوكيل: يراه كاملاً ثم يعتمده أو يُرجعه، ولا يعدّل مبلغاً (R30، السؤال 293). */
function PendingRequest({ request, structure }: { request: PayRequest; structure: Structure }) {
  const approve = usePayrollMutation(() => payrollApi.approvePay(request.id))
  const withdraw = usePayrollMutation(() => payrollApi.withdrawPay(request.id))
  const names = employeeCount(request.people.length)
  return (
    <Card
      title="مرتبات تنتظر اعتماد الوكيل"
      actions={
        <div className="flex flex-wrap gap-2">
          {structure.can_decide ? (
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
          {structure.can_prepare ? (
            <ActionDialog
              trigger="سحب الطلب"
              title={`سحب قرار ${request.decision_ref}`}
              description="يُسحب قبل أن يبت فيه الوكيل، ولا يتغير مرتب أحد. يمكنك إرساله من جديد."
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
            تغيّرت درجة أو مبالغها أو مرتب أحد الأسماء بعد الإرسال. لا يُعتمد هذا الطلب، ويُرسل من جديد
            بمبالغه الأخيرة.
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
        <PayTable
          caption={`مرتبات القرار ${request.decision_ref}`}
          rows={request.people}
          components={structure.components}
        />
        <p className="text-sm">
          {names} · الفرق الشهري <Amount value={request.difference} className="font-semibold" />
        </p>
      </div>
    </Card>
  )
}

export function PayRequests({ structure }: { structure: Structure }) {
  return (
    <>
      {structure.requests.map((request) =>
        request.status === "PENDING" ? (
          <PendingRequest key={request.id} request={request} structure={structure} />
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
const EMPTY = { ref: "", note: "", file: null as AttachmentRef | null }

/** من يختلف مرتبه عن درجته: يُرسله معدّ الرواتب بقرار مرفق، لاسم أو لعدة أسماء معاً. */
export function SendPay({ structure, onSent }: { structure: Structure; onSent: () => void }) {
  const { proposals } = structure
  const [left, setLeft] = React.useState<ReadonlySet<number>>(() => new Set())
  const [draft, setDraft] = React.useState({ ...EMPTY, from: structure.earliest_month })
  const chosen = proposals.filter((row) => !left.has(row.employee.id))
  const dirty = Boolean(draft.ref || draft.note || draft.file)
  useUnsaved(FORM_ID, dirty)
  const send = usePayrollMutation(
    () =>
      payrollApi.submitPay({
        employees: chosen.map((row) => row.employee.id),
        decision_ref: draft.ref.trim(),
        effective_from: draft.from,
        note: draft.note.trim(),
        attachment: draft.file?.id ?? null,
      }),
    () => {
      setDraft({ ...EMPTY, from: structure.earliest_month })
      setLeft(new Set())
      onSent()
    }
  )
  const errors = fieldErrors(send.error)
  const change = (patch: Partial<typeof draft>) => {
    send.reset()
    setDraft((old) => ({ ...old, ...patch }))
  }
  if (proposals.length === 0) return null
  const reason =
    chosen.length === 0
      ? "اختر اسماً واحداً على الأقل."
      : !draft.ref.trim()
        ? "اكتب رقم القرار."
        : !draft.file
          ? "أرفق القرار."
          : null
  return (
    <Card title="مرتبات لم تُرسل للاعتماد">
      <div className="flex flex-col gap-4">
        <p className="text-sm text-text-secondary">
          مرتب هؤلاء يختلف عن مبالغ درجاتهم. أرسلها إلى الوكيل بقرارها، ولا يتغير مرتب أحد قبل
          اعتماده.
        </p>
        <PayTable
          caption="مرتبات لم تُرسل للاعتماد"
          rows={proposals}
          components={structure.components}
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
            hint="المرتب السابق يُنهى في آخر يوم قبله، ويبقى في التاريخ."
          >
            {(props) => (
              <MonthSelect
                {...props}
                from={structure.earliest_month}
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
        <div className="flex justify-end">
          <ActionDialog
            trigger="إرسال للاعتماد"
            triggerVariant="primary"
            title="إرسال المرتبات إلى الوكيل"
            description={
              <>
                {employeeCount(chosen.length)} بالقرار <Code>{draft.ref.trim()}</Code>، من{" "}
                <MonthText value={draft.from} />. يراها الوكيل كما هي، فيعتمدها أو يُرجعها.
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

export function PayState({ row }: { row: Structure["rows"][number] }) {
  return <StatusBadge tone={STATE_TONE[row.state]}>{row.state_label}</StatusBadge>
}
