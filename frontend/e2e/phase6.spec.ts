/**
 * اختبارات المرحلة 6 في المتصفح (WORK_ORDER 21): إدخال الموازنة واعتمادها، والاحتياط، وتعليق السند
 * وتغطيته، وتقرير الأداء. موازنة السنة الجارية معتمدة من التجهيز بسقوف واسعة واحتياط صفر.
 */
import { expect, test, type Browser, type Locator, type Page } from "@playwright/test"

import { PDF_FILE, review, sessionFor, VIEWER, login } from "./helpers"
import { seedEmployee, seedNextYear, seedRoute, seedVouchers } from "./seed"

const [CLERK, VICE, DEAN, AUDITOR] = ["e2e_clerk", "e2e_vice", "e2e_dean", "e2e_auditor"]
/** بند لا تستعمله اختبارات سابقة: سقفه 900,000,000، والسند يتجاوزه بمئة ألف. */
const HELD_LINE = [{ account: "53102", amount: "900100000" }]

test.describe.configure({ mode: "serial" })
test.beforeAll(() => {
  seedRoute()
  seedNextYear()
  seedEmployee({ structure: true })
})

const dialog = (page: Page) => page.getByRole("dialog")
const button = (page: Page, name: string) => page.getByRole("button", { name, exact: true })
/** الشارة رمز ثم نص. */
const badge = (scope: Page | Locator, text: string) =>
  scope.getByText(new RegExp(`^[✓!▲■]?${text}$`))
const tile = (page: Page, label: string) =>
  page
    .locator("main dl > div")
    .filter({ has: page.locator("dt", { hasText: new RegExp(`^${label}$`) }) })
const open = async (browser: Browser, username: string, path: string) => {
  const context = await sessionFor(browser, username)
  const page = await context.newPage()
  await page.goto(path)
  await expect(page.getByRole("heading", { level: 1 })).toBeVisible()
  return page
}
const today = (page: Page) =>
  page.evaluate(async () => {
    const me = (await (await fetch("/api/auth/me/")).json()) as { today: string }
    return me.today
  })
const attach = (page: Page, label: string) =>
  dialog(page)
    .getByLabel("إرفاق ملف PDF أو صورة")
    .setInputFiles({ ...PDF_FILE, name: `${label}.pdf`, buffer: Buffer.from(`%PDF-1.4 ${label}`) })

