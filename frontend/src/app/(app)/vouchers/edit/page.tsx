import * as React from "react"

import { VoucherEditScreen } from "@/features/vouchers/voucher-edit-screen"

export default function Page() {
  return (
    <React.Suspense>
      <VoucherEditScreen />
    </React.Suspense>
  )
}
