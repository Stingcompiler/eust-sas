import * as React from "react"

import { StructureScreen } from "@/features/payroll/structure-screen"

export default function Page() {
  return (
    <React.Suspense>
      <StructureScreen />
    </React.Suspense>
  )
}