test("test_R64_budget_is_entered_and_its_totals_come_from_the_server", async ({ browser }) => {
  const page = await open(browser, VICE, "/budget/")
  const year = Number((await today(page)).slice(0, 4))
  await expect(badge(page, "معتمدة")).toBeVisible()
  await expect(page.getByLabel(/^السقف، /)).toHaveCount(0)

  await page.getByLabel("السنة المالية").selectOption(String(year + 1))
  await expect(page.getByText(`لا موازنة لسنة ${year + 1} بعد`)).toBeVisible()
  await page.getByRole("button", { name: /إنشاء موازنة/ }).click()
  const maintenance = page.getByLabel(/^السقف، 2-11 /)
  await expect(maintenance).toBeVisible()
  // السنة السابقة بجانب كل سقف (القسم 12.1).
  await expect(page.getByRole("columnheader", { name: `سقف ${year}` }).first()).toBeVisible()
  // مجموع الهيكل السنوي بجانب سقف بند المرتبات (القسم 10.1): 40,000 لاثني عشر شهراً.
  await expect(page.getByRole("row", { name: /1-01 / })).toContainText(
    /الهيكل الراتبي السنوي: 480,000\.00/
  )
  await expect(button(page, "إرسال إلى العميد")).toBeDisabled()

  // ما ليس مبلغاً يُسمّى بجانب حقله ولا يُرسل.
  await maintenance.fill("12.345")
  await expect(button(page, "حفظ")).toBeDisabled()
  await expect(page.locator("tr", { has: maintenance }).getByText(/بأرقام وخانتين/)).toBeVisible()
  await maintenance.fill("٤٠٠٠٠٠٠")
  await page.getByLabel(/^السقف، 2-13 /).fill("3000000")
  await page.getByLabel(/^السقف، 1-01 /).fill("120000000")
  await page.getByLabel(/^السقف، .*احتياط/).fill("10000000")
  // المجموع من آخر حفظ: لا يتغير بالكتابة.
  await expect(tile(page, "الإجمالي")).toContainText("0.00")
  await expect(tile(page, "الإجمالي")).toContainText("من آخر حفظ")
  await expect(page.getByLabel("السنة المالية")).toBeDisabled()
  await button(page, "حفظ").click()
  await expect(page.getByText("حُفظت الموازنة، والمجاميع محدَّثة.")).toBeVisible()
  await expect(tile(page, "الإجمالي")).toContainText("137,000,000.00")
  await expect(tile(page, "الاحتياط")).toContainText("10,000,000.00")
  await expect(maintenance).toHaveValue("4,000,000.00")

  // تقدير بعملة أجنبية: مبلغه يحسبه الخادم.
  await button(page, "إضافة تقدير").click()
  await page.getByLabel("الحساب، التقدير 1").fill("41201")
  await page.keyboard.press("Enter")
  await page.getByLabel("مبلغ العملة، التقدير 1").fill("1000")
  await page.getByLabel("سعر الصرف، التقدير 1").fill("600")
  await expect(page.getByLabel("المبلغ، التقدير 1")).toBeDisabled()
  await page.getByLabel("إرفاق ملف PDF أو صورة").setInputFiles({
    ...PDF_FILE,
    name: "committee.pdf",
    buffer: Buffer.from("%PDF-1.4 committee"),
  })
  await expect(page.getByText("committee.pdf")).toBeVisible()
  await page.keyboard.press("Control+s")
  await expect(tile(page, "تقديرات الإيرادات")).toContainText("600,000.00")
  await expect(page.getByLabel("المبلغ، التقدير 1")).toHaveValue("600,000.00")
  await expect(page.getByText("اكتمل ما يلزم الإرسال.")).toBeVisible()
  await review(page, "phase6-budget-entry")

  await button(page, "إرسال إلى العميد").click()
  await expect(page.getByText("أُرسلت إلى العميد، ولا تُعدَّل حتى يبت فيها.")).toBeVisible()
  await expect(page.getByLabel(/^السقف، /)).toHaveCount(0)
})

test("the first year, started midway, takes what was spent and moved before it", async ({
  browser,
}) => {
  const page = await open(browser, VICE, "/budget/")
  const first = Number((await today(page)).slice(0, 4)) - 1
  await page.getByLabel("السنة المالية").selectOption(String(first))
  await page.getByRole("button", { name: /إنشاء موازنة/ }).click()
  await page.getByLabel(/^السقف، 2-11 /).fill("4000000")
  await page.getByLabel(/^المنصرف قبل البدء، 2-11 /).fill("900000")
  await page.getByLabel(/^الوارد من الاحتياط قبل البدء، 2-11 /).fill("200000")
  await expect(page.getByLabel(/^المنصرف قبل البدء، .*احتياط/)).toHaveCount(0)
  await button(page, "حفظ").click()
  // ما خرج من الاحتياط لا يساوي ما ورد إلى البنود: يقوله الخادم.
  await expect(page.getByText(/لا يساوي مجموع ما ورد إلى البنود 200,000\.00/).first()).toBeVisible()
  await page.getByLabel(/^السقف، .*احتياط/).fill("1000000")
  await page.getByLabel(/^الخارج من الاحتياط قبل البدء، /).fill("200000")
  await button(page, "حفظ").click()
  await expect(page.getByText(/لا يساوي مجموع/)).toHaveCount(0)
  await review(page, "phase6-budget-first-year")
})

