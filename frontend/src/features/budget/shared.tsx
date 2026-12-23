"use client"

import * as React from "react"
import { usePathname, useRouter, useSearchParams } from "next/navigation"

import { useBudgetYears, type BudgetStatus, type BudgetYear, type Performance } from "@/api/budget"
import { Amount, Code, DateText } from "@/components/amount"
import { useCurrentUser } from "@/components/shell/app-shell"
import { StatusBadge, type Tone } from "@/components/ui/feedback"
import { Select } from "@/components/ui/field"
import { isZero, parseInteger } from "@/lib/format"
import { cn } from "@/lib/utils"

const BUDGET_TONE: Record<BudgetStatus, Tone> = {
  DRAFT: "outline",
  PENDING_DEAN: "info",
  APPROVED: "success",
}

export function BudgetBadge({ row }: { row: BudgetYear }) {
  return (
    <StatusBadge tone={row.status ? BUDGET_TONE[row.status] : "neutral"}>
      {row.status_label}
    </StatusBadge>
  )
}

/**
 * السنة المعروضة: من `?year=` (رابط الإشعار)، وإلا سنة اليوم، وإلا أحدث سنة. تبقى في الرابط،
 * فتعود كما هي عند الرجوع إلى الشاشة.
 */
export function useBudgetYear() {
  const me = useCurrentUser()
  const router = useRouter()
  const pathname = usePathname()
  const asked = parseInteger(useSearchParams().get("year") ?? "")
  const query = useBudgetYears()
  const years = query.data ?? []
  const row =
    years.find((item) => item.year === asked) ??
    years.find((item) => me.today.startsWith(`${item.year}-`)) ??
    years[0]
  const picker = (locked = false) => (
    <div className="w-amount">
      <Select
        aria-label="السنة المالية"
        disabled={locked || years.length === 0}
        value={row?.year ?? ""}
        onChange={(event) => router.replace(`${pathname}?year=${event.target.value}`)}
      >
        {years.map((item) => (
          <option key={item.year} value={item.year}>
            السنة المالية {item.year}
          </option>
        ))}
      </Select>
    </div>
  )
  return { query, years, row, picker }
}

/** بند برمزه واسمه. الرمز معزول الاتجاه (R65). */
export function ItemName({
  item,
  strong = false,
}: {
  item: { code: string; name: string }
  strong?: boolean
}) {
  return (
    <>
      <Code className={cn(strong && "font-semibold")}>{item.code}</Code> {item.name}
    </>
  )
}

export const th = "px-3 py-2 text-start font-semibold whitespace-nowrap"
export const thEnd = "px-3 py-2 text-end font-semibold whitespace-nowrap"
export const td = "px-3 py-2"
export const tdEnd = "px-3 py-2 text-end"

type Historical = NonNullable<Performance["historical"]>

/** عنوان عمود السنة السابقة. اسمه يميزه عن أرقام الدفاتر، ولا يُجمع معها (R50). */
export function HistoricalHeader({ historical }: { historical: Historical }) {
  return (
    <>
      سنة سابقة (تاريخي) <Code>{historical.year}</Code>
    </>
  )
}

/** مدى العمود ومصدره، وما لا بند له فيه: يُعرض ولا يُترك فرقاً بلا سبب. */
export function HistoricalNote({ historical }: { historical: Historical }) {
  return (
    <p className="text-sm text-text-muted">
      عمود «سنة سابقة (تاريخي)» من بيانات مستوردة، لا من الدفاتر: من{" "}
      <DateText value={historical.date_from} /> إلى <DateText value={historical.date_to} />، ومجموعه{" "}
      <Amount value={historical.total} />.
      {isZero(historical.unclassified) ? null : (
        <>
          {" "}
          منه غير مصنف على بند: <Amount value={historical.unclassified} />.
        </>
      )}
    </p>
  )
}
