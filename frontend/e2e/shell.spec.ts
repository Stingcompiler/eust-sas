/**
 * الهيكل للوحة المفاتيح والهاتف (DESIGN_SYSTEM 6 و10، R67). يعمل بعد phase7 و phase8: القوائم فيها صفوف.
 */
import AxeBuilder from "@axe-core/playwright"
import { expect, test, type Browser, type Page } from "@playwright/test"

import { sessionFor } from "./helpers"

const PHONE = { width: 375, height: 812 }
const open = async (browser: Browser, username: string, path: string) => {
  const page = await (await sessionFor(browser, username)).newPage()
  await page.goto(path)
  await expect(page.locator("main h1")).toBeVisible()
  return page
}
const menu = (page: Page) => page.getByRole("dialog", { name: "القائمة" })
const crumbs = (page: Page) => page.getByRole("navigation", { name: "مسار الموقع" })

test("test_R67_list_rows_open_from_the_keyboard", async ({ browser }) => {
  const lists = [
    ["e2e_fm", "/payees/"],
    ["e2e_fm", "/payroll/employees/"],
    ["e2e_fm", "/custody/"],
    ["e2e_fm", "/deductions/"],
    ["e2e_dean", "/audit/"],
    ["e2e_sysadmin", "/admin/users/"],
  ] as const
  for (const [username, path] of lists) {
    const page = await open(browser, username, path)
    const row = page.locator("tr[aria-selected]").first()
    await expect(row).toHaveAttribute("aria-selected", "false")
    await row.getByRole("button").focus()
    await page.keyboard.press("Enter")
    await expect(row, path).toHaveAttribute("aria-selected", "true")
    await page.close()
  }
})

test("each page names its browser tab, also after moving inside the app", async ({ browser }) => {
  const page = await open(browser, "e2e_fm", "/vouchers/")
  await expect(page).toHaveTitle(/^(\(\d+\) )?السندات - ./)
  await page
    .getByRole("navigation", { name: "القائمة الرئيسية" })
    .getByRole("link", { name: "المستفيدون" })
    .click()
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("المستفيدون")
  await expect(page).toHaveTitle(/^(\(\d+\) )?المستفيدون - ./)
  // ما يكتبه الإطار بعد الانتقال لا يمحو العنوان.
  await page.waitForTimeout(500)
  await expect(page).toHaveTitle(/^(\(\d+\) )?المستفيدون - ./)
  await page.goto("/account/")
  await expect(page).toHaveTitle(/^(\(\d+\) )?حسابي - ./)
  await expect(crumbs(page)).toContainText("حسابي")
})

test("test_R67_first_tab_skips_the_menu", async ({ browser }) => {
  const page = await open(browser, "e2e_dean", "/vouchers/")
  await page.keyboard.press("Tab")
  const skip = page.getByRole("link", { name: "انتقل إلى المحتوى" })
  await expect(skip).toBeFocused()
  await expect(skip).toBeInViewport()
  await page.keyboard.press("Enter")
  await expect(page.locator("main")).toBeFocused()
  await page.keyboard.press("Tab")
  expect(await page.evaluate(() => document.activeElement!.closest("main") !== null)).toBe(true)
})

test("the open item of a long menu is in view", async ({ browser }) => {
  const page = await open(browser, "e2e_fm", "/closing/")
  await expect(
    page.getByRole("navigation", { name: "القائمة الرئيسية" }).locator("[aria-current=page]")
  ).toBeInViewport({ ratio: 1 })
})

test("test_R67_phone_menu_is_a_dialog", async ({ browser }) => {
  const page = await open(browser, "e2e_fm", "/payees/")
  await page.setViewportSize(PHONE)
  const button = page.getByRole("button", { name: "فتح القائمة" })
  expect((await button.boundingBox())!.width).toBeGreaterThanOrEqual(40)
  await expect(crumbs(page).getByText("المستفيدون")).toBeInViewport({ ratio: 1 })

  await button.click()
  await expect(menu(page)).toBeVisible()
  for (let i = 0; i < 45; i++) {
    await page.keyboard.press("Tab")
    expect(
      await page.evaluate(() => document.activeElement!.closest("[role=dialog]") !== null)
    ).toBe(true)
  }
  for (const mode of ["light", "dark"]) {
    await page.evaluate((m) => document.documentElement.setAttribute("data-theme", m), mode)
    await page.waitForTimeout(300)
    const result = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa"]).analyze()
    expect(result.violations.map((v) => `${mode} ${v.id}`)).toEqual([])
    await page.screenshot({ path: `test-results/shell-phone-menu-${mode}.png` })
  }
  await page.keyboard.press("Escape")
  await expect(menu(page)).toBeHidden()
  await expect(button).toBeFocused()

  await button.click()
  await menu(page).getByRole("link", { name: "السندات", exact: true }).click()
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("السندات")
  await expect(menu(page)).toBeHidden()

  // نافذة وُسّعت والدرج مفتوح لا تبقى معطَّلة.
  await button.click()
  await page.setViewportSize({ width: 1440, height: 900 })
  await expect(menu(page)).toHaveCount(0)
  await page.getByRole("link", { name: "المستفيدون" }).click()
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("المستفيدون")
})
