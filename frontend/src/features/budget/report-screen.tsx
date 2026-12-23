"use client"

import * as React from "react"
import Link from "next/link"

import {
  usePerformance,
  type ItemStatus,
  type Performance,
  type PerformanceItem,
  type PerformanceTotal,
  type ReportRange,
} from "@/api/budget"
import { ApiError } from "@/api/client"
import { Amount, Code, DateText } from "@/components/amount"
import { PageHeader } from "@/components/page"
import { QueryState } from "@/components/query-state"
import { useCurrentUser } from "@/components/shell/app-shell"
import { SummaryTile, SummaryTiles } from "@/components/summary-tile"
import { DateInput } from "@/components/typed-inputs"
import { Button, buttonClass } from "@/components/ui/button"
import { Card } from "@/components/ui/card"
import { EmptyState, StatusBadge, type Tone } from "@/components/ui/feedback"
import { Select } from "@/components/ui/field"
import { HistoricalHeader, HistoricalNote, ItemName, useBudgetYear } from "@/features/budget/shared"
import { ReportLink } from "@/features/reports/shared"
import { voucherHref } from "@/features/vouchers/shared"
import {
  allWhole,
  formatFraction,
  formatPercent,
  isZero,
  itemCount,
  MONTHS,
  parseDate,
  transferCount,
  voucherCount,
} from "@/lib/format"
import { cn } from "@/lib/utils"

const STATUS_TONE: Record<ItemStatus, Tone> = {
  RESERVE: "outline",
  HELD: "danger",
  DEFICIT: "danger",
  EXHAUSTED: "inverse",
  WARNING: "warning",
  OK: "success",
}

const COLUMNS = [
  ["approved", "المصدَّق"],
  ["covered", "من الاحتياط"],
  ["effective", "السقف الفعّال"],
  ["actual", "الفعلي"],
  ["committed", "الملتزم به"],
  ["available", "المتاح"],
] as const

type Figures = Pick<PerformanceTotal, (typeof COLUMNS)[number][0] | "ratio" | "historical">
type Row = {
  key: string | number
  name: React.ReactNode
  figures: Figures
  /** صف يُفتح تفصيله في الكرت التالي. */
  onOpen?: () => void
  open?: boolean
  hint?: string
  muted?: boolean
  badge?: React.ReactNode
}

/** خلية مبلغ: الصفر خافت، والسالب بلون الخطر. */
function Figure({ value, whole }: { value: string; whole: boolean }) {
  return (
    <Amount
      value={value}
      decimals={!whole}
      className={cn(isZero(value) && "text-text-muted")}
      tone={value.startsWith("-") && !isZero(value) ? "danger" : undefined}
    />
  )
}

/**
 * جدول من جداول التقرير الثلاثة (القالب ج): أعمدة واحدة من الإجمالي إلى البند. المبالغ بلا كسور
 * حين يخلو التقرير كله منها (DESIGN_SYSTEM 4.1).
 */
