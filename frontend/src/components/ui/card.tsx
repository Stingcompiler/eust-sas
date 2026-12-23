import * as React from "react"

import { cn } from "@/lib/utils"

/** الكرت (DESIGN_SYSTEM 7.1): زوايا 20، ظل في الفاتح وإطار في الداكن، حشوة 20، عنوان 17 بوزن 700. */
export function Card({
  title,
  actions,
  className,
  children,
  ...props
}: Omit<React.ComponentProps<"section">, "title"> & { title?: string; actions?: React.ReactNode }) {
  return (
    <section
      className={cn(
        "rounded-lg bg-surface p-5 shadow-card dark:border dark:border-card-border dark:shadow-none",
        className
      )}
      {...props}
    >
      {title || actions ? (
        <header className="mb-4 flex items-center justify-between gap-4">
          {title ? <h2 className="text-md font-bold">{title}</h2> : <span />}
          {actions}
        </header>
      ) : null}
      {children}
    </section>
  )
}
