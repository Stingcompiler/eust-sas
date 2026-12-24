/**
 * عميل واحد لكل الطلبات (ARCHITECTURE 11): CSRF، مفتاح عدم التكرار، شكل الخطأ، كشف الانقطاع.
 * لا يحفظ رداً في أي مخزن (R68)، ولا يعيد إرسال طلب (R69).
 */

import type { components } from "@/api/schema"
import { markUnreachable } from "@/lib/pwa/connection"
import { noteServerBuild } from "@/lib/pwa/update"
import { noteUnauthenticated } from "@/lib/session"

export type ApiErrorBody = components["schemas"]["Error"]

const TIMEOUT_MS = 20_000

/** خطأ بقاعدة عمل أو صلاحية: رد HTTP من الخادم. الاتصال قائم. */
export class ApiError extends Error {
  readonly status: number
  readonly code: string
  readonly fields: Record<string, string[]>
  readonly details: Record<string, unknown>

  constructor(status: number, body: Partial<ApiErrorBody>) {
    super(body.message ?? "تعذّر تنفيذ الطلب.")
    this.status = status
    this.code = body.code ?? "ERROR"
    this.fields = (body.fields as Record<string, string[]> | undefined) ?? {}
    this.details = (body.details as Record<string, unknown> | undefined) ?? {}
  }
}

/** لم يصل رد: خطأ شبكة أو انتهاء مهلة. حالة الطلب مجهولة، فلا يُعاد آلياً. */
export class ConnectionLostError extends Error {
  constructor() {
    super("انقطع الاتصال قبل وصول الرد. راجع حالة السند قبل أن تعيد الإرسال.")
  }
}

function readCookie(name: string): string | null {
  const prefix = `${name}=`
  for (const part of document.cookie.split(";")) {
    const trimmed = part.trim()
    if (trimmed.startsWith(prefix)) return decodeURIComponent(trimmed.slice(prefix.length))
  }
  return null
}

let csrfReady: Promise<void> | null = null

async function ensureCsrf(): Promise<string | null> {
  if (!readCookie("csrftoken")) {
    csrfReady ??= fetch("/api/auth/csrf/", { credentials: "same-origin", cache: "no-store" })
      .then(() => undefined)
      .finally(() => {
        csrfReady = null
      })
    await csrfReady
  }
  return readCookie("csrftoken")
}

export type RequestOptions = {
  method?: "GET" | "POST" | "PATCH" | "PUT" | "DELETE"
  body?: unknown
  /** مفتاح عدم التكرار لإجراءات الاعتماد والصرف والتأكيد (ARCHITECTURE 3.4). */
  idempotencyKey?: string
  /** طلب لا يمدّ الجلسة (سؤال الاتصال، الإشعارات الدورية). */
  passive?: boolean
  signal?: AbortSignal
}

export async function apiRequest<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const method = options.method ?? "GET"
  const headers: Record<string, string> = { Accept: "application/json" }
  const form = options.body instanceof FormData ? options.body : null
  if (options.body !== undefined && !form) headers["Content-Type"] = "application/json"
  if (options.passive) headers["X-Activity"] = "passive"
  if (options.idempotencyKey) headers["Idempotency-Key"] = options.idempotencyKey

  const controller = new AbortController()
  const timeout = setTimeout(() => controller.abort(), TIMEOUT_MS)
  options.signal?.addEventListener("abort", () => controller.abort())

  let response: Response
  try {
    if (method !== "GET") {
      const token = await ensureCsrf()
      if (token) headers["X-CSRFToken"] = token
    }
    response = await fetch(path, {
      method,
      headers,
      body: form ?? (options.body === undefined ? undefined : JSON.stringify(options.body)),
      credentials: "same-origin",
      cache: "no-store",
      signal: controller.signal,
    })
  } catch (error) {
    if (options.signal?.aborted) throw error
    markUnreachable()
    throw new ConnectionLostError()
  } finally {
    clearTimeout(timeout)
  }

  noteServerBuild(response.headers.get("X-Build-Id"))

  if (response.status === 204) return undefined as T
  const text = await response.text()
  const data: unknown = text ? JSON.parse(text) : undefined
  // خطوات الدخول نفسها ترد 401 بمعنى آخر: انتهت مهلة خطوتها.
  if (response.status === 401 && !/^\/api\/auth\/(login|totp)\//.test(path)) noteUnauthenticated()
  if (!response.ok) throw new ApiError(response.status, (data ?? {}) as Partial<ApiErrorBody>)
  return data as T
}

export function isUnauthenticated(error: unknown): boolean {
  return error instanceof ApiError && error.status === 401
}

/** رفع ملف واحد. الملف لا يُحفظ في الجهاز ولا يُعاد إرساله آلياً. */
export function apiUpload<T>(path: string, file: File, signal?: AbortSignal): Promise<T> {
  const body = new FormData()
  body.append("file", file)
  return apiRequest<T>(path, { method: "POST", body, signal })
}

export function errorMessage(error: unknown): string | null {
  if (!error) return null
  if (error instanceof ApiError || error instanceof ConnectionLostError) return error.message
  return "تعذّر تنفيذ الطلب."
}

export function fieldErrors(error: unknown): Record<string, string[]> {
  return error instanceof ApiError ? error.fields : {}
}
