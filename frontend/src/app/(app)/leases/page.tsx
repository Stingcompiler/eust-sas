import { LeasesScreen } from "@/features/registers/leases-screen"
import * as React from "react"

export default function Page() {
  return (
    <React.Suspense>
      <LeasesScreen />
    </React.Suspense>
  )
}
