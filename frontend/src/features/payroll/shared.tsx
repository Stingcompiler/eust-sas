"use client"

import * as React from "react"

import type { EmployeeRef, StructureChange } from "@/api/payroll"
import { Amount, Code, DateTimeText, MonthText } from "@/components/amount"
import { AttachmentLink } from "@/components/attachment"
import { useOfflineReason } from "@/components/shell/connection"
import { Button, buttonClass } from "@/components/ui/button"
import { DisabledReason } from "@/components/ui/feedback"
import { setFormDirty } from "@/lib/pwa/update"

export const runHref = (id: number) => `/payroll/view/?id=${id}`
export const runPrintHref = (id: number) => `/payroll/print/?id=${id}`
export const insuranceHref = (id: number) => `/payroll/insurance/?id=${id}`
export const recordsHref = (month: string) => `/payroll/records/?month=${month}`

export const th = "px-3 py-2 text-start font-semibold whitespace-nowrap"
export const thEnd = "px-3 py-2 text-end font-semibold whitespace-nowrap"
export const td = "px-3 py-2"
export const tdEnd = "px-3 py-2 text-end"

/** الموظف باسمه ورقمه الوظيفي. */
export function EmployeeName({ employee }: { employee: EmployeeRef }) {
  return (
    <span className="flex flex-col">
      <span className="font-semibold">{employee.name}</span>
      <Code className="self-start text-text-muted">{employee.staff_no}</Code>
    </span>
  )
}

/** تغيير لم يُحفظ يمنع تفعيل نسخة جديدة من الواجهة (R70)، ويسأل المتصفح قبل ترك الصفحة. */
export function useUnsaved(formId: string, dirty: boolean): void {
  React.useEffect(() => {
    setFormDirty(formId, dirty)
    if (!dirty) return
    const warn = (event: BeforeUnloadEvent) => event.preventDefault()
    window.addEventListener("beforeunload", warn)
    return () => window.removeEventListener("beforeunload", warn)
  }, [formId, dirty])
  React.useEffect(() => () => setFormDirty(formId, false), [formId])
}

/** تنزيل ملف من الخادم. معطَّل بسببه عند الانقطاع: لا نسخة محفوظة في الجهاز (R68). */
export function DownloadLink({ href, children }: { href: string; children: React.ReactNode }) {
  const offline = useOfflineReason()
  if (offline) {
    return (
      <DisabledReason reason={offline}>
        <Button variant="secondary">{children}</Button>
      </DisabledReason>
    )
  }
  return (
    <a href={href} download className={buttonClass("secondary")}>
      {children}
    </a>
  )
}

/** قرارات الهيكل: ما كان وما صار لكل موظف ومكوّن، بمستند القرار (R30). */
export function StructureChanges({ changes }: { changes: StructureChange[] }) {
  return (
    <ul className="flex flex-col divide-y divide-border text-sm">
      {changes.map((change) => (
        <li key={change.id} className="flex flex-col gap-2 py-3">
          <div className="flex flex-wrap items-baseline justify-between gap-2">
            <span className="font-semibold">
              قرار <Code>{change.decision_ref}</Code> · يسري من{" "}
              <MonthText value={change.effective_from} />
            </span>
            <AttachmentLink attachment={change.attachment} />
          </div>
          <p className="text-text-muted">
            سجّله {change.created_by} في <DateTimeText value={change.created_at} />
            {change.note ? <> · {change.note}</> : null}
          </p>
          <ul className="flex flex-col gap-1">
            {change.lines.map((line) => (
              <li
                key={`${line.employee.id}-${line.component.id}`}
                className="flex flex-wrap items-baseline justify-between gap-x-4"
              >
                <span>
                  {line.employee.name} · {line.component.name}
                </span>
                <span className="text-text-secondary">
                  من <Amount value={line.before} /> إلى{" "}
                  <Amount value={line.after} className="font-semibold text-text" />
                </span>
              </li>
            ))}
          </ul>
        </li>
      ))}
    </ul>
  )
}
