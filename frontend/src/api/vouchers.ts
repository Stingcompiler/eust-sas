/**
 * السندات وصندوق الوارد والأرصدة الافتتاحية (المرحلة 4). الأنواع من المخطط المولَّد (D47).
 */
import { useInfiniteQuery, useQuery, useQueryClient } from "@tanstack/react-query"

import { pathOf, type Page } from "@/api/access"
import { queryKeys as authKeys } from "@/api/auth"
import { ApiError, apiRequest, ConnectionLostError } from "@/api/client"
import { postOnce, useWriteMutation } from "@/api/mutation"
import type { components } from "@/api/schema"

type Schemas = components["schemas"]
export type Voucher = Schemas["Voucher"]
export type VoucherSummary = Schemas["VoucherSummary"]
export type VoucherType = Schemas["VoucherTypeEnum"]
export type VoucherStatus = Schemas["VoucherStatusEnum"]
export type VoucherAction = Schemas["VoucherActionEnum"]
export type VoucherWrite = Schemas["VoucherWriteRequest"]
export type VoucherOptions = Schemas["VoucherOptions"]
export type VoucherVersion = Schemas["VoucherVersion"]
export type VoucherPrint = Schemas["VoucherPrint"]
export type LineAccount = Schemas["LineAccount"]
export type JournalPurpose = Schemas["JournalPurposeEnum"]
export type Preview = Schemas["Preview"]
export type BudgetPositionRow = Schemas["BudgetPosition"]
export type PreviewIssue = Schemas["Issue"]
export type FcMove = Schemas["FcMove"]
export type EntryLine = Schemas["EntryLine"]
export type RouteStation = Schemas["RouteStation"]
export type InboxItem = Schemas["InboxItem"]
export type BulkApproveResponse = Schemas["BulkApproveResponse"]
export type PayBody = Schemas["PayRequest"]
export type Opening = Schemas["Opening"]
export type OpeningAccount = Schemas["OpeningAccount"]
export type OpeningWrite = Schemas["OpeningWriteRequest"]
export type OpeningCorrectionWrite = Schemas["OpeningCorrectionWriteRequest"]
export type OpeningChange = Schemas["OpeningChange"]
export type OpeningReversed = Schemas["OpeningReversed"]

export type VoucherFilters = {
  type: string
  status: string
  mine: boolean
  q: string
  date_from: string
  date_to: string
}

const keys = {
  vouchers: ["vouchers"] as const,
  inbox: ["inbox"] as const,
  opening: ["opening"] as const,
  setup: ["financial-setup"] as const,
  // المتاح والحجز والاحتياط تتغير بالموافقة والصرف والإلغاء.
  budgets: ["budgets"] as const,
  // كشف المرتبات والسلف تتبع حالة سنداتها.
  payroll: ["payroll"] as const,
  // أرصدة العهد وما قُدّم من تسوياتها.
  custody: ["custody"] as const,
  // ترحيل على حساب بنك يعيد مطابقاته مسودة (R51)، والعكس يغيّر سنده، والتقارير تُحسب من القيود.
  banking: ["banking"] as const,
  reversals: ["reversals"] as const,
  settlement: ["settlement"] as const,
  // المستحق من الإيجار وسجل الأصول يتغيران بترحيل السند وعكسه.
  registers: ["registers"] as const,
}
const detailKey = (id: number) => [...keys.vouchers, "detail", id] as const

const post = <T>(path: string, body?: unknown) => apiRequest<T>(path, { method: "POST", body })

// ---------- القراءة ----------

export function useVouchers(filters: VoucherFilters) {
  const params = new URLSearchParams()
  for (const [name, value] of Object.entries(filters)) {
    if (value) params.set(name, String(value))
  }
  const query = params.toString()
  return useInfiniteQuery({
    queryKey: [...keys.vouchers, "list", query],
    initialPageParam: `/api/vouchers/${query ? `?${query}` : ""}`,
    queryFn: ({ pageParam, signal }) => apiRequest<Page<VoucherSummary>>(pageParam, { signal }),
    getNextPageParam: (last) => (last.next ? pathOf(last.next) : undefined),
  })
}

/** بحث عن سند مرحَّل ليُصحَّح حسابه النقدي: برقمه أو بيانه. */
export function useVoucherSearch(search: string, enabled: boolean) {
  const query = `?status=PAID&q=${encodeURIComponent(search.trim())}`
  return useQuery({
    queryKey: [...keys.vouchers, "search", query],
    queryFn: ({ signal }) => apiRequest<Page<VoucherSummary>>(`/api/vouchers/${query}`, { signal }),
    enabled,
  })
}

