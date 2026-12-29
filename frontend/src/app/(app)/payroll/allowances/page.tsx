import * as React from "react"

import { AllowancesScreen } from "@/features/payroll/allowances-screen"

export default function Page() {
  return (
    <React.Suspense>
      <AllowancesScreen />
    </React.Suspense>
  )
}
