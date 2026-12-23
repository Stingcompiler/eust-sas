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

const NEVER_CACHED = [/^\/api\//, /^\/files\//]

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

serwist.addEventListeners()
