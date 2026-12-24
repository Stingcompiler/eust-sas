"use client"

import * as React from "react"

import { Button } from "@/components/ui/button"
import { StatusBadge, type Tone } from "@/components/ui/feedback"
import { cn } from "@/lib/utils"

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
  const listRef = React.useRef<HTMLDivElement>(null)
  const ref = React.useRef<HTMLDivElement>(null)
  const opened = panel ? ((React.isValidElement(panel) ? panel.key : null) ?? "open") : null
  React.useEffect(() => {
    // تحت 1280 تقع اللوحة أسفل القائمة، فتُجلب إلى الشاشة عند الاختيار. ارتفاعها شاشة على الأقل:
    // محتواها لم يصل بعد، وبدونه يقف التمرير عند آخر القائمة.
    if (opened && !window.matchMedia("(min-width: 80rem)").matches) {
      ref.current?.scrollIntoView({ block: "start" })
    }
  }, [opened])
  return (
    <div className="flex flex-col items-start gap-5 xl:flex-row">
      <div ref={listRef} className="w-full min-w-0 flex-1">
        {list}
      </div>
      {panel ? (
        <div ref={ref} className="min-h-dvh w-full shrink-0 self-stretch xl:min-h-0 xl:w-panel">
          <Button
            variant="quiet"
            className="my-2 xl:hidden"
            onClick={() => {
              const chosen = listRef.current?.querySelector("tr[aria-selected=true]")
              ;(chosen ?? listRef.current)?.scrollIntoView({ block: "center" })
            }}
          >
            العودة إلى القائمة
          </Button>
          <div className="panel-sticky">{panel}</div>
        </div>
      ) : null}
    </div>
  )
}
