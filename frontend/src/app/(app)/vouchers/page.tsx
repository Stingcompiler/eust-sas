import * as React from "react"

import { VouchersScreen } from "@/features/vouchers/vouchers-screen"

export default function Page() {
  return (
    <React.Suspense>
      <VouchersScreen />
    </React.Suspense>
  )
}
