import * as React from "react"

import { GradesScreen } from "@/features/payroll/grades-screen"

export default function Page() {
  return (
    <React.Suspense>
      <GradesScreen />
    </React.Suspense>
  )
}
