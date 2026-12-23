import { AssetsScreen } from "@/features/registers/assets-screen"
import * as React from "react"

export default function Page() {
  return (
    <React.Suspense>
      <AssetsScreen />
    </React.Suspense>
  )
}
