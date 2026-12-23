import Link from "next/link"

import type { Voucher } from "@/api/vouchers"
import { DateTimeText } from "@/components/amount"
import { Card } from "@/components/ui/card"
import { ReversalBadge, reversalHref } from "@/features/reversals/shared"

/** طلبات العكس على السند. لا تظهر البطاقة لسند بلا طلب. */
export function ReversalsCard({ voucher }: { voucher: Voucher }) {
  if (voucher.reversals.length === 0) return null
  return (
    <Card title="طلبات العكس">
      <ul className="flex flex-col divide-y divide-border text-sm">
        {voucher.reversals.map((row) => (
          <li key={row.id} className="flex flex-wrap items-center justify-between gap-2 py-2">
            <span>
              <Link
                href={reversalHref(row.id)}
                className="font-semibold text-primary-strong underline-offset-2 hover:underline"
              >
                {row.case_label}
              </Link>
              <span className="block text-text-muted">
                <DateTimeText value={row.requested_at} />
              </span>
            </span>
            <ReversalBadge status={row.status} label={row.status_label} />
          </li>
        ))}
      </ul>
    </Card>
  )
}
