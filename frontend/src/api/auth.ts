/**
 * طلبات الجلسة. الأنواع من المخطط المولَّد (D47)، ولا نوع رد يُكتب باليد.
 */
import { useQuery } from "@tanstack/react-query"

import type { components } from "@/api/schema"
import { apiRequest } from "@/api/client"

export type Me = components["schemas"]["Me"]
export type NavGroup = components["schemas"]["NavGroup"]
export type UiTheme = components["schemas"]["UiThemeEnum"]
export type UiWeight = Me["ui_weight"]
export type LoginResponse = components["schemas"]["LoginResponse"]
export type TotpSetup = components["schemas"]["TotpSetupResponse"]
export type NotificationList = components["schemas"]["NotificationList"]
export type OrgPublic = components["schemas"]["OrgPublic"]

export const queryKeys = {
  me: ["auth", "me"] as const,
  org: ["org", "public"] as const,
  notifications: ["notifications"] as const,
}

export function useMe() {
  return useQuery({
    queryKey: queryKeys.me,
    // فتح الصفحة فعل من المستخدم. ما بعده سؤال دوري لا يمدّ الجلسة.
    queryFn: ({ signal, client, queryKey }) =>
      apiRequest<Me>("/api/auth/me/", {
        signal,
        passive: client.getQueryData(queryKey) !== undefined,
      }),
    // من ينتظر تأكيد دوره تظهر له شاشاته متى أُكِّد، دون إعادة تحميل.
    refetchInterval: ({ state }) => (state.data && !state.data.user.role ? 30_000 : false),
  })
}

export function useOrgPublic() {
  return useQuery({
    queryKey: queryKeys.org,
    queryFn: ({ signal }) => apiRequest<OrgPublic>("/api/org/public/", { signal }),
  })
}

/** الإشعارات تُسأل دورياً بطلب لا يمدّ الجلسة (ARCHITECTURE 12.4). */
export function useNotifications(enabled: boolean) {
  return useQuery({
    queryKey: queryKeys.notifications,
    queryFn: ({ signal }) =>
      apiRequest<NotificationList>("/api/notifications/", { signal, passive: true }),
    enabled,
    refetchInterval: 60_000,
    // العدد في عنوان اللسان، فيبقى حديثاً ولسان آخر مفتوح.
    refetchIntervalInBackground: true,
  })
}

export const authApi = {
  login: (username: string, password: string) =>
    apiRequest<LoginResponse>("/api/auth/login/", {
      method: "POST",
      body: { username, password },
    }),
  verifyTotp: (token: string) =>
    apiRequest<Me>("/api/auth/totp/verify/", { method: "POST", body: { token } }),
  beginTotpSetup: () => apiRequest<TotpSetup>("/api/auth/totp/setup/", { method: "POST" }),
  /** ربط تطبيق من "حسابي" أو تغييره. */
  beginTotpChange: (body: components["schemas"]["TotpChangeRequest"]) =>
    apiRequest<TotpSetup>("/api/auth/totp/change/", { method: "POST", body }),
  confirmTotpSetup: (token: string) =>
    apiRequest<Me>("/api/auth/totp/confirm/", { method: "POST", body: { token } }),
  logout: () => apiRequest<void>("/api/auth/logout/", { method: "POST" }),
  setTheme: (ui_theme: UiTheme) =>
    apiRequest<components["schemas"]["Preferences"]>("/api/auth/me/preferences/", {
      method: "PATCH",
      body: { ui_theme },
    }),
  setWeight: (ui_weight: UiWeight) =>
    apiRequest<components["schemas"]["Preferences"]>("/api/auth/me/preferences/", {
      method: "PATCH",
      body: { ui_weight },
    }),
  markRead: (ids: number[]) =>
    apiRequest<void>("/api/notifications/read/", { method: "POST", body: { ids } }),
  markAllRead: (upTo: number) =>
    apiRequest<void>("/api/notifications/read/", { method: "POST", body: { up_to: upTo } }),
}
