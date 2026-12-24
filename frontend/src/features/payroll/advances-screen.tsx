"use client"

import * as React from "react"
import Link from "next/link"

import type { AttachmentRef } from "@/api/access"
import { fieldErrors } from "@/api/client"
import {
  payrollApi,
  useAdvance,
  useAdvances,
  usePayrollMutation,
  type AdvanceStatus,
  type AdvanceSummary,
  type Installment,
} from "@/api/payroll"
import { useVoucherOptions } from "@/api/vouchers"
import { ActionDialog } from "@/components/action-dialog"
import { Amount, Code, DateText, MonthText } from "@/components/amount"
import { AttachmentInput, AttachmentLink } from "@/components/attachment"
import { DataTable, onePage, type Column } from "@/components/data-table"
import { PageHeader } from "@/components/page"
import { QueryState } from "@/components/query-state"
import { useCurrentUser } from "@/components/shell/app-shell"
import { SummaryTile, SummaryTiles } from "@/components/summary-tile"
import { MonthSelect } from "@/components/typed-inputs"
import { buttonClass } from "@/components/ui/button"
import { Card } from "@/components/ui/card"
import { InlineMessage, StatusBadge, type Tone } from "@/components/ui/feedback"
import { Field, Select, Textarea } from "@/components/ui/field"
import { Detail, ListWithPanel } from "@/features/access-shared"
import { EmployeeName, td, tdEnd, th, thEnd } from "@/features/payroll/shared"
import { voucherHref } from "@/features/vouchers/shared"
import { installmentCount, shiftMonth } from "@/lib/format"

const STATUS: Record<AdvanceStatus, [Tone, string]> = {
  ACTIVE: ["info", "قائمة"],
  SETTLED: ["success", "مسدَّدة"],
  WRITTEN_OFF: ["neutral", "معدومة"],
}

const INSTALLMENT_TONE: Record<Installment["status"], Tone> = {
  DUE: "outline",
  DEDUCTED: "success",
  DEFERRED: "warning",
  REPAID: "success",
  CANCELLED: "neutral",
}

const columns: Column<AdvanceSummary>[] = [
  { key: "employee", header: "الموظف", cell: (row) => <EmployeeName employee={row.employee} /> },
  {
    key: "schedule",
    header: "الأقساط",
    cell: (row) => (
      <span className="flex flex-col">
        <span>{installmentCount(row.installments)}</span>
        <span className="text-text-muted">
          من <MonthText value={row.first_month} />
        </span>
      </span>
    ),
  },
  {
    key: "status",
    header: "الحالة",
    cell: (row) => <StatusBadge tone={STATUS[row.status][0]}>{row.status_label}</StatusBadge>,
  },
  { key: "amount", header: "السلفة", align: "end", cell: (row) => <Amount value={row.amount} /> },
  {
    key: "balance",
    header: "الرصيد",
    align: "end",
    cell: (row) => <Amount value={row.balance} className="font-semibold" />,
  },
]

/** تأجيل قسط إلى شهر لاحق بسببه ومستنده (القسم 10.4). */
function DeferDialog({ row }: { row: Installment }) {
  const { today } = useCurrentUser()
  const due = row.deferred_to ?? row.month
  const next = shiftMonth(due, 1)
  const current = shiftMonth(today, 0)
  const from = next > current ? next : current
  const [month, setMonth] = React.useState("")
  const [reason, setReason] = React.useState("")
  const [file, setFile] = React.useState<AttachmentRef | null>(null)
  const defer = usePayrollMutation(() =>
    payrollApi.defer(row.id, {
      to_month: month,
      reason: reason.trim(),
      attachment: file?.id ?? null,
    })
  )
  const errors = fieldErrors(defer.error)
  return (
    <ActionDialog
      trigger="تأجيل"
      triggerFor={`القسط ${row.number}`}
      triggerVariant="quiet"
      title={`تأجيل القسط ${row.number} من ${row.count}`}
      description={
        <>
          قسط <Amount value={row.amount} /> المستحق في <MonthText value={due} />. يُخصم في كشف الشهر
          الذي تختاره، ويظهر التأجيل لكل محطات الكشف. إن كان في كشف لم يُصرف وجب توليده من جديد.
        </>
      }
      confirmLabel="تأجيل القسط"
      mutation={defer}
      canSubmit={month !== "" && reason.trim() !== "" && file !== null}
    >
      <Field label="إلى شهر" error={errors.to_month?.[0]}>
        {(props) => (
          <MonthSelect {...props} from={from} count={24} value={month} onChange={setMonth} />
        )}
      </Field>
      <Field label="السبب" error={errors.reason?.[0]}>
        {(props) => (
          <Textarea
            {...props}
            rows={2}
            maxLength={300}
            value={reason}
            onChange={(event) => setReason(event.target.value)}
          />
        )}
      </Field>
      <AttachmentInput
        label="المستند"
        value={file}
        onChange={setFile}
        error={errors.attachment?.[0]}
      />
    </ActionDialog>
  )
}

