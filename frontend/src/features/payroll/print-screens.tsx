"use client"

import * as React from "react"
import Link from "next/link"

import {
  useInsurance,
  useRunPrint,
  type Insurance,
  type PayrollColumn,
  type PayrollPrint,
} from "@/api/payroll"
import { Amount, Code, DateText, DateTimeText } from "@/components/amount"
import { stationName, stationTask } from "@/components/approval-path"
import { PrintOrg } from "@/components/org-logo"
import { PageHeader } from "@/components/page"
import { QueryState } from "@/components/query-state"
import { SummaryTile, SummaryTiles } from "@/components/summary-tile"
import { Button, buttonClass } from "@/components/ui/button"
import { Card } from "@/components/ui/card"
import { EmptyState } from "@/components/ui/feedback"
import {
  amountOf,
  DownloadLink,
  EmployeeName,
  runHref,
  SectionHead,
  sectionsOf,
  td,
  tdEnd,
  th,
  thEnd,
} from "@/features/payroll/shared"
import { voucherNumber } from "@/features/vouchers/draft"
import { allWhole, employeeCount } from "@/lib/format"
import { useQueryId } from "@/lib/use-query-id"

function Missing({
  title,
  id,
  query,
}: {
  title: string
  id: number | null
  query: { error: unknown; refetch: () => unknown }
}) {
  return (
    <>
      <PageHeader title={title} />
      <Card>
        {id === null ? (
          <EmptyState title="لا كشف بهذا العنوان">افتح الكشف من قائمة الكشوف.</EmptyState>
        ) : (
          <QueryState query={query} />
        )}
      </Card>
    </>
  )
}

/** جدول الكشف: عمود لكل مجموعة بنود ولكل استقطاع كما كوّنها الخادم. البنود نفسها في جدول تفصيلها. */
function RunTable({ run }: { run: PayrollPrint["run"] }) {
  const { kind_columns: earnings, deduction_columns: deductions, totals } = run
  const whole = allWhole([
    ...run.employees.flatMap((row) => [row.net, row.gross, row.deductions]),
    ...run.employees.flatMap((row) =>
      [...row.earnings_by_kind, ...row.deductions_by_kind].map((cell) => cell.amount)
    ),
  ])
  const figure = (value: string | undefined) =>
    value === undefined ? (
      <span className="text-text-muted">—</span>
    ) : (
      <Amount value={value} decimals={!whole} />
    )
  return (
    <div className="overflow-x-auto print:overflow-visible">
      <table className="w-full table-wide border-collapse text-sm">
        <caption className="sr-only">كشف المرتبات بالموظفين</caption>
        <thead>
          <tr className="bg-surface-alt text-text-muted">
            <th scope="col" className={th}>
              الموظف
            </th>
            {earnings.map((column) => (
              <th key={column.key} scope="col" className={thEnd}>
                {column.label}
              </th>
            ))}
            <th scope="col" className={thEnd}>
              الإجمالي
            </th>
            {deductions.map((column) => (
              <th key={column.key} scope="col" className="px-3 py-2 text-end font-semibold">
                {column.label}
              </th>
            ))}
            <th scope="col" className={thEnd}>
              الصافي
            </th>
          </tr>
        </thead>
        {sectionsOf(run).map(({ group, people, titled }) => (
          <tbody key={group.category}>
            {titled ? (
              <SectionHead label={group.label} span={earnings.length + deductions.length + 3} />
            ) : null}
            {people.map((row) => (
              <tr key={row.employee.id} className="break-inside-avoid border-b border-border">
                <th scope="row" className={`${td} text-start font-regular`}>
                  <EmployeeName employee={row.employee} grade={row.grade_name} />
                </th>
                {earnings.map((column) => (
                  <td key={column.key} className={tdEnd}>
                    {figure(amountOf(row.earnings_by_kind, column.key))}
                  </td>
                ))}
                <td className={`${tdEnd} font-semibold`}>{figure(row.gross)}</td>
                {deductions.map((column) => (
                  <td key={column.key} className={tdEnd}>
                    {figure(amountOf(row.deductions_by_kind, column.key))}
                  </td>
                ))}
                <td className={`${tdEnd} font-bold`}>{figure(row.net)}</td>
              </tr>
            ))}
            {titled ? (
              <tr className="break-inside-avoid border-b border-border-strong font-semibold">
                <th scope="row" className={`${td} text-start`}>
                  {group.total_label}
                </th>
                {earnings.map((column) => (
                  <td key={column.key} className={tdEnd}>
                    {figure(amountOf(group.kind_columns, column.key))}
                  </td>
                ))}
                <td className={tdEnd}>{figure(group.totals.gross)}</td>
                {deductions.map((column) => (
                  <td key={column.key} className={tdEnd}>
                    {figure(amountOf(group.deduction_columns, column.key))}
                  </td>
                ))}
                <td className={tdEnd}>{figure(group.totals.net)}</td>
              </tr>
            ) : null}
          </tbody>
        ))}
        {/* المتصفح يعيد التذييل في كل ورقة، فيُقرأ المجموع كأنه لها وحدها. */}
        <tfoot className="print:table-row-group">
          <tr className="border-t-2 border-border-strong font-bold">
            <th scope="row" className={`${td} text-start`}>
              المجموع
            </th>
            {earnings.map((column) => (
              <td key={column.key} className={tdEnd}>
                {figure(column.amount)}
              </td>
            ))}
            <td className={tdEnd}>{figure(totals.gross)}</td>
            {deductions.map((column) => (
              <td key={column.key} className={tdEnd}>
                {figure(column.amount)}
              </td>
            ))}
            <td className={tdEnd}>{figure(totals.net)}</td>
          </tr>
        </tfoot>
      </table>
    </div>
  )
}

