/**
 * الموازنة والاحتياط وتقرير الأداء (المرحلة 6). الأنواع من المخطط المولَّد (D47).
 */
import { keepPreviousData, useQuery, useQueryClient } from "@tanstack/react-query"

import { keys as accessKeys } from "@/api/access"
import { queryKeys as authKeys } from "@/api/auth"
import { ApiError, apiRequest } from "@/api/client"
import { postOnce, useWriteMutation } from "@/api/mutation"
import type { components } from "@/api/schema"

type Schemas = components["schemas"]
export type Budget = Schemas["Budget"]
export type BudgetLine = Schemas["BudgetLine"]
export type BudgetYear = Schemas["BudgetYear"]
export type BudgetWrite = Schemas["BudgetWriteRequest"]
export type BudgetStatus = Schemas["BudgetStatusEnum"]
export type BudgetPending = Schemas["BudgetPending"]
export type RevenueWrite = Schemas["RevenueWriteRequest"]
export type Performance = Schemas["Performance"]
export type PerformanceTotal = Schemas["PerformanceTotal"]
export type PerformanceItem = Schemas["PerformanceItem"]
export type ItemStatus = Schemas["BudgetItemStatusEnum"]
export type Reserve = Schemas["Reserve"]
export type ReserveTransfer = Schemas["ReserveTransfer"]
export type ReserveSupplement = Schemas["ReserveSupplement"]
export type TransferStatus = Schemas["TransferStatusEnum"]
export type SupplementStatus = Schemas["SupplementStatusEnum"]
export type TransferWrite = Schemas["TransferWriteRequest"]

/** مدى التقرير: السنة حتى تاريخه (فارغ)، أو شهر، أو مدى بتاريخين كما ينتظرهما الخادم. */
export type ReportRange = { month?: string; date_from?: string; date_to?: string }

const keys = {
  all: ["budgets"] as const,
  list: ["budgets", "list"] as const,
  pending: ["budgets", "pending"] as const,
}

/** كل أرقام الموازنة تجميع لحظة السؤال: تُقرأ عند كل فتح. */
function useBudgetRead<T>(key: readonly unknown[], path: string, enabled: boolean, keep = false) {
  return useQuery({
    queryKey: key,
    queryFn: ({ signal }) => apiRequest<T>(path, { signal }),
    enabled,
    staleTime: 0,
    placeholderData: keep ? keepPreviousData : undefined,
  })
}

export const useBudgetYears = () => useBudgetRead<BudgetYear[]>(keys.list, "/api/budgets/", true)

export const useBudgetPending = (enabled = true) =>
  useBudgetRead<BudgetPending[]>(keys.pending, "/api/budgets/pending/", enabled)

export const useBudget = (year: number, enabled: boolean) =>
  useBudgetRead<Budget>([...keys.all, year, "entry"], `/api/budgets/${year}/`, enabled)

export const useReserve = (year: number, enabled: boolean) =>
  useBudgetRead<Reserve>([...keys.all, year, "reserve"], `/api/budgets/${year}/reserve/`, enabled)

export function usePerformance(year: number, range: ReportRange, enabled: boolean) {
  const query = new URLSearchParams(range).toString()
  return useBudgetRead<Performance>(
    [...keys.all, year, "report", query],
    `/api/budgets/${year}/report/${query ? `?${query}` : ""}`,
    enabled,
    // تغيير المدى لا يفرّغ الشاشة: السابق يبقى حتى يصل الجديد.
    true
  )
}

const post = <T>(path: string, body?: unknown) => apiRequest<T>(path, { method: "POST", body })

export const budgetApi = {
  create: (year: number) => post<Budget>("/api/budgets/", { year }),
  save: (year: number, body: BudgetWrite) =>
    apiRequest<Budget>(`/api/budgets/${year}/`, { method: "PUT", body }),
  submit: (year: number) => post<Budget>(`/api/budgets/${year}/submit/`),
  decide: (year: number, action: "confirm" | "return", note = "") =>
    postOnce<Budget>(`budget:${year}:${action}`, `/api/budgets/${year}/${action}/`, { note }),
  createTransfer: (year: number, body: TransferWrite) =>
    postOnce<ReserveTransfer>(`transfer:${year}`, `/api/budgets/${year}/transfers/`, body),
  transferAction: (id: number, action: "confirm" | "execute" | "withdraw") =>
    postOnce<ReserveTransfer>(
      `transfer:${id}:${action}`,
      `/api/reserve-transfers/${id}/${action}/`
    ),
  createSupplement: (year: number, body: Schemas["SupplementWriteRequest"]) =>
    post<ReserveSupplement>(`/api/budgets/${year}/supplements/`, body),
  supplementAction: (id: number, action: "confirm" | "reject", note = "") =>
    postOnce<ReserveSupplement>(
      `supplement:${id}:${action}`,
      `/api/reserve-supplements/${id}/${action}/`,
      { note }
    ),
}

/**
 * كتابة على الموازنة. بعد رد الخادم وحده تتغير الشاشة: تُعاد قراءة الموازنة، والسندات التي يتغير
 * موقفها، وما ينتظر التأكيد. ورفض 409 يعني أن المعروض تغيّر منذ قُرئ.
 */
export function useBudgetMutation<TData, TVariables = undefined>(
  mutationFn: (variables: TVariables) => Promise<TData>,
  onSuccess?: (data: TData, variables: TVariables) => void
) {
  const queryClient = useQueryClient()
  const reread = () => {
    for (const key of [
      keys.all,
      ["vouchers"],
      ["inbox"],
      accessKeys.confirmations,
      accessKeys.audit,
      authKeys.notifications,
    ]) {
      void queryClient.invalidateQueries({ queryKey: key })
    }
  }
  return useWriteMutation<TData, TVariables>({
    mutationFn,
    onSuccess: (data, variables) => {
      if (isBudget(data)) queryClient.setQueryData([...keys.all, data.year, "entry"], data)
      reread()
      onSuccess?.(data, variables)
    },
    onError: (error) => {
      if (error instanceof ApiError && error.status === 409) reread()
    },
  })
}

function isBudget(data: unknown): data is Budget {
  return typeof data === "object" && data !== null && "chapters" in data && "blockers" in data
}
