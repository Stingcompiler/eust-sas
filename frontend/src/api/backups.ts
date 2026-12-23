/** النسخ الاحتياطي (المرحلة 14، القسم 3.2): الحالة والسجل وطلب نسخة. لمدير النظام وحده. */
import { useQuery, useQueryClient } from "@tanstack/react-query"

import { apiRequest } from "@/api/client"
import { useWriteMutation } from "@/api/mutation"
import type { components } from "@/api/schema"

export type Backups = components["schemas"]["Backups"]
export type BackupRun = components["schemas"]["BackupRun"]

const KEY = ["admin", "backups"] as const
const POLL_MS = 5000

export const useBackups = () =>
  useQuery({
    queryKey: KEY,
    queryFn: ({ signal }) => apiRequest<Backups>("/api/admin/backups/", { signal, passive: true }),
    // نسخة قيد التنفيذ تنتهي في العامل: تُستعلم حتى تنتهي.
    refetchInterval: (query) => (query.state.data?.running ? POLL_MS : false),
  })

export function useRequestBackup() {
  const client = useQueryClient()
  return useWriteMutation({
    mutationFn: () => apiRequest<Backups>("/api/admin/backups/", { method: "POST" }),
    onSuccess: (state: Backups) => client.setQueryData(KEY, state),
  })
}