function FiguresTable({
  caption,
  first,
  rows,
  total,
  whole,
  historical,
  badges = false,
}: {
  caption: string
  first: string
  rows: Row[]
  total: { label: string; figures: Figures }
  whole: boolean
  /** عمود السنة السابقة، حين نُشرت بياناتها. */
  historical: Performance["historical"]
  badges?: boolean
}) {
  // العمود الإضافي يأخذ مكانه من الحشو، فيبقى الجدول كله ظاهراً على عرض المكتب.
  const cell = historical ? "px-2 py-2" : "px-3 py-2"
  const cells = (figures: Figures, muted = false) => (
    <>
      {COLUMNS.map(([key]) => (
        <td key={key} className={cn(cell, "text-end")}>
          <Figure value={figures[key]} whole={whole} />
        </td>
      ))}
      <td className={cn(cell, "text-end")}>
        {figures.ratio === null ? (
          <span className="whitespace-nowrap text-text-muted">{muted ? "لا يُصرف منه" : "—"}</span>
        ) : (
          <Code>{formatPercent(figures.ratio)}</Code>
        )}
      </td>
      {historical ? (
        <td className={cn(cell, "text-end")}>
          <Figure value={figures.historical} whole={whole} />
        </td>
      ) : null}
    </>
  )
  return (
    <div tabIndex={0} role="region" aria-label={caption} className="overflow-x-auto">
      <table className="w-full table-wide border-collapse text-sm">
        <caption className="sr-only">{caption}</caption>
        <thead>
          <tr className="bg-surface-alt text-text-muted">
            <th scope="col" className={cn(cell, "text-start font-semibold")}>
              {first}
            </th>
            {COLUMNS.map(([key, label]) => (
              <th
                key={key}
                scope="col"
                className={cn(cell, "text-end font-semibold whitespace-nowrap")}
              >
                {label}
              </th>
            ))}
            <th scope="col" className={cn(cell, "text-end font-semibold whitespace-nowrap")}>
              نسبة الصرف
            </th>
            {historical ? (
              <th scope="col" className={cn(cell, "text-end font-semibold")}>
                <HistoricalHeader historical={historical} />
              </th>
            ) : null}
            {badges ? (
              <th scope="col" className={cn(cell, "text-start font-semibold")}>
                الحالة
              </th>
            ) : null}
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => (
            <tr
              key={row.key}
              className={cn(
                "border-b border-border transition-colors duration-hover",
                row.open ? "bg-row-selected" : row.muted ? "bg-surface-alt" : "hover:bg-row-hover"
              )}
            >
              <th
                scope="row"
                className={cn(
                  cell,
                  "min-w-amount text-start font-regular",
                  row.open && "font-bold row-marker"
                )}
              >
                {row.onOpen ? (
                  <button
                    type="button"
                    aria-expanded={row.open}
                    onClick={row.onOpen}
                    className="text-start text-primary-strong underline-offset-2 hover:underline"
                  >
                    {row.name}
                  </button>
                ) : (
                  row.name
                )}
                {row.hint ? (
                  <span className="font-regular text-text-muted"> · {row.hint}</span>
                ) : null}
              </th>
              {cells(row.figures, row.muted)}
              {badges ? <td className={cell}>{row.badge}</td> : null}
            </tr>
          ))}
        </tbody>
        <tfoot>
          <tr className="border-t-2 border-border-strong font-bold">
            <th scope="row" className={cn(cell, "text-start")}>
              {total.label}
            </th>
            {cells(total.figures)}
            {badges ? <td /> : null}
          </tr>
        </tfoot>
      </table>
    </div>
  )
}

/** يبدأ التقرير مفتوحاً على أول قسم فيه ما يستدعي النظر، وإلا فعلى الأول. */
function firstToOpen(report: Performance): { chapter: number; section: number } | null {
  const sections = report.chapters.flatMap((chapter) =>
    chapter.sections.map((section) => ({
      chapter: chapter.no,
      section: section.id,
      items: section.items,
    }))
  )
  for (const statuses of [
    ["HELD", "DEFICIT"],
    ["EXHAUSTED", "WARNING"],
  ] as ItemStatus[][]) {
    const found = sections.find(({ items }) => items.some((item) => statuses.includes(item.status)))
    if (found) return found
  }
  return sections[0] ?? null
}

function heldNotes(items: PerformanceItem[], whole: boolean) {
  return items.flatMap((item) =>
    item.held.map((held) => (
      <p key={`${item.item.id}-${held.voucher}`} className="text-sm text-text-muted">
        البند <Code>{item.item.code}</Code> عليه سند معلَّق عند المراجع الداخلي لتجاوزه المتاح بمبلغ{" "}
        <Amount value={held.overrun} decimals={!whole} />: {held.description}.{" "}
        <Link
          href={voucherHref(held.voucher)}
          className="font-semibold text-primary-strong underline underline-offset-2"
        >
          فتح السند
        </Link>
      </p>
    ))
  )
}

