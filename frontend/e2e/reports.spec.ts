/**
 * اختبارات المرحلة 11 في المتصفح (WORK_ORDER 21): كل تقرير يُفتح ويُقرأ بالوضعين، التتبع من القائمة
 * إلى السند ومرفقه، التصدير والطباعة، حدود المشاهد، لوحة التحكم، وتاريخ التوقيع الورقي.
 */
import { expect, test, type Browser, type Page } from "@playwright/test"

import { lightToken, login, review, sessionFor } from "./helpers"
import {
  payAll,
  seedBankMonth,
  seedCustody,
  seedLateVoucher,
  seedLeases,
  seedRoute,
  seedVouchers,
} from "./seed"

const [FM, AUDITOR, TREASURER, VICE, DEAN] = [
  "e2e_fm",
  "e2e_auditor",
  "e2e_treasurer",
  "e2e_vice",
  "e2e_dean",
]
const PRINTS = "ورق طباعة للتقارير"

test.describe.configure({ timeout: 120_000 })
test.beforeAll(() => {
  seedRoute()
  seedCustody()
  seedLeases()
  seedBankMonth("5000000")
  payAll(seedVouchers([PRINTS], { signatures: 5 }))
})

const open = async (browser: Browser, username: string, path: string) => {
  const context = await sessionFor(browser, username)
  const page = await context.newPage()
  await page.goto(path)
  await expect(page.getByRole("heading", { level: 1 })).toBeVisible()
  return page
}
const settled = async (page: Page) => {
  await expect(page.locator("main [aria-busy=true]")).toHaveCount(0)
  await expect(page.locator("main").getByRole("alert")).toHaveCount(0)
}
/** لا عمود يخرج عن الورقة: المتصفح يقصه بلا تنبيه. العرض ما يبقى من A4 بعد هامشه. */
const fitsPaper = async (page: Page, name: string) => {
  const viewport = page.viewportSize() ?? { width: 1440, height: 900 }
  await page.emulateMedia({ media: "print" })
  const landscape = await page
    .locator("main article")
    .evaluate((article) => getComputedStyle(article).page === "report")
  const width = landscape ? 1016 : 687
  await page.setViewportSize({ width, height: viewport.height })
  const outside = await page.locator("main article *:visible").evaluateAll((found) =>
    found
      .filter((el) => !el.closest(".sr-only"))
      .map((el) => el.getBoundingClientRect())
      .filter((box) => box.left < -1 || box.right > document.documentElement.clientWidth + 1)
      .map((box) => Math.round(box.left))
  )
  expect(outside, `${name}: ما خرج عن الورقة`).toEqual([])
  await page.emulateMedia({ media: null })
  await page.setViewportSize(viewport)
}
const view = (report: string, query = "") => `/reports/view/?report=${report}${query}`

/** كل تقرير في القائمة بعنوانه، في ثلاث دفعات تُشغَّل معاً. */
const CATALOG: Record<string, [string, string][]> = {
  "statements and books": [
    ["income", "قائمة الإيرادات والمصروفات"],
    ["position", "قائمة المركز المالي"],
    ["cash", "قائمة المقبوضات والمدفوعات"],
    ["trial", "ميزان المراجعة"],
    ["journal", "دفتر اليومية"],
  ],
  "budget and treasury": [
    ["budget", "أداء الموازنة"],
    ["overruns", "تجاوزات بعد الصرف"],
    ["reserve", "مناقلات الاحتياط"],
    ["monthly", "المصروفات الشهرية"],
    ["custody", "كشف العهد وأعمارها"],
    ["bank", "مذكرة تسوية البنك"],
    ["currency", "خزينة العملة الأجنبية"],
  ],
  "people and records": [
    ["individuals", "المدفوعات للأفراد"],
    ["payroll", "كشف المرتبات"],
    ["insurance", "كشف التأمينات الاجتماعية"],
    ["deductions-due", "استقطاعات لم تُورَّد"],
    ["receivables", "الذمم المدينة والسلف"],
    ["leases", "الإيجارات"],
    ["assets", "سجل الأصول الثابتة"],
    ["stations", "السندات في المحطات"],
    ["late", "سندات الإدخال المتأخر"],
    ["audit", "سجل التدقيق"],
  ],
}

