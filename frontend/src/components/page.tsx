"use client"

import * as React from "react"

import { usePageTitle } from "@/lib/page-title"

/** رأس الصفحة (DESIGN_SYSTEM 7.2): العنوان وشارته وسطر توضيح، والإجراءات عند النهاية. عنوانه عنوان اللسان. */
export function PageHeader({
  title,
  badge,
  description,
  actions,
}: {
  title: string
  badge?: React.ReactNode
  description?: React.ReactNode
  actions?: React.ReactNode
}) {
  usePageTitle(title)
  return (
    <header className="mb-6 flex flex-wrap items-start justify-between gap-4">
      <div className="flex flex-col gap-1">
        <div className="flex items-center gap-3">
          <h1 className="font-display text-xl font-bold">{title}</h1>
          {badge}
        </div>
        {description ? <p className="text-base text-text-secondary">{description}</p> : null}
      </div>
      {actions ? <div className="flex flex-wrap items-center gap-2">{actions}</div> : null}
    </header>
  )
}

/**
 * شريط الإجراءات السفلي في النماذج (DESIGN_SYSTEM 7.2): الحالة عند البداية والأزرار عند النهاية،
 * والأساسي آخرها. يلتصق بأسفل النافذة بعرض المحتوى كله.
 */
export function ActionBar({
  status,
  children,
}: {
  status?: React.ReactNode
  children: React.ReactNode
}) {
  return (
    <div className="sticky bottom-0 z-10 -mx-content-x mt-6 -mb-content-y border-t border-border bg-surface-bar safe-bottom">
      <div className="flex flex-wrap items-start justify-between gap-x-4 gap-y-2 px-content-x py-3">
        <div
          className="flex min-h-control min-w-0 flex-1 items-center text-sm text-text-secondary"
          aria-live="polite"
        >
          {status}
        </div>
        <div className="flex flex-wrap items-start gap-2">{children}</div>
      </div>
    </div>
  )
}
