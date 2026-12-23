import * as React from "react"

import { cn } from "@/lib/utils"

/**
 * مربع ملخص (DESIGN_SYSTEM 7.2): تسمية، ورقم بارز، وسطر توضيح. المعكوس للاحتياط وحده.
 * المبلغ يصل جاهزاً داخل Amount.
 */
export function SummaryTile({
  label,
  value,
  hint,
  inverse = false,
}: {
  label: string
  value: React.ReactNode
  hint?: React.ReactNode
  inverse?: boolean
}) {
  return (
    <div
      className={cn(
        "flex flex-col px-4 py-3",
        inverse
          ? "summary-tile--reserve rounded-md bg-inverse text-inverse-text"
          : "rounded-lg bg-surface shadow-card dark:border dark:border-card-border dark:shadow-none"
      )}
    >
      <dt className={cn("text-base", !inverse && "text-text-muted")}>{label}</dt>
      <dd className="flex flex-col">
        <span className="text-figure font-semibold">{value}</span>
        {hint ? (
          <span className={cn("text-base", !inverse && "text-text-muted")}>{hint}</span>
        ) : null}
      </dd>
    </div>
  )
}

/** صف المربعات: يملأ العرض بالتساوي، خمسة على الأكثر. */
export function SummaryTiles({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <dl aria-label={label} className="shared-row gap-4">
      {children}
    </dl>
  )
}
