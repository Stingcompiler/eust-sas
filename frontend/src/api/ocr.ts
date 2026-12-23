/**
 * قراءة المستندات (المرحلة 13، القسم 19.3). ما يعود اقتراح: لا يدخل نموذجاً إلا بضغطة المستخدم (R16).
 */
import { useQuery } from "@tanstack/react-query"

import { apiRequest, apiUpload } from "@/api/client"
import type { components } from "@/api/schema"

type Schemas = components["schemas"]
export type OcrDocument = Schemas["OcrDocument"]
export type OcrFields = Schemas["OcrFields"]
export type OcrProvider = Schemas["OcrProviderEnum"]

const POLL_MS = 2000

export const uploadDocument = (file: File) => apiUpload<OcrDocument>("/api/ocr/documents/", file)

/** المستند حتى تنتهي قراءته في الطابور. الرد الأول من الرفع نفسه. */
export const useOcrDocument = (uploaded: OcrDocument | null) =>
  useQuery({
    queryKey: ["ocr", uploaded?.id ?? null],
    queryFn: ({ signal }) =>
      apiRequest<OcrDocument>(`/api/ocr/documents/${uploaded?.id}/`, { signal }),
    enabled: uploaded?.status === "QUEUED",
    initialData: uploaded ?? undefined,
    staleTime: 0,
    refetchInterval: (query) => (query.state.data?.status === "QUEUED" ? POLL_MS : false),
  })
