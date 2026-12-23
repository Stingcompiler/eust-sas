/**
 * الإقفال السنوي (المرحلة 12، القسم 15). الأنواع من المخطط المولَّد (D47)، وكل رقم من الخادم (R64).
 */
import { useQuery, useQueryClient } from "@tanstack/react-query"

import { ApiError, apiRequest } from "@/api/client"
import { postOnce, useWriteMutation } from "@/api/mutation"
import type { components } from "@/api/schema"

type Schemas = components["schemas"]
export type ClosingOverview = Schemas["ClosingOverview"]
export type ClosingYear = Schemas["ClosingYear"]
export type ClosingDetail = Schemas["ClosingDetail"]
export type ClosingRequest = Schemas["ClosingRequest"]
export type ClosingNotes = Schemas["ClosingNotes"]
export type ClosingBlocker = Schemas["ClosingBlocker"]
export type ClosingEntry = Schemas["ClosingEntry"]
export type ClosingStage = Schemas["ClosingStageEnum"]
export type ClosingAction = Schemas["ClosingActionEnum"]

const closingRoot = ["closing"] as const
const yearKey = (year: number | null) => [...closingRoot, "year", year] as const

/** تُقرأ عند كل فتح: قيد من جلسة أخرى يغيّر الشروط. */
export const useClosingYears = () =>
  useQuery({
    queryKey: [...closingRoot, "overview"],
    queryFn: ({ signal }) => apiRequest<ClosingOverview>("/api/closing/", { signal }),
    staleTime: 0,
  })

export const useClosingYear = (year: number | null) =>
  useQuery({
    queryKey: yearKey(year),
    queryFn: ({ signal }) => apiRequest<ClosingDetail>(`/api/closing/years/${year}/`, { signal }),
    enabled: year !== null,
    staleTime: 0,
  })

export const closingApi = {
  request: (year: number, body: Schemas["ClosingRequestWriteRequest"]) =>
    postOnce<ClosingDetail>(
      `closing-request:${year}`,
      `/api/closing/years/${year}/requests/`,
      body
    ),
  withdraw: (id: number) =>
    apiRequest<ClosingDetail>(`/api/closing/requests/${id}/withdraw/`, { method: "POST" }),
  review: (id: number, approve: boolean, note = "") =>
    postOnce<ClosingDetail>(`closing-review:${id}`, `/api/closing/requests/${id}/review/`, {
      approve,
      note,
    }),
  decide: (id: number, confirm: boolean, note = "") =>
    postOnce<ClosingDetail>(`closing-decide:${id}`, `/api/closing/requests/${id}/decide/`, {
      confirm,
      note,
    }),
}

/**
 * إجراء على الإقفال. تأكيده يغيّر السنة وفتراتها وأرصدتها وسندات تنتقل إلى السنة التالية، فيُعاد
 * قراءة كل ما على الشاشات بعده. ورفض 409 يعيد القراءة: الشروط تغيّرت.
 */
export function useClosingMutation<TVariables = undefined>(
  mutationFn: (variables: TVariables) => Promise<ClosingDetail>,
  onSuccess?: (data: ClosingDetail) => void
) {
  const queryClient = useQueryClient()
  return useWriteMutation<ClosingDetail, TVariables>({
    mutationFn,
    onSuccess: (data) => {
      void queryClient.invalidateQueries()
      queryClient.setQueryData(yearKey(data.year), data)
      onSuccess?.(data)
    },
    onError: (error) => {
      if (error instanceof ApiError && error.status === 409) {
        void queryClient.invalidateQueries({ queryKey: closingRoot })
      }
    },
  })
}
