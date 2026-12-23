import * as React from "react"

import { ReportScreen } from "@/features/budget/report-screen"

export default function Page() {
  return (
    <React.Suspense>
      <ReportScreen />
    </React.Suspense>
  )
}
