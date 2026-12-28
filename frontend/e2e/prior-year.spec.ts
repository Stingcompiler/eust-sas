/**
 * المرحلة 13 في المتصفح (WORK_ORDER 21): ملف سنة سابقة من الرفع إلى النشر ثم السحب والدفاتر كما هي
 * (R50)، ومستند يُقرأ فيقترح ولا يكتب (R16).
 *
 * بعد ملفات المراحل ترتيباً: يحتاج حساباتها. وينتهي بسحب ما نشره وإعادة القراءة إلى اليدوي.
 */
import { expect, test, type Browser, type Locator, type Page } from "@playwright/test"

import { PDF_FILE, review, sessionFor } from "./helpers"
import { runPython, seedRoute } from "./seed"
import { ledgerMark, readQueued, seedPrior } from "./seed-prior"

const [ADMIN, FM, CLERK] = ["e2e_sysadmin", "e2e_fm", "e2e_clerk"]
const XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

let prior: ReturnType<typeof seedPrior>
let batch: string

test.describe.configure({ mode: "serial", timeout: 90_000 })
test.beforeAll(() => {
  seedRoute()
  prior = seedPrior()
})
test.afterAll(() => {
  runPython(`
from core.models import OrgSettings
OrgSettings.objects.update(ocr_provider="")
`)
})

const dialog = (page: Page) => page.getByRole("dialog")
const button = (scope: Page | Locator, name: string) =>
  scope.getByRole("button", { name, exact: true })
const open = async (browser: Browser, username: string, path: string) => {
  const context = await sessionFor(browser, username)
  const page = await context.newPage()
  await page.goto(path)
  await expect(page.getByRole("heading", { level: 1 })).toBeVisible()
  return page
}
const table = (page: Page, name: string) => page.getByRole("table", { name })
const row = (page: Page, name: string, text: string) =>
  table(page, name).getByRole("row").filter({ hasText: text })
/** عنوان العمود، والمبلغ الذي تحته في صف. */
const PRIOR_COLUMN = /سنة سابقة \(تاريخي\)/

test("a_past_year_file_is_previewed_then_parsed", async ({ browser }) => {
  const page = await open(browser, CLERK, "/")
  await page
    .getByRole("navigation", { name: "القائمة الرئيسية" })
    .getByRole("link", { name: "البيانات التاريخية" })
    .click()
  await page
    .getByLabel("رفع ملف Excel")
    .setInputFiles({ name: `مصروفات ${prior.year}.xlsx`, mimeType: XLSX, buffer: prior.file })
  await expect(page).toHaveURL(/\/history\/batch\/\?id=\d+/)
  batch = page.url()

  // المعاينة تقترح الأعمدة، والورقة التي لا جدول فيها لا تُختار.
  await expect(page.getByRole("heading", { name: "مارس" })).toBeVisible()
  const chosen = page.getByRole("checkbox", { name: "تُقرأ هذه الورقة" })
  await expect(chosen).toHaveCount(3)
  expect(
    await chosen.evaluateAll((all) => all.map((el) => (el as HTMLInputElement).checked))
  ).toEqual([true, true, false])
  await expect(page.getByLabel("صف العناوين").first()).toHaveValue("2")
  await expect(page.getByRole("checkbox", { name: /أدوات مكتبية/ }).first()).toBeChecked()
  await review(page, "phase13-preview")

  // ورقة ناقصة تمنع التحليل بسببها.
  await page.getByLabel("عمود التاريخ").first().selectOption("")
  await expect(page.getByText("ورقة «مارس» لم تكتمل.")).toBeVisible()
  await expect(button(page, "تحليل الأوراق")).toBeDisabled()
  await page.getByLabel("عمود التاريخ").first().selectOption({ index: 2 })
  await button(page, "تحليل الأوراق").click()

  // تقرير التحليل: مجموع كل ورقة وفرقه عن المكتوب فيها، وما لم يُقرأ مبلغاً.
  const report = "ما قُرئ من كل ورقة"
  await expect(row(page, report, "مارس")).toContainText("5,650.50")
  await expect(row(page, report, "مارس")).toContainText("مطابق")
  await expect(row(page, report, "أبريل")).toContainText("500.00")
  await expect(row(page, report, "أبريل")).toContainText("600.00")
  await expect(row(page, report, "أبريل")).toContainText("100.00")
  // مجموع الأعمدة لا يحل محل الإجمالي المكتوب: يُذكر بمصدره وفرقه، ولا يُذكر لورقة لا فرق فيها.
  const columns = page.getByRole("listitem").filter({ hasText: "مجموع خلايا الأعمدة" })
  await expect(columns).toHaveCount(1)
  await expect(columns).toContainText("(الصف 4): 450.00")
  await expect(columns).toContainText("50.00")
  await page.getByText(/ورقة «أبريل»: خلايا لم تُقرأ/).click()
  await expect(page.getByText("كما سبق")).toBeVisible()
  await page.context().close()
})