export function useVoucher(id: number | null) {
  return useQuery({
    queryKey: detailKey(id ?? 0),
    queryFn: ({ signal }) => apiRequest<Voucher>(`/api/vouchers/${id}/`, { signal }),
    enabled: id !== null,
    // حالة السند تُقرأ من الخادم عند كل فتح: قد يكون غيرك وقّع بعد آخر قراءة.
    staleTime: 0,
  })
}

export function useVoucherVersion(id: number, version: number) {
  return useQuery({
    queryKey: [...detailKey(id), "version", version],
    queryFn: ({ signal }) =>
      apiRequest<VoucherVersion>(`/api/vouchers/${id}/versions/${version}/`, { signal }),
  })
}

export function useVoucherPrint(id: number | null) {
  return useQuery({
    queryKey: [...detailKey(id ?? 0), "print"],
    queryFn: ({ signal }) => apiRequest<VoucherPrint>(`/api/vouchers/${id}/print/`, { signal }),
    enabled: id !== null,
    staleTime: 0,
  })
}

export function useVoucherOptions(type: string, purpose: string) {
  const query = new URLSearchParams()
  if (type) query.set("type", type)
  if (purpose) query.set("purpose", purpose)
  return useQuery({
    queryKey: [...keys.vouchers, "options", query.toString()],
    queryFn: ({ signal }) =>
      apiRequest<VoucherOptions>(`/api/vouchers/options/?${query.toString()}`, { signal }),
    placeholderData: (previous) => previous,
  })
}

/**
 * معاينة المسودة من الخادم (ARCHITECTURE 3.2). تحسب ولا تكتب، فهي قراءة وإن كانت POST.
 * `body` هو الجسم بعد التأخير، ومفتاح الاستعلام نصه: كل تغيير معاينة جديدة، والسابقة تبقى معروضة.
 */
export function useVoucherPreview(body: string, attachments: number, enabled: boolean) {
  return useQuery({
    queryKey: ["voucher-preview", body, attachments],
    queryFn: ({ signal }) =>
      apiRequest<Preview>("/api/vouchers/preview/", {
        method: "POST",
        body: JSON.parse(body) as unknown,
        signal,
      }),
    enabled,
    retry: false,
    gcTime: 0,
    placeholderData: (previous) => previous,
  })
}

export function useInbox() {
  return useInfiniteQuery({
    queryKey: [...keys.inbox, "list"],
    initialPageParam: "/api/inbox/",
    queryFn: ({ pageParam, signal }) => apiRequest<Page<InboxItem>>(pageParam, { signal }),
    getNextPageParam: (last) => (last.next ? pathOf(last.next) : undefined),
    staleTime: 0,
  })
}

/** عدّاد القائمة الجانبية. سؤال دوري لا يمدّ الجلسة، كالإشعارات. */
export function useInboxCount(enabled: boolean) {
  return useQuery({
    queryKey: [...keys.inbox, "count"],
    queryFn: ({ signal }) => apiRequest<Page<InboxItem>>("/api/inbox/", { signal, passive: true }),
    select: (page) => ({ count: page.results.length, more: page.next !== null }),
    enabled,
    refetchInterval: 60_000,
  })
}

export function useOpening() {
  return useQuery({
    queryKey: keys.opening,
    queryFn: ({ signal }) => apiRequest<Opening>("/api/financial-setup/opening/", { signal }),
    staleTime: 0,
  })
}

/**
 * رد كتابة من هذه النافذة يدخل المعروض قبل إعادة القراءة، فلا يُظن أن غيرها كتبه.
 */
export function useOpeningReplies() {
  const queryClient = useQueryClient()
  return {
    saved: (opening: Opening) => queryClient.setQueryData(keys.opening, opening),
    /** مرفق لا يغيّر الصفوف. زادت المراجعة أكثر من واحدة: صفوف غيرنا لم تُقرأ، فتأتي معها لا قبلها. */
    changed: ({ id, revision }: Voucher) =>
      queryClient.setQueryData<Opening>(keys.opening, (old) => {
        if (old?.voucher?.id === id && old.voucher.revision + 1 === revision) {
          return { ...old, voucher: { ...old.voucher, revision } }
        }
        const correction = old?.correction
        if (old && correction?.voucher.id === id && correction.voucher.revision + 1 === revision) {
          return {
            ...old,
            correction: { ...correction, voucher: { ...correction.voucher, revision } },
          }
        }
        return old
      }),
  }
}

// ---------- الكتابة ----------

