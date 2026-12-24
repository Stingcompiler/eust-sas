"use client"

import * as React from "react"

import { setFormDirty } from "@/lib/pwa/update"

/**
 * تغيير لم يُحفظ: لا تُفعَّل فوقه نسخة جديدة من الواجهة (R70)، ويسأل المتصفح قبل إغلاق الصفحة،
 * ويسأل الهيكل قبل الانتقال منها داخل النظام (`LeaveGuard`).
 */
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
