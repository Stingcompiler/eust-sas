import * as React from "react"

import { ReversalScreen } from "@/features/reversals/reversal-screen"

export default function Page() {
  return (
    <React.Suspense>
      <ReversalScreen />
    </React.Suspense>
  )
}
