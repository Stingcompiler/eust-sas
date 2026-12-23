/**
 * إشعارات الجهاز (السؤال 263). الأنواع من المخطط المولَّد (D47).
 */
import { useQuery } from "@tanstack/react-query"

import { apiRequest } from "@/api/client"
import type { components } from "@/api/schema"

type Schemas = components["schemas"]
export type PushState = Schemas["PushState"]
export type PushSubscribe = Schemas["PushSubscribeRequest"]

export const pushKey = ["push"] as const

const readState = (signal?: AbortSignal) =>
  apiRequest<PushState>("/api/push/", { signal, passive: true })

export function usePushState(enabled: boolean) {
  return useQuery({
    queryKey: pushKey,
    queryFn: ({ signal }) => readState(signal),
    enabled,
    staleTime: 0,
  })
}

export const pushApi = {
  state: () => readState(),
  subscribe: (body: PushSubscribe) => apiRequest<void>("/api/push/", { method: "POST", body }),
  forget: (endpoint: string) =>
    apiRequest<void>("/api/push/forget/", { method: "POST", body: { endpoint } }),
  test: () => apiRequest<Schemas["PushTest"]>("/api/push/test/", { method: "POST" }),
}
