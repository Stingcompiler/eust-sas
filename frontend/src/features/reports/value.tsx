import * as React from "react"
import Link from "next/link"

import type { ReportTile, ValueKind } from "@/api/reports"
import { Amount, Code, DateText, DateTimeText, MonthText } from "@/components/amount"
import { SummaryTile, SummaryTiles } from "@/components/summary-tile"
import { StatusBadge } from "@/components/ui/feedback"
import { formatPercent, formatRate, isZero } from "@/lib/format"
import { cn } from "@/lib/utils"

type Tone = ReportTile["tone"]

/** قيمة وصلت نصاً بنوعها: تُنسَّق ولا تُحسب (R64). */
export function Value({
  value,
  kind,
  tone = "",
  whole = false,
}: {
  value: string | null
  kind: ValueKind
  tone?: Tone
  /** كل مبالغ العمود بلا كسور (DESIGN_SYSTEM 4.1). */
  whole?: boolean
}) {
  if (value === null) return null
  const color = cn(
    tone === "danger" && "font-semibold text-danger dark:text-danger-strong",
    tone === "warning" && "font-semibold text-warning-strong"
  )
  switch (kind) {
    case "money":
      return (
        <Amount
          value={value}
          decimals={!whole}
          className={cn(isZero(value) && "text-text-muted", color)}
        />
      )
    case "date":
      return <DateText value={value} className={color} />
    case "month":
      return <MonthText value={value} className={color} />
    case "datetime":
      return <DateTimeText value={value} className={color} />
    case "percent":
      return <Code className={color}>{formatPercent(value)}</Code>
    case "rate":
      return <Code className={color}>{formatRate(value)}</Code>
    case "status":
      return <StatusBadge tone={tone || "neutral"}>{value}</StatusBadge>
    case "count":
    case "code":
      return <Code className={color}>{value}</Code>
    default:
      return <span className={color}>{value}</span>
  }
}

/** رقم يفتح مكوّناته. الرابط من الخادم بحدود القارئ، وما لا رابط له نص (القسم 17.4). */
export function Drill({ href, children }: { href: string | null; children: React.ReactNode }) {
  if (!href) return <>{children}</>
  const className =
    "text-primary-strong underline-offset-2 hover:underline print:text-text print:no-underline"
  if (href.startsWith("/files/")) {
    return (
      <a href={href} target="_blank" rel="noreferrer" className={className}>
        {children}
      </a>
    )
  }
  return (
    <Link href={href} className={className}>
      {children}
    </Link>
  )
}

export function ReportTiles({ label, tiles }: { label: string; tiles: ReportTile[] }) {
  if (tiles.length === 0) return null
  return (
    <SummaryTiles label={label}>
      {tiles.map((tile) => (
        <SummaryTile
          key={tile.label}
          label={tile.label}
          value={
            <Drill href={tile.href}>
              <Value value={tile.value} kind={tile.kind} tone={tile.tone} />
            </Drill>
          }
          hint={tile.hint || undefined}
        />
      ))}
    </SummaryTiles>
  )
}
