"use client"

import * as React from "react"
import Link from "next/link"
import { useRouter } from "next/navigation"

import {
  payrollApi,
  usePayrollMutation,
  useRuns,
  type PayrollRuns,
  type PayrollRunSummary,
} from "@/api/payroll"
import { ActionDialog } from "@/components/action-dialog"
import { Amount } from "@/components/amount"
import { DataTable, onePage, type Column } from "@/components/data-table"
import { PageHeader } from "@/components/page"
import { Card } from "@/components/ui/card"
import { StatusBadge } from "@/components/ui/feedback"
import { Field, Select } from "@/components/ui/field"
import { runHref } from "@/features/payroll/shared"
import { ReportLink } from "@/features/reports/shared"
import { VoucherBadge } from "@/features/vouchers/shared"
import { formatAge, formatCount } from "@/lib/format"

const columns: Column<PayrollRunSummary>[] = [
  {
    key: "month",
    header: "الكشف",
    cell: (row) => (
      <Link
        href={runHref(row.id)}
        className="font-semibold text-primary-strong underline-offset-2 hover:underline"
      >
        كشف {row.label}
      </Link>
    ),
  },
  {
    key: "status",
    header: "الحالة",
    cell: (row) => (
      <span className="flex flex-wrap gap-2">
        <VoucherBadge status={row.voucher.status} label={row.voucher.status_label} />
        {row.stale ? <StatusBadge tone="warning">قديم</StatusBadge> : null}
      </span>
    ),
  },
  {
    key: "station",
    header: "عند",
    cell: (row) => (
      <span className="flex flex-col">
        <span>{row.voucher.current_station_label}</span>
        <span className="text-text-muted">{formatAge(row.voucher.age_days)}</span>
      </span>
    ),
  },
  { key: "count", header: "الموظفون", align: "end", cell: (row) => formatCount(row.employees) },
  {
    key: "gross",
    header: "الإجمالي",
    align: "end",
    cell: (row) => <Amount value={row.gross_total} />,
  },
  {
    key: "deductions",
    header: "الاستقطاعات",
    align: "end",
    cell: (row) => <Amount value={row.deductions_total} tone="secondary" />,
  },
  {
    key: "net",
    header: "الصافي",
    align: "end",
    cell: (row) => <Amount value={row.voucher.net_total} className="font-semibold" />,
  },
]

function GenerateRun({ months }: { months: PayrollRuns["open_months"] }) {
  const router = useRouter()
  const [picked, setPicked] = React.useState(0)
  const month = months[picked] ?? months[0]
  const create = usePayrollMutation(
    () => payrollApi.createRun({ year: month?.year ?? 0, month: month?.month ?? 0 }),
    (run) => router.push(runHref(run.id))
  )
  return (
    <ActionDialog
      trigger="توليد كشف شهر"
      triggerVariant="primary"
      title="توليد كشف المرتبات"
      description="يجمع النظام الهيكل الساري في الشهر وأقساط السلف وسجلات الغياب والإضافي والتسويات، ثم يحسب التأمين والضريبة والدمغة."
      confirmLabel="توليد الكشف"
      mutation={create}
      disabledReason={months.length === 0 ? "لا شهر بلا كشف حتى اليوم." : null}
    >
      <Field label="الشهر">
        {(props) => (
          <Select
            {...props}
            value={picked}
            onChange={(event) => {
              create.reset()
              setPicked(event.target.selectedIndex)
            }}
          >
            {months.map((row, index) => (
              <option key={row.label} value={index}>
                {row.label}
              </option>
            ))}
          </Select>
        )}
      </Field>
    </ActionDialog>
  )
}

/** كشوف المرتبات (الشاشة 5): كشف لكل شهر بحالته ومن يقف عنده. */
export function PayrollRunsScreen() {
  const query = useRuns()
  return (
    <>
      <PageHeader
        title="كشف المرتبات"
        description="كشف واحد لكل شهر، يمر على المحطات السبع قبل صرفه."
        actions={
          <>
            <ReportLink report="payroll" />
            {query.data?.can_create ? <GenerateRun months={query.data.open_months} /> : null}
          </>
        }
      />
      <Card>
        <DataTable
          caption="كشوف المرتبات"
          columns={columns}
          query={onePage(query, query.data?.rows)}
          rowKey={(row) => row.id}
          empty={{
            title: "لا كشوف بعد",
            hint: query.data?.can_create ? "ابدأ بتوليد كشف شهر من أعلى الصفحة." : undefined,
          }}
        />
      </Card>
    </>
  )
}
