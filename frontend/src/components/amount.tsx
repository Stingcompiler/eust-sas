import { cn } from "@/lib/utils"
import {
  asMoney,
  formatDate,
  formatDateTime,
  formatMoney,
  formatMonth,
  type IsoDate,
  type Money,
} from "@/lib/format"

/**
 * المبلغ معزول الاتجاه بالتنسيق المثبَّت (R65، DESIGN_SYSTEM 7.2). لا حساب هنا (R64).
 */
export function Amount({
  value,
  tone,
  decimals,
  className,
}: {
  /** نص المبلغ كما وصل من الخادم. ما ليس بصيغته يُرفض ولا يُعرض. */
  value: Money | string
  tone?: "danger" | "secondary"
  decimals?: boolean
  className?: string
}) {
  return (
    <span
      className={cn(
        "bidi-isolate",
        tone === "danger" && "text-danger dark:text-danger-strong",
        tone === "secondary" && "text-text-secondary",
        className
      )}
    >
      {formatMoney(asMoney(value), { decimals })}
    </span>
  )
}

/** رمز بند أو حساب أو رقم سند أو تاريخ، معزول الاتجاه (R65). */
export function Code({ children, className }: { children: string | number; className?: string }) {
  return <span className={cn("bidi-isolate", className)}>{children}</span>
}

/** تاريخ من الخادم يُعرض DD/MM/YYYY داخل Code. */
export function DateText({ value, className }: { value: IsoDate | string; className?: string }) {
  return <Code className={className}>{formatDate(value)}</Code>
}

/** شهر من الخادم يُعرض MM/YYYY داخل Code. */
export function MonthText({ value, className }: { value: IsoDate | string; className?: string }) {
  return <Code className={className}>{formatMonth(value)}</Code>
}

/** وقت من الخادم بمنطقة المؤسسة، معزول الاتجاه. */
export function DateTimeText({ value, className }: { value: string; className?: string }) {
  return <Code className={className}>{formatDateTime(value)}</Code>
}