for (const [group, reports] of Object.entries(CATALOG)) {
  test(`every report opens and reads in both modes: ${group}`, async ({ browser }) => {
    const page = await open(browser, DEAN, "/reports/")
    for (const [key, title] of reports) {
      await page.goto("/reports/")
      await page.locator("main").getByRole("link", { name: title, exact: true }).click()
      await expect(page.getByRole("heading", { level: 1 })).toHaveText(title)
      await expect(page).toHaveURL(new RegExp(`report=${key}$`))
      await settled(page)
      await review(page, `phase11-${key}`)
      await fitsPaper(page, key)
    }
  })
}

test("test_drill_from_the_statement_to_the_voucher_and_its_attachment", async ({ browser }) => {
  const page = await open(browser, FM, view("income"))
  await review(page, "phase11-catalog-income")
  const main = page.locator("main")
  // من فصل الموازنة إلى بنده، ثم إلى قيوده، ثم السند ومرفقه.
  await main
    .getByRole("row", { name: /الأدوات المكتبية/ })
    .getByRole("link")
    .first()
    .click()
  await expect(page).toHaveURL(/report=(movement|statement)/)
  await settled(page)
  await review(page, "phase11-movement")
  await main
    .getByRole("row", { name: new RegExp(PRINTS) })
    .first()
    .getByRole("link")
    .last()
    .click()
  await expect(page).toHaveURL(/vouchers\/view|report=entry/)
  if (page.url().includes("report=entry")) {
    await settled(page)
    await main
      .getByRole("link", { name: /سند|صرف/ })
      .first()
      .click()
  }
  await expect(page).toHaveURL(/vouchers\/view/)
  await expect(page.getByRole("link", { name: "invoice.pdf" }).first()).toBeVisible()
  await page.goBack()
  await settled(page)
  await expect(page).toHaveURL(/reports\/view/)
})

test("filters live in the address and a bad range is corrected in place", async ({ browser }) => {
  const page = await open(browser, FM, view("trial"))
  await page.getByLabel("المستوى").selectOption("1")
  await expect(page).toHaveURL(/level=1/)
  await settled(page)
  const from = page.getByLabel("من تاريخ")
  const start = await from.inputValue()
  await from.fill("31/12/2099")
  await from.press("Enter")
  await expect(page.locator("main").getByRole("alert").first()).toBeVisible()
  await from.fill(start)
  await from.press("Enter")
  await settled(page)
  await expect(page.locator("main table").first()).toBeVisible()
})

test("the ledger opens one account and exports what it shows", async ({ browser }) => {
  const page = await open(browser, FM, "/ledger/")
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("كشف حساب")
  await expect(page.getByRole("button", { name: "طباعة" })).toBeDisabled()
  await page.getByLabel("الحساب").fill("11104")
  await expect(page.getByRole("listbox").getByRole("option").first()).toContainText("11104")
  await page.keyboard.press("Enter")
  await expect(page).toHaveURL(/account=\d+/)
  await expect(page.locator("main table")).toContainText(PRINTS)
  await review(page, "phase11-ledger")
  await fitsPaper(page, "ledger")
  const download = page.waitForEvent("download")
  await page.getByRole("link", { name: "تصدير Excel" }).click()
  expect((await download).suggestedFilename()).toMatch(/\.xlsx$/)
})

test("test_R67_a_report_prints_light_from_the_dark_mode", async ({ browser }) => {
  const page = await open(browser, FM, view("budget"))
  await settled(page)
  await page.evaluate(() => document.documentElement.setAttribute("data-theme", "dark"))
  await page.emulateMedia({ media: "print" })
  await expect(page.getByRole("navigation", { name: "القائمة الرئيسية" })).toBeHidden()
  await expect(page.getByRole("button", { name: "طباعة" })).toBeHidden()
  await expect(page.getByRole("group", { name: "خيارات التقرير" })).toBeHidden()
  await expect(page.locator("main article > div > header:visible")).toContainText("أداء الموازنة")
  const paper = await page.evaluate(() => {
    const table = document.querySelector("main table")!
    return {
      page: getComputedStyle(document.querySelector("main article")!).page,
      text: getComputedStyle(table).color,
      card: getComputedStyle(table.closest("section")!).backgroundColor,
      primary: getComputedStyle(document.documentElement)
        .getPropertyValue("--primary-strong")
        .trim()
        .toLowerCase(),
    }
  })
  expect(paper).toEqual({
    page: "report",
    text: "rgb(0, 0, 0)",
    card: "rgb(255, 255, 255)",
    primary: lightToken("--primary-strong").toLowerCase(),
  })
  await page.pdf({ path: "test-results/phase11-print.pdf", preferCSSPageSize: true })
  // أعرض تقرير: اثنا عشر شهراً بمجموعها.
  await page.goto(view("monthly"))
  await expect(page.locator("main table:visible").first()).toContainText("المجموع")
  await settled(page)
  await page.pdf({ path: "test-results/phase11-print-monthly.pdf", preferCSSPageSize: true })
})