function Schedule({ rows, canDefer }: { rows: Installment[]; canDefer: boolean }) {
  return (
    <div className="overflow-x-auto">
      <table className="w-full border-collapse text-sm">
        <caption className="sr-only">جدول الأقساط</caption>
        <thead>
          <tr className="bg-surface-alt text-text-muted">
            <th scope="col" className={th}>
              الشهر
            </th>
            <th scope="col" className={th}>
              الحالة
            </th>
            <th scope="col" className={thEnd}>
              القسط
            </th>
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => (
            <tr key={row.id} className="border-b border-border align-top">
              <th scope="row" className={`${td} text-start font-regular`}>
                <MonthText value={row.deferred_to ?? row.month} />
                {row.deferred_to ? (
                  <span className="block text-text-muted">
                    كان <MonthText value={row.month} />
                  </span>
                ) : null}
              </th>
              <td className={td}>
                <StatusBadge tone={INSTALLMENT_TONE[row.status]}>{row.status_label}</StatusBadge>
                {row.defer_reason ? <span className="block pt-1">{row.defer_reason}</span> : null}
                {row.defer_attachment ? <AttachmentLink attachment={row.defer_attachment} /> : null}
              </td>
              <td className={tdEnd}>
                <Amount value={row.amount} />
                {row.amount === row.original_amount ? null : (
                  <span className="block text-text-muted">
                    كان <Amount value={row.original_amount} />
                  </span>
                )}
                {canDefer && (row.status === "DUE" || row.status === "DEFERRED") ? (
                  <DeferDialog key={row.deferred_to} row={row} />
                ) : null}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

function AdvancePanel({ id, canDefer }: { id: number; canDefer: boolean }) {
  const query = useAdvance(id)
  const advance = query.data
  if (!advance) {
    return (
      <Card>
        <QueryState query={query} />
      </Card>
    )
  }
  return (
    <Card title={`سلفة ${advance.employee.name}`}>
      <div className="flex flex-col gap-4">
        <dl className="grid grid-cols-2 gap-4">
          <Detail label="السلفة">
            <Amount value={advance.amount} />
          </Detail>
          <Detail label="الرصيد">
            <Amount value={advance.balance} className="text-figure font-semibold" />
          </Detail>
          {advance.voucher !== null ? (
            <Detail label="سندها">
              <Link
                href={voucherHref(advance.voucher)}
                className="font-semibold text-primary-strong underline-offset-2 hover:underline"
              >
                سلفة <Code>{`${advance.voucher_number}/${advance.voucher_year}`}</Code>
              </Link>
            </Detail>
          ) : null}
          {advance.paid_on ? (
            <Detail label="صُرفت في">
              <DateText value={advance.paid_on} />
            </Detail>
          ) : null}
        </dl>
        {advance.opening ? (
          <InlineMessage tone="info">
            سلفة قائمة قبل بدء التشغيل: رصيدها من القيد الافتتاحي، ولا سند صرف لها.
          </InlineMessage>
        ) : null}
        <Schedule rows={advance.schedule} canDefer={canDefer} />
      </div>
    </Card>
  )
}

/** سلف الموظفين وأقساطها (الشاشة 7، القالب ب). */
export function AdvancesScreen() {
  const [status, setStatus] = React.useState("ACTIVE")
  const [selected, setSelected] = React.useState<number | null>(null)
  const query = useAdvances(status)
  const options = useVoucherOptions("", "")
  const creates = options.data?.types.some((row) => row.value === "ADVANCE")
  return (
    <>
      <PageHeader
        title="السلف"
        description="سلف الموظفين وأقساطها. القسط يدخل كشف شهره تلقائياً."
        actions={
          creates ? (
            <Link href="/vouchers/edit/?type=ADVANCE" className={buttonClass("primary")}>
              سلفة جديدة
            </Link>
          ) : null
        }
      />
      <div className="flex flex-col gap-5">
        {query.data ? (
          <SummaryTiles label="مجموع السلف">
            <SummaryTile
              label="الرصيد غير المخصوم"
              value={<Amount value={query.data.total_balance} />}
              hint={status ? `السلف: ${STATUS[status as AdvanceStatus][1]}` : "كل السلف"}
            />
          </SummaryTiles>
        ) : null}
        <ListWithPanel
          list={
            <Card>
              <div className="mb-4 w-amount">
                <Field label="الحالة">
                  {(props) => (
                    <Select
                      {...props}
                      value={status}
                      onChange={(event) => {
                        setStatus(event.target.value)
                        setSelected(null)
                      }}
                    >
                      <option value="">كل السلف</option>
                      {Object.entries(STATUS).map(([value, [, label]]) => (
                        <option key={value} value={value}>
                          {label}
                        </option>
                      ))}
                    </Select>
                  )}
                </Field>
              </div>
              <DataTable
                caption="السلف"
                columns={columns}
                query={onePage(query, query.data?.rows)}
                rowKey={(row) => row.id}
                selected={selected}
                onSelect={(row) => setSelected(row.id)}
                empty={{
                  title: status === "ACTIVE" ? "لا سلف قائمة" : "لا سلف",
                  hint: "تظهر السلفة هنا بعد صرف سندها.",
                }}
              />
            </Card>
          }
          panel={
            selected !== null ? (
              <AdvancePanel
                key={selected}
                id={selected}
                canDefer={query.data?.can_defer ?? false}
              />
            ) : null
          }
        />
      </div>
    </>
  )
}
