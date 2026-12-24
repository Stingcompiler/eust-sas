"use client"

import * as React from "react"
import { Dialog as DialogPrimitive } from "radix-ui"
import { XIcon } from "lucide-react"

import { cn } from "@/lib/utils"

/**
 * مربع الحوار (DESIGN_SYSTEM 7.1). يُرسم خارج شجرة الصفحة، فيأخذ dir="rtl" صراحة (DESIGN_SYSTEM 5).
 */
export const Dialog = DialogPrimitive.Root
export const DialogTrigger = DialogPrimitive.Trigger
export const DialogClose = DialogPrimitive.Close

export function DialogContent({
  className,
  children,
  title,
  description,
  dismissible = true,
  ...props
}: React.ComponentProps<typeof DialogPrimitive.Content> & {
  title: string
  description?: React.ReactNode
  /** false: حوار لا يُغلق إلا بإتمامه، فلا زر إغلاق فيه. */
  dismissible?: boolean
}) {
  return (
    <DialogPrimitive.Portal>
      <DialogPrimitive.Overlay className="fixed inset-0 z-40 bg-inverse/40 data-open:animate-fade" />
      <DialogPrimitive.Content
        dir="rtl"
        className={cn(
          "fixed start-1/2 top-1/2 z-50 flex max-h-full w-dialog max-w-full translate-x-1/2 -translate-y-1/2 flex-col gap-4 overflow-y-auto rounded-lg border border-card-border bg-surface p-5 text-text shadow-card data-open:animate-enter",
          className
        )}
        {...props}
      >
        <div className="flex items-start justify-between gap-4">
          <DialogPrimitive.Title className="text-md font-bold">{title}</DialogPrimitive.Title>
          {dismissible ? (
            <DialogPrimitive.Close
              aria-label="إغلاق"
              className="inline-flex size-control items-center justify-center rounded-md text-text-secondary hover:bg-surface-alt"
            >
              <XIcon aria-hidden="true" className="size-icon" strokeWidth={1.8} />
            </DialogPrimitive.Close>
          ) : null}
        </div>
        {description ? (
          <DialogPrimitive.Description className="text-base text-text-secondary">
            {description}
          </DialogPrimitive.Description>
        ) : (
          <DialogPrimitive.Description className="sr-only">{title}</DialogPrimitive.Description>
        )}
        {children}
      </DialogPrimitive.Content>
    </DialogPrimitive.Portal>
  )
}

export function DialogFooter({ className, ...props }: React.ComponentProps<"div">) {
  return <div className={cn("flex flex-wrap justify-end gap-2", className)} {...props} />
}
