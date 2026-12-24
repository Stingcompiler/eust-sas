/**
 * اختبارات المرحلة 8 في المتصفح (WORK_ORDER 21): أمين العهدة وحدوده، صرفها بمحطاتها السبع، تسويتها
 * والنقد المُعاد، الاستعاضة، الجرد، الكشف، ومسار التسوية بقرار الوكيل وتأكيد العميد.
 */
import { expect, test, type Browser, type Locator, type Page } from "@playwright/test"

import { PDF_FILE, review, sessionFor } from "./helpers"
import { approveUntil, seedCustody, seedRoute } from "./seed"

const [FM, CLERK, VICE, DEAN, AUDITOR, TREASURER] = [
  "e2e_fm",
  "e2e_clerk",
  "e2e_vice",
  "e2e_dean",
  "e2e_auditor",
  "e2e_treasurer",
]
const NAME = "عبدالله الطاهر"

test.describe.configure({ mode: "serial" })
test.beforeAll(() => {
  seedRoute()
  seedCustody()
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
const pdf = (name: string) => ({
  ...PDF_FILE,
  name: `${name}.pdf`,
  buffer: Buffer.from(`%PDF-1.4 ${name}`),
})
const attachInvoice = async (page: Page, name: string) => {
  await page.getByLabel("إرفاق مستند").setInputFiles(pdf(name))
  await expect(page.getByText(`${name}.pdf`)).toBeVisible()
}
const pickCustodian = (page: Page) =>
  page.getByLabel("أمين العهدة").selectOption({ label: `${NAME} · \u206611201\u2069` })
const writeLine = async (page: Page, no: number, code: string, amount: string) => {
  await page.getByLabel(`الحساب، السطر ${no}`).fill(code)
  await expect(page.getByRole("listbox").getByRole("option").first()).toContainText(code)
  await page.keyboard.press("Enter")
  await page.getByLabel(`الإجمالي، السطر ${no}`).fill(amount)
}
const send = async (page: Page) => {
  await button(page, "إرسال للاعتماد").click()
  await expect(page.getByText(/أُرسل السند/)).toBeVisible()
  return Number(new URL(page.url()).searchParams.get("id"))
}
const openRow = (page: Page) => page.getByRole("row", { name: new RegExp(NAME) }).click()

test("the holder of the custody limits registers a custodian", async ({ browser }) => {
  const page = await open(browser, FM, "/custody/")
  await button(page, "أمين عهدة جديد").click()
  const box = dialog(page)
  const save = box.getByRole("button", { name: "تسجيل الأمين" })
  await expect(save).toBeDisabled()
  await box.getByLabel("الأمين", { exact: true }).fill("عبدالله")
  await page.getByRole("option", { name: new RegExp(NAME) }).click()
  await box.getByLabel("حساب العهدة").selectOption({ index: 1 })
  await box.getByLabel("سقف العملية الواحدة").fill("1500000")
  for (const [code, name] of [
    ["2-36", "كهرباء ومياه"],
    ["2-31", "وقود"],
  ] as const) {
    await box.getByLabel("إضافة بند مسموح").fill(code)
    await page
      .getByRole("option", { name: new RegExp(name) })
      .first()
      .click()
    await expect(box.getByRole("list", { name: "البنود المسموحة" })).toContainText(name)
  }
  await review(page, "phase8-custodian-form")
  await save.click()
  await expect(box).toBeHidden()
  await expect(page.getByRole("table", { name: "أمناء العهد" })).toContainText(NAME)
  await expect(page.getByRole("heading", { name: `عهدة ${NAME}` })).toBeVisible()
  await review(page, "phase8-custodians")
})

test("a custody of 5,000,000 passes the seven stations, and its ceiling starts when paid", async ({
  browser,
}) => {
  const page = await open(browser, CLERK, "/vouchers/edit/?type=CUSTODY_ISSUE")
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("صرف عهدة جديد")
  await pickCustodian(page)
  await page.getByLabel("سقف العهدة الجديد").fill("5000000")
  await page.getByLabel("المبلغ المصروف").fill("5000001")
  await expect(page.getByText(/فوق سقفها/).first()).toBeVisible()
  await page.getByLabel("المبلغ المصروف").fill("5000000")
  await page.getByLabel("حساب الصرف").selectOption({ index: 1 })
  await page.getByLabel("طريقة الدفع").selectOption({ index: 1 })
  await page.getByLabel("البيان").fill("عهدة تشغيل")
  await attachInvoice(page, "custody-order")
  await expect(page.getByRole("list", { name: "مسار الاعتماد" }).getByRole("listitem")).toHaveCount(
    7
  )
  await expect(button(page, "إرسال للاعتماد")).toBeEnabled()
  await review(page, "phase8-issue-form")
  const id = await send(page)
  approveUntil(id, "TREASURER")

  const custody = await open(browser, TREASURER, "/custody/")
  await openRow(custody)
  await expect(custody.getByText("0.00").first()).toBeVisible()
  const treasurer = await open(browser, TREASURER, `/vouchers/view/?id=${id}`)
  await expect(treasurer.getByText("سقف العهدة الجديد")).toBeVisible()
  await button(treasurer, "صرف").click()
  await dialog(treasurer).getByRole("button", { name: "أكّد الصرف" }).click()
  await expect(treasurer.getByText(/صُرف السند برقم/)).toBeVisible()
  await review(treasurer, "phase8-issue-paid")
  await custody.reload()
  await expect(custody.getByRole("row", { name: new RegExp(NAME) })).toContainText(
    /5,000,000\.00.*5,000,000\.00/
  )
})

test("test_R43_R12_settlement_is_held_to_the_limits_then_leaves_3000000", async ({ browser }) => {
  const page = await open(browser, CLERK, "/vouchers/edit/?type=CUSTODY_SETTLEMENT")
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("تسوية عهدة جديدة")
  await expect(page.getByText("اختر أمين العهدة أولاً")).toBeVisible()
  await pickCustodian(page)
  // حسابات بنود الأمين وحدها.
  await page.getByLabel("الحساب، السطر 1").fill("54201")
  await expect(page.getByText(/لا نتيجة/)).toBeVisible()
  await writeLine(page, 1, "54101", "1500001")
  await expect(page.getByText(/أكبر من سقف العملية/).first()).toBeVisible()
  await page.getByLabel("الإجمالي، السطر 1").fill("1200000")
  await button(page, "سطر جديد").click()
  await writeLine(page, 2, "54103", "800000")
  await page.getByLabel("نقد مُعاد (اختياري)").fill("4000000")
  await expect(page.getByText(/أكبر من الرصيد غير المسوّى/).first()).toBeVisible()
  await page.getByLabel("نقد مُعاد (اختياري)").fill("")
  await page.getByLabel("البيان").fill("تسوية كهرباء ووقود")
  await attachInvoice(page, "invoices")
  // دمغة واحدة على الكلية: القيد يزيد جنيهاً على السطور.
  const entry = page.getByRole("table", { name: "القيد المتوقع" })
  await expect(entry).toContainText("54210")
  await expect(entry).toContainText("2,000,001.00")
  await expect(button(page, "إرسال للاعتماد")).toBeEnabled()
  await review(page, "phase8-settlement-form")
  const id = await send(page)
  await expect(page.getByRole("list", { name: "مسار الاعتماد" }).getByRole("listitem")).toHaveCount(
    4
  )
  approveUntil(id, "TREASURER")

  const treasurer = await open(browser, TREASURER, `/vouchers/view/?id=${id}`)
  await button(treasurer, "ترحيل التسوية").click()
  await expect(dialog(treasurer).getByLabel("طريقة الدفع")).toHaveCount(0)
  await review(treasurer, "phase8-settlement-post")
  await dialog(treasurer).getByRole("button", { name: "أكّد الترحيل" }).click()
  await expect(treasurer.getByText(/رُحّلت التسوية برقم/)).toBeVisible()

  await treasurer.goto("/custody/")
  await openRow(treasurer)
  await treasurer.getByRole("link", { name: "كشف العهدة وأعمارها" }).click()
  const ages = treasurer.getByRole("table", { name: "أعمار الرصيد غير المسوّى" })
  await expect(ages.getByRole("cell").first()).toHaveText(/3,000,000\.00/)
  const moves = treasurer.getByRole("table", { name: "حركات العهدة" })
  await expect(moves.getByRole("row", { name: /تسوية عهدة/ })).toContainText("2,000,000.00")
  await review(treasurer, "phase8-statement")
  await treasurer.emulateMedia({ media: "print" })
  await treasurer.screenshot({ path: "test-results/phase8-statement-paper.png", fullPage: true })
  await treasurer.emulateMedia({ media: null })
  // تاريخ لم يكتمل لا يُرسل إلى الخادم.
  await treasurer.getByLabel("من تاريخ").fill("01/0")
  await expect(treasurer.getByText("اكتب التاريخ كاملاً ليُحسب المدى.")).toBeVisible()
})

test("a replenishment is linked to its settlement and stops at the ceiling", async ({
  browser,
}) => {
  const page = await open(browser, CLERK, "/vouchers/edit/?type=CUSTODY_ISSUE")
  await page.getByLabel("الغرض").selectOption({ label: "استعاضة بعد تسوية" })
  await expect(page.getByLabel("التسوية المستعاضة")).toBeDisabled()
  await pickCustodian(page)
  await page.getByLabel("التسوية المستعاضة").selectOption({ index: 1 })
  // المقترح ما يتسع له السقف، من الخادم.
  await expect(page.getByLabel("المبلغ المصروف")).toHaveValue("2,000,000.00")
  await page.getByLabel("المبلغ المصروف").fill("2000001")
  await expect(page.getByText(/فوق سقفها/).first()).toBeVisible()
  await page.getByLabel("المبلغ المصروف").fill("2000000")
  await page.getByLabel("البيان").fill("استعاضة العهدة")
  await expect(page.getByText(/فوق سقفها/)).toHaveCount(0)
  await review(page, "phase8-replenish-form")
})

test("a sent settlement is cancelled only with a reason and a document", async ({ browser }) => {
  const page = await open(browser, CLERK, "/vouchers/edit/?type=CUSTODY_SETTLEMENT")
  await pickCustodian(page)
  await writeLine(page, 1, "54103", "500")
  await page.getByLabel("نقد مُعاد (اختياري)").fill("250")
  await page.getByLabel("الحساب الذي استلم النقد").selectOption({ index: 1 })
  await page.getByLabel("البيان").fill("تسوية بنقد مُعاد")
  await attachInvoice(page, "fuel")
  await expect(page.getByRole("table", { name: "سطور السند" })).toContainText("750.00")
  await review(page, "phase8-settlement-cash-form")
  await send(page)
  await expect(page.getByText("نقد مُعاد إلى الخزينة أو البنك")).toBeVisible()
  await review(page, "phase8-settlement-view")
  await page.getByRole("link", { name: "نسخة للطباعة" }).click()
  await expect(page.getByRole("article", { name: "السند المطبوع" })).toContainText("750.00")
  await review(page, "phase8-settlement-print")
  await page.goBack()

  await button(page, "إلغاء السند").click()
  const box = dialog(page)
  const confirm = box.getByRole("button", { name: "تأكيد إلغاء السند" })
  await expect(confirm).toBeDisabled()
  await box.getByLabel("سبب الإلغاء").fill("رُدّ النقد إلى العهدة")
  await expect(confirm).toBeDisabled()
  await box.getByLabel("إرفاق ملف PDF أو صورة").setInputFiles(pdf("cash-back"))
  await expect(confirm).toBeEnabled()
  await review(page, "phase8-settlement-cancel")
  await confirm.click()
  await expect(page.getByText(/أُلغي السند/)).toBeVisible()
})

test("the auditor records a surprise count, and explains its difference", async ({ browser }) => {
  const page = await open(browser, AUDITOR, "/custody/")
  await openRow(page)
  await page.getByRole("link", { name: "جرد مفاجئ" }).click()
  await expect(page.getByLabel("العهدة", { exact: true }).locator("option:checked")).toHaveText(
    NAME
  )
  await page.getByLabel("النقد الموجود").fill("2900000")
  await page.getByLabel("الفواتير غير المسوّاة").fill("50000")
  await expect(page.getByText("-50,000.00")).toBeVisible()
  await expect(button(page, "تسجيل الجرد")).toBeDisabled()
  await page.getByLabel("تفسير الفرق").fill("نقص يُحقَّق فيه")
  await review(page, "phase8-count-form")
  await button(page, "تسجيل الجرد").click()
  await dialog(page).getByRole("button", { name: "تأكيد التسجيل" }).click()
  await expect(page.getByText(`سُجّل جرد عهدة ${NAME}.`)).toBeVisible()
  await expect(page.getByRole("table", { name: "سجل الجرد" })).toContainText("نقص يُحقَّق فيه")
  await review(page, "phase8-counts")

  // المدير المالي يقرأ السجل ولا يسجّل.
  const fm = await open(browser, FM, "/custody/counts/")
  await expect(fm.getByRole("table", { name: "سجل الجرد" })).toBeVisible()
  await expect(fm.getByRole("heading", { name: "جرد جديد" })).toHaveCount(0)
})

test("the vice dean chooses the settlement path, and it waits for the dean", async ({
  browser,
}) => {
  const vice = await open(browser, VICE, "/custody/")
  await button(vice, "اختيار المسار الكامل").click()
  await dialog(vice).getByLabel("السبب (اختياري)").fill("مبالغ كبيرة")
  await dialog(vice).getByRole("button", { name: "إرسال للعميد" }).click()
  await expect(dialog(vice)).toBeHidden()
  await expect(vice.getByText("الساري الآن: المسار المتوسط")).toBeVisible()
  await expect(button(vice, "اختيار المسار الكامل")).toBeDisabled()
  await review(vice, "phase8-path")

  const dean = await open(browser, DEAN, "/confirmations/")
  const row = dean.getByRole("listitem").filter({ hasText: "المسار الكامل" })
  await review(dean, "phase8-confirmation")
  await row.getByRole("button", { name: /^تأكيد/ }).click()
  await dialog(dean)
    .getByRole("button", { name: /^تأكيد/ })
    .click()
  await expect(row).toHaveCount(0)
  await vice.reload()
  await expect(vice.getByText("الساري الآن: المسار الكامل")).toBeVisible()
})

test("wizard steps 5 and 6 show the budget and the custodians", async ({ browser }) => {
  const page = await open(browser, FM, "/setup/")
  await expect(page.getByText("الموازنة معتمدة.")).toBeVisible()
  await expect(page.getByText(/أمناء العهد النشطون/)).toContainText("1")
  await review(page, "phase8-wizard")
})

test("test_R31_custody_opens_only_to_who_may_read_it", async ({ browser }) => {
  const page = await open(browser, CLERK, "/custody/")
  await expect(page.getByRole("alert").first()).toBeVisible()
  await expect(
    page
      .getByRole("navigation", { name: "القائمة الرئيسية" })
      .getByRole("link", { name: "العهد", exact: true })
  ).toHaveCount(0)
  expect(await page.evaluate(async () => (await fetch("/api/custody/custodians/")).status)).toBe(
    403
  )
})
