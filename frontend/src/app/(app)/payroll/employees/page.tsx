import * as React from "react"

import { EmployeesScreen } from "@/features/payroll/employees-screen"

export default function Page() {
  return (
    <React.Suspense>
      <EmployeesScreen />
    </React.Suspense>
  )
}
