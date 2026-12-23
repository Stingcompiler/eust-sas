import * as React from "react"

import { PayrollRunScreen } from "@/features/payroll/run-screen"

export default function Page() {
  return (
    <React.Suspense>
      <PayrollRunScreen />
    </React.Suspense>
  )
}
