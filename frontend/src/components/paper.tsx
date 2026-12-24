"use client"

import * as React from "react"

import { PrintOrg } from "@/components/org-logo"
import { useCurrentUser } from "@/components/shell/app-shell"

/**
 * ورقة تُطبع من شاشتها نفسها (DESIGN_SYSTEM 8.1): مخفية على الشاشة، وبالوضع الفاتح على A4.
 * الشاشة التي تحتها تُلف بـ `print:hidden`.
 */
export function Paper({
  label,
  title,
  note,
  children,
}: {
  label: string
  title: string
  note?: React.ReactNode
  children: React.ReactNode
}) {
  const { org } = useCurrentUser()
  return (
    <article aria-label={label} className="hidden flex-col gap-6 print:flex">
      <header className="flex items-start justify-between gap-4 border-b-2 border-border-strong pb-4">
        <PrintOrg org={org} />
        <div className="flex flex-col items-end gap-1">
          <h2 className="font-display text-xl font-bold">{title}</h2>
          {note ? <p className="text-sm">{note}</p> : null}
        </div>
      </header>
      {children}
    </article>
  )
}

/** خانات التوقيع في الورقة: المهمة، ومن أداها إن أداها. */
export function Signatures({ rows }: { rows: { task: string; by: string | null }[] }) {
  return (
    <section aria-label="التوقيعات" className="grid grid-cols-3 gap-3">
      {rows.map((row) => (
        <div
          key={row.task}
          className="flex signature-box flex-col gap-1 border border-border-strong p-3 text-sm"
        >
          <p className="font-semibold">{row.task}</p>
          <p>{row.by}</p>
        </div>
      ))}
    </section>
  )
}