test("test_R52_the_viewer_reads_totals_without_their_parts", async ({ page }) => {
  await login(page)
  await page.goto("/reports/")
  const main = page.locator("main")
  await expect(main.getByRole("link", { name: "قائمة المركز المالي" })).toBeVisible()
  for (const name of ["دفتر اليومية", "كشف المرتبات", "المدفوعات للأفراد", "سجل التدقيق"]) {
    await expect(main.getByRole("link", { name, exact: true })).toHaveCount(0)
  }
  await page.goto(view("position"))
  await settled(page)
  await expect(main.locator("table").first()).toBeVisible()
  // الرابط الوحيد يفتح قائمة إجمالية مثلها: لا كشف حساب ولا قيد ولا سند.
  const links = await main
    .locator("table a")
    .evaluateAll((found) => found.map((link) => new URL((link as HTMLAnchorElement).href).search))
  expect(links.filter((query) => !query.startsWith("?report=income&"))).toEqual([])
  await page.goto("/ledger/")
  await expect(page.getByText(/ليست لديك صلاحية/)).toBeVisible()
})

test("the dashboard shows each role its own figures", async ({ browser, page }) => {
  const fm = await open(browser, FM, "/")
  const tiles = fm.getByLabel("ملخص اليوم")
  for (const label of ["أرصدة البنوك والخزائن", "عهد لم تُسوَّ", "رصيد الاحتياط"]) {
    await expect(tiles.getByText(label, { exact: true })).toBeVisible()
  }
  await expect(fm.getByRole("heading", { name: "البنوك والخزائن" })).toBeVisible()
  await settled(fm)
  await review(fm, "phase11-dashboard-fm")
  const treasurer = await open(browser, TREASURER, "/")
  await settled(treasurer)
  await expect(treasurer.getByText("رصيد الاحتياط")).toHaveCount(0)
  await review(treasurer, "phase11-dashboard-treasurer")
  await login(page)
  await settled(page)
  await review(page, "phase11-dashboard-viewer")
})

test("a paper signature keeps the date written on the paper", async ({ browser }) => {
  const text = "صيانة صُرفت على الورق"
  const id = seedLateVoucher(text, "ورقي-31")
  const vice = await open(browser, VICE, "/inbox/")
  await expect(vice.getByLabel(new RegExp(`${text}: إدخال متأخر`))).toBeDisabled()
  await vice.goto(`/vouchers/view/?id=${id}`)
  await vice.getByRole("button", { name: "موافقة", exact: true }).click()
  const dialog = vice.getByRole("dialog")
  const confirm = dialog.getByRole("button", { name: "أوافق على السند" })
  await expect(confirm).toBeDisabled()
  const field = dialog.getByLabel("تاريخ التوقيع على الورق")
  await field.fill("31/12/2099")
  await confirm.click()
  await expect(dialog.getByText("التاريخ قادم.")).toBeVisible()
  const today = await vice.evaluate(async () => {
    const response = await fetch("/api/auth/me/")
    return ((await response.json()) as { today: string }).today.split("-").reverse().join("/")
  })
  await field.fill(today)
  await review(vice, "phase11-paper-signature")
  await confirm.click()
  await expect(dialog).toBeHidden()
  await expect(vice.getByText(/وُقّع على الورق في/)).toContainText(today)
  const auditor = await open(browser, AUDITOR, view("late"))
  await expect(auditor.locator("main table").first()).toContainText("ورقي-31")
  await settled(auditor)
  await review(auditor, "phase11-late-entry")
})
