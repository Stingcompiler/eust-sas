import * as React from "react"

import { VoucherPrintScreen } from "@/features/vouchers/voucher-print-screen"

export default function Page() {
  return (
    <React.Suspense>
      <VoucherPrintScreen />
    </React.Suspense>
  )
}