test("the dean returns the budget with a note, then approves it from the confirmations screen", async ({
  browser,
}) => {
  const dean = await open(browser, DEAN, "/confirmations/")
  const year = Number((await today(dean)).slice(0, 4)) + 1
  const row = dean.getByRole("listitem").filter({ hasText: `موازنة سنة ${year}` })
  await expect(row).toContainText("137,000,000.00")
  await review(dean, "phase6-confirmations")
  await row.getByRole("button", { name: "إعادة إلى الوكيل" }).click()
  await expect(dialog(dean).getByRole("button", { name: "إعادة الموازنة" })).toBeDisabled()
  await dialog(dean).getByLabel("الملاحظة").fill("راجع سقف صيانة المباني.")
  await dialog(dean).getByRole("button", { name: "إعادة الموازنة" }).click()
  // الحوار المفتوح يخفي القائمة عن الأدوار: يُنتظر إغلاقه، وهو بعد رد الخادم.
  await expect(dialog(dean)).toBeHidden()
  await expect(row).toHaveCount(0)

  const vice = await open(browser, VICE, `/budget/?year=${year}`)
  await expect(vice.getByText("راجع سقف صيانة المباني.")).toBeVisible()
  await vice.getByLabel(/^السقف، 2-13 /).fill("3500000")
  // الإرسال يحفظ ما لم يُحفظ أولاً.
  await button(vice, "إرسال إلى العميد").click()
  await expect(tile(vice, "الإجمالي")).toContainText("137,500,000.00")

  // الدفعة نفسها: الطلب يذهب إلى منفذ الموازنة بسنتها، لا إلى منفذ الإنابة برقمها (السؤال 117).
  await dean.reload()
  const sent = dean.waitForRequest((request) => request.method() === "POST")
  await row.getByRole("button", { name: /^اعتماد موازنة/ }).click()
  await dialog(dean).getByRole("button", { name: "اعتماد الموازنة" }).click()
  const request = await sent
  expect(new URL(request.url()).pathname).toBe(`/api/budgets/${year}/confirm/`)
  expect(request.headers()["idempotency-key"]).toBeTruthy()
  // النافذة المفتوحة تخفي القائمة، فغياب الصف وحده لا يعني أن الاعتماد اكتمل.
  expect((await request.response())?.status()).toBe(200)
  await expect(dialog(dean)).toBeHidden()
  await expect(row).toHaveCount(0)
  await dean.goto(`/budget/?year=${year}`)
  await expect(badge(dean, "معتمدة")).toBeVisible()
  await expect(button(dean, "اعتماد الموازنة")).toHaveCount(0)
})

test("test_R58_supplement_raises_the_reserve_only_after_the_dean_confirms", async ({ browser }) => {
  const vice = await open(browser, VICE, "/budget/reserve/")
  await expect(tile(vice, "الاحتياط المتاح")).toContainText("0.00")
  await expect(button(vice, "مناقلة جديدة")).toHaveCount(0)
  await button(vice, "اعتماد إضافي").click()
  await dialog(vice).getByLabel("المبلغ").fill("5000000")
  await attach(vice, "decision")
  await expect(dialog(vice).getByText("decision.pdf")).toBeVisible()
  await dialog(vice).getByRole("button", { name: "إرسال إلى العميد" }).click()
  await expect(dialog(vice)).toBeHidden()
  const requests = vice.getByRole("table", { name: "الاعتمادات الإضافية للاحتياط" })
  await expect(requests).toContainText("5,000,000.00")
  await expect(tile(vice, "الاحتياط المتاح")).not.toContainText("5,000,000")

  const dean = await open(browser, DEAN, "/budget/reserve/")
  await dean.getByRole("button", { name: /^تأكيد الاعتماد الإضافي/ }).click()
  await dialog(dean).getByRole("button", { name: "تأكيد الاعتماد" }).click()
  await expect(tile(dean, "الاحتياط المتاح")).toContainText("5,000,000.00")
})

