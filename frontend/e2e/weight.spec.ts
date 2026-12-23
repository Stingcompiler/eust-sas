/** وزن الخط لصاحب الحساب وحده (السؤال 265)، على جهاز يتناوب عليه مستخدمان. */
import { expect, test, type Page } from "@playwright/test"

import { login, review, sessionFor, VIEWER } from "./helpers"

const CLERK = "e2e_clerk"
const FM = "e2e_fm"

test.describe.configure({ mode: "serial" })

const bodyWeight = (page: Page) => page.evaluate(() => getComputedStyle(document.body).fontWeight)
const option = (page: Page, name: string) => page.getByRole("radio", { name, exact: true })

async function logout(page: Page) {
  await page.getByRole("button", { name: "تسجيل الخروج" }).click()
  await expect(page).toHaveURL(/\/login\/$/)
  await expect(page.getByLabel("اسم المستخدم")).toBeVisible()
}

async function choose(page: Page, name: string) {
  const saved = page.waitForResponse((r) => r.url().includes("/api/auth/me/preferences/"))
  await option(page, name).click()
  expect((await saved).ok()).toBe(true)
  await expect(option(page, name)).toBeChecked()
}

test("one user's font weight never reaches another user of the same computer", async ({
  browser,
}) => {
  const shared = await sessionFor(browser, CLERK)
  const page = await shared.newPage()
  await page.goto("/account/")
  await expect(option(page, "عادي")).toBeChecked()
  expect(await bodyWeight(page)).toBe("400")

  await choose(page, "عريض")
  expect(await bodyWeight(page)).toBe("600")
  // يبقى بعد إعادة التحميل، ولا يُكتب في الجهاز (R68).
  await page.reload()
  await expect(option(page, "عريض")).toBeChecked()
  expect(await bodyWeight(page)).toBe("600")
  expect(await page.evaluate(() => Object.keys(localStorage))).toEqual(["ui-theme"])
  // الورقة واحدة لكل المستخدمين.
  await page.emulateMedia({ media: "print" })
  expect(await bodyWeight(page)).toBe("400")
  await page.emulateMedia({ media: null })

  // يتبع صاحبه إلى جهاز آخر.
  const second = await sessionFor(browser, CLERK)
  const elsewhere = await second.newPage()
  await elsewhere.goto("/account/")
  await expect(option(elsewhere, "عريض")).toBeChecked()
  expect(await bodyWeight(elsewhere)).toBe("600")
  await second.close()

  // يخرج، ويدخل زميله من الجهاز نفسه: لا شيء من اختيار الأول، لا في شاشة الدخول ولا بعدها.
  await logout(page)
  expect(await bodyWeight(page)).toBe("400")
  await login(page, VIEWER)
  expect(await bodyWeight(page)).toBe("400")
  await page.goto("/account/")
  await expect(option(page, "عادي")).toBeChecked()
  await choose(page, "متوسط")
  expect(await bodyWeight(page)).toBe("500")
  await choose(page, "عادي")
  expect(await bodyWeight(page)).toBe("400")
  await shared.close()
})

test("a weight that was not saved returns to what it was", async ({ browser }) => {
  const context = await browser.newContext()
  const page = await context.newPage()
  await login(page, VIEWER)
  await page.goto("/account/")
  await page.route("**/api/auth/me/preferences/", (route) => route.abort())
  await option(page, "عريض").click()
  await expect(option(page, "عادي")).toBeChecked()
  await expect.poll(() => bodyWeight(page)).toBe("400")
  await context.close()
})

test("test_R66_R67_screens_at_the_heaviest_weight", async ({ browser }) => {
  const context = await sessionFor(browser, FM)
  const page = await context.newPage()
  await page.goto("/account/")
  await choose(page, "عريض")
  for (const [path, name] of [
    ["/account/", "weight-account"],
    ["/", "weight-dashboard"],
    ["/budget/", "weight-budget"],
    ["/accounts/", "weight-accounts"],
  ] as const) {
    await page.goto(path)
    await expect(page.getByRole("heading", { level: 1 })).toBeVisible()
    expect(await bodyWeight(page)).toBe("600")
    await review(page, name)
  }
  await page.setViewportSize({ width: 390, height: 844 })
  await page.goto("/account/")
  await expect(option(page, "عريض")).toBeChecked()
  await page.screenshot({ path: "test-results/weight-phone.png", fullPage: true })
  await choose(page, "عادي")
  await context.close()
})
