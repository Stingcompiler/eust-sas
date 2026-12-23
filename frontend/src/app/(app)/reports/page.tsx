import * as React from "react"

import { ReportCatalogScreen } from "@/features/reports/catalog-screen"

export default function Page() {
  return (
    <React.Suspense>
      <ReportCatalogScreen />
    </React.Suspense>
  )
}