test("the_review_maps_columns_and_settles_every_flag", async ({ browser }) => {
  const page = await open(browser, CLERK, batch)
  await expect(page.getByText(/تحتاج مراجعة قبل النشر/)).toBeVisible()
  const map = async (header: string, code: string) => {
    await page.getByLabel(`حساب العمود ${header}`).fill(code)
    await expect(page.getByRole("listbox").getByRole("option").first()).toContainText(code)
    await page.keyboard.press("Enter")
    await expect(page.getByLabel(`حساب العمود ${header}`)).toHaveValue(new RegExp(code))
    await expect(page.getByLabel(`حساب العمود ${header}`)).toBeEnabled()
  }
  await map("أدوات مكتبية", "51201")
  await review(page, "phase13-review")
  await map("صيانة المباني", "51202")
  await expect(page.getByText(/عمود بلا حساب ·/)).toHaveCount(0)

  // تاريخ مقلوب يُقبل بالجملة، وغيره حركة حركة.
  const swapped = page.getByRole("listitem").filter({ hasText: "تاريخ مقلوب صُحِّح" })
  await swapped.getByRole("button", { name: /^قبولها/ }).click()
  await button(dialog(page), "قبول الحركات").click()
  await expect(swapped).toHaveCount(0)

  const entries = "الحركات التاريخية"
  await row(page, entries, "أقفال")
    .getByRole("button", { name: /مراجعة/ })
    .click()
  await expect(dialog(page)).toContainText(`10//5/${prior.year}`)
  await expect(dialog(page)).toContainText("75.00")
  await review(page, "phase13-entry")
  await dialog(page).getByLabel("التاريخ").fill("10/05/1999")
  await button(dialog(page), "حفظ وقبول").click()
  await expect(dialog(page)).toContainText("التاريخ في سنة الدفعة")
  await dialog(page).getByLabel("التاريخ").fill(`10/03/${prior.year}`)
  await button(dialog(page), "حفظ وقبول").click()
  await expect(dialog(page)).toHaveCount(0)
  await expect(row(page, entries, "أقفال")).toHaveCount(0)

  await row(page, entries, "مفاتيح")
    .getByRole("button", { name: /مراجعة/ })
    .click()
  await dialog(page).getByLabel("الحالة بعد الحفظ").selectOption("SKIPPED")
  await button(dialog(page), "حفظ واستبعاد").click()
  await expect(dialog(page)).toHaveCount(0)

  await row(page, entries, "بلا بيان")
    .getByRole("button", { name: /مراجعة/ })
    .click()
  await dialog(page).getByLabel("البيان").fill("أقلام")
  await button(dialog(page), "حفظ وقبول").click()
  await expect(page.getByText("رُوجعت الحركات كلها.", { exact: true })).toBeVisible()

  // من يراجع لا ينشر.
  await button(page, "التالي").click()
  await expect(page.getByText("رُوجعت الحركات كلها. ينشرها المدير المالي.")).toBeVisible()
  await expect(button(page, "نشر")).toHaveCount(0)
  await page.context().close()
})

test("test_R50_published_history_shows_in_the_comparison_and_leaves_the_books_alone", async ({
  browser,
}) => {
  const before = ledgerMark()
  const year = prior.year + 1
  const report = `/budget/report/?year=${year}`
  const page = await open(browser, FM, report)
  await expect(table(page, "أداء الموازنة بالفصول")).toBeVisible()
  await expect(page.getByRole("columnheader", { name: PRIOR_COLUMN })).toHaveCount(0)

  await page.goto(batch)
  await expect(page.getByText("6,125.50")).toBeVisible()
  await review(page, "phase13-publish")
  await button(page, "نشر").click()
  await expect(dialog(page)).toContainText("الدفاتر لا تتغير")
  await button(dialog(page), "نشر الدفعة").click()
  await expect(button(page, "سحب")).toBeVisible()

  // السنة كلها، فلا يتغير الناتج بيوم التشغيل.
  await page.goto(report)
  await page.getByLabel("المدى").selectOption("range")
  await page.getByLabel("من تاريخ").fill(`01/01/${year}`)
  await page.getByLabel("إلى تاريخ").fill(`31/12/${year}`)
  await expect(page.getByRole("columnheader", { name: PRIOR_COLUMN }).first()).toContainText(
    String(prior.year)
  )
  const total = row(page, "أداء الموازنة بالفصول", "الإجمالي العام")
  await expect(total.getByRole("cell").last()).toHaveText("6,125.50")
  await expect(page.getByText(/من بيانات مستوردة، لا من الدفاتر/)).toBeVisible()
  await review(page, "phase13-comparison")
  await page.goto(`/budget/?year=${year}`)
  await expect(page.getByRole("columnheader", { name: PRIOR_COLUMN }).first()).toBeVisible()
  await review(page, "phase13-budget")

  await page.goto(batch)
  await button(page, "سحب").click()
  await button(dialog(page), "سحب الدفعة").click()
  await expect(button(page, "نشر")).toBeVisible()
  await page.goto("/history/")
  await expect(row(page, "دفعات البيانات التاريخية", "مسحوب")).toBeVisible()
  await review(page, "phase13-batches")
  await page.goto(report)
  await expect(table(page, "أداء الموازنة بالفصول")).toBeVisible()
  await expect(page.getByRole("columnheader", { name: PRIOR_COLUMN })).toHaveCount(0)
  expect(ledgerMark()).toBe(before)
  await page.context().close()
})

