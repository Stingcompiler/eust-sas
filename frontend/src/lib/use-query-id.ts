"use client"

import { useSearchParams } from "next/navigation"

import { parseInteger } from "@/lib/format"

/** رقم السجل من نص الاستعلام `?id=`: التصدير الثابت بلا مسارات متغيرة (ARCHITECTURE 2). */
export function useQueryId(): number | null {
  const text = useSearchParams().get("id") ?? ""
  return /^\d+$/.test(text) ? parseInteger(text) : null
}
