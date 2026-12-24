/**
 * الحسابات والسنوات والبنود والسياسة المالية والمستفيدون (المرحلة 2). الأنواع من المخطط المولَّد (D47).
 */
import { useInfiniteQuery, useQuery, useQueryClient } from "@tanstack/react-query"

import { keys as accessKeys, pathOf, type Page } from "@/api/access"
import { queryKeys as authKeys } from "@/api/auth"
import { apiRequest } from "@/api/client"
import { useWriteMutation } from "@/api/mutation"
import type { components } from "@/api/schema"

type Schemas = components["schemas"]
export type Account = Schemas["Account"]
export type Accounts = Schemas["Accounts"]
export type AccountKind = Schemas["AccountKindEnum"]
export type PaymentClass = Schemas["PaymentClassEnum"]
export type BudgetTemplate = Schemas["BudgetTemplate"]
export type TemplateItem = Schemas["TemplateItem"]
export type FiscalYear = Schemas["FiscalYear"]
export type FiscalYears = Schemas["FiscalYears"]
export type FinancialSetup = Schemas["FinancialSetup"]
export type FinancialPolicy = Schemas["FinancialPolicy"]
export type PolicyChange = Schemas["PolicyChange"]
export type Payee = Schemas["Payee"]
export type DeductionRules = Schemas["DeductionRules"]
export type DeductionRule = Schemas["DeductionRule"]
export type RuleVersion = Schemas["RuleVersion"]
export type RuleRevision = Schemas["RuleReviseRequest"]
export type PayeeKind = Schemas["PayeeKindEnum"]

const keys = {
  accounts: ["accounts"] as const,
  budgetItems: ["budget-items"] as const,
  years: ["fiscal-years"] as const,
  setup: ["financial-setup"] as const,
  policy: ["financial-policy"] as const,
  payees: ["payees"] as const,
  deductions: ["deduction-rules"] as const,
}

function useRead<T>(key: readonly unknown[], path: string, enabled = true) {
  return useQuery({
    queryKey: key,
    queryFn: ({ signal }) => apiRequest<T>(path, { signal }),
    enabled,
  })
}

export const useAccounts = (enabled = true) =>
  useRead<Accounts>(keys.accounts, "/api/accounts/", enabled)
export const useBudgetItems = () => useRead<BudgetTemplate>(keys.budgetItems, "/api/budget-items/")
export const useFiscalYears = () => useRead<FiscalYears>(keys.years, "/api/fiscal-years/")
export const useFinancialSetup = (enabled = true) =>
  useRead<FinancialSetup>(keys.setup, "/api/financial-setup/", enabled)
export const useFinancialPolicy = () =>
  useRead<FinancialPolicy>(keys.policy, "/api/financial-policy/")

export const useDeductionRules = () =>
  useRead<DeductionRules>(keys.deductions, "/api/deduction-rules/")

/** الرمز التالي في الفئة وأنواع حساباتها. */
export const useAccountSuggestion = (category: number | null) =>
  useRead<Schemas["AccountSuggestion"]>(
    [...keys.accounts, "suggest", category],
    `/api/accounts/suggest/?category=${category ?? ""}`,
    category !== null
  )

export function usePayees(search: string, enabled = true) {
  const query = search.trim() ? `?q=${encodeURIComponent(search.trim())}` : ""
  return useInfiniteQuery({
    queryKey: [...keys.payees, search.trim()],
    initialPageParam: `/api/payees/${query}`,
    queryFn: ({ pageParam, signal }) => apiRequest<Page<Payee>>(pageParam, { signal }),
    getNextPageParam: (last) => (last.next ? pathOf(last.next) : undefined),
    enabled,
  })
}

const post = <T>(path: string, body?: unknown) => apiRequest<T>(path, { method: "POST", body })
const put = <T>(path: string, body: unknown) => apiRequest<T>(path, { method: "PUT", body })

export const financeApi = {
  createAccount: (body: Schemas["AccountCreateRequest"]) => post<Account>("/api/accounts/", body),
  updateAccount: (id: number, body: Schemas["AccountWriteRequest"]) =>
    put<Account>(`/api/accounts/${id}/`, body),
  accountAction: (id: number, action: "activate" | "deactivate") =>
    post<Account>(`/api/accounts/${id}/${action}/`),
  deleteAccount: (id: number) =>
    apiRequest<undefined>(`/api/accounts/${id}/`, { method: "DELETE" }),
  setGoLive: (date: string) =>
    put<FinancialPolicy>("/api/financial-policy/", { go_live_date: date }),
  requestPolicyChange: (body: Schemas["PolicyChangeRequestRequest"]) =>
    post<FinancialPolicy>("/api/financial-policy/changes/", body),
  policyChangeAction: (id: number, action: "confirm" | "reject", note = "") =>
    post<PolicyChange>(`/api/financial-policy/changes/${id}/${action}/`, { note }),
  chartReviewed: () => post<undefined>("/api/financial-setup/chart-reviewed/"),
  deductionsReviewed: () => post<undefined>("/api/financial-setup/deductions-reviewed/"),
  reviseRule: (code: string, body: RuleRevision) =>
    post<DeductionRules>(`/api/deduction-rules/${code}/versions/`, body),
  withdrawRuleVersion: (id: number) =>
    apiRequest<DeductionRules>(`/api/deduction-rule-versions/${id}/`, { method: "DELETE" }),
  createNextYear: () => post<FiscalYears>("/api/fiscal-years/"),
  /** المدير المالي يقفل شهراً أو يعيد فتحه لقيد بتاريخه الفعلي (R11). */
  periodAction: (id: number, action: "close" | "reopen") =>
    post<FiscalYears>(`/api/fiscal-periods/${id}/${action}/`),
  requestItemChange: (body: Schemas["BudgetItemChangeRequestRequest"]) =>
    post<Schemas["BudgetItemChange"]>("/api/budget-item-changes/", body),
  itemChangeAction: (id: number, action: "confirm" | "reject", note = "") =>
    post<Schemas["BudgetItemChange"]>(`/api/budget-item-changes/${id}/${action}/`, { note }),
  createPayee: (body: Schemas["PayeeCreateRequest"]) => post<Payee>("/api/payees/", body),
  updatePayee: (id: number, body: Schemas["PayeeUpdateRequest"]) =>
    put<Payee>(`/api/payees/${id}/`, body),
  mergePayee: (id: number, into: number) => post<Payee>(`/api/payees/${id}/merge/`, { into }),
}

/** إجراء كتابة على الإعداد المالي. بعد رد الخادم تُعاد قراءة ما يتأثر به: لا تحديث متفائل. */
export function useFinanceMutation<TData, TVariables = undefined>(
  mutationFn: (variables: TVariables) => Promise<TData>,
  onSuccess?: (data: TData) => void
) {
  const queryClient = useQueryClient()
  return useWriteMutation<TData, TVariables>({
    mutationFn,
    onSuccess: (data) => {
      for (const key of [
        ...Object.values(keys),
        accessKeys.confirmations,
        accessKeys.audit,
        // حسبة السندات تتبع قواعد الاستقطاع والسياسة المالية.
        ["vouchers"],
        // الأرصدة الافتتاحية بتاريخ بدء التشغيل.
        ["opening"],
        authKeys.me,
      ]) {
        void queryClient.invalidateQueries({ queryKey: key })
      }
      onSuccess?.(data)
    },
  })
}
