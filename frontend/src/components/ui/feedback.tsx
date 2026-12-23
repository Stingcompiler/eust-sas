import * as React from "react"
import { CircleAlertIcon, CircleCheckIcon, InfoIcon, TriangleAlertIcon } from "lucide-react"

import { cn } from "@/lib/utils"

export type Tone = "success" | "warning" | "danger" | "info" | "neutral" | "inverse" | "outline"

const badgeTone: Record<Tone, string> = {
  success: "bg-success-soft text-success-strong",
  warning: "bg-warning-soft text-warning-strong",
  danger: "bg-danger-soft text-danger-strong",
  info: "bg-info-soft text-info-strong",
  neutral: "bg-neutral-soft text-neutral-strong",
  inverse: "bg-inverse text-inverse-text",
  outline: "border border-border-strong bg-surface text-text-secondary",
}

const badgeSymbol: Partial<Record<Tone, string>> = {
  success: "✓",
  warning: "▲",
  danger: "!",
  inverse: "■",
}

/** الشارة (DESIGN_SYSTEM 7.1، 7.3): نص ورمز، فلا حالة بلون وحده. */
export function StatusBadge({ tone, children }: { tone: Tone; children: React.ReactNode }) {
  const symbol = badgeSymbol[tone]
  return (
    <span
      className={cn(
        "inline-flex items-center gap-1 rounded-pill px-3 text-sm leading-table font-semibold whitespace-nowrap",
        badgeTone[tone]
      )}
    >
      {symbol ? <span aria-hidden="true">{symbol}</span> : null}
      {children}
    </span>
  )
}

const messageIcon = {
  success: CircleCheckIcon,
  warning: TriangleAlertIcon,
  danger: CircleAlertIcon,
  info: InfoIcon,
} as const

/** نتيجة إجراء قرب مكانه، في منطقة aria-live (DESIGN_SYSTEM 7.1). */
export function InlineMessage({
  tone,
  children,
  className,
}: {
  tone: keyof typeof messageIcon
  children: React.ReactNode
  className?: string
}) {
  const Icon = messageIcon[tone]
  return (
    <div
      role={tone === "danger" ? "alert" : "status"}
      aria-live="polite"
      className={cn(
        "flex animate-enter items-start gap-2 rounded-md px-3 py-2 text-sm",
        badgeTone[tone],
        className
      )}
    >
      <Icon aria-hidden="true" className="mt-px size-icon-inline shrink-0" strokeWidth={1.8} />
      <div>{children}</div>
    </div>
  )
}

/** حالة فارغة: جملة تقول ما سيظهر وكيف يُضاف. بلا رسوم. */
export function EmptyState({ title, children }: { title: string; children?: React.ReactNode }) {
  return (
    <div className="flex flex-col items-center gap-2 px-4 py-8 text-center">
      <p className="text-base font-semibold">{title}</p>
      {children ? <p className="text-sm text-text-muted">{children}</p> : null}
    </div>
  )
}

/** هيكل التحميل: مستطيلات بلون --surface-alt بلا وميض. */
export function Skeleton({ className }: { className?: string }) {
  return <div aria-hidden="true" className={cn("rounded-md bg-surface-alt", className)} />
}

/**
 * زر معطَّل بسببه (DESIGN_SYSTEM 7.2): جملة بلون الخطر تحته مربوطة بـ aria-describedby.
 * الابن زر واحد يُمرَّر له disabled و aria-describedby.
 */
export function DisabledReason({
  reason,
  children,
}: {
  reason: string | null
  children: React.ReactElement<{ disabled?: boolean; "aria-describedby"?: string }>
}) {
  const id = React.useId()
  if (!reason) return children
  return (
    <div className="flex flex-col items-end gap-1">
      {React.cloneElement(children, { disabled: true, "aria-describedby": id })}
      <p id={id} className="text-sm text-danger dark:text-danger-strong">
        {reason}
      </p>
    </div>
  )
}
