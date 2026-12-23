import * as React from "react"

import { ClosingScreen } from "@/features/closing/closing-screen"

export default function Page() {
  return (
    <React.Suspense>
      <ClosingScreen />
    </React.Suspense>
  )
}
