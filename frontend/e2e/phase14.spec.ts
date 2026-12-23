/**
 * اختبارات المرحلة 14 في المتصفح: شاشة النسخ الاحتياطي وتنبيه 48 ساعة، بأداة النسخ الفعلية
 * ومخزن داخل مجلد هذا التشغيل. وترويسات الأمان وعامل الخدمة كما يقدّمها nginx.
 */
import { expect, test } from "@playwright/test"

import { review, sessionFor } from "./helpers"
import { runPython } from "./seed"

const [SYSADMIN, FM] = ["e2e_sysadmin", "e2e_fm"]

/** العامل لا يعمل في الاختبارات: تُنفَّذ مهمة النسخ وحدها كما ينفّذها. */
const work = () =>
  runPython(`
from core import backup_service, jobs
from core.models import Job, JobStatus
for job in Job.objects.filter(kind=backup_service.JOB, status=JobStatus.QUEUED):
    job.attempts = 1
    job.save()
    jobs.execute(job)
`)

const lastSuccess = (hours: number) =>
  runPython(`
from datetime import timedelta
from core import time
from core.models import BackupRun, BackupStatus
at = time.now() - timedelta(hours=${hours})
BackupRun.objects.create(status=BackupStatus.DONE, taken_at=at, finished_at=at, external_at=at,
    database_bytes=5_000_000, files_count=12)
BackupRun.objects.create(status=BackupStatus.FAILED, taken_at=None, finished_at=time.now(),
    error="تعذر نسخ قاعدة البيانات. تحقق من مساحة القرص.")
`)

test("test_backup_alert_after_48_hours_then_a_real_backup_clears_it", async ({ browser }) => {
  test.setTimeout(120_000)
  lastSuccess(49)
  const context = await sessionFor(browser, SYSADMIN)
  const page = await context.newPage()
  await page.goto("/")
  await expect(page.getByText("لا نسخة ناجحة منذ أكثر من 48 ساعة")).toBeVisible()
  await review(page, "phase14-dashboard-alert")
  await page
    .getByRole("main")
    .getByRole("link", { name: /النسخ الاحتياطي/ })
    .first()
    .click()

  await expect(page.getByRole("heading", { name: "النسخ الاحتياطي", level: 1 })).toBeVisible()
  await expect(page.getByRole("alert").filter({ hasText: "48 ساعة" })).toBeVisible()
  await expect(page.getByRole("row").filter({ hasText: "فشلت" })).toContainText("مساحة القرص")
  await review(page, "phase14-backups-overdue")

  await page.getByRole("button", { name: "خذ نسخة الآن" }).click()
  await expect(page.getByRole("button", { name: "نسخة قيد التنفيذ" })).toBeDisabled()
  work()
  // الشاشة تعرف وحدها أن النسخة انتهت.
  await expect(page.getByRole("button", { name: "خذ نسخة الآن" })).toBeEnabled({ timeout: 15_000 })
  const row = page.getByRole("row").nth(1)
  await expect(row).toContainText("ناجحة")
  await expect(row).toContainText("مدير النظام")
  await expect(page.getByText("48 ساعة")).toHaveCount(0)
  await review(page, "phase14-backups")

  await page.goto("/")
  await expect(page.getByRole("heading", { name: "لوحة التحكم" })).toBeVisible()
  await expect(page.locator("main [aria-busy=true]")).toHaveCount(0)
  await expect(page.getByRole("main").getByText("النسخ الاحتياطي")).toHaveCount(0)
  // بطاقات الحالة تبقى حين لا تنبيه: النسخة التي أُخذت الآن ظاهرة على الخادم وخارجه.
  const health = page.getByRole("listitem").filter({ hasText: "آخر نسخة" })
  await expect(health).toHaveCount(2)
  await expect(page.getByRole("heading", { name: "المستخدمون والأدوار" })).toBeVisible()
  await review(page, "phase14-admin-dashboard")
  await context.close()
})

test("test_backups_are_for_the_system_admin_only", async ({ browser }) => {
  const context = await sessionFor(browser, FM)
  const page = await context.newPage()
  await page.goto("/")
  const nav = page.getByRole("navigation", { name: "القائمة الرئيسية" })
  await expect(nav).toBeVisible()
  await expect(nav.getByText("النسخ الاحتياطي")).toHaveCount(0)
  expect((await page.request.get("/api/admin/backups/")).status()).toBe(403)
  await context.close()
})

test("test_security_headers_on_every_kind_of_response", async ({ request }) => {
  const kinds = {
    page: "/login/",
    api: "/api/healthz/",
    file: "/files/1/",
    worker: "/sw.js",
    manifest: "/manifest.webmanifest",
    missing: "/no-such-page/",
  }
  for (const [kind, path] of Object.entries(kinds)) {
    const headers = (await request.get(path)).headers()
    expect(headers["strict-transport-security"], kind).toContain("max-age=31536000")
    expect(headers["x-frame-options"], kind).toBe("DENY")
    expect(headers["x-content-type-options"], kind).toBe("nosniff")
    expect(headers["referrer-policy"], kind).toBe("same-origin")
    const policy = headers["content-security-policy"] ?? ""
    expect(policy, kind).toContain("frame-ancestors 'none'")
    expect(policy, kind).toContain("default-src 'self'")
    expect(policy, kind).not.toMatch(/script-src[^;]*'unsafe/)
    expect(headers["server"] ?? "", kind).not.toMatch(/\d/)
  }
  for (const path of [kinds.api, kinds.file])
    expect((await request.get(path)).headers()["cache-control"], path).toBe("no-store")
  // عامل الخدمة: لا تخزين ولا رد مشروط، فلا يفوت متصفحاً تحديث (R70).
  const worker = await request.get(kinds.worker)
  expect(worker.headers()["cache-control"]).toBe("no-cache")
  expect(worker.headers()["etag"]).toBeUndefined()
  expect(worker.headers()["last-modified"]).toBeUndefined()
})
