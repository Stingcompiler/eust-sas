import * as React from "react"

import { ReconciliationScreen } from "@/features/banking/reconciliation-screen"

export default function Page() {
  return (
    <React.Suspense>
      <ReconciliationScreen />
    </React.Suspense>
  )
}
