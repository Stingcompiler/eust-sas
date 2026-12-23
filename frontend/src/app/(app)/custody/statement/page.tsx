import * as React from "react"

import { CustodyStatementScreen } from "@/features/custody/statement-screen"

export default function Page() {
  return (
    <React.Suspense>
      <CustodyStatementScreen />
    </React.Suspense>
  )
}