function Report({ report }: { report: Performance }) {
  const [picked, setPicked] = React.useState(() => firstToOpen(report))
  const chapter = report.chapters.find((row) => row.no === picked?.chapter) ?? report.chapters[0]
  const section =
    chapter?.sections.find((row) => row.id === picked?.section) ?? chapter?.sections[0]
  const { reserve, grand_total: grand, items_total: items } = report

  const allItems = report.chapters.flatMap((row) => row.sections.flatMap((part) => part.items))
  const { historical } = report
  const whole = allWhole([
    ...allItems.flatMap((row) => COLUMNS.map(([key]) => row[key])),
    ...(historical ? [...allItems.map((row) => row.historical), historical.unclassified] : []),
  ])
  const figure = (value: string) => <Amount value={value} decimals={!whole} />

  // المصدر يضع الاحتياط في فصله، فيُعرض تحته مفصولاً: "منه الاحتياط"، ومجموع الفصول يبقى الإجمالي.
  const chapterRows = report.chapters.flatMap((row): Row[] => {
    const rows: Row[] = [
      {
        key: row.no,
        name: row.name,
        figures: row.total,
        open: row.no === chapter?.no,
        hint: row.no === chapter?.no ? "مفتوح أدناه" : undefined,
        onOpen: () => setPicked({ chapter: row.no, section: row.sections[0]?.id ?? 0 }),
      },
    ]
    const holdsReserve = row.sections.some((part) =>
      part.items.some((item) => item.item.is_reserve)
    )
    if (reserve && holdsReserve) {
      rows.push({
        key: "reserve",
        name: (
          <>
            منه الاحتياط <Code className="text-text-muted">{reserve.item.code}</Code>
          </>
        ),
        figures: reserve,
        hint: isZero(reserve.supplements) ? undefined : "بعد اعتماد إضافي",
        muted: true,
      })
    }
    return rows
  })

  return (
    <div className="flex flex-col gap-5">
      <SummaryTiles label="ملخص الأداء">
        <SummaryTile
          label="المصدَّق"
          value={figure(grand.approved)}
          hint={itemCount(allItems.length)}
        />
        <SummaryTile
          label="الفعلي"
          value={figure(grand.actual)}
          hint={
            items.ratio === null ? (
              "لا سقف بعد"
            ) : (
              <>
                <Code>{formatPercent(items.ratio)}</Code> من سقف البنود
              </>
            )
          }
        />
        <SummaryTile
          label="الملتزم به"
          value={figure(grand.committed)}
          hint={
            report.held_count > 0
              ? `المعلَّق على الموازنة: ${voucherCount(report.held_count)}`
              : "سندات معتمدة لم تُصرف"
          }
        />
        <SummaryTile label="المتاح" value={figure(grand.available)} hint="يشمل الاحتياط" />
        {reserve ? (
          <SummaryTile
            inverse
            label="الاحتياط المتاح"
            value={figure(reserve.available)}
            hint={
              <>
                من {figure(reserve.approved)}
                {isZero(reserve.supplements) ? null : (
                  <>
                    {" و"}
                    {figure(reserve.supplements)} إضافية
                  </>
                )}{" "}
                · {transferCount(report.transfers_count)}
              </>
            }
          />
        ) : null}
      </SummaryTiles>

      <Card title="الفصول">
        <FiguresTable
          caption="أداء الموازنة بالفصول"
          first="الفصل"
          rows={chapterRows}
          total={{ label: "الإجمالي العام", figures: grand }}
          whole={whole}
          historical={historical}
        />
        {historical ? (
          <div className="pt-3">
            <HistoricalNote historical={historical} />
          </div>
        ) : null}
      </Card>

      {chapter ? (
        <Card title={`${chapter.name}، بأقسامه`}>
          <FiguresTable
            caption={`أقسام ${chapter.name}`}
            first="القسم"
            rows={chapter.sections.map((row) => ({
              key: row.id,
              name: row.name,
              figures: row.total,
              open: row.id === section?.id,
              hint: `${itemCount(row.items.length)}${row.id === section?.id ? " · مفتوح أدناه" : ""}`,
              onOpen: () => setPicked({ chapter: chapter.no, section: row.id }),
            }))}
            total={{ label: "مجموع الفصل", figures: chapter.total }}
            whole={whole}
            historical={historical}
          />
        </Card>
      ) : null}

      {section ? (
        <Card
          title={`${section.name}، بنداً بنداً`}
          actions={
            <span className="text-sm text-text-muted">
              التنبيه عند بلوغ الفعلي والملتزم{" "}
              <Code>{formatFraction(report.warning_threshold)}</Code> من السقف الفعّال
            </span>
          }
        >
          <div className="flex flex-col gap-3">
            <FiguresTable
              caption={`بنود ${section.name}`}
              first="البند"
              badges
              rows={section.items.map((row) => ({
                key: row.item.id,
                name: <ItemName item={row.item} />,
                figures: row,
                muted: row.item.is_reserve,
                badge: <StatusBadge tone={STATUS_TONE[row.status]}>{row.status_label}</StatusBadge>,
              }))}
              total={{ label: "مجموع القسم", figures: section.total }}
              whole={whole}
              historical={historical}
            />
            {heldNotes(section.items, whole)}
          </div>
        </Card>
      ) : null}
    </div>
  )
}

