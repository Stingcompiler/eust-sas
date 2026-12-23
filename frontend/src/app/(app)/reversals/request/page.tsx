import * as React from "react"

import { ReversalRequestScreen } from "@/features/reversals/request-screen"

export default function Page() {
  return (
    <React.Suspense>
      <ReversalRequestScreen />
    </React.Suspense>
  )
}
