"use client"

import type { Voucher, VoucherStatus, VoucherType } from "@/api/vouchers"
import { Code } from "@/components/amount"
import { StatusBadge, type Tone } from "@/components/ui/feedback"
import { voucherNumber } from "@/features/vouchers/draft"

/** لون شارة السند (DESIGN_SYSTEM 7.3). النص من الخادم. */
const TONES: Record<VoucherStatus, Tone> = {
  DRAFT: "outline",
  IN_APPROVAL: "info",
  ON_HOLD_BUDGET: "danger",
  READY_TO_PAY: "success",
  PAID: "success",
  RETURNED: "warning",
  CANCELLED: "neutral",
  REVERSED: "inverse",
}

export const STATUS_LABELS: Record<VoucherStatus, string> = {
  DRAFT: "مسودة",
  IN_APPROVAL: "في الاعتماد",
  ON_HOLD_BUDGET: "معلَّق على الموازنة",
  READY_TO_PAY: "جاهز للصرف",
  PAID: "مرحَّل",
  RETURNED: "مُرجَع",
  CANCELLED: "ملغى",
  REVERSED: "معكوس",
}

export function VoucherBadge({ status, label }: { status: VoucherStatus; label: string }) {
  return <StatusBadge tone={TONES[status]}>{label}</StatusBadge>
}

/** «سند صرف 12/2031»، أو نوعه وحده قبل أن يأخذ رقماً. */
export function VoucherName({
  voucher,
}: {
  voucher: { type_label: string; number: number | null; year: number | null }
}) {
  const number = voucherNumber(voucher)
  return (
    <>
      {voucher.type_label}
      {number ? (
        <>
          {" "}
          <Code>{number}</Code>
        </>
      ) : null}
    </>
  )
}

const FEMININE: ReadonlySet<VoucherType> = new Set(["ADVANCE", "CUSTODY_SETTLEMENT", "BANK_CHARGE"])

/** مسار من محطتين: من يؤكد السند يرحّله. */
export const isShort = (path: Voucher["path"]): boolean =>
  path === "RECEIPT" || path === "ADJUSTMENT" || path === "BANK_CHARGE"

/** «سند صرف جديد»، و«سلفة جديدة». */
export const newVoucherLabel = (type: VoucherType, label: string) =>
  `${label} ${FEMININE.has(type) ? "جديدة" : "جديد"}`

export const voucherHref = (id: number) => `/vouchers/view/?id=${id}`
export const editHref = (id: number) => `/vouchers/edit/?id=${id}`
export const printHref = (id: number) => `/vouchers/print/?id=${id}`

/**
 * نتيجة إجراء انتقل بصاحبه إلى شاشة السند، تُعرض هناك مرة. في ذاكرة الصفحة وحدها (R68).
 */
let flash: { id: number; text: string } | null = null

export function setFlash(id: number, text: string): void {
  flash = { id, text }
}

export function peekFlash(id: number): string | null {
  return flash?.id === id ? flash.text : null
}

export function clearFlash(): void {
  flash = null
}
