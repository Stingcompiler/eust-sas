/**
 * تحديث الواجهة (ARCHITECTURE 12.5، R70).
 *
 * - كل رد يحمل X-Build-Id. إن خالف رقم هذه الواجهة يُطلب من المتصفح فحص عامل الخدمة.
 * - لا skipWaiting عند التنصيب. العامل المنتظر يُفعَّل في ثلاث حالات فقط:
 *   شاشة الدخول، الانتقال بين الشاشات بلا نموذج فيه تغيير، أو "تحديث الآن".
 * - نموذج فيه تغيير غير محفوظ لا يُقطع: `hasDirtyForm()`.
 */

export const CLIENT_BUILD_ID = process.env.NEXT_PUBLIC_BUILD_ID ?? "dev"

type Listener = () => void
const listeners = new Set<Listener>()
let waiting: ServiceWorker | null = null
let checking = false
const dirtyForms = new Set<string>()

function emit(): void {
  for (const listener of listeners) listener()
}

export function subscribeUpdate(listener: Listener): () => void {
  listeners.add(listener)
  return () => listeners.delete(listener)
}

export function updateAvailable(): boolean {
  return waiting !== null
}

export function setWaitingWorker(worker: ServiceWorker | null): void {
  waiting = worker
  emit()
}

/** النماذج تعلن تغييرها غير المحفوظ هنا. */
export function setFormDirty(formId: string, dirty: boolean): void {
  if (dirty) dirtyForms.add(formId)
  else dirtyForms.delete(formId)
}

export function hasDirtyForm(): boolean {
  return dirtyForms.size > 0
}

export function noteServerBuild(serverBuild: string | null): void {
  if (!serverBuild || serverBuild === CLIENT_BUILD_ID || checking) return
  if (typeof navigator === "undefined" || !("serviceWorker" in navigator)) return
  checking = true
  void navigator.serviceWorker
    .getRegistration("/")
    .then((registration) => registration?.update())
    .catch(() => undefined)
    .finally(() => {
      checking = false
    })
}

/**
 * يفعّل العامل المنتظر ثم يحمّل `target` تحميلاً كاملاً. يعيد false إن لم يكن تحديث، أو كان
 * في الشاشة نموذج فيه تغيير (إلا مع force عند شاشة الدخول حيث لا نموذج بيانات).
 */
export function activateUpdate(target?: string, options: { force?: boolean } = {}): boolean {
  if (!waiting) return false
  if (!options.force && hasDirtyForm()) return false
  const worker = waiting
  navigator.serviceWorker.addEventListener(
    "controllerchange",
    () => {
      if (target) window.location.assign(target)
      else window.location.reload()
    },
    { once: true }
  )
  worker.postMessage({ type: "SKIP_WAITING" })
  return true
}
