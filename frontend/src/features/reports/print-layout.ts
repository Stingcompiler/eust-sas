/**
 * هل يتسع سطر الورقة لأعمدة الجدول؟ القياس بالأحرف لأن الخط لا يصغر عن 14 (DESIGN_SYSTEM 4):
 * ما زاد عن الورقة بالطول يُطبع بالعرض، وما زاد عنها يُقسم أجزاءً يتكرر في كل منها اسم الصف.
 * بلا ذلك يقص المتصفح الأعمدة الأخيرة، ومنها عمود المجموع.
 */
import type { ReportRow, ReportTable, ValueKind } from "@/api/reports"

/** ما يتسع له سطر A4 بهامشه من أرقام بحجم 14. */
const PORTRAIT = 84
const LANDSCAPE = 126
/** النص يلتف، فلا يُحسب بأطول من هذا. */
const TEXT_LIMIT = 14
/** حشو الخلية من الجانبين. */
const PADDING = 1.25

const FIXED: Partial<Record<ValueKind, number>> = {
  date: 10,
  month: 7,
  datetime: 16,
  percent: 6,
}

/** طول المبلغ كما يُعرض: بفواصل الآلاف، وبلا خانتين حين يخلو العمود من الكسور. */
function moneyLength(value: string): number {
  const [whole = "", fraction = ""] = value.replace("-", "").split(".")
  const sign = value.startsWith("-") ? 1 : 0
  const cents = /[1-9]/.test(fraction) ? 3 : 0
  return sign + whole.length + Math.floor((whole.length - 1) / 3) + cents
}

function columnWidth(table: ReportTable, index: number, rows: ReportRow[]): number {
  const column = table.columns[index]
  if (!column) return 0
  const longest = Math.max(
    0,
    ...rows.map((row) => {
      const value = row.cells[index]?.value ?? ""
      return column.kind === "money" ? moneyLength(value) : value.length
    })
  )
  const word = Math.max(...column.label.split(" ").map((part) => part.length))
  const content = column.kind === "text" ? Math.min(longest, TEXT_LIMIT) : longest
  return Math.max(FIXED[column.kind] ?? content, word) + PADDING
}

/** عنوان الصف: أول عمود نصي، وإلا أول عمود. */
export const headingOf = (table: ReportTable): number =>
  Math.max(
    table.columns.findIndex((column) => column.kind === "text"),
    0
  )

function widths(table: ReportTable): number[] {
  const rows = table.footer ? [...table.rows, table.footer] : table.rows
  return table.columns.map((_, index) => columnWidth(table, index, rows))
}

const sum = (sizes: number[]) => sizes.reduce((total, size) => total + size, 0)

export const needsLandscape = (table: ReportTable): boolean => sum(widths(table)) > PORTRAIT

/** أعمدة كل جزء مطبوع. جزء واحد حين يتسع السطر للجدول كله. */
export function printedParts(table: ReportTable): number[][] {
  const sizes = widths(table)
  const all = sizes.map((_, index) => index)
  if (sum(sizes) <= LANDSCAPE) return [all]
  const heading = headingOf(table)
  const repeated = all.filter((index) => index <= heading)
  const room = LANDSCAPE - sum(repeated.map((index) => sizes[index] ?? 0))
  const parts: number[][] = [[]]
  let used = 0
  for (const index of all.slice(repeated.length)) {
    const size = sizes[index] ?? 0
    if (used + size > room && parts.at(-1)?.length) {
      parts.push([])
      used = 0
    }
    parts.at(-1)?.push(index)
    used += size
  }
  return parts.map((part) => [...repeated, ...part])
}
