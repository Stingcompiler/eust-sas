/**
 * العكس بعد الصرف (المرحلة 9، القسم 14.3): الطلب وموافقاته واستلام ما استُرد. الأنواع من المخطط
 * المولَّد (D47)، وكل رقم من الخادم (R64).
 */
import { useInfiniteQuery, useQuery } from "@tanstack/react-query"

import { pathOf, type Page } from "@/api/access"
import { apiRequest } from "@/api/client"
import { postOnce } from "@/api/mutation"
import type { components } from "@/api/schema"

type Schemas = components["schemas"]
export type Reversal = Schemas["Reversal"]
export type ReversalOptions = Schemas["ReversalOptions"]
export type ReversalOptionLine = Schemas["ReversalOptionLine"]
export type ReversalOptionEmployee = Schemas["ReversalOptionEmployee"]
export type ReversalCase = Schemas["ReversalCaseEnum"]
export type ReversalStatus = Schemas["ReversalStatusEnum"]
export type ReversalWrite = Schemas["ReversalWriteRequest"]

export const reversalsRoot = ["reversals"] as const

export function useReversals(filters: { status: string; waiting: boolean }) {
  const params = new URLSearchParams()
  if (filters.status) params.set("status", filters.status)
  if (filters.waiting) params.set("waiting", "true")
  const query = params.toString()
  return useInfiniteQuery({
    queryKey: [...reversalsRoot, "list", query],
    initialPageParam: `/api/reversals/${query ? `?${query}` : ""}`,
    queryFn: ({ pageParam, signal }) => apiRequest<Page<Reversal>>(pageParam, { signal }),
    getNextPageParam: (last) => (last.next ? pathOf(last.next) : undefined),
    staleTime: 0,
  })
}

export const useReversal = (id: number | null) =>
  useQuery({
    queryKey: [...reversalsRoot, "detail", id],
    queryFn: ({ signal }) => apiRequest<Reversal>(`/api/reversals/${id}/`, { signal }),
    enabled: id !== null,
    staleTime: 0,
  })

/** حقوق كل سطر أو موظف الآن: قد يكون غيرك طلب عكسه بعد آخر قراءة. */
export const useReversalOptions = (voucher: number | null) =>
  useQuery({
    queryKey: [...reversalsRoot, "options", voucher],
    queryFn: ({ signal }) =>
      apiRequest<ReversalOptions>(`/api/vouchers/${voucher}/reversal-options/`, { signal }),
    enabled: voucher !== null,
    staleTime: 0,
  })

export const reversalApi = {
  request: (voucher: number, body: ReversalWrite) =>
    postOnce<Reversal>(`reversal-request:${voucher}`, `/api/vouchers/${voucher}/reversals/`, body),
  approve: (row: Reversal) =>
    postOnce<Reversal>(`reversal-approve:${row.id}`, `/api/reversals/${row.id}/approve/`, {
      version: row.version,
    }),
  receive: (row: Reversal, received_on: string | null) =>
    postOnce<Reversal>(`reversal-receive:${row.id}`, `/api/reversals/${row.id}/receive/`, {
      version: row.version,
      received_on,
    }),
  /** الرفض، وسحب مقدّم الطلب لطلبه: مسار واحد. */
  reject: (row: Reversal, reason: string) =>
    apiRequest<Reversal>(`/api/reversals/${row.id}/reject/`, {
      method: "POST",
      body: { version: row.version, reason },
    }),
}
