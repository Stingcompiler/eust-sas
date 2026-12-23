"use client"

import * as React from "react"

import { cn } from "@/lib/utils"

import { StatusBadge, type Tone } from "@/components/ui/feedback"

const REQUEST_TONE: Record<string, Tone> = {
  PENDING_DEAN: "info",
  REQUESTED: "info",
  ACTIVE: "success",
  REJECTED: "danger",
  REVOKED: "neutral",
  ENDED: "neutral",
}

/** شارة حالة طلب أو إنابة. النص من الخادم، واللون يتبع الحالة ولا ينفرد بالمعنى. */
export function RequestBadge({ status, label }: { status: string; label: string }) {
  return <StatusBadge tone={REQUEST_TONE[status] ?? "outline"}>{label}</StatusBadge>
}

/** تعريف وقيمته في لوحة التفاصيل. */
export function Detail({
  label,
  wide = false,
  children,
}: {
  label: string
  /** نص طويل يأخذ عمودي القائمة. */
  wide?: boolean
  children: React.ReactNode
}) {
  return (
    <div className={cn("flex flex-col gap-1", wide && "col-span-2")}>
      <dt className="text-sm font-semibold text-text-muted">{label}</dt>
      <dd className="text-sm">{children}</dd>
    </div>
  )
}

/** قائمة وتفاصيل (القالب ب): الجدول يأخذ المتاح، ولوحة التفاصيل بعرضها الثابت عند النهاية. */
export function ListWithPanel({ list, panel }: { list: React.ReactNode; panel: React.ReactNode }) {
  const ref = React.useRef<HTMLDivElement>(null)
  const opened = panel ? ((React.isValidElement(panel) ? panel.key : null) ?? "open") : null
  React.useEffect(() => {
    // تحت 1280 تقع اللوحة أسفل القائمة، فتُجلب إلى الشاشة عند الاختيار.
    if (opened && !window.matchMedia("(min-width: 80rem)").matches) {
      ref.current?.scrollIntoView({ block: "start" })
    }
  }, [opened])
  return (
    <div className="flex flex-col items-start gap-5 xl:flex-row">
      <div className="w-full min-w-0 flex-1">{list}</div>
      {panel ? (
        <div ref={ref} className="w-full shrink-0 self-stretch xl:w-panel">
          <div className="panel-sticky">{panel}</div>
        </div>
      ) : null}
    </div>
  )
}
