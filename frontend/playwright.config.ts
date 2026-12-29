import { defineConfig, devices } from "@playwright/test"

/**
 * اختبارات الواجهة على ناتج البناء الحقيقي خلف nginx (scripts/e2e.sh يشغّل الخدمات).
 * عامل واحد: الحسابات مشتركة وبعض الاختبارات تبدّل تفضيل الوضع في الحساب.
 */
export default defineConfig({
  testDir: "e2e",
  fullyParallel: false,
  workers: 1,
  retries: 0,
  // مهلة الاختبار كله: اختبارات تصوير الشاشات تأخذ نحو 25 ثانية وثلاث مجموعات تعمل معاً. مهلة كل فحص كما هي.
  timeout: 90_000,
  reporter: [["list"]],
  globalSetup: "./e2e/global-setup.ts",
  use: {
    baseURL: process.env.E2E_BASE_URL ?? "http://localhost:8080",
    locale: "ar-SD",
    timezoneId: "Africa/Khartoum",
    serviceWorkers: "allow",
    trace: "retain-on-failure",
  },
  projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"], viewport: { width: 1440, height: 900 } } }],
})