test("the_reading_service_is_chosen_in_settings", async ({ browser }) => {
  const page = await open(browser, ADMIN, "/admin/settings/")
  const choice = page.getByLabel("طريقة القراءة")
  await expect(choice).toHaveValue("")
  await choice.selectOption("vision_api")
  await expect(page.getByText(/تُرسل إلى خدمة خارج خادم المؤسسة/)).toBeVisible()
  await button(page, "حفظ طريقة القراءة").click()
  await expect(page.getByText("حُفظت طريقة القراءة.")).toBeVisible()
  await expect(page.getByText("المستعمل الآن: خدمة سحابية")).toBeVisible()
  await review(page, "phase13-settings")
  await page.context().close()
})

test("test_R16_a_scan_fills_nothing_until_each_field_is_used", async ({ browser }) => {
  const page = await open(browser, CLERK, "/vouchers/edit/?type=PAYMENT")
  // فاتورة مرسومة هنا: صورة حقيقية بلا بيانات حقيقية.
  const paper = await page.context().newPage()
  await paper.setViewportSize({ width: 600, height: 360 })
  await paper.setContent(
    `<div dir="rtl" style="font:22px sans-serif;padding:32px;background:white">
      <h2>مكتبة الاختبار</h2><p>فاتورة رقم 77</p><p>أوراق طباعة</p><p>الإجمالي 1,250.50</p></div>`
  )
  const image = { name: "فاتورة.png", mimeType: "image/png", buffer: await paper.screenshot() }
  await paper.close()

  const description = page.getByLabel("البيان", { exact: true })
  const amount = page.getByLabel("الإجمالي، السطر 1")
  await page.getByLabel("قراءة مستند").setInputFiles(image)
  await expect(page.getByText(/^يُقرأ المستند/)).toBeVisible()
  await expect(page.getByRole("img", { name: /المستند فاتورة/ })).toBeVisible()
  readQueued({
    amount: ["1,250.5", "0.60"],
    party: ["مكتبة الاختبار", "0.95"],
    description: ["أوراق طباعة", "0.90"],
    doc_no: ["77", "0.99"],
  })
  const found = page.getByRole("list", { name: "ما قُرئ من المستند" })
  await expect(found.getByRole("listitem")).toHaveCount(4)
  await expect(description).toHaveValue("")
  await expect(amount).toHaveValue("")
  // ما ثقته منخفضة معلَّم بنصه لا بلونه وحده.
  await expect(found.getByText(/غير واضح، راجعه/)).toHaveCount(1)
  await expect(found.getByRole("listitem").filter({ hasText: "المبلغ" })).toContainText("غير واضح")
  await review(page, "phase13-scan")

  await button(found, "استعمال البيان").click()
  await expect(description).toHaveValue("أوراق طباعة")
  await expect(amount).toHaveValue("")
  await button(found, "استعمال المبلغ").click()
  await expect(amount).toHaveValue("1,250.50")
  await button(found, "استعمال رقم المستند").click()
  await expect(page.getByLabel("مرجع المستند (اختياري)")).toHaveValue("77")
  await button(found, "استعمال الجهة").click()
  await page.getByLabel("الحساب، السطر 1").fill("51201")
  await expect(page.getByRole("listbox").getByRole("option").first()).toContainText("51201")
  await page.keyboard.press("Enter")
  await page.getByRole("button", { name: /^حفظ مسودة/ }).click()
  // المستند صار مرفق السند، بلا رفع ثانٍ.
  await expect(page.getByRole("list", { name: "المرفقات" })).toContainText("فاتورة.png")
  await expect(page.getByText("أُرفق المستند بالسند.")).toBeVisible()

  // الملف نفسه في سند آخر: تنبيه بما هو مرفق به.
  await page.goto("/vouchers/edit/?type=PAYMENT")
  await page.getByLabel("قراءة مستند").setInputFiles(image)
  await expect(page.getByText(/الملف نفسه رُفع من قبل/)).toContainText("أوراق طباعة")
  await page.context().close()
})

test("without_a_service_the_document_stays_beside_the_form", async ({ browser }) => {
  runPython(`
from core.models import OrgSettings
OrgSettings.objects.update(ocr_provider="manual")
`)
  const page = await open(browser, CLERK, "/vouchers/edit/?type=PAYMENT")
  await page.getByLabel("قراءة مستند").setInputFiles({
    ...PDF_FILE,
    name: "receipt.pdf",
    buffer: Buffer.from("%PDF-1.4 receipt beside the form"),
  })
  await expect(page.getByText(/القراءة الآلية غير مفعَّلة/)).toBeVisible()
  await expect(page.getByRole("link", { name: "receipt.pdf" })).toBeVisible()
  await page.context().close()
})
