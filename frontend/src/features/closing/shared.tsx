"use client"

import type { ClosingRequest, ClosingStage, ClosingYear } from "@/api/closing"
import { StatusBadge, type Tone } from "@/components/ui/feedback"

export const YEAR_TONE: Record<ClosingYear["status"], Tone> = {
  OPEN: "success",
  SOFT_CLOSED: "warning",
  CLOSED: "inverse",
}

const REQUEST_TONE: Record<ClosingRequest["status"], Tone> = {
  PENDING_AUDITOR: "info",
  PENDING_DEAN: "info",
  CONFIRMED: "success",
  RETURNED: "warning",
  WITHDRAWN: "neutral",
}

export const STAGE_NAME: Record<ClosingStage, string> = {
  SOFT: "الإقفال المبدئي",
  FINAL: "الإقفال النهائي",
}

export const closingHref = (year: number) => `/closing/?year=${year}`

export function RequestStatus({ row }: { row: ClosingRequest }) {
  return <StatusBadge tone={REQUEST_TONE[row.status]}>{row.status_label}</StatusBadge>
}

export const linkClass = "font-semibold text-primary-strong underline-offset-2 hover:underline"
