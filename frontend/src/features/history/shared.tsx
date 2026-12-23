import type { HistoryBatch } from "@/api/history"
import { Code } from "@/components/amount"
import { StatusBadge, type Tone } from "@/components/ui/feedback"
import { formatCount } from "@/lib/format"

export const batchHref = (id: number) => `/history/batch/?id=${id}`

const TONE: Record<HistoryBatch["status"], Tone> = {
  UPLOADED: "outline",
  PARSED: "info",
  IN_REVIEW: "warning",
  PUBLISHED: "success",
  WITHDRAWN: "neutral",
}

export function BatchStatus({ batch }: { batch: Pick<HistoryBatch, "status" | "status_label"> }) {
  return <StatusBadge tone={TONE[batch.status]}>{batch.status_label}</StatusBadge>
}

/** عدد معزول الاتجاه بفواصله. */
export const Count = ({ value }: { value: number }) => <Code>{formatCount(value)}</Code>
