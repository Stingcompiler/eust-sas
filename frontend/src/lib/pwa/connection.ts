/**
 * حالة الاتصال بالخادم (ARCHITECTURE 12.4، R69).
 *
 * - الانقطاع: خطأ شبكة أو انتهاء مهلة في أي طلب إلى /api/. أي رد HTTP، ولو خطأ، يعني أن الاتصال قائم.
 *   `navigator.onLine` لا يُعتمد عليه.
 * - أثناءه: سؤال /api/auth/me/ كل 10 ثوانٍ، بترويسة لا تمدّ الجلسة.
 * - عند العودة: `recovering` حتى تُعاد قراءة بيانات الشاشة، ثم `online`. الأزرار تبقى معطَّلة حتى `online`.
 * - لا طابور ولا إعادة إرسال: هذا الملف لا يعرف طلبات الكتابة أصلاً.
 */

export type ConnectionState = "online" | "offline" | "recovering"

type Listener = () => void

const PROBE_INTERVAL_MS = 10_000

let state: ConnectionState = "online"
const listeners = new Set<Listener>()
let probeTimer: ReturnType<typeof setInterval> | null = null
let onRecover: (() => Promise<unknown>) | null = null

function emit(): void {
  for (const listener of listeners) listener()
}

function setState(next: ConnectionState): void {
  if (state === next) return
  state = next
  emit()
}

export function getConnectionState(): ConnectionState {
  return state
}

export function subscribeConnection(listener: Listener): () => void {
  listeners.add(listener)
  return () => listeners.delete(listener)
}

/** تُسجّل ما يُعاد قراءته عند عودة الاتصال (مكتبة الاستعلامات). */
export function setRecoveryHandler(handler: () => Promise<unknown>): void {
  onRecover = handler
}

async function probe(): Promise<void> {
  try {
    await fetch("/api/auth/me/", {
      credentials: "same-origin",
      cache: "no-store",
      headers: { "X-Activity": "passive", Accept: "application/json" },
    })
  } catch {
    return
  }
  // أي رد HTTP يعني أن الخادم يجيب.
  await markReachable()
}

function startProbing(): void {
  if (probeTimer !== null) return
  probeTimer = setInterval(() => void probe(), PROBE_INTERVAL_MS)
}

function stopProbing(): void {
  if (probeTimer === null) return
  clearInterval(probeTimer)
  probeTimer = null
}

export function markUnreachable(): void {
  if (state === "offline") return
  setState("offline")
  startProbing()
}

export async function markReachable(): Promise<void> {
  if (state === "online") return
  if (state === "recovering") return
  stopProbing()
  setState("recovering")
  try {
    if (onRecover) await onRecover()
  } finally {
    // إن فشلت إعادة القراءة بخطأ شبكة يكون markUnreachable قد أعاد الحالة إلى offline.
    if (getConnectionState() === "recovering") setState("online")
  }
}

/** يدوياً: زر "إعادة المحاولة". */
export function retryNow(): void {
  void probe()
}

/** للاختبارات فقط. */
export function resetConnectionForTests(): void {
  stopProbing()
  state = "online"
  onRecover = null
  emit()
}
