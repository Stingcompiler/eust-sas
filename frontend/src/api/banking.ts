/**
 * مطابقة البنك (المرحلة 9، القسم 14.1). العمولة البنكية سند من `api/vouchers`. الأنواع من المخطط
 * المولَّد (D47)، وكل رقم من الخادم (R64).
 */
import { useQuery, useQueryClient } from "@tanstack/react-query"

import { keys as accessKeys } from "@/api/access"
import { queryKeys as authKeys } from "@/api/auth"
import { ApiError, apiRequest } from "@/api/client"
import { postOnce, useWriteMutation } from "@/api/mutation"
import type { components } from "@/api/schema"

type Schemas = components["schemas"]
export type Banking = Schemas["BankingOverview"]
export type BankAccount = Schemas["BankAccount"]
export type BankMonth = Schemas["BankMonth"]
export type Reconciliation = Schemas["Reconciliation"]
export type ReconciliationLine = Schemas["ReconciliationLine"]
export type ReconciliationWrite = Schemas["ReconciliationWriteRequest"]

export const bankingRoot = ["banking"] as const
const detailKey = (id: number | null) => [...bankingRoot, "reconciliation", id] as const

/** الأرصدة والشهور تُقرأ عند كل فتح: ترحيل من جلسة أخرى يعيد المطابقة مسودة (R51). */
export const useBanking = (enabled = true) =>
  useQuery({
    queryKey: [...bankingRoot, "overview"],
    queryFn: ({ signal }) => apiRequest<Banking>("/api/banking/", { signal }),
    enabled,
    staleTime: 0,
  })

export const useReconciliation = (id: number | null) =>
  useQuery({
    queryKey: detailKey(id),
    queryFn: ({ signal }) =>
      apiRequest<Reconciliation>(`/api/banking/reconciliations/${id}/`, { signal }),
    enabled: id !== null,
    staleTime: 0,
  })

export const bankingApi = {
  open: (body: Schemas["ReconciliationOpenRequest"]) =>
    apiRequest<Reconciliation>("/api/banking/reconciliations/", { method: "POST", body }),
  update: (id: number, body: ReconciliationWrite) =>
    apiRequest<Reconciliation>(`/api/banking/reconciliations/${id}/`, { method: "PUT", body }),
  /** ما عُرض على المعتمِد: نسخة المطابقة وبصمة سطورها. تغيّر أحدهما بعد العرض: يُرفض (409). */
  approve: (id: number, shown: Schemas["ReconciliationVersionRequest"]) =>
    postOnce<Reconciliation>(
      `reconciliation:${id}`,
      `/api/banking/reconciliations/${id}/approve/`,
      shown
    ),
}

/** كتابة على المطابقة. بعد رد الخادم وحده تتغير الشاشة، ورفض 409 يعيد القراءة. */
export function useBankingMutation<TVariables = undefined>(
  mutationFn: (variables: TVariables) => Promise<Reconciliation>,
  onSuccess?: (data: Reconciliation, variables: TVariables) => void
) {
  const queryClient = useQueryClient()
  const reread = () => {
    for (const key of [bankingRoot, accessKeys.audit, authKeys.notifications]) {
      void queryClient.invalidateQueries({ queryKey: key })
    }
  }
  return useWriteMutation<Reconciliation, TVariables>({
    mutationFn,
    onSuccess: (data, variables) => {
      reread()
      queryClient.setQueryData(detailKey(data.id), data)
      onSuccess?.(data, variables)
    },
    onError: (error) => {
      if (error instanceof ApiError && error.status === 409) reread()
    },
  })
}
