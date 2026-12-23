import type { ReportColumn, ReportRow, ReportTable } from "@/api/reports"
import { EmptyState } from "@/components/ui/feedback"
import { headingOf, printedParts } from "@/features/reports/print-layout"
import { Drill, Value } from "@/features/reports/value"
import { allWhole } from "@/lib/format"
import { cn } from "@/lib/utils"

const NUMERIC: ReadonlySet<string> = new Set(["money", "count", "rate", "percent"])
/** أطول نص يبقى في سطر واحد على الشاشة، بالأحرف. */
const SHORT = 24
const INDENT = ["ps-3 print:ps-1", "ps-5", "ps-8"] as const
const CELL = "px-3 py-2 print:px-1"

/** جدول أعمدته من الخادم. على الورق يُقسم ما لا يتسع له السطر، فلا يُقص عمود. */
export function ReportTableView({ table }: { table: ReportTable }) {
  if (table.rows.length === 0 && !table.footer) return <EmptyState title={table.empty} />
  const parts = printedParts(table)
  const split = parts.length > 1
  return (
    <>
      <div
        className={cn("overflow-x-auto print:overflow-visible", split && "print:hidden")}
        // جدول أعرض من كرته يُمرَّر بلوحة المفاتيح أيضاً.
        tabIndex={0}
        role="region"
        aria-label={table.title}
      >
        <Grid table={table} shown={table.columns.map((_, index) => index)} />
      </div>
      {split
        ? parts.map((shown, index) => (
            <div key={index} className="mb-5 hidden print:block">
              <Grid table={table} shown={shown} />
            </div>
          ))
        : null}
      {table.rows.length === 0 ? (
        <p className="px-3 py-2 text-sm text-text-secondary">{table.empty}</p>
      ) : null}
    </>
  )
}

/** عمود الاسم يحمل المستوى بإزاحته، والمجاميع بوزن خطها. */
function Grid({ table, shown }: { table: ReportTable; shown: number[] }) {
  const { columns, rows, footer } = table
  const all = footer ? [...rows, footer] : rows
  const texts = (index: number) => all.flatMap((row) => row.cells[index]?.value ?? [])
  const whole = columns.map((column, index) => column.kind === "money" && allWhole(texts(index)))
  const short = columns.map((_, index) => texts(index).every((value) => value.length <= SHORT))
  const wide = columns.length > 7
  const heading = headingOf(table)

  const cells = (row: ReportRow) =>
    shown.map((index) => {
      const column = columns[index]
      const cell = row.cells[index]
      if (!column) return null
      const content = cell ? (
        <Drill href={cell.href}>
          <Value value={cell.value} kind={column.kind} tone={cell.tone} whole={whole[index]} />
        </Drill>
      ) : null
      const align = NUMERIC.has(column.kind) ? "text-end" : "text-start"
      return index === heading ? (
        <th
          key={column.key}
          scope="row"
          className={cn(
            CELL,
            align,
            wide && "min-w-amount print:min-w-0",
            INDENT[Math.min(row.indent, INDENT.length - 1)],
            row.style === "" && "font-regular"
          )}
        >
          {content}
        </th>
      ) : (
        <td
          key={column.key}
          className={cn(
            CELL,
            align,
            // عبارة قصيرة (حالة أو محطة) في سطر واحد: التفافها يضاعف ارتفاع كل صف.
            column.kind === "text" && short[index] && "whitespace-nowrap print:whitespace-normal"
          )}
        >
          {content}
        </td>
      )
    })

  return (
    <table className={cn("w-full border-collapse text-sm", wide && "table-wide print:min-w-0")}>
      <caption className="sr-only">{table.title}</caption>
      <thead>
        <tr className="bg-surface-alt text-text-muted">
          {shown.map((index) => {
            const column = columns[index]
            return column ? <Heading key={column.key} column={column} /> : null
          })}
        </tr>
      </thead>
      <tbody>
        {rows.map((row, index) => (
          <tr
            // صفوف التقرير بلا معرّف، وترتيبها من الخادم.
            key={index}
            className={cn(
              "break-inside-avoid border-b border-border",
              row.style === "group" && "font-semibold",
              row.style === "subtotal" && "bg-surface-alt font-bold",
              row.style === "total" && "border-b-2 border-border-strong font-bold"
            )}
          >
            {cells(row)}
          </tr>
        ))}
        {/* في المتن لا في ذيل الجدول: ذيله يتكرر في كل ورقة مطبوعة. */}
        {footer ? (
          <tr className="break-inside-avoid border-t-2 border-border-strong font-bold">
            {cells(footer)}
          </tr>
        ) : null}
      </tbody>
    </table>
  )
}

function Heading({ column }: { column: ReportColumn }) {
  return (
    <th
      scope="col"
      className={cn(
        CELL,
        "align-bottom font-semibold",
        NUMERIC.has(column.kind) ? "text-end" : "text-start"
      )}
    >
      {column.label}
    </th>
  )
}