export const voucherApi = {
  create: (body: VoucherWrite) => post<Voucher>("/api/vouchers/", body),
  /**
   * `revision`: مراجعة المسودة التي تعرضها الشاشة. حُفظت بعدها من نافذة أخرى فالخادم يرفض، ولا
   * يُحفظ فوقها ولا يُرسل ما لم يره صاحبها.
   */
  update: (id: number, revision: number, body: VoucherWrite) =>
    apiRequest<Voucher>(`/api/vouchers/${id}/`, { method: "PUT", body: { ...body, revision } }),
  remove: (id: number) => apiRequest<undefined>(`/api/vouchers/${id}/`, { method: "DELETE" }),
  submit: (id: number, revision: number) =>
    post<Voucher>(`/api/vouchers/${id}/submit/`, { revision }),
  /** تسوية حجزت أثرها لا تُلغى إلا بسبب ومرفق (القسم 12.5). */
  cancel: (id: number, body?: Schemas["CancelRequest"]) =>
    post<Voucher>(`/api/vouchers/${id}/cancel/`, body),
  sendBack: (id: number, version: number, reason: string) =>
    post<Voucher>(`/api/vouchers/${id}/return/`, { version, reason }),
  /**
   * المحطة في نطاق المفتاح: الوكيل يوقّع النسخة نفسها في محطتين، وتوقيعه الثاني إجراء آخر
   * لا إعادة إرسال للأول.
   */
  approve: (id: number, version: number, station: string, paperSignedOn?: string | null) =>
    postOnce<Voucher>(`approve:${id}:${station}`, `/api/vouchers/${id}/approve/`, {
      version,
      ...(paperSignedOn ? { paper_signed_on: paperSignedOn } : {}),
    }),
  confirm: (id: number, version: number) =>
    postOnce<Voucher>(`confirm:${id}`, `/api/vouchers/${id}/confirm/`, { version }),
  pay: (id: number, body: PayBody) =>
    postOnce<Voucher>(`pay:${id}`, `/api/vouchers/${id}/pay/`, body),
  approveMany: (rows: InboxItem[]) =>
    postOnce<BulkApproveResponse>(
      `inbox:${rows.map((row) => `${row.id}@${row.current_station}`).join()}`,
      "/api/inbox/approve/",
      { items: rows.map(({ id, version }) => ({ id, version })) }
    ),
  attach: (id: number, attachment: number) =>
    post<Voucher>(`/api/vouchers/${id}/attachments/`, { attachment }),
  detach: (id: number, attachment: number) =>
    apiRequest<Voucher>(`/api/vouchers/${id}/attachments/?attachment=${attachment}`, {
      method: "DELETE",
    }),
  saveOpening: (body: OpeningWrite) =>
    apiRequest<Opening>("/api/financial-setup/opening/", { method: "PUT", body }),
  /** الأرصدة الصحيحة كلها، وسبب التصحيح. القيد المرحَّل لا يتغير حتى يؤكد العميد. */
  saveOpeningCorrection: (body: OpeningCorrectionWrite) =>
    apiRequest<Opening>("/api/financial-setup/opening/correction/", { method: "PUT", body }),
}

/**
 * كتابة على سند. بعد رد الخادم وحده تتغير الشاشة: السند العائد يحل محل المعروض، وتُعاد قراءة
 * القوائم. ورفض 409 يعني أن السند تغيّر منذ قُرئ، فيُقرأ من جديد.
 */
export function useVoucherMutation<TData, TVariables = undefined>(
  mutationFn: (variables: TVariables) => Promise<TData>,
  onSuccess?: (data: TData, variables: TVariables) => void
) {
  const queryClient = useQueryClient()
  const reread = () => {
    for (const key of [
      keys.vouchers,
      keys.inbox,
      keys.opening,
      keys.setup,
      keys.budgets,
      keys.payroll,
      keys.custody,
      keys.banking,
      keys.reversals,
      keys.settlement,
      keys.registers,
      authKeys.notifications,
    ]) {
      void queryClient.invalidateQueries({ queryKey: key })
    }
  }
  return useWriteMutation<TData, TVariables>({
    mutationFn,
    onSuccess: (data, variables) => {
      if (isVoucher(data)) queryClient.setQueryData(detailKey(data.id), data)
      reread()
      onSuccess?.(data, variables)
    },
    onError: (error) => {
      if (error instanceof ApiError && error.status === 409) reread()
    },
  })
}

function isVoucher(data: unknown): data is Voucher {
  return typeof data === "object" && data !== null && "route" in data && "actions" in data
}

/** الحالة مجهولة: الطلب خرج ولم يصل رده. */
export function isUnknownOutcome(error: unknown): boolean {
  return error instanceof ConnectionLostError
}
