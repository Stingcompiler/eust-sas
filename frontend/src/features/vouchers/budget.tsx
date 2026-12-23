"use client"

import * as React from "react"
import Link from "next/link"

import type { BudgetPositionRow, Voucher } from "@/api/vouchers"
import { Amount, Code } from "@/components/amount"
import { BudgetPosition } from "@/components/budget-position"
import { useCurrentUser } from "@/components/shell/app-shell"
import { buttonClass } from "@/components/ui/button"
import { Card } from "@/components/ui/card"
import { InlineMessage } from "@/components/ui/feedback"
import { cn } from "@/lib/utils"

/** كرت موقف البنود في نموذج السند وصفحته. لا يظهر لسند لا يمس الموازنة. */
export function BudgetCard({
  rows,
  note,
  busy,
}: {
  rows: BudgetPositionRow[]
  note?: string
  busy?: boolean
}) {
  if (rows.length === 0) return null
  return (
    <Card title={rows.length === 1 ? "موقف البند" : "موقف البنود"} aria-busy={busy}>
      <div className="flex flex-col gap-4">
        {rows.map((row, index) => (
          <BudgetPosition
            key={row.item.id}
            row={row}
            className={cn(index > 0 && "border-t border-border pt-4")}
          />
        ))}
        {note ? <p className="text-sm text-text-muted">{note}</p> : null}
      </div>
    </Card>
  )
}

export const exceeding = (voucher: Voucher) => voucher.preview.budget.filter((row) => row.exceeds)

function Overruns({ rows }: { rows: BudgetPositionRow[] }) {
  return rows.map((row, index) => (
    <React.Fragment key={row.item.id}>
      {index > 0 ? "، و" : null}
      البند <Code>{row.item.code}</Code> بمبلغ <Amount value={row.overrun} />
    </React.Fragment>
  ))
}

/** السند المعلَّق على الموازنة: سببه بمبلغه، وطريق رفعه لمن ينفّذه (القسم 12.3). */
export function HoldNotice({ voucher }: { voucher: Voucher }) {
  const me = useCurrentUser()
  if (voucher.status !== "ON_HOLD_BUDGET") return null
  const rows = exceeding(voucher)
  const year = rows[0]?.year
  return (
    <div className="flex flex-col items-start gap-3">
      <InlineMessage tone={rows.length > 0 ? "danger" : "info"} className="w-full">
        {rows.length > 0 ? (
          <>
            السند يتجاوز المتاح في <Overruns rows={rows} />. يُغطّى بمناقلة من الاحتياط أو يُرجَع.
          </>
        ) : (
          "اتسع المتاح لهذا السند. يمضي حين يوافق عليه المراجع الداخلي."
        )}
      </InlineMessage>
      {rows.length > 0 && me.acting_role === "INTERNAL_AUDITOR" ? (
        <Link
          href={`/budget/reserve/?${year ? `year=${year}&` : ""}voucher=${voucher.id}`}
          className={buttonClass("secondary")}
        >
          مناقلة من الاحتياط
        </Link>
      ) : null}
    </div>
  )
}