test("test_R46_voucher_over_its_ceiling_is_held_then_covered_from_the_reserve", async ({
  browser,
}) => {
  const [id = 0] = seedVouchers(["صيانة المولد الرئيسي"], { signatures: 4, lines: HELD_LINE })
  const [other = 0] = seedVouchers(["أدوات مكتبية للامتحانات"], { signatures: 4 })
  const page = await open(browser, AUDITOR, "/inbox/")
  await page.getByRole("button", { name: "صيانة المولد الرئيسي" }).click()
  const panel = page.getByRole("region", { name: "السند المحدد" })
  await expect(panel.getByText("يتجاوز المتاح").first()).toBeVisible()
  await expect(panel).toContainText("900,000,000.00")
  await expect(panel).toContainText("100,000.00")

  // الموافقة الجماعية: المتجاوز يُعلَّق وحده، والآخر يمضي.
  await page.getByLabel("تحديد صيانة المولد الرئيسي").check()
  await page.getByLabel("تحديد أدوات مكتبية للامتحانات").check()
  await button(page, "موافقة على المحدد").click()
  await dialog(page).getByRole("button", { name: "أوافق على المحدد" }).click()
  await expect(page.getByText(/سُجلت موافقتك على سند واحد/)).toBeVisible()
  await expect(page.getByRole("alert").filter({ hasText: "لم يُعتمد سند واحد" })).toContainText(
    /صيانة المولد الرئيسي.*100,000\.00/
  )
  await expect(badge(panel, "معلَّق على الموازنة")).toBeVisible()
  await expect(panel.getByRole("button", { name: "موافقة", exact: true })).toBeDisabled()
  await review(page, "phase6-inbox-held")

  // من السند إلى نموذج المناقلة ببنده ومبلغه.
  await page.goto(`/vouchers/view/?id=${id}`)
  await expect(page.getByRole("heading", { name: "موقف البن" })).toBeVisible()
  await review(page, "phase6-voucher-held")
  await page.getByRole("link", { name: "مناقلة من الاحتياط" }).click()
  const box = dialog(page)
  await expect(box.getByLabel("المبلغ")).toHaveValue("100,000.00")
  await expect(box.getByLabel("السند المعلَّق (اختياري)")).toHaveValue(String(id))
  const execute = box.getByRole("button", { name: "تنفيذ المناقلة" })
  await expect(execute).toBeDisabled()
  const day = (await today(page)).split("-").reverse().join("/")
  await box.getByLabel("تاريخ الاجتماع").fill(day)
  await box.getByLabel("الحضور").fill("العميد والوكيل والمدير المالي والمراجع الداخلي")
  await attach(page, "minutes")
  await expect(box.getByText("minutes.pdf")).toBeVisible()
  await review(page, "phase6-transfer-form")

  // test_R69: الضغط بلا اتصال لا يُعاد وحده، وما كُتب يبقى.
  const writes: string[] = []
  page.on("request", (request) => {
    if (request.method() !== "GET") writes.push(request.url())
  })
  await page.context().setOffline(true)
  await execute.click()
  await expect(execute).toBeDisabled()
  await expect(box.getByText("لا اتصال بالخادم")).toBeVisible()
  writes.length = 0
  await page.context().setOffline(false)
  await expect(execute).toBeEnabled({ timeout: 30_000 })
  expect(writes).toEqual([])
  await expect(box.getByLabel("المبلغ")).toHaveValue("100,000.00")
  await execute.click()
  await expect(box).toBeHidden()
  await expect(tile(page, "الاحتياط المتاح")).toContainText("4,900,000.00")
  await expect(
    page.getByRole("table", { name: "مناقلات الاحتياط" }).locator("tbody tr")
  ).toHaveCount(1)
  await expect(page.getByText("لا سند معلَّق على الموازنة، ولا بند تجاوز سقفه.")).toBeVisible()
  await review(page, "phase6-reserve")

  await page.goto(`/vouchers/view/?id=${id}`)
  await expect(page.getByText("ضمن المتاح").first()).toBeVisible()
  await button(page, "موافقة").click()
  await dialog(page).getByRole("button", { name: "أوافق على السند" }).click()
  await expect(page.getByText(/سُجلت موافقتك/)).toBeVisible()
  await expect(page.getByText("هذا السند، ضمن المحجوز").first()).toBeVisible()
  expect(other).toBeGreaterThan(0)
})

test("voucher form shows the budget position before sending", async ({ browser }) => {
  const [id = 0] = seedVouchers(["كراسات إجابة للامتحانات"], { submit: false })
  const page = await open(browser, CLERK, `/vouchers/edit/?id=${id}`)
  await expect(page.getByRole("heading", { name: "موقف البن" })).toBeVisible()
  await expect(
    page.getByText("الحجز الفعلي يتم عند المراجع الداخلي، لا عند الإرسال.")
  ).toBeVisible()
  await review(page, "phase6-voucher-form")
  await page.getByLabel("الإجمالي، السطر 1").fill("950000000")
  await expect(page.getByText("يتجاوز المتاح").first()).toBeVisible()
  // التجاوز لا يمنع الإرسال: يقف السند عند المراجع (القسم 12.3).
  await expect(button(page, "إرسال للاعتماد")).toBeEnabled()
})

