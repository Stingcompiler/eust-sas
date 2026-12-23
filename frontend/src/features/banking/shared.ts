import type { BankMonth } from "@/api/banking"
import type { Tone } from "@/components/ui/feedback"
import { monthName } from "@/lib/format"

export const reconciliationHref = (id: number) => `/banking/reconciliation/?id=${id}`
export const newChargeHref = (reconciliation: number) =>
  `/vouchers/edit/?type=BANK_CHARGE&reconciliation=${reconciliation}`

export const MONTH_TONE: Record<BankMonth["status"], Tone> = {
  APPROVED: "success",
  DRAFT: "info",
  REQUIRED: "warning",
  EXEMPT: "neutral",
}

/** «مارس 2031» من السنة والشهر كما يرسلهما الخادم. */
export const monthOf = (row: { year: number; month: number }) =>
  monthName(`${row.year}-${String(row.month).padStart(2, "0")}-01`)
