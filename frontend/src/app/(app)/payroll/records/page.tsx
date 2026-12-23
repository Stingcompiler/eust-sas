import * as React from "react"

import { RecordsScreen } from "@/features/payroll/records-screen"

export default function Page() {
  return (
    <React.Suspense>
      <RecordsScreen />
    </React.Suspense>
  )
}
