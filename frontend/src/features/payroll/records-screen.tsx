"use client"

import * as React from "react"
import { useSearchParams } from "next/navigation"

import type { AttachmentRef } from "@/api/access"
import { fieldErrors, errorMessage } from "@/api/client"
import {
  payrollApi,
  usePayrollMutation,
  useRecords,
  type AdjustmentKind,
  type RecordKind,
  type Records,
} from "@/api/payroll"
import { ActionDialog } from "@/components/action-dialog"
import { Amount, Code } from "@/components/amount"
import { AttachmentInput, AttachmentLink } from "@/components/attachment"
import { PageHeader } from "@/components/page"
import { QueryState } from "@/components/query-state"
import { useCurrentUser } from "@/components/shell/app-shell"
import { useOfflineReason } from "@/components/shell/connection"
import { AmountInput, MonthSelect } from "@/components/typed-inputs"
import { Button } from "@/components/ui/button"
import { Card } from "@/components/ui/card"
import type { Option } from "@/components/ui/combobox"
import { DisabledReason, InlineMessage, StatusBadge } from "@/components/ui/feedback"
import { Field, Input, Select } from "@/components/ui/field"
import { ListWithPanel } from "@/features/access-shared"
import { EmployeeName, td, tdEnd, th, thEnd } from "@/features/payroll/shared"
import { StaffPicker } from "@/features/payroll/staff-picker"
import { dayCount, latinDigits, parseAmount, parseInteger } from "@/lib/format"
import { useUnsaved } from "@/lib/use-unsaved"

const KINDS: Record<RecordKind, string> = {
  absences: "غياب",
  overtime: "عمل إضافي",
  adjustments: "خصم أو إضافة",
}

type Row = {
  id: number
  employee: Records["absences"][number]["employee"]
  amount: string
  attachment: AttachmentRef
  entered_by: string
  can_delete: boolean
}

function DeleteRecord({ kind, row }: { kind: RecordKind; row: Row }) {
  const remove = usePayrollMutation(() => payrollApi.deleteRecord(kind, row.id))
  return (
    <ActionDialog
      trigger="حذف"
      triggerFor={`سجل ${KINDS[kind]}: ${row.employee.name}`}
      triggerVariant="quiet"
      title={`حذف سجل ${KINDS[kind]}`}
      description={
        <>
          سجل {row.employee.name} بمبلغ <Amount value={row.amount} />. إن دخل كشفاً لم يُصرف صار الكشف
          قديماً ويُعاد توليده. الحذف يبقى في سجل التدقيق.
        </>
      }
      confirmLabel="حذف السجل"
      mutation={remove}
    />
  )
}

