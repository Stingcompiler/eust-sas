import * as React from "react"

import type { BudgetPositionRow } from "@/api/vouchers"
import { Amount, Code } from "@/components/amount"
import { StatusBadge } from "@/components/ui/feedback"
import { formatMoney, asMoney, isZero } from "@/lib/format"
import { cn } from "@/lib/utils"

/** عرض الجزء نسبة إلى السقف: يحسبها المتصفح في CSS من نصي الخادم، ولا مبلغ يُحسب هنا (R64). */
const share = (value: string, ceiling: string) => ({ width: `calc(100% * ${value} / ${ceiling})` })

/** الشريط: منصرف، محجوز، هذا السند، والتجاوز بالأحمر. يمتلئ من اليمين مرة عند ظهوره. */
function Bar({ row }: { row: BudgetPositionRow }) {
  const reserved = !isZero(row.own)
  const label = [
    `المنصرف ${formatMoney(asMoney(row.spent))} والمحجوز ${formatMoney(asMoney(row.committed))}`,
    `من سقف ${formatMoney(asMoney(row.ceiling))}`,
    row.exceeds ? `والتجاوز ${formatMoney(asMoney(row.overrun))}` : null,
  ]
    .filter(Boolean)
    .join(" ")
  const segment = "h-position shrink-0"
  return (
    <div
      role="img"
      aria-label={label}
      className="h-position overflow-hidden rounded-pill bg-bar-track"
    >
      <div className="flex h-position origin-right animate-fill">
        {isZero(row.ceiling) ? null : (
          <>
            <span className={cn(segment, "bg-bar-actual")} style={share(row.spent, row.ceiling)} />
            <span
              className={cn(segment, "bg-bar-committed")}
              style={share(row.committed, row.ceiling)}
            />
          </>
        )}
        {row.exceeds ? (
          <span className="h-position flex-1 bg-bar-over" />
        ) : reserved || isZero(row.ceiling) ? null : (
          <span
            className={cn(segment, "bg-bar-current")}
            style={share(row.required, row.ceiling)}
          />
        )}
      </div>
    </div>
  )
}

function Line({
  label,
  value,
  swatch,
  strong = false,
  danger = false,
}: {
  label: string
  value: string
  /** لون الجزء المقابل في الشريط. */
  swatch?: string
  strong?: boolean
  danger?: boolean
}) {
  return (
    <div className={cn("flex items-baseline justify-between gap-3", strong && "font-semibold")}>
      <dt className={cn("flex items-baseline gap-2", !strong && "text-text-muted")}>
        {swatch ? <span aria-hidden="true" className={cn("size-swatch shrink-0", swatch)} /> : null}
        <span className={cn(danger && "text-danger dark:text-danger-strong")}>{label}</span>
      </dt>
      <dd>
        <Amount value={value} tone={danger ? "danger" : undefined} />
      </dd>
    </div>
  )
}

/** موقف بند يمسه السند الآن (DESIGN_SYSTEM 7.2). كل رقم فيه من الخادم، ولا يُستنتج رقم من آخر. */
export function BudgetPosition({ row, className }: { row: BudgetPositionRow; className?: string }) {
  const id = React.useId()
  const reserved = !isZero(row.own)
  return (
    <section aria-labelledby={id} className={cn("flex flex-col gap-3 text-sm", className)}>
      <div className="flex flex-wrap items-start justify-between gap-2">
        <h3 id={id} className="min-w-0 flex-1 text-base font-bold">
          <Code>{row.item.code}</Code> {row.item.name}
        </h3>
        {!row.approved ? (
          <StatusBadge tone="warning">لا موازنة معتمدة</StatusBadge>
        ) : row.exceeds ? (
          <StatusBadge tone="danger">يتجاوز المتاح</StatusBadge>
        ) : (
          <StatusBadge tone="success">ضمن المتاح</StatusBadge>
        )}
      </div>
      {row.approved ? (
        <>
          <Bar row={row} />
          <dl className="flex flex-col gap-1">
            <Line label="السقف" value={row.ceiling} />
            <Line label="المنصرف" value={row.spent} swatch="bg-bar-actual" />
            <Line label="المحجوز لسندات معتمدة" value={row.committed} swatch="bg-bar-committed" />
            <div className="h-px bg-border" />
            <Line label="المتاح الآن" value={row.available} strong />
            <Line
              label={reserved ? "هذا السند، ضمن المحجوز" : "هذا السند"}
              value={row.required}
              swatch={reserved || row.exceeds ? undefined : "bg-bar-current"}
            />
            {row.exceeds ? (
              <Line label="التجاوز" value={row.overrun} swatch="bg-bar-over" strong danger />
            ) : null}
          </dl>
        </>
      ) : (
        <p className="text-text-muted">
          هذا السند <Amount value={row.required} />. لا يمر من المراجع الداخلي قبل اعتماد موازنة{" "}
          {row.year === null ? "سنته" : <Code>{row.year}</Code>}.
        </p>
      )}
    </section>
  )
}
