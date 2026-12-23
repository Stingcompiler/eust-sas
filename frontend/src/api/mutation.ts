/**
 * الدالة الوحيدة لطلبات الكتابة (TOOLING 3.3، R69).
 *
 * `networkMode: 'always'` و`retry: false`: الإعداد الافتراضي لمكتبة الاستعلامات يوقف الطلب عند
 * الانقطاع ويرسله بعد العودة، وهذا هو الطابور الممنوع. هنا يفشل الطلب فوراً، والإرسال بفعل المستخدم.
 */

import { useMutation, type UseMutationOptions } from "@tanstack/react-query"

import { ApiError, apiRequest } from "@/api/client"

export function useWriteMutation<TData, TVariables>(
  options: Omit<UseMutationOptions<TData, Error, TVariables>, "networkMode" | "retry">
) {
  return useMutation<TData, Error, TVariables>({
    ...options,
    networkMode: "always",
    retry: false,
  })
}

type PendingKey = { key: string; body: string }
const pendingKeys = new Map<string, PendingKey>()

/**
 * مفتاح عدم التكرار (ARCHITECTURE 3.4، 12.4): يُولَّد عند فتح مربع التأكيد ويبقى مع الإجراء نفسه
 * حتى يصل رده، ولو أُغلق المربع وفُتح من جديد. في ذاكرة الصفحة وحدها.
 * طلب بجسم آخر إجراء آخر، فيأخذ مفتاحاً جديداً.
 */
export function idempotencyKey(scope: string, body: unknown): string {
  const text = JSON.stringify(body)
  const pending = pendingKeys.get(scope)
  if (pending?.body === text) return pending.key
  const key = crypto.randomUUID()
  pendingKeys.set(scope, { key, body: text })
  return key
}

/** وصل رد الخادم، نجاحاً أو رفضاً: انتهى الإجراء وانتهى مفتاحه. */
export function releaseIdempotencyKey(scope: string): void {
  pendingKeys.delete(scope)
}

/**
 * إجراء بمفتاح عدم التكرار. المفتاح يبقى إن انقطع الاتصال قبل وصول الرد، فإعادة المستخدم للإرسال
 * تحمل المفتاح نفسه ولا تُنفَّذ مرتين (R69). أي رد من الخادم ينهيه.
 */
export async function postOnce<T>(scope: string, path: string, body?: unknown): Promise<T> {
  const key = idempotencyKey(scope, body ?? null)
  try {
    const result = await apiRequest<T>(path, { method: "POST", body, idempotencyKey: key })
    releaseIdempotencyKey(scope)
    return result
  } catch (error) {
    if (error instanceof ApiError) releaseIdempotencyKey(scope)
    throw error
  }
}
