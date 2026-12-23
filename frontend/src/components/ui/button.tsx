import * as React from "react"
import { Slot } from "radix-ui"

import { cn } from "@/lib/utils"

/**
 * الزر (DESIGN_SYSTEM 7.1): ارتفاع 40، زوايا 12، وزن 600.
 * أساسي بلون --primary ووزن 700، ثانوي بإطار، هادئ بلا إطار. المعطَّل بخلفية محايدة.
 */
export type ButtonVariant = "primary" | "secondary" | "quiet"

const base =
  "inline-flex h-control shrink-0 items-center justify-center gap-2 rounded-md px-4 text-sm font-semibold whitespace-nowrap transition-colors duration-hover ease-standard select-none focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary disabled:cursor-not-allowed disabled:border-transparent disabled:bg-neutral-soft disabled:text-text-muted"

const variants: Record<ButtonVariant, string> = {
  primary: "bg-primary font-bold text-on-primary hover:bg-primary-strong",
  secondary:
    "border border-border-strong bg-surface text-text hover:border-border-hover hover:bg-surface-alt",
  quiet: "bg-transparent text-text-secondary hover:bg-surface-alt hover:text-text",
}

export function buttonClass(variant: ButtonVariant = "primary", className?: string): string {
  return cn(base, variants[variant], className)
}

type ButtonProps = React.ComponentProps<"button"> & {
  variant?: ButtonVariant
  loading?: boolean
  asChild?: boolean
}

export function Button({
  variant = "primary",
  loading = false,
  asChild = false,
  className,
  disabled,
  children,
  type = "button",
  ...props
}: ButtonProps) {
  if (asChild) {
    return (
      <Slot.Root data-slot="button" className={buttonClass(variant, className)} {...props}>
        {children}
      </Slot.Root>
    )
  }
  return (
    <button
      data-slot="button"
      type={type}
      className={buttonClass(variant, className)}
      disabled={disabled || loading}
      aria-busy={loading || undefined}
      {...props}
    >
      {loading ? <Spinner /> : null}
      {children}
    </button>
  )
}

export function Spinner() {
  return (
    <span
      aria-hidden="true"
      className="inline-block size-spinner animate-spin rounded-pill border-2 border-current border-t-transparent"
    />
  )
}
