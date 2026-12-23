import * as React from "react"

import { VoucherViewScreen } from "@/features/vouchers/voucher-view-screen"

export default function Page() {
  return (
    <React.Suspense>
      <VoucherViewScreen />
    </React.Suspense>
  )
}
