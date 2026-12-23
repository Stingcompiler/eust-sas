import * as React from "react"

import { InsuranceScreen } from "@/features/payroll/print-screens"

export default function Page() {
  return (
    <React.Suspense>
      <InsuranceScreen />
    </React.Suspense>
  )
}
