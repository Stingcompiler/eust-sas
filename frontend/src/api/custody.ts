/**
 * العهد (المرحلة 8، القسم 11): الأمناء وحدودهم، الكشف، الجرد، ومسار التسوية. صرف العهدة وتسويتها
 * سندان من `api/vouchers`. الأنواع من المخطط المولَّد (D47).
 */
import { keepPreviousData, useInfiniteQuery, useQuery, useQueryClient } from "@tanstack/react-query"

import { keys as accessKeys, pathOf, type Page } from "@/api/access"
import { queryKeys as authKeys } from "@/api/auth"
import { ApiError, apiRequest } from "@/api/client"
import { postOnce, useWriteMutation } from "@/api/mutation"
import type { components } from "@/api/schema"

type Schemas = components["schemas"]
export type Custodian = Schemas["Custodian"]
export type Custodians = Schemas["Custodians"]
export type CustodyItem = Schemas["CustodyItem"]
export type CustodyOption = Schemas["CustodyOption"]
export type CustodyStatement = Schemas["CustodyStatement"]
export type CustodyCount = Schemas["CustodyCount"]
export type CustodyPath = Schemas["CustodyPath"]
export type PathDecision = Schemas["PathDecision"]
export type SettlementPath = Schemas["CustodySettlementPathEnum"]
export type CountWrite = Schemas["CountWriteRequest"]

const root = ["custody"] as const

// ---------- القراءة ----------

/** أرصدة العهد تُقرأ عند كل فتح: قد يكون غيرك صرف أو سوّى بعد آخر قراءة. */
function useCustodyRead<T>(key: readonly unknown[], path: string, enabled = true) {
  return useQuery({
    queryKey: [...root, ...key],
    queryFn: ({ signal }) => apiRequest<T>(path, { signal }),
    enabled,
    staleTime: 0,
  })
}

export const useCustodians = () =>
  useCustodyRead<Custodians>(["custodians"], "/api/custody/custodians/")

/** ما يحتاجه مُعدّ سند العهدة. السند الذي يُعدَّل لا يُحسب على نفسه. */
export const useCustodyOptions = (voucher: number | null, enabled: boolean) =>
  useQuery({
    queryKey: [...root, "options", voucher],
    queryFn: ({ signal }) =>
      apiRequest<CustodyOption[]>(
        `/api/custody/options/${voucher === null ? "" : `?voucher=${voucher}`}`,
        { signal }
      ),
    enabled,
    staleTime: 0,
    placeholderData: keepPreviousData,
  })

export type StatementRange = { date_from?: string; date_to?: string }
export function useCustodyStatement(id: number | null, range: StatementRange, enabled: boolean) {
  const query = new URLSearchParams(range).toString()
  return useCustodyRead<CustodyStatement>(
    ["statement", id, query],
    `/api/custody/custodians/${id}/statement/${query ? `?${query}` : ""}`,
    enabled && id !== null
  )
}

export function useCustodyCounts(custodian: number | null) {
  return useInfiniteQuery({
    queryKey: [...root, "counts", custodian],
    initialPageParam: `/api/custody/counts/${custodian === null ? "" : `?custodian=${custodian}`}`,
    queryFn: ({ pageParam, signal }) => apiRequest<Page<CustodyCount>>(pageParam, { signal }),
    getNextPageParam: (last) => (last.next ? pathOf(last.next) : undefined),
  })
}

export const useCustodyPath = () => useCustodyRead<CustodyPath>(["path"], "/api/custody/path/")

/** الفرق كما سيُحفظ، والمراجع يكتب أرقامه. `body` نصه مفتاح الاستعلام، كمعاينة السند. */
export function useCountPreview(body: string | null) {
  return useQuery({
    queryKey: [...root, "count-preview", body],
    queryFn: ({ signal }) =>
      apiRequest<Schemas["CountPreview"]>("/api/custody/counts/preview/", {
        method: "POST",
        body: JSON.parse(body ?? "null") as unknown,
        signal,
      }),
    enabled: body !== null,
    retry: false,
    gcTime: 0,
  })
}

// ---------- الكتابة ----------

const post = <T>(path: string, body?: unknown) => apiRequest<T>(path, { method: "POST", body })

export const custodyApi = {
  create: (body: Schemas["CustodianCreateRequest"]) =>
    post<Custodian>("/api/custody/custodians/", body),
  update: (id: number, body: Schemas["CustodianUpdateRequest"]) =>
    apiRequest<Custodian>(`/api/custody/custodians/${id}/`, { method: "PUT", body }),
  recordCount: (body: CountWrite) =>
    postOnce<CustodyCount>("custody-count", "/api/custody/counts/", body),
  requestPath: (chosen_path: SettlementPath, note: string) =>
    post<CustodyPath>("/api/custody/path/", { chosen_path, note }),
  pathAction: (id: number, action: "confirm" | "reject", note = "") =>
    post<CustodyPath>(`/api/custody/path-decisions/${id}/${action}/`, { note }),
}

/** كتابة على العهد. بعد رد الخادم وحده تتغير الشاشة، ورفض 409 يعيد القراءة. */
export function useCustodyMutation<TData, TVariables = undefined>(
  mutationFn: (variables: TVariables) => Promise<TData>,
  onSuccess?: (data: TData, variables: TVariables) => void
) {
  const queryClient = useQueryClient()
  const reread = () => {
    for (const key of [root, ["financial-setup"], accessKeys.audit, authKeys.notifications]) {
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
