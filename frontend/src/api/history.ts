/**
 * البيانات التاريخية (المرحلة 13، القسم 19.2). كل مجموع وفرق من الخادم (R64)، ولا شيء هنا يمس
 * الدفاتر (R50).
 */
import { keepPreviousData, useInfiniteQuery, useQuery, useQueryClient } from "@tanstack/react-query"

import { pathOf } from "@/api/access"
import { ApiError, apiRequest, apiUpload } from "@/api/client"
import { postOnce, useWriteMutation } from "@/api/mutation"
import type { components } from "@/api/schema"

type Schemas = components["schemas"]
export type HistoryList = Schemas["HistoryList"]
export type HistoryBatch = Schemas["HistoryBatch"]
export type HistoryDetail = Schemas["HistoryDetail"]
export type HistoryEntry = Schemas["HistoryEntry"]
export type HistoryColumn = Schemas["HistoryColumn"]
export type HistoryFlag = Schemas["HistoryFlagEnum"]
export type HistoryStatus = Schemas["HistoryEntryStatusEnum"]
export type HistoryOptions = Schemas["HistoryOptions"]
export type OutlineSheet = Schemas["HistoryOutlineSheet"]
export type SheetLayout = Schemas["HistoryLayoutRequest"]
export type EntryWrite = Schemas["PatchedHistoryEntryWriteRequest"]
export type EntryFilter = {
  status: HistoryStatus | ""
  flag: HistoryFlag | ""
  column: string
  search: string
}

const root = ["history"] as const
const batchKey = (id: number | null) => [...root, "batch", id] as const

export const useHistoryBatches = () =>
  useQuery({
    queryKey: [...root, "list"],
    queryFn: ({ signal }) => apiRequest<HistoryList>("/api/history/", { signal }),
    staleTime: 0,
  })

export const useHistoryBatch = (id: number | null) =>
  useQuery({
    queryKey: batchKey(id),
    queryFn: ({ signal }) => apiRequest<HistoryDetail>(`/api/history/${id}/`, { signal }),
    enabled: id !== null,
    staleTime: 0,
  })

export const useHistoryOutline = (id: number, enabled: boolean) =>
  useQuery({
    queryKey: [...root, "outline", id],
    queryFn: ({ signal }) =>
      apiRequest<Schemas["HistoryOutline"]>(`/api/history/${id}/outline/`, { signal }),
    enabled,
  })

export const useHistoryOptions = () =>
  useQuery({
    queryKey: [...root, "options"],
    queryFn: ({ signal }) => apiRequest<HistoryOptions>("/api/history/options/", { signal }),
  })

export function useHistoryEntries(id: number, filter: EntryFilter) {
  const query = new URLSearchParams(Object.entries(filter).filter(([, value]) => value !== ""))
  return useInfiniteQuery({
    queryKey: [...root, "entries", id, filter],
    initialPageParam: `/api/history/${id}/entries/?${query}`,
    queryFn: ({ pageParam, signal }) =>
      apiRequest<Schemas["HistoryEntryPage"]>(pageParam, { signal }),
    getNextPageParam: (last) => (last.next ? pathOf(last.next) : undefined),
    placeholderData: keepPreviousData,
    staleTime: 0,
  })
}

const post = (path: string, body: unknown) =>
  apiRequest<HistoryDetail>(path, { method: "POST", body })

export const historyApi = {
  upload: (file: File) => apiUpload<HistoryDetail>("/api/history/", file),
  parse: (id: number, sheets: SheetLayout[]) => post(`/api/history/${id}/parse/`, { sheets }),
  mapColumn: (id: number, header: string, account: number | null) =>
    post(`/api/history/${id}/columns/`, { header, account }),
  resolve: (id: number, body: { status: "READY" | "SKIPPED"; flag?: HistoryFlag }) =>
    post(`/api/history/${id}/resolve/`, body),
  updateEntry: (id: number, body: EntryWrite) =>
    apiRequest<HistoryEntry>(`/api/history/entries/${id}/`, { method: "PATCH", body }),
  publish: (id: number) =>
    postOnce<HistoryDetail>(`history-publish:${id}`, `/api/history/${id}/publish/`),
  withdraw: (id: number) =>
    postOnce<HistoryDetail>(`history-withdraw:${id}`, `/api/history/${id}/withdraw/`),
}

/**
 * كتابة على دفعة. النشر والسحب يغيّران عمود المقارنة في الموازنة وتقاريرها، فيُعاد قراءة كل شيء.
 * ورفض 409 يعيد القراءة: غيّرها غيرك.
 */
export function useHistoryMutation<TData, TVariables = undefined>(
  mutationFn: (variables: TVariables) => Promise<TData>,
  onSuccess?: (data: TData) => void
) {
  const queryClient = useQueryClient()
  return useWriteMutation<TData, TVariables>({
    mutationFn,
    onSuccess: (data) => {
      void queryClient.invalidateQueries()
      onSuccess?.(data)
    },
    onError: (error) => {
      if (error instanceof ApiError && error.status === 409) {
        void queryClient.invalidateQueries({ queryKey: root })
      }
    },
  })
}
