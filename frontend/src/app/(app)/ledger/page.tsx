import * as React from "react"

import { ReportScreen } from "@/features/reports/report-screen"

export default function Page() {
  return (
    <React.Suspense>
      <ReportScreen fixed="statement" />
    </React.Suspense>
  )
}
