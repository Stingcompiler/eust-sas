import * as React from "react"

import { BudgetScreen } from "@/features/budget/budget-screen"

export default function Page() {
  return (
    <React.Suspense>
      <BudgetScreen />
    </React.Suspense>
  )
}
