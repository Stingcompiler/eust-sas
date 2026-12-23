import * as React from "react"

import { CustodyCountsScreen } from "@/features/custody/counts-screen"

export default function Page() {
  return (
    <React.Suspense>
      <CustodyCountsScreen />
    </React.Suspense>
  )
}