test("test_R66_R67_performance_report_reads_from_chapter_to_item", async ({ browser }) => {
  seedVouchers(["ترميم سور الكلية"], {
    signatures: 4,
    lines: [{ account: "53101", amount: "901000000" }],
  })
  const auditor = await open(browser, AUDITOR, "/inbox/")
  await auditor.getByRole("button", { name: "ترميم سور الكلية" }).click()
  await auditor
    .getByRole("region", { name: "السند المحدد" })
    .getByRole("button", { name: "موافقة", exact: true })
    .click()
  await expect(dialog(auditor).getByText(/لن تُسجَّل موافقتك/)).toBeVisible()
  await dialog(auditor).getByRole("button", { name: "أوافق على السند" }).click()
  await expect(dialog(auditor).getByRole("alert")).toContainText("عُلِّق السند")

  const page = await open(browser, AUDITOR, "/budget/report/")
  const chapters = page.getByRole("table", { name: "أداء الموازنة بالفصول" })
  await expect(chapters.locator("tbody tr")).toHaveCount(4)
  await expect(chapters.getByRole("row", { name: /منه الاحتياط/ })).toContainText("4,900,000")
  // يبدأ مفتوحاً على القسم الذي فيه سند معلَّق.
  await expect(badge(page, "سند معلَّق")).toBeVisible()
  await expect(page.getByRole("link", { name: "فتح السند" })).toBeVisible()
  await expect(page.getByText(/التنبيه عند بلوغ/)).toContainText(/\d+%/)
  await expect(tile(page, "الاحتياط المتاح")).toContainText("مناقلة واحدة")
  await review(page, "phase6-report")

  await chapters.getByRole("button").first().click()
  await expect(page.getByRole("heading", { name: /بأقسامه$/ })).toContainText(
    (await chapters.getByRole("button").first().textContent()) ?? ""
  )
  const month = page.waitForRequest((request) => request.url().includes("/report/?month="))
  await page.getByLabel("المدى").selectOption("month")
  await month
  await page.getByLabel("المدى").selectOption("range")
  await expect(page.getByText("اكتب التاريخين كاملين ليُحسب المدى.")).toBeVisible()
  const day = await today(page)
  await page.getByLabel("من تاريخ").fill(`01/01/${day.slice(0, 4)}`)
  const range = page.waitForRequest((request) => request.url().includes(`date_to=${day}`))
  await page.getByLabel("إلى تاريخ").fill(day.split("-").reverse().join("/"))
  await range
  await expect(page.getByText("اكتب التاريخين كاملين ليُحسب المدى.")).toHaveCount(0)
  await expect(chapters.locator("tbody tr")).toHaveCount(4)
})

test("readers see the budget without acting on it, and preparers do not reach it", async ({
  browser,
  page,
}) => {
  await login(page, VIEWER)
  const nav = page.getByRole("navigation", { name: "القائمة الرئيسية" })
  await nav.getByRole("link", { name: "الاحتياط", exact: true }).click()
  await expect(tile(page, "الاحتياط المتاح")).toBeVisible()
  // البند المفتوح وحده معلَّم، لا كل ما يبدأ بمساره.
  await expect(nav.locator('[aria-current="page"]')).toHaveCount(1)
  await expect(nav.locator('[aria-current="page"]')).toHaveText("الاحتياط")
  await expect(button(page, "مناقلة جديدة")).toHaveCount(0)
  await expect(button(page, "اعتماد إضافي")).toHaveCount(0)
  await nav.getByRole("link", { name: "تقرير أداء الموازنة" }).click()
  await expect(page.getByRole("table", { name: "أداء الموازنة بالفصول" })).toBeVisible()

  const clerk = await open(browser, CLERK, "/")
  await expect(
    clerk
      .getByRole("navigation", { name: "القائمة الرئيسية" })
      .getByRole("link", { name: "الموازنة" })
  ).toHaveCount(0)
  expect(await clerk.evaluate(async () => (await fetch("/api/budgets/")).status)).toBe(403)
})
