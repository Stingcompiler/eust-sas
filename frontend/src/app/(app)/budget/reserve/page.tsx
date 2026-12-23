import * as React from "react"

import { ReserveScreen } from "@/features/budget/reserve-screen"

export default function Page() {
  return (
    <React.Suspense>
      <ReserveScreen />
    </React.Suspense>
  )
}
