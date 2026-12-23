import * as React from "react"

import { AdvancesScreen } from "@/features/payroll/advances-screen"

export default function Page() {
  return (
    <React.Suspense>
      <AdvancesScreen />
    </React.Suspense>
  )
}
