/**
 * التحديث ببناءين مختلفي BUILD_ID (R70، TOOLING 3.4): العامل الجديد ينتظر ولا يقطع الشاشة،
 * ويُفعَّل عند شاشة الدخول.
 */
import { renameSync, symlinkSync } from "node:fs"

import { expect, test, type Page } from "@playwright/test"

import { login, sessionFor } from "./helpers"

const link = process.env.E2E_WWW_LINK
const buildA = process.env.E2E_BUILD_A
const buildB = process.env.E2E_BUILD_B

function serve(target: string) {
  const temp = `${link}.next`
  symlinkSync(target, temp)
  renameSync(temp, link!)
}

const buildId = (page: Page) => page.locator('meta[name="build-id"]').getAttribute("content")

test.describe("التحديث", () => {
  test.skip(!link || !buildA || !buildB, "يحتاج بناءين من scripts/e2e.sh")
  test.afterEach(() => serve(buildA!))

  test("test_R70_new_worker_waits_then_activates_at_login", async ({ page }) => {
    await login(page)
    await page.evaluate(() => navigator.serviceWorker.ready)
    await page.reload()
    await expect
      .poll(() => page.evaluate(() => Boolean(navigator.serviceWorker.controller)))
      .toBe(true)
    const before = await buildId(page)

    serve(buildB!)
    await page.evaluate(async () => {
      const registration = await navigator.serviceWorker.getRegistration("/")
      await registration?.update()
    })
    await expect
      .poll(() =>
        page.evaluate(async () =>
          Boolean((await navigator.serviceWorker.getRegistration("/"))?.waiting)
        )
      )
      .toBe(true)

    // العامل ينتظر: الصفحة المفتوحة لا تُقطع، ويظهر تنبيه التحديث.
    await expect(page.getByText("صدرت نسخة جديدة من النظام.")).toBeVisible()
    expect(await buildId(page)).toBe(before)

    // شاشة الدخول تفعّله دون سؤال.
    await page.goto("/login/")
    await expect.poll(() => buildId(page), { timeout: 15_000 }).not.toBe(before)
    await expect(page.getByRole("button", { name: "دخول" })).toBeVisible()
  })

  test("test_R70_unsaved_voucher_blocks_activation_until_it_is_saved", async ({ browser }) => {
    const context = await sessionFor(browser, "e2e_clerk")
    const page = await context.newPage()
    await page.goto("/vouchers/edit/?type=PAYMENT")
    await page.evaluate(() => navigator.serviceWorker.ready)
    await page.reload()
    await expect
      .poll(() => page.evaluate(() => Boolean(navigator.serviceWorker.controller)))
      .toBe(true)
    const before = await buildId(page)
    // بيان أقصر من أن يُحفظ: يبقى التغيير غير محفوظ مهما طال الانتظار.
    await page.getByLabel("البيان").fill("قلم")
    let loads = 0
    page.on("load", () => (loads += 1))

    serve(buildB!)
    await page.evaluate(async () => {
      await (await navigator.serviceWorker.getRegistration("/"))?.update()
    })
    await expect(page.getByText("صدرت نسخة جديدة من النظام.")).toBeVisible()
    await page.getByRole("button", { name: "تحديث الآن" }).click()
    await expect(page.getByText("في النموذج تغيير لم يُحفظ. احفظ المسودة ثم حدّث.")).toBeVisible()
    await expect(page.getByLabel("البيان")).toHaveValue("قلم")
    expect(await buildId(page)).toBe(before)
    expect(loads).toBe(0)

    // بعد الحفظ يُفعَّل بطلب المستخدم، والمسودة في الخادم.
    await page.getByLabel("البيان").fill("أقلام للمكتبة")
    await page.getByLabel("البيان").blur()
    await expect(page.getByText("المسودة محفوظة في الخادم.")).toBeVisible()
    await page.getByRole("button", { name: "تحديث الآن" }).click()
    await expect.poll(() => buildId(page), { timeout: 15_000 }).not.toBe(before)
    await expect(page.getByLabel("البيان")).toHaveValue("أقلام للمكتبة")
    await context.close()
  })
})
