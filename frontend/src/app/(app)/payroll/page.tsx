import * as React from "react"

import { PayrollRunsScreen } from "@/features/payroll/runs-screen"

export default function Page() {
  return (
    <React.Suspense>
      <PayrollRunsScreen />
    </React.Suspense>
  )
}
