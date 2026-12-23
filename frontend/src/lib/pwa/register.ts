/**
 * تسجيل عامل الخدمة (ARCHITECTURE 12.3): بعد تحميل الصفحة، بالنطاق `/` و`updateViaCache: 'none'`.
 * في `next dev` لا يُسجَّل.
 */

import { setWaitingWorker } from "@/lib/pwa/update"

function track(registration: ServiceWorkerRegistration): void {
  if (registration.waiting && navigator.serviceWorker.controller) {
    setWaitingWorker(registration.waiting)
  }
  registration.addEventListener("updatefound", () => {
    const installing = registration.installing
    if (!installing) return
    installing.addEventListener("statechange", () => {
      // أول تنصيب لا ينتظر شيئاً. التحديث ينتظر حتى يُفعَّل بإحدى الحالات الثلاث.
      if (installing.state === "installed" && navigator.serviceWorker.controller) {
        setWaitingWorker(registration.waiting ?? installing)
      }
    })
  })
}

export function registerServiceWorker(): void {
  if (process.env.NODE_ENV !== "production") return
  if (typeof window === "undefined" || !("serviceWorker" in navigator)) return
  const start = () => {
    navigator.serviceWorker
      .register("/sw.js", { scope: "/", updateViaCache: "none" })
      .then(track)
      .catch(() => undefined)
  }
  if (document.readyState === "complete") start()
  else window.addEventListener("load", start, { once: true })
}
