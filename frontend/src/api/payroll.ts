/**
 * المرتبات والسلف وسجلات الشهر (المرحلة 7). الأنواع من المخطط المولَّد (D47).
 */
import { keepPreviousData, useInfiniteQuery, useQuery, useQueryClient } from "@tanstack/react-query"

import { keys as accessKeys, pathOf, type Page } from "@/api/access"
import { queryKeys as authKeys } from "@/api/auth"
import { ApiError, apiRequest } from "@/api/client"
import { useWriteMutation } from "@/api/mutation"
import type { components } from "@/api/schema"

type Schemas = components["schemas"]
export type PayrollRun = Schemas["PayrollRun"]
export type PayrollRuns = Schemas["PayrollRuns"]
export type PayrollRunSummary = Schemas["PayrollRunSummary"]
export type PayrollPerson = Schemas["PayrollPerson"]
export type PayrollItem = Schemas["PayrollItem"]
export type PayrollVariance = Schemas["PayrollVariance"]
export type PayrollColumn = Schemas["PayrollColumn"]
export type PayrollPrint = Schemas["PayrollPrint"]
export type PayrollOptions = Schemas["PayrollOptions"]
export type PayrollRunWrite = Schemas["PayrollRunUpdateRequest"]
export type Insurance = Schemas["Insurance"]
export type EmployeeRef = Schemas["EmployeeRef"]
export type Employee = Schemas["Employee"]
export type Employees = Schemas["Employees"]
export type Structure = Schemas["Structure"]
export type StructureGrade = Schemas["StructureGrade"]
export type ScaleAmounts = Schemas["ScaleAmountsRequest"]
export type ScaleDecision = Schemas["ScaleDecision"]
export type SalaryComponent = Schemas["Component"]
export type PeoplePay = Schemas["PeoplePay"]
export type PersonPay = Schemas["StructureRow"]
export type StructureChange = Schemas["StructureChange"]
export type StaffCategory = Schemas["PayrollGroup"]["category"] & ("STAFF" | "FACULTY")
export type Grade = Schemas["Grade"]
export type Grades = Schemas["Grades"]
export type GradeOption = Schemas["GradeOption"]
export type PositionOption = Schemas["PositionOption"]
export type FamilyStatus = Schemas["FamilyStatusEnum"]
export type Allowances = Schemas["Allowances"]
export type AllowanceAmounts = Schemas["AllowanceAmountsRequest"]
export type AdminPosition = Schemas["Position"]
export type SalaryItem = Schemas["SalaryItem"]
export type ItemKind = Schemas["SalaryComponentKindEnum"]
export type PayChange = Schemas["PayChange"]
export type PayRequest = Schemas["SalaryRequest"]
export type PayrollGroup = Schemas["PayrollGroup"]
export type StructureAnnual = Schemas["StructureAnnual"]
export type AdvanceSummary = Schemas["AdvanceSummary"]
export type Advance = Schemas["Advance"]
export type AdvanceStatus = Schemas["AdvanceStatusEnum"]
export type Installment = Schemas["Installment"]
export type ScheduleRow = Schemas["ScheduleRow"]
export type Records = Schemas["Records"]
export type AdjustmentKind = Schemas["AdjustmentKindEnum"]
export type PayableOvertime = Schemas["PayableOvertime"]
export type RecordKind = "absences" | "overtime" | "adjustments"

const root = ["payroll"] as const
const runKey = (id: number) => [...root, "run", id] as const

/** أرقام المرتبات تُقرأ عند كل فتح: قد يكون غيرك غيّر سجلاً أو وقّع بعد آخر قراءة. */
function usePayrollRead<T>(
  key: readonly unknown[],
  path: string,
  { enabled = true, keep = false }: { enabled?: boolean; keep?: boolean } = {}
) {
  return useQuery({
    queryKey: [...root, ...key],
    queryFn: ({ signal }) => apiRequest<T>(path, { signal }),
    enabled,
    staleTime: 0,
    placeholderData: keep ? keepPreviousData : undefined,
  })
}

// ---------- القراءة ----------

export const useRuns = () => usePayrollRead<PayrollRuns>(["runs"], "/api/payroll/runs/")
export const useRun = (id: number | null) =>
  usePayrollRead<PayrollRun>(["run", id ?? 0], `/api/payroll/runs/${id}/`, { enabled: id !== null })
export const useRunPrint = (id: number | null) =>
  usePayrollRead<PayrollPrint>(["print", id ?? 0], `/api/payroll/runs/${id}/print/`, {
    enabled: id !== null,
  })
export const useInsurance = (id: number | null) =>
  usePayrollRead<Insurance>(["insurance", id ?? 0], `/api/payroll/runs/${id}/insurance/`, {
    enabled: id !== null,
  })
export const usePayrollOptions = (enabled: boolean) =>
  usePayrollRead<PayrollOptions>(["options"], "/api/payroll/options/", { enabled })

