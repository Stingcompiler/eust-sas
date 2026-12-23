/**
 * السجلات المساندة (المرحلة 10، القسم 16): عقود الإيجار وسجل الأصول. الأنواع من المخطط المولَّد
 * (D47)، وكل رقم من الخادم (R64).
 */
import { useInfiniteQuery, useQuery, useQueryClient } from "@tanstack/react-query"

import { keys as accessKeys, pathOf, type Page } from "@/api/access"
import { queryKeys as authKeys } from "@/api/auth"
import { ApiError, apiRequest } from "@/api/client"
import { postOnce, useWriteMutation } from "@/api/mutation"
import type { components } from "@/api/schema"

type Schemas = components["schemas"]
export type LeaseReport = Schemas["LeaseReport"]
export type LeaseRow = Schemas["LeaseRow"]
export type Lease = Schemas["Lease"]
export type LeaseStatus = Schemas["LeaseStatusEnum"]
export type LeaseOption = Schemas["LeaseOption"]
export type LeaseWrite = Schemas["LeaseWriteRequest"]
export type Premises = Schemas["Premises"]
export type AssetRow = Schemas["AssetRow"]
export type Asset = Schemas["Asset"]
export type AssetStatus = Schemas["AssetStatusEnum"]
export type AssetMatch = Schemas["AssetMatch"]
export type AssetWrite = Schemas["AssetWriteRequest"]

export const registersRoot = ["registers"] as const
const leaseKey = (id: number | null) => [...registersRoot, "lease", id] as const
const assetKey = (id: number | null) => [...registersRoot, "asset", id] as const

/** المستحق والمتأخر يتغيران باليوم وبكل قبض، فتُقرأ القوائم عند كل فتح. */
const useRead = <T>(key: readonly unknown[], path: string, enabled = true) =>
  useQuery({
    queryKey: key,
    queryFn: ({ signal }) => apiRequest<T>(path, { signal }),
    enabled,
    staleTime: 0,
  })

export const useLeases = () => useRead<LeaseReport>([...registersRoot, "leases"], "/api/leases/")
export const useLease = (id: number | null) =>
  useRead<Lease>(leaseKey(id), `/api/leases/${id}/`, id !== null)
export const usePremises = () =>
  useRead<Premises[]>([...registersRoot, "premises"], "/api/premises/")

/** عقود يُربط بها سطر السند وشهورها، وما بقي من كل شهر لهذا السند. */
export const useLeaseOptions = (voucher: number | null) =>
  useRead<LeaseOption[]>(
    [...registersRoot, "lease-options", voucher],
    `/api/leases/options/${voucher === null ? "" : `?voucher=${voucher}`}`
  )

export function useAssets(filters: { q: string; account: string; status: string }) {
  const params = new URLSearchParams()
  if (filters.q.trim()) params.set("q", filters.q.trim())
  if (filters.account) params.set("account", filters.account)
  if (filters.status) params.set("status", filters.status)
  const query = params.toString()
  return useInfiniteQuery({
    queryKey: [...registersRoot, "assets", query],
    initialPageParam: `/api/assets/${query ? `?${query}` : ""}`,
    queryFn: ({ pageParam, signal }) => apiRequest<Page<AssetRow>>(pageParam, { signal }),
    getNextPageParam: (last) => (last.next ? pathOf(last.next) : undefined),
    staleTime: 0,
  })
}
export const useAsset = (id: number | null) =>
  useRead<Asset>(assetKey(id), `/api/assets/${id}/`, id !== null)
export const useAssetMatch = () =>
  useRead<AssetMatch>([...registersRoot, "match"], "/api/assets/match/")

export const registersApi = {
  createPremises: (body: Schemas["PremisesWriteRequest"]) =>
    apiRequest<Premises>("/api/premises/", { method: "POST", body }),
  createLease: (body: LeaseWrite) => apiRequest<Lease>("/api/leases/", { method: "POST", body }),
  confirmLease: (id: number) =>
    postOnce<Lease>(`lease-confirm:${id}`, `/api/leases/${id}/confirm/`),
  rejectLease: (id: number, reason: string) =>
    postOnce<Lease>(`lease-reject:${id}`, `/api/leases/${id}/reject/`, { reason }),
  withdrawLease: (id: number) => apiRequest<null>(`/api/leases/${id}/`, { method: "DELETE" }),
  updateAsset: (id: number, body: AssetWrite) =>
    apiRequest<Asset>(`/api/assets/${id}/`, { method: "PUT", body }),
  disposeAsset: (id: number, body: Schemas["AssetDisposeRequest"]) =>
    postOnce<Asset>(`asset-dispose:${id}`, `/api/assets/${id}/dispose/`, body),
}

/** كتابة على السجلات. بعد رد الخادم وحده تتغير الشاشة، ورفض 409 يعيد القراءة. */
export function useRegistersMutation<TData, TVariables = undefined>(
  mutationFn: (variables: TVariables) => Promise<TData>,
  onSuccess?: (data: TData, variables: TVariables) => void
) {
  const queryClient = useQueryClient()
  const reread = () => {
    for (const key of [registersRoot, accessKeys.audit, authKeys.notifications]) {
      void queryClient.invalidateQueries({ queryKey: key })
    }
  }
  return useWriteMutation<TData, TVariables>({
    mutationFn,
    onSuccess: (data, variables) => {
      reread()
      onSuccess?.(data, variables)
    },
    onError: (error) => {
      if (error instanceof ApiError && error.status === 409) reread()
    },
  })
}