/** بنود مجموعة واحدة لكل موظف. مجموعة من بند واحد عمودها في جدول الكشف يكفي. */
function ItemsTable({
  run,
  columns,
  title,
}: {
  run: PayrollPrint["run"]
  columns: PayrollColumn[]
  title: string
}) {
  const keys = new Set(columns.map((column) => column.key))
  const people = run.employees.filter((row) =>
    row.earnings_by_component.some((cell) => keys.has(cell.key))
  )
  const whole = allWhole(
    people.flatMap((row) => row.earnings_by_component.map((cell) => cell.amount))
  )
  return (
    <div className="overflow-x-auto print:overflow-visible">
      <table className="w-full table-wide border-collapse text-sm">
        <caption className="sr-only">{title}</caption>
        <thead>
          <tr className="bg-surface-alt text-text-muted">
            <th scope="col" className={th}>
              الموظف
            </th>
            {columns.map((column) => (
              <th key={column.key} scope="col" className="px-3 py-2 text-end font-semibold">
                {column.label}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {people.map((row) => (
            <tr key={row.employee.id} className="break-inside-avoid border-b border-border">
              <th scope="row" className={`${td} text-start font-regular`}>
                <EmployeeName employee={row.employee} grade={row.grade_name} />
              </th>
              {columns.map((column) => {
                const value = amountOf(row.earnings_by_component, column.key)
                return (
                  <td key={column.key} className={tdEnd}>
                    {value === undefined ? (
                      <span className="text-text-muted">—</span>
                    ) : (
                      <Amount value={value} decimals={!whole} />
                    )}
                  </td>
                )
              })}
            </tr>
          ))}
        </tbody>
        <tfoot className="print:table-row-group">
          <tr className="border-t-2 border-border-strong font-bold">
            <th scope="row" className={`${td} text-start`}>
              المجموع
            </th>
            {columns.map((column) => (
              <td key={column.key} className={tdEnd}>
                <Amount value={column.amount} decimals={!whole} />
              </td>
            ))}
          </tr>
        </tfoot>
      </table>
    </div>
  )
}

/** كشف المرتبات المطبوع (الشاشة 5، القالب ج): A4 بالعرض، بتوقيع كل محطة في مساره. */
export function PayrollPrintScreen() {
  const id = useQueryId()
  const query = useRunPrint(id)
  if (!query.data) return <Missing title="طباعة كشف المرتبات" id={id} query={query} />
  const { org, run, printed_at, printed_by } = query.data
  const { voucher } = run
  const number = voucherNumber(voucher)
  return (
    <div className="flex flex-col gap-5 page-report">
      <div className="print:hidden">
        <PageHeader
          title={`كشف مرتبات \u2066${run.label}\u2069`}
          description="ورقة A4 بالعرض وبالوضع الفاتح."
          actions={
            <>
              <Link href={runHref(run.id)} className={buttonClass("quiet")}>
                رجوع إلى الكشف
              </Link>
              <DownloadLink href={`/api/payroll/runs/${run.id}/export/`}>تصدير Excel</DownloadLink>
              <Button onClick={() => window.print()}>طباعة</Button>
            </>
          }
        />
      </div>
      <header className="hidden items-start justify-between gap-4 border-b-2 border-border-strong pb-3 print:flex">
        <PrintOrg org={org} />
        <div className="flex flex-col items-end">
          <h1 className="font-display text-lg font-bold">
            كشف مرتبات <Code>{run.label}</Code>
          </h1>
          <p className="text-sm">
            {voucher.status_label}
            {number ? (
              <>
                {" "}
                · رقم <Code>{number}</Code>
              </>
            ) : null}
          </p>
        </div>
      </header>
      <SummaryTiles label="مجاميع الكشف">
        <SummaryTile
          label="الإجمالي"
          value={<Amount value={run.totals.gross} />}
          hint={employeeCount(run.employees.length)}
        />
        <SummaryTile label="الاستقطاعات" value={<Amount value={run.totals.deductions} />} />
        <SummaryTile label="الصافي" value={<Amount value={run.totals.net} />} />
        <SummaryTile
          label="على الكلية فوق الإجمالي"
          value={<Amount value={run.totals.employer} />}
          hint="حصتها في التأمين"
        />
      </SummaryTiles>
      <Card title="تفصيل الكشف">
        <RunTable run={run} />
      </Card>
      {run.kind_columns.map((kind) => {
        const columns = run.earning_columns.filter((column) => column.kind === kind.key)
        const title = `بنود ${kind.label}`
        return columns.length > 1 ? (
          <Card key={kind.key} title={title}>
            <ItemsTable run={run} columns={columns} title={title} />
          </Card>
        ) : null
      })}
      <section
        aria-label="التوقيعات"
        className="grid break-inside-avoid grid-cols-2 gap-3 md:grid-cols-4"
      >
        {voucher.route.map((station, index) => (
          <div
            key={station.station}
            className="flex signature-box flex-col gap-1 border border-border-strong bg-surface p-3 text-sm"
          >
            <p className="font-semibold">{stationName(station)}</p>
            <p className="text-text-muted">{stationTask(voucher.route, index, false)}</p>
            {station.state === "DONE" ? (
              <>
                <p>{station.signer}</p>
                {station.acting_for ? <p>بالإنابة عن {station.acting_for}</p> : null}
                {station.at ? (
                  <p>
                    <DateTimeText value={station.at} />
                  </p>
                ) : null}
              </>
            ) : null}
          </div>
        ))}
      </section>
      <footer className="text-sm text-text-muted">
        طبعه {printed_by} في <DateTimeText value={printed_at} />.
        {voucher.entry ? (
          <>
            {" "}
            القيد <Code>{`${voucher.entry.number}/${voucher.entry.year}`}</Code> بتاريخ{" "}
            <DateText value={voucher.entry.date} />.
          </>
        ) : (
          " الكشف لم يُصرف بعد."
        )}
      </footer>
    </div>
  )
}

function InsuranceTable({ report }: { report: Insurance }) {
  if (report.rows.length === 0) {
    return <EmptyState title="لا موظف في وعاء التأمين هذا الشهر" />
  }
  const cells = (row: Insurance["totals"]) => (
    <>
      {[row.base, row.employee_share, row.college_share, row.total].map((value, index) => (
        <td key={index} className={tdEnd}>
          <Amount value={value} />
        </td>
      ))}
    </>
  )
  return (
    <div className="overflow-x-auto">
      <table className="w-full border-collapse text-sm">
        <caption className="sr-only">كشف التأمينات بالموظفين</caption>
        <thead>
          <tr className="bg-surface-alt text-text-muted">
            <th scope="col" className={th}>
              الموظف
            </th>
            {["وعاء التأمين", "حصة الموظف", "حصة الكلية", "المستحق توريده"].map((label) => (
              <th key={label} scope="col" className={thEnd}>
                {label}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {report.rows.map((row) => (
            <tr key={row.employee.id} className="border-b border-border">
              <th scope="row" className={`${td} text-start font-regular`}>
                <EmployeeName employee={row.employee} />
              </th>
              {cells(row)}
            </tr>
          ))}
        </tbody>
        <tfoot>
          <tr className="border-t-2 border-border-strong font-bold">
            <th scope="row" className={`${td} text-start`}>
              المجموع
            </th>
            {cells(report.totals)}
          </tr>
        </tfoot>
      </table>
    </div>
  )
}

/** كشف التأمينات الاجتماعية لشهر (القالب ج): ما يُورَّد عن كل موظف بحصتيه. */
export function InsuranceScreen() {
  const id = useQueryId()
  const query = useInsurance(id)
  const report = query.data
  if (!report) return <Missing title="كشف التأمينات" id={id} query={query} />
  return (
    <div className="page-report">
      <PageHeader
        title={`كشف التأمينات \u2066${report.label}\u2069`}
        description={
          report.posted
            ? "صُرف كشف الشهر، فالأرقام نهائية ومستحقة التوريد."
            : `كشف الشهر في حالة «${report.status_label}»، فالأرقام قد تتغير حتى يُصرف.`
        }
        actions={
          <div className="flex flex-wrap gap-2 print:hidden">
            <Link href={runHref(report.run)} className={buttonClass("quiet")}>
              كشف المرتبات
            </Link>
            <DownloadLink href={`/api/payroll/runs/${report.run}/insurance/export/`}>
              تصدير Excel
            </DownloadLink>
            <Button onClick={() => window.print()}>طباعة</Button>
          </div>
        }
      />
      <Card>
        <InsuranceTable report={report} />
      </Card>
    </div>
  )
}
