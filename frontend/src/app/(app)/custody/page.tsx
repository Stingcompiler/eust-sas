import * as React from "react"

import { CustodiansScreen } from "@/features/custody/custodians-screen"

export default function Page() {
  return (
    <React.Suspense>
      <CustodiansScreen />
    </React.Suspense>
  )
}