type Mode = "year" | "month" | "range"

/** محدد المدى: لا يُسأل الخادم قبل أن يكتمل ما كُتب. */
function useRange() {
  const { today } = useCurrentUser()
  const [mode, setMode] = React.useState<Mode>("year")
  const [month, setMonth] = React.useState(() => today.slice(5, 7).replace(/^0/, ""))
  const [from, setFrom] = React.useState("")
  const [to, setTo] = React.useState("")
  const dateFrom = parseDate(from)
  const dateTo = parseDate(to)
  const range: ReportRange =
    mode === "month"
      ? { month }
      : mode === "range" && dateFrom && dateTo
        ? { date_from: dateFrom, date_to: dateTo }
        : {}
  const waiting = mode === "range" && !(dateFrom && dateTo)
  const controls = (
    <>
      <div className="w-amount">
        <Select
          aria-label="المدى"
          value={mode}
          onChange={(event) => setMode(event.target.value as Mode)}
        >
          <option value="year">السنة حتى تاريخه</option>
          <option value="month">شهر محدد</option>
          <option value="range">مدى تواريخ</option>
        </Select>
      </div>
      {mode === "month" ? (
        <div className="w-amount">
          <Select
            aria-label="الشهر"
            value={month}
            onChange={(event) => setMonth(event.target.value)}
          >
            {MONTHS.map(([value, label]) => (
              <option key={value} value={value}>
                {label}
              </option>
            ))}
          </Select>
        </div>
      ) : null}
      {mode === "range" ? (
        <>
          <div className="w-amount">
            <DateInput aria-label="من تاريخ" value={from} onChange={setFrom} />
          </div>
          <div className="w-amount">
            <DateInput aria-label="إلى تاريخ" value={to} onChange={setTo} />
          </div>
        </>
      ) : null}
    </>
  )
  return { range, waiting, controls }
}

/** تقرير أداء الموازنة (القسم 12.4، القالب ج). كل رقم فيه من الخادم (R64). */
export function ReportScreen() {
  const { query, row, picker } = useBudgetYear()
  const { range, waiting, controls } = useRange()
  const approved = row?.status === "APPROVED"
  const report = usePerformance(row?.year ?? 0, range, approved && !waiting)
  // عند تغيير السنة لا تبقى أرقام السنة السابقة تحت عنوان الجديدة.
  const data = approved && report.data?.year === row.year ? report.data : undefined
  const failed = report.error instanceof ApiError ? report : null
  return (
    <div className="page-report">
      <PageHeader
        title="تقرير أداء الموازنة"
        description={
          data ? (
            <>
              موازنة <Code>{data.year}</Code> معتمدة · من <DateText value={data.date_from} /> إلى{" "}
              <DateText value={data.date_to} />
            </>
          ) : (
            "المصدَّق والفعلي والملتزم به والمتاح، من الفصل إلى البند."
          )
        }
        actions={
          <div className="flex flex-wrap items-center gap-2 print:hidden">
            {picker()}
            {approved ? controls : null}
            {data ? <ReportLink report="budget" params={{ year: data.year }} /> : null}
            <Button variant="secondary" disabled={!data} onClick={() => window.print()}>
              طباعة
            </Button>
          </div>
        }
      />
      {waiting ? (
        <p role="status" className="mb-4 text-sm text-text-secondary print:hidden">
          اكتب التاريخين كاملين ليُحسب المدى.
        </p>
      ) : null}
      {failed ? (
        <Card>
          <QueryState query={failed} />
        </Card>
      ) : data ? (
        <div aria-busy={report.isFetching}>
          <Report key={data.year} report={data} />
        </div>
      ) : (
        <Card>
          {query.data && !approved ? (
            <>
              <EmptyState title={row ? `موازنة ${row.year} غير معتمدة` : "لا سنة مالية بعد"}>
                يظهر التقرير بعد اعتماد العميد للموازنة.
              </EmptyState>
              {row ? (
                <p className="text-center">
                  <Link href={`/budget/?year=${row.year}`} className={buttonClass("secondary")}>
                    موازنة السنة
                  </Link>
                </p>
              ) : null}
            </>
          ) : (
            <QueryState query={query.data ? report : query} />
          )}
        </Card>
      )}
    </div>
  )
}
