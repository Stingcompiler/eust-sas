import * as React from "react"

import { PayrollPrintScreen } from "@/features/payroll/print-screens"

export default function Page() {
  return (
    <React.Suspense>
      <PayrollPrintScreen />
    </React.Suspense>
  )
}