export const useGrades = () => usePayrollRead<Grades>(["grades"], "/api/payroll/grades/")
export const useAllowances = () =>
  usePayrollRead<Allowances>(["allowances"], "/api/payroll/allowances/")
export const useStructure = () =>
  usePayrollRead<Structure>(["structure"], "/api/payroll/structure/")
/** مرتبات العاملين بأسمائهم، وما ينتظر الاعتماد منها. */
export const usePeoplePay = () => usePayrollRead<PeoplePay>(["pay"], "/api/payroll/pay/")
export const useStructureAnnual = (year: number, enabled: boolean) =>
  usePayrollRead<StructureAnnual[]>(
    ["structure", "annual", year],
    `/api/payroll/structure/annual/?year=${year}`,
    { enabled }
  )
function useHistory<T>(key: string, path: string, enabled: boolean) {
  return useInfiniteQuery({
    queryKey: [...root, key, "history"],
    initialPageParam: path,
    queryFn: ({ pageParam, signal }) => apiRequest<Page<T>>(pageParam, { signal }),
    getNextPageParam: (last) => (last.next ? pathOf(last.next) : undefined),
    enabled,
  })
}

/** قرارات الهيكل بالدرجات، ومعها قرارات البدلات. */
export const useStructureHistory = (enabled: boolean) =>
  useHistory<ScaleDecision>("structure", "/api/payroll/structure/history/", enabled)
/** كل قرار غيّر مرتبات، بأسماء أصحابها. */
export const usePayHistory = (enabled: boolean) =>
  useHistory<StructureChange>("pay", "/api/payroll/pay/history/", enabled)

export function useEmployees(search: string) {
  const text = search.trim()
  return usePayrollRead<Employees>(
    ["employees", text],
    `/api/payroll/employees/${text ? `?q=${encodeURIComponent(text)}` : ""}`,
    { keep: true }
  )
}

/** أسماء الموظفين النشطين، لمن يُعدّ سنداً أو سجلاً. */
export const useStaff = (enabled = true) =>
  usePayrollRead<EmployeeRef[]>(["staff"], "/api/payroll/staff/", { enabled })

export const useAdvances = (status: string) =>
  usePayrollRead<Schemas["Advances"]>(
    ["advances", status],
    `/api/payroll/advances/${status ? `?status=${status}` : ""}`,
    { keep: true }
  )
export const useAdvance = (id: number) =>
  usePayrollRead<Advance>(["advance", id], `/api/payroll/advances/${id}/`)
export const useOpenAdvances = (payee: number | null) =>
  usePayrollRead<AdvanceSummary[]>(
    ["advances", "open", payee],
    `/api/payroll/advances/open/?payee=${payee ?? ""}`,
    { enabled: payee !== null }
  )
/** أوامر تنتظر سند صرف، ومعها أوامر السند الذي يُعدَّل. */
export const usePayableOvertime = (voucher: number | null) =>
  usePayrollRead<PayableOvertime[]>(
    ["overtime", "payable", voucher],
    `/api/payroll/overtime/payable/${voucher === null ? "" : `?voucher=${voucher}`}`,
    { keep: true }
  )

export const useRecords = (month: string) =>
  usePayrollRead<Records>(
    ["records", month],
    `/api/payroll/records/${month ? `?month=${month}` : ""}`,
    { keep: true }
  )

/** جدول أقساط سلفة قبل صرفها، بحسبة الخادم. `body` نصه مفتاح الاستعلام، كمعاينة السند. */
export function useSchedulePreview(body: string | null) {
  return useQuery({
    queryKey: [...root, "schedule", body],
    queryFn: ({ signal }) =>
      apiRequest<ScheduleRow[]>("/api/payroll/advances/schedule/", {
        method: "POST",
        body: JSON.parse(body ?? "null") as unknown,
        signal,
      }),
    enabled: body !== null,
    retry: false,
    gcTime: 0,
  })
}

/** أثر مبالغ قبل حفظها، بحسبة الخادم. */
function useEffectOf<T>(path: string, body: string) {
  return useQuery({
    queryKey: [...root, path, body],
    queryFn: ({ signal }) =>
      apiRequest<T>(path, {
        method: "POST",
        body: JSON.parse(body) as unknown,
        signal,
      }),
    retry: false,
    gcTime: 0,
  })
}

export const useAllowanceEffect = (body: string) =>
  useEffectOf<Schemas["AllowanceEffect"]>("/api/payroll/allowances/preview/", body)
export const useScaleEffect = (body: string) =>
  useEffectOf<Schemas["ScaleEffect"]>("/api/payroll/structure/preview/", body)

// ---------- الكتابة ----------

const post = <T>(path: string, body?: unknown) => apiRequest<T>(path, { method: "POST", body })
const put = <T>(path: string, body: unknown) => apiRequest<T>(path, { method: "PUT", body })

