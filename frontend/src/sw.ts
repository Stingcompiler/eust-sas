/// <reference lib="webworker" />
/**
 * عامل الخدمة (ARCHITECTURE 12.3، R67، R68).
 *
 * يخزّن ملفات الواجهة وحدها: صفحات out/ ونصوصها وأنماطها وخطوطها وأيقوناتها، والقائمة يولّدها
 * `serwist build` من مجلد out/ كله. لا تخزين وقت التشغيل، فلا يمر به /api/ ولا /files/ ولا
 * طلب غير GET: تلك تذهب إلى الشبكة مباشرة ولا تُحفظ.
 *
 * - التنقل يُخدم من المخزَّن مع تجاهل نص الاستعلام كله، فيفتح أي مسار في الواجهة بلا اتصال.
 * - مسار غير معروف: صفحة 404 المخزّنة.
 * - إشعارات الجهاز (السؤال 263): يعرض النص الذي وصل ويفتح شاشته. لا يسأل الخادم ولا يحفظ شيئاً.
 * - لا skipWaiting عند التنصيب: النسخة الجديدة تنتظر رسالة SKIP_WAITING من الواجهة (R70).
 */
import type { PrecacheEntry, SerwistGlobalConfig } from "serwist"
import { Serwist } from "serwist"

declare global {
  interface WorkerGlobalScope extends SerwistGlobalConfig {
    __SW_MANIFEST: (PrecacheEntry | string)[] | undefined
  }
}

declare const self: ServiceWorkerGlobalScope

/** ومعها ملف التعريف وأيقوناته: يعطيها الخادم من شعار المؤسسة، فلا نسخة لها هنا (السؤال 273). */
const NEVER_CACHED = [/^\/api\//, /^\/files\//, /^\/manifest\.webmanifest$/, /^\/icons\/.*\.png$/]

const serwist = new Serwist({
  precacheEntries: (self.__SW_MANIFEST ?? []).filter((entry) => {
    const url = typeof entry === "string" ? entry : entry.url
    const path = new URL(url, self.location.origin).pathname
    return !NEVER_CACHED.some((pattern) => pattern.test(path))
  }),
  precacheOptions: {
    cleanupOutdatedCaches: true,
    ignoreURLParametersMatching: [/.*/],
    directoryIndex: "index.html",
    cleanURLs: true,
    navigateFallback: "/404.html",
    navigateFallbackDenylist: NEVER_CACHED,
  },
  skipWaiting: false,
  clientsClaim: false,
  navigationPreload: false,
  disableDevLogs: true,
})

self.addEventListener("message", (event) => {
  if (event.data && (event.data as { type?: string }).type === "SKIP_WAITING") {
    void self.skipWaiting()
  }
})

type Alert = { text?: string; link?: string }

function readAlert(data: PushMessageData | null): Alert {
  try {
    return (data?.json() ?? {}) as Alert
  } catch {
    return {}
  }
}

self.addEventListener("push", (event) => {
  const { text, link = "/" } = readAlert(event.data)
  event.waitUntil(
    self.registration.showNotification(text ?? "لديك إشعار جديد.", {
      lang: "ar",
      dir: "rtl",
      icon: "/icons/icon-192.png",
      // تنبيه ثانٍ للشاشة نفسها يحل محل الأول ولا يتكدّس فوقه.
      tag: link,
      renotify: true,
      data: link,
    } as NotificationOptions)
  )
})

self.addEventListener("notificationclick", (event) => {
  event.notification.close()
  const wanted = new URL(String(event.notification.data ?? "/"), self.location.origin)
  const target = wanted.origin === self.location.origin ? wanted : new URL(self.location.origin)
  event.waitUntil(
    self.clients.matchAll({ type: "window", includeUncontrolled: true }).then((windows) => {
      // نافذة مفتوحة على شاشة أخرى قد يكون فيها نموذج لم يُحفظ، فلا تُنقل: تُفتح نافذة جديدة.
      const open = windows.find((client) => client.url === target.href)
      return open ? open.focus() : self.clients.openWindow(target.href)
    })
  )
})

serwist.addEventListeners()
