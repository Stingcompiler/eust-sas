/**
 * الأدوار والصلاحيات والإنابة وسجل التدقيق (المرحلة 1). الأنواع من المخطط المولَّد (D47).
 */
import { useInfiniteQuery, useQuery, useQueryClient } from "@tanstack/react-query"

import type { components } from "@/api/schema"
import { apiRequest, apiUpload } from "@/api/client"
import { queryKeys as authKeys } from "@/api/auth"
import { useWriteMutation } from "@/api/mutation"

type Schemas = components["schemas"]
export type Role = Schemas["RoleEnum"]
export type Permission = Schemas["PermissionEnum"]
export type User = Schemas["User"]
export type RoleAssignment = Schemas["RoleAssignment"]
export type PermissionGrant = Schemas["PermissionGrant"]
export type Delegation = Schemas["Delegation"]
export type DelegationPair = Schemas["DelegationPair"]
export type ConfirmationItem = Schemas["ConfirmationItem"]
export type Confirmations = Schemas["Confirmations"]
export type AuditLog = Schemas["AuditLog"]
export type AttachmentRef = Schemas["AttachmentRef"]
export type AccessCatalog = Schemas["AccessCatalog"]
export type SetupStatus = Schemas["SetupStatus"]
export type Org = Schemas["OrgDetail"]

export type Page<T> = { next: string | null; previous: string | null; results: T[] }

export const keys = {
  users: ["users"] as const,
  roleAssignments: ["role-assignments"] as const,
  permissionGrants: ["permission-grants"] as const,
  delegations: ["delegations"] as const,
  delegationOptions: ["delegations", "options"] as const,
  confirmations: ["confirmations"] as const,
  audit: ["audit"] as const,
  // ما يسري بتأكيد العميد من طلبات مالية: تُعاد قراءته بعد التأكيد من صندوق الطلبات.
  budgetItems: ["budget-items"] as const,
  policy: ["financial-policy"] as const,
  catalog: ["access", "catalog"] as const,
  setup: ["admin", "setup"] as const,
  org: ["admin", "org"] as const,
}

/** رابط الصفحة التالية يعيده الخادم كاملاً. يُؤخذ منه المسار والاستعلام وحدهما. */
export function pathOf(url: string): string {
  const parsed = new URL(url)
  return parsed.pathname + parsed.search
}

/** قائمة بترقيم المؤشر، 50 صفاً في الصفحة (ARCHITECTURE 3.5). */
function usePaged<T>(key: readonly string[], path: string) {
  return useInfiniteQuery({
    queryKey: key,
    initialPageParam: path,
    queryFn: ({ pageParam, signal }) => apiRequest<Page<T>>(pageParam, { signal }),
    getNextPageParam: (last) => (last.next ? pathOf(last.next) : undefined),
  })
}

export const useUsers = () => usePaged<User>(keys.users, "/api/users/")
export const useRoleAssignments = () =>
  usePaged<RoleAssignment>(keys.roleAssignments, "/api/role-assignments/")
export const usePermissionGrants = () =>
  usePaged<PermissionGrant>(keys.permissionGrants, "/api/permission-grants/")
export const useDelegations = () => usePaged<Delegation>(keys.delegations, "/api/delegations/")
export const useAudit = () => usePaged<AuditLog>(keys.audit, "/api/audit/")

export function useCatalog() {
  return useQuery({
    queryKey: keys.catalog,
    queryFn: ({ signal }) => apiRequest<AccessCatalog>("/api/access/catalog/", { signal }),
  })
}

export function useSetupStatus() {
  return useQuery({
    queryKey: keys.setup,
    queryFn: ({ signal }) => apiRequest<SetupStatus>("/api/admin/setup/", { signal }),
  })
}

export function useOrg() {
  return useQuery({
    queryKey: keys.org,
    queryFn: ({ signal }) => apiRequest<Org>("/api/admin/org/", { signal }),
  })
}

export function useConfirmations() {
  return useQuery({
    queryKey: keys.confirmations,
    queryFn: ({ signal }) => apiRequest<Confirmations>("/api/confirmations/", { signal }),
  })
}