export const payrollApi = {
  createRun: (body: Schemas["PayrollRunCreateRequest"]) =>
    post<PayrollRun>("/api/payroll/runs/", body),
  updateRun: (id: number, body: PayrollRunWrite) =>
    put<PayrollRun>(`/api/payroll/runs/${id}/`, body),
  regenerate: (id: number) => post<PayrollRun>(`/api/payroll/runs/${id}/regenerate/`),
  updateItem: (run: number, item: number, amount: string) =>
    put<PayrollRun>(`/api/payroll/runs/${run}/items/${item}/`, { amount }),
  createEmployee: (body: Schemas["EmployeeCreateRequest"]) =>
    post<Employee>("/api/payroll/employees/", body),
  updateEmployee: (id: number, body: Schemas["EmployeeUpdateRequest"]) =>
    put<Employee>(`/api/payroll/employees/${id}/`, body),
  createGrade: (body: Schemas["GradeCreateRequest"]) => post<Grades>("/api/payroll/grades/", body),
  updateGrade: (id: number, body: Schemas["GradeUpdateRequest"]) =>
    put<Grades>(`/api/payroll/grades/${id}/`, body),
  changeAllowances: (body: Schemas["AllowanceDecisionRequest"]) =>
    post<Allowances>("/api/payroll/allowances/", body),
  createItemKind: (body: Schemas["SalaryItemCreateRequest"]) =>
    post<Allowances>("/api/payroll/items/", body),
  updateItemKind: (id: number, body: Schemas["SalaryItemUpdateRequest"]) =>
    put<Allowances>(`/api/payroll/items/${id}/`, body),
  createPosition: (body: Schemas["PositionCreateRequest"]) =>
    post<Allowances>("/api/payroll/positions/", body),
  updatePosition: (id: number, body: Schemas["PositionUpdateRequest"]) =>
    put<Allowances>(`/api/payroll/positions/${id}/`, body),
  submitScale: (body: Schemas["ScaleRequestRequest"]) =>
    post<Structure>("/api/payroll/structure/requests/", body),
  approveScale: (id: number) => post<Structure>(`/api/payroll/structure/requests/${id}/approve/`),
  returnScale: (id: number, reason: string) =>
    post<Structure>(`/api/payroll/structure/requests/${id}/return/`, { reason }),
  withdrawScale: (id: number) => post<Structure>(`/api/payroll/structure/requests/${id}/withdraw/`),
  submitPay: (body: Schemas["SalaryRequestWriteRequest"]) =>
    post<PeoplePay>("/api/payroll/pay-requests/", body),
  approvePay: (id: number) => post<PeoplePay>(`/api/payroll/pay-requests/${id}/approve/`),
  returnPay: (id: number, reason: string) =>
    post<PeoplePay>(`/api/payroll/pay-requests/${id}/return/`, { reason }),
  withdrawPay: (id: number) => post<PeoplePay>(`/api/payroll/pay-requests/${id}/withdraw/`),
  defer: (installment: number, body: Schemas["DeferRequest"]) =>
    post<Advance>(`/api/payroll/installments/${installment}/defer/`, body),
  recordAbsence: (body: Schemas["AbsenceWriteRequest"]) =>
    post<Records>("/api/payroll/absences/", body),
  recordOvertime: (body: Schemas["OvertimeWriteRequest"]) =>
    post<Records>("/api/payroll/overtime/", body),
  recordAdjustment: (body: Schemas["AdjustmentWriteRequest"]) =>
    post<Records>("/api/payroll/adjustments/", body),
  deleteRecord: (kind: RecordKind, id: number) =>
    apiRequest<undefined>(`/api/payroll/records/${kind}/${id}/`, { method: "DELETE" }),
}

/**
 * كتابة على المرتبات. بعد رد الخادم وحده تتغير الشاشة: الكشف العائد يحل محل المعروض، ويُعاد قراءة
 * ما يتبعه: سجل واحد يجعل كشفاً قديماً، والكشف سند له موقف في الموازنة.
 */
export function usePayrollMutation<TData, TVariables = undefined>(
  mutationFn: (variables: TVariables) => Promise<TData>,
  onSuccess?: (data: TData, variables: TVariables) => void
) {
  const queryClient = useQueryClient()
  const reread = () => {
    for (const key of [
      root,
      ["vouchers"],
      ["inbox"],
      ["budgets"],
      ["payees"],
      accessKeys.audit,
      accessKeys.confirmations,
      authKeys.notifications,
    ]) {
      void queryClient.invalidateQueries({ queryKey: key })
    }
  }
  return useWriteMutation<TData, TVariables>({
    mutationFn,
    onSuccess: (data, variables) => {
      if (isRun(data)) queryClient.setQueryData(runKey(data.id), data)
      reread()
      onSuccess?.(data, variables)
    },
    onError: (error) => {
      if (error instanceof ApiError && error.status === 409) reread()
    },
  })
}

function isRun(data: unknown): data is PayrollRun {
  return typeof data === "object" && data !== null && "employees" in data && "voucher" in data
}
