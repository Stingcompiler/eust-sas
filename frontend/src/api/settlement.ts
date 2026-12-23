/**
 * تقارير التسويات (المرحلة 9): الذمم بأعمارها، ما لم يُورَّد من الاستقطاع، التجاوزات بعد الصرف،
 * وخزينة العملة الأجنبية. الأنواع من المخطط المولَّد (D47)، وكل رقم من الخادم (R64).
 */
import { useQuery } from "@tanstack/react-query"

import { apiRequest } from "@/api/client"
import type { components } from "@/api/schema"

type Schemas = components["schemas"]
export type Receivables = Schemas["Receivables"]
export type DeductionsDue = Schemas["DeductionsDue"]
export type DeductionDue = Schemas["DeductionDue"]
export type Overruns = Schemas["Overruns"]
export type OverrunItem = Schemas["OverrunItem"]
export type OverrunVoucher = Schemas["OverrunVoucher"]
export type FcTreasury = Schemas["FcTreasury"]

export const settlementRoot = ["settlement"] as const

/** تُحسب من سطور القيود لحظة السؤال (R8)، فتُقرأ عند كل فتح. */
const useReport = <T>(name: string) =>
  useQuery({
    queryKey: [...settlementRoot, name],
    queryFn: ({ signal }) => apiRequest<T>(`/api/reports/${name}/`, { signal }),
    staleTime: 0,
  })

export const useReceivables = () => useReport<Receivables>("receivables")
export const useDeductionsDue = () => useReport<DeductionsDue>("deductions-due")
export const useOverruns = () => useReport<Overruns>("overruns")
export const useFcTreasury = () => useReport<FcTreasury>("fc-treasury")

/** مسودة سند توريد بالرصيد المستحق. يكملها المُعدّ ويرسلها من نموذج السند. */
export const remit = (account: number) =>
  apiRequest<Schemas["RemitDraft"]>("/api/reports/deductions-due/remit/", {
    method: "POST",
    body: { account },
  })