/**
 * عدّاد القائمة الجانبية: ما يقف عند منصبي ولم أبتّ فيه، والموازنات المنتظِرة. عدد طلبات لا مبلغ.
 * سؤال دوري لا يمدّ الجلسة. مفتاحه تحت مفتاح الطلبات، فيُعاد مع كل تأكيد.
 */
export function useConfirmationsCount(enabled: boolean) {
  return useQuery({
    queryKey: [...keys.confirmations, "count"],
    queryFn: async ({ signal }) => {
      const [requests, budgets] = await Promise.all([
        apiRequest<Confirmations>("/api/confirmations/", { signal, passive: true }),
        apiRequest<Schemas["BudgetPending"][]>("/api/budgets/pending/", { signal, passive: true }),
      ])
      return requests.items.filter((item) => !item.awaiting_other).length + budgets.length
    },
    enabled,
    refetchInterval: 60_000,
  })
}

export function useDelegationOptions(enabled: boolean) {
  return useQuery({
    queryKey: keys.delegationOptions,
    queryFn: ({ signal }) =>
      apiRequest<Schemas["DelegationOptions"]>("/api/delegations/options/", { signal }),
    enabled,
  })
}

export function uploadAttachment(file: File): Promise<AttachmentRef> {
  return apiUpload<AttachmentRef>("/api/attachments/", file)
}

const post = <T>(path: string, body?: unknown) => apiRequest<T>(path, { method: "POST", body })

export const accessApi = {
  createUser: (body: Schemas["UserCreateRequest"]) => post<User>("/api/users/", body),
  userAction: (id: number, action: "activate" | "deactivate" | "unlock" | "reset-totp") =>
    post<User>(`/api/users/${id}/${action}/`),
  resetPassword: (id: number, password: string) =>
    post<User>(`/api/users/${id}/reset-password/`, { password }),
  saveOrg: (body: Schemas["OrgRequest"]) =>
    apiRequest<Org>("/api/admin/org/", { method: "PUT", body }),
  saveLogo: (file: File) => apiUpload<Org>("/api/admin/org/logo/", file),
  removeLogo: () => apiRequest<Org>("/api/admin/org/logo/", { method: "DELETE" }),
  firstDean: (body: Schemas["FirstDeanRequest"]) => post<User>("/api/admin/setup/dean/", body),
  requestRole: (body: Schemas["RoleRequestRequest"]) =>
    post<RoleAssignment>("/api/role-assignments/", body),
  roleAction: (id: number, action: "confirm" | "reject" | "revoke", note = "") =>
    post<RoleAssignment>(`/api/role-assignments/${id}/${action}/`, { note }),
  requestPermission: (body: Schemas["PermissionRequestRequest"]) =>
    post<PermissionGrant>("/api/permission-grants/", body),
  permissionAction: (id: number, action: "confirm" | "reject" | "revoke", note = "") =>
    post<PermissionGrant>(`/api/permission-grants/${id}/${action}/`, { note }),
  requestDelegation: (body: Schemas["DelegationRequestRequest"]) =>
    post<Delegation>("/api/delegations/", body),
  delegationAction: (id: number, action: "confirm" | "reject" | "end", note = "") =>
    post<Delegation>(`/api/delegations/${id}/${action}/`, { note }),
  changePassword: (body: Schemas["PasswordChangeRequest"]) =>
    post<Schemas["Me"]>("/api/auth/password/", body),
}

/**
 * إجراء كتابة على نطاق الأدوار. بعد رد الخادم تُعاد قراءة كل ما يتأثر به: لا تحديث متفائل،
 * ولا تظهر نتيجة قبل وصول ردها.
 */
export function useAccessMutation<TData, TVariables>(
  mutationFn: (variables: TVariables) => Promise<TData>,
  onSuccess?: (data: TData) => void
) {
  const queryClient = useQueryClient()
  return useWriteMutation<TData, TVariables>({
    mutationFn,
    onSuccess: (data) => {
      for (const key of [
        keys.users,
        keys.roleAssignments,
        keys.permissionGrants,
        keys.delegations,
        keys.confirmations,
        keys.setup,
        keys.catalog,
        keys.org,
        keys.audit,
        keys.budgetItems,
        keys.policy,
        authKeys.me,
        authKeys.org,
        authKeys.notifications,
      ]) {
        void queryClient.invalidateQueries({ queryKey: key })
      }
      onSuccess?.(data)
    },
  })
}
