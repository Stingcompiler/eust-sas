import type { ReversalCase, ReversalStatus } from "@/api/reversals"
import { StatusBadge, type Tone } from "@/components/ui/feedback"

export const reversalHref = (id: number) => `/reversals/view/?id=${id}`
export const requestHref = (voucher: number) => `/reversals/request/?id=${voucher}`

const TONES: Record<ReversalStatus, Tone> = {
  REQUESTED: "info",
  FM_APPROVED: "info",
  AUDITOR_APPROVED: "warning",
  POSTED: "success",
  REJECTED: "danger",
}

export const REVERSAL_STATUS: Record<ReversalStatus, string> = {
  REQUESTED: "بانتظار المدير المالي",
  FM_APPROVED: "بانتظار المراجع الداخلي",
  AUDITOR_APPROVED: "بانتظار استلام النقد",
  POSTED: "مرحَّل",
  REJECTED: "مرفوض",
}

export function ReversalBadge({ status, label }: { status: ReversalStatus; label: string }) {
  return <StatusBadge tone={TONES[status]}>{label}</StatusBadge>
}

/** ما يفعله القيد العكسي في كل حالة (القسم 14.3). */
export const CASE_EFFECT: Record<ReversalCase, string> = {
  RECLASSIFY:
    "المبلغ صحيح والحساب خطأ: ينتقل السطر كله إلى الحساب الصحيح وبنده، بلا أثر على النقد ولا الاستقطاع.",
  RECOVERED:
    "عاد المال أو جزء منه: يُرحَّل القيد حين يؤكد أمين الخزينة استلام النقد، وبتاريخ استلامه.",
  NOT_RECOVERED: "لم يعد المال: يُحمَّل ذمة على من استلمه، ويسددها لاحقاً بسند قبض.",
}
