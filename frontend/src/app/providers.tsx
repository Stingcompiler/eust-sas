"use client"

// أول ما يُحمَّل: مستمع زر الرجوع يسبق مستمع موجّه الإطار.
import "@/lib/back-button"

import * as React from "react"
import { QueryClient, QueryClientProvider } from "@tanstack/react-query"

import { DirectionProvider } from "@/components/ui/direction"
import { ConnectionLostError } from "@/api/client"
import { setRecoveryHandler } from "@/lib/pwa/connection"
import { registerServiceWorker } from "@/lib/pwa/register"
import { applyTheme, storedTheme } from "@/lib/theme"

/**
 * ذاكرة الاستعلامات في الصفحة وحدها (R68): لا مخزن دائم.
 * الاستعلامات لا تُعاد آلياً بعد خطأ اتصال: حالة الاتصال تتولى إعادة القراءة عند العودة.
 */
function makeQueryClient(): QueryClient {
  return new QueryClient({
    defaultOptions: {
      queries: {
        networkMode: "always",
        retry: (count, error) => !(error instanceof ConnectionLostError) && count < 1,
        refetchOnWindowFocus: false,
        staleTime: 30_000,
      },
      mutations: { networkMode: "always", retry: false },
    },
  })
}

export function Providers({ children }: { children: React.ReactNode }) {
  const [client] = React.useState(makeQueryClient)

  React.useEffect(() => {
    applyTheme(storedTheme())
    setRecoveryHandler(() => client.refetchQueries({ type: "active" }))
    registerServiceWorker()
  }, [client])

  return (
    <QueryClientProvider client={client}>
      <DirectionProvider dir="rtl">{children}</DirectionProvider>
    </QueryClientProvider>
  )
}