function RecordsTable<T extends Row>({
  kind,
  title,
  rows,
  columns,
  empty,
  note,
}: {
  kind: RecordKind
  title: string
  rows: T[]
  columns: { header: string; cell: (row: T) => React.ReactNode }[]
  empty: string
  note?: React.ReactNode
}) {
  return (
    <Card title={title}>
      {note ? <p className="pb-3 text-sm text-text-muted">{note}</p> : null}
      {rows.length === 0 ? (
        <p className="text-sm text-text-muted">{empty}</p>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full border-collapse text-sm">
            <caption className="sr-only">{title}</caption>
            <thead>
              <tr className="bg-surface-alt text-text-muted">
                <th scope="col" className={th}>
                  الموظف
                </th>
                {columns.map((column) => (
                  <th key={column.header} scope="col" className={th}>
                    {column.header}
                  </th>
                ))}
                <th scope="col" className={th}>
                  المستند
                </th>
                <th scope="col" className={thEnd}>
                  المبلغ
                </th>
                <th scope="col">
                  <span className="sr-only">حذف</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {rows.map((row) => (
                <tr key={row.id} className="border-b border-border">
                  <th scope="row" className={`${td} text-start font-regular`}>
                    <EmployeeName employee={row.employee} />
                  </th>
                  {columns.map((column) => (
                    <td key={column.header} className={td}>
                      {column.cell(row)}
                    </td>
                  ))}
                  <td className={td}>
                    <span className="flex flex-col">
                      <AttachmentLink attachment={row.attachment} />
                      <span className="text-text-muted">سجّله {row.entered_by}</span>
                    </span>
                  </td>
                  <td className={tdEnd}>
                    <Amount value={row.amount} />
                  </td>
                  <td className={tdEnd}>
                    {row.can_delete ? <DeleteRecord kind={kind} row={row} /> : null}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Card>
  )
}

const EMPTY = {
  employee: null as Option | null,
  amount: "",
  days: "",
  text: "",
  direction: "DEDUCTION" as AdjustmentKind,
  file: null as AttachmentRef | null,
}

/** سجل جديد في الشهر المعروض، بمستنده (القسم 10.2). قيمة الغياب يكتبها المعدّ، ولا تُحسب من أيامه. */
function NewRecord({ records }: { records: Records }) {
  const offline = useOfflineReason()
  const [kind, setKind] = React.useState<RecordKind>("absences")
  const [draft, setDraft] = React.useState(EMPTY)
  const [added, setAdded] = React.useState<string | null>(null)
  const amount = parseAmount(draft.amount)
  const days = parseInteger(draft.days)
  const dirty = Boolean(
    draft.employee || draft.amount || draft.days || draft.text.trim() || draft.file
  )
  useUnsaved("payroll-record", dirty)
  const create = usePayrollMutation(
    () => {
      const common = {
        employee: draft.employee?.id ?? 0,
        month: records.month,
        amount: amount ?? "",
        attachment: draft.file?.id ?? null,
      }
      if (kind === "absences") return payrollApi.recordAbsence({ ...common, days: days ?? 0 })
      if (kind === "overtime") {
        return payrollApi.recordOvertime({ ...common, order_ref: draft.text.trim() })
      }
      return payrollApi.recordAdjustment({
        ...common,
        kind: draft.direction,
        reason: draft.text.trim(),
      })
    },
    () => {
      setAdded(`سُجّل ${KINDS[kind]} باسم ${draft.employee?.name ?? ""}.`)
      setDraft({ ...EMPTY, direction: draft.direction })
    }
  )
  const errors = fieldErrors(create.error)
  const change = (patch: Partial<typeof EMPTY>) => {
    create.reset()
    setAdded(null)
    setDraft((old) => ({ ...old, ...patch }))
  }
  const complete =
    draft.employee !== null &&
    amount !== null &&
    draft.file !== null &&
    (kind === "absences" ? days !== null : draft.text.trim() !== "")
  return (
    <Card title="سجل جديد">
      <form
        noValidate
        className="flex flex-col gap-4"
        onSubmit={(event) => {
          event.preventDefault()
          if (complete && !create.isPending && !offline) create.mutate(undefined)
        }}
      >
        <Field label="نوع السجل">
          {(props) => (
            <Select
              {...props}
              value={kind}
              onChange={(event) => {
                change({ days: "", text: "" })
                setKind(event.target.value as RecordKind)
              }}
            >
              {Object.entries(KINDS).map(([value, label]) => (
                <option key={value} value={value}>
                  {label}
                </option>
              ))}
            </Select>
          )}
        </Field>
        {kind === "adjustments" ? (
          <Field label="الأثر" error={errors.kind?.[0]}>
            {(props) => (
              <Select
                {...props}
                value={draft.direction}
                onChange={(event) => change({ direction: event.target.value as AdjustmentKind })}
              >
                <option value="DEDUCTION">خصم من الصافي</option>
                <option value="ADDITION">إضافة إلى الإجمالي</option>
              </Select>
            )}
          </Field>
        ) : null}
        <Field label="الموظف" error={errors.employee?.[0]}>
          {(props) => (
            <StaffPicker
              {...props}
              by="employee"
              value={draft.employee}
              onChange={(employee) => change({ employee })}
            />
          )}
        </Field>
        {kind === "absences" ? (
          <Field label="أيام الغياب" error={errors.days?.[0]}>
            {(props) => (
              <Input
                {...props}
                dir="ltr"
                inputMode="numeric"
                autoComplete="off"
                className="text-start"
                value={draft.days}
                onChange={(event) => change({ days: latinDigits(event.target.value) })}
              />
            )}
          </Field>
        ) : (
          <Field
            label={kind === "overtime" ? "رقم أمر العمل الإضافي" : "السبب"}
            error={errors.order_ref?.[0] ?? errors.reason?.[0]}
          >
            {(props) => (
              <Input
                {...props}
                dir="auto"
                maxLength={kind === "overtime" ? 64 : 300}
                value={draft.text}
                onChange={(event) => change({ text: event.target.value })}
              />
            )}
          </Field>
        )}
        <Field
          label={kind === "absences" ? "المبلغ الذي ينقص من المرتب" : "المبلغ"}
          error={
            errors.amount?.[0] ??
            (draft.amount.trim() && !amount ? "اكتب مبلغاً بأرقام وخانتين على الأكثر." : undefined)
          }
        >
          {(props) => (
            <AmountInput
              {...props}
              value={draft.amount}
              onChange={(text) => change({ amount: text })}
            />
          )}
        </Field>
        <AttachmentInput
          label="المستند"
          value={draft.file}
          onChange={(file) => change({ file })}
          error={errors.attachment?.[0]}
        />
        {create.error ? (
          <InlineMessage tone="danger">{errorMessage(create.error)}</InlineMessage>
        ) : null}
        {added ? <InlineMessage tone="success">{added}</InlineMessage> : null}
        <div className="flex justify-end">
          <DisabledReason reason={offline}>
            <Button type="submit" loading={create.isPending} disabled={!complete}>
              تسجيل
            </Button>
          </DisabledReason>
        </div>
      </form>
    </Card>
  )
}

/** سجلات الشهر التي تفسّر فروق الكشف (الشاشة 7، القالب ب). */
export function RecordsScreen() {
  const me = useCurrentUser()
  const asked = useSearchParams().get("month") ?? ""
  // فارغ: الشهر الذي يختاره الخادم، وهو ما ينتظر كشفه.
  const [month, setMonth] = React.useState(/^\d{4}-\d{2}-01$/.test(asked) ? asked : "")
  const query = useRecords(month)
  const records = query.data
  return (
    <>
      <PageHeader
        title="الغياب والإضافي والتسويات"
        description="كل ما يغيّر مرتب موظف في شهر، بمستنده. يدخل الكشف عند توليده."
        actions={
          <div className="w-amount">
            <MonthSelect
              aria-label="الشهر"
              from={me.today}
              count={-12}
              placeholder={null}
              value={month || (records?.month ?? "")}
              onChange={setMonth}
            />
          </div>
        }
      />
      {!records ? (
        <Card>
          <QueryState query={query} />
        </Card>
      ) : (
        <ListWithPanel
          list={
            <div className="flex flex-col gap-5" aria-busy={query.isPlaceholderData || undefined}>
              {records.closed ? (
                <InlineMessage tone="info">
                  صُرف كشف <Code>{records.label}</Code>، فلا تتغير سجلاته.
                </InlineMessage>
              ) : null}
              <RecordsTable
                kind="absences"
                title="الغياب"
                rows={records.absences}
                empty="لا غياب مسجَّل في هذا الشهر."
                columns={[{ header: "المدة", cell: (row) => dayCount(row.days) }]}
              />
              <RecordsTable
                kind="overtime"
                title="العمل الإضافي"
                rows={records.overtime}
                empty="لا أوامر عمل إضافي في هذا الشهر."
                note={
                  records.overtime_mode === "IN_PAYROLL"
                    ? "السياسة المالية: يُصرف ضمن كشف المرتبات."
                    : "السياسة المالية: يُصرف بسند صرف مستقل يُربط بالأمر، ولا يدخل الكشف."
                }
                columns={[
                  { header: "الأمر", cell: (row) => <Code>{row.order_ref}</Code> },
                  {
                    header: "الحالة",
                    cell: (row) => (
                      <StatusBadge tone={row.status === "PAID" ? "success" : "info"}>
                        {row.status_label}
                      </StatusBadge>
                    ),
                  },
                ]}
              />
              <RecordsTable
                kind="adjustments"
                title="الخصوم والإضافات"
                rows={records.adjustments}
                empty="لا خصوم ولا إضافات في هذا الشهر."
                columns={[
                  { header: "النوع", cell: (row) => row.kind_label },
                  { header: "السبب", cell: (row) => row.reason },
                ]}
              />
            </div>
          }
          panel={
            records.can_record && !query.isPlaceholderData ? (
              <NewRecord key={records.month} records={records} />
            ) : null
          }
        />
      )}
    </>
  )
}
