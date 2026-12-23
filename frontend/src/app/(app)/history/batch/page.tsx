import { BatchScreen } from "@/features/history/batch-screen"
import * as React from "react"

export default function Page() {
  return (
    <React.Suspense>
      <BatchScreen />
    </React.Suspense>
  )
}
