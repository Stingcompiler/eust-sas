/**
 * اختبارات قبول المرحلة 2 في المتصفح (WORK_ORDER 21): القسم المالي من المعالج، الشجرة، بنود
 * الموازنة، السياسة، المستفيدون. تعمل بعد المرحلة 1 على قاعدتها: العميد والمدير المالي منها.
 */
import AxeBuilder from "@axe-core/playwright"
import { expect, test, type Page } from "@playwright/test"

import { minFontSize, sessionFor } from "./helpers"
import { seedFinance } from "./seed"

const SYSADMIN = "e2e_sysadmin"
const DEAN = "e2e_dean"
const FM = "e2e_fm"
const CLERK = "e2e_clerk"

test.describe.configure({ mode: "serial" })
test.beforeAll(() => seedFinance())

const dialog = (page: Page) => page.getByRole("dialog")
const get = (page: Page, path: string) =>
  page.evaluate(async (p) => {
    const response = await fetch(p)
    return { status: response.status, body: await response.json() }
  }, path)

test("financial wizard step 1: no suggested date, mid-year start closes the earlier periods", async ({
  browser,
}) => {
  const page = await (await sessionFor(browser, FM)).newPage()
  await page.goto("/")
  await expect(page.getByText("الإعداد المالي لم يكتمل")).toBeVisible()
  await page.getByRole("link", { name: "فتح المعالج" }).click()
  const today = (await get(page, "/api/auth/me/")).body.today as string
  const first = Number.parseInt(today.slice(0, 4), 10) - 1

  const field = page.getByLabel("تاريخ بدء التشغيل")
  const save = page.getByRole("button", { name: "حفظ التاريخ وإنشاء السنة" })
  await expect(field).toHaveValue("")
  await expect(save).toBeDisabled()
  await field.fill(`31/02/${first}`)
  await expect(page.getByText("اكتب التاريخ بصيغة يوم/شهر/سنة.")).toBeVisible()
  await field.fill(`15/04/${first}`)
  await expect(page.getByText(`السنة المالية الأولى ${first}`)).toBeVisible()
  await save.click()
  await expect(page.getByText("حُفظ التاريخ، وأُنشئت السنة المالية")).toBeVisible()

  await page.goto("/years/")
  const table = page.getByRole("table", { name: `فترات السنة المالية ${first}` })
  await expect(table.getByRole("row")).toHaveCount(13)
  await expect(table.getByText("مقفلة")).toHaveCount(3)
  await expect(table.getByText("مفتوحة")).toHaveCount(9)

  // السنة التالية مسبقاً من المدير المالي.
  await page.getByRole("button", { name: "إنشاء السنة القادمة" }).click()
  await dialog(page).getByRole("button", { name: "إنشاء السنة" }).click()
  await expect(dialog(page)).toBeHidden()
  await expect(page.getByRole("heading", { name: `السنة المالية ${first + 1}` })).toBeVisible()
  await expect(page.getByRole("banner")).toContainText(String(first + 1))
})

test("test_R17_R25_new_account_takes_the_next_code_and_needs_a_budget_item", async ({
  browser,
}) => {
  const page = await (await sessionFor(browser, FM)).newPage()
  await page.goto("/accounts/")
  await page.getByRole("button", { name: "حساب جديد" }).click()
  const box = dialog(page)
  // لا يُختار إلا من فئات المستوى الثالث.
  const options = await box.getByLabel("الفئة").locator("option").allInnerTexts()
  for (const text of options.slice(1)) expect(text).toMatch(/^\u2066\d{3}\u2069 /)
  await box.getByLabel("الفئة").selectOption({ label: "\u2066542\u2069 مستلزمات ومصروفات إدارية" })
  await expect(box.getByText("54212")).toBeVisible()
  await box.getByLabel("اسم الحساب").fill("اشتراكات دورية")
  const submit = box.getByRole("button", { name: "إضافة الحساب" })
  await expect(submit).toBeDisabled()
  await box.getByLabel("بند الموازنة").selectOption({ label: "معفى من الموازنة" })
  await expect(submit).toBeEnabled()
  await box.getByLabel("بند الموازنة").selectOption({ index: 20 })
  await submit.click()
  await expect(box).toBeHidden()

  await page.getByLabel("بحث بالرمز أو الاسم أو رمز البند").fill("اشتراكات دوريه")
  const row = page.getByRole("row").filter({ hasText: "54212" })
  await expect(row).toBeVisible()
  // الآباء يظهرون مع النتيجة وحدهم: الرأس وثلاثة مستويات والحساب.
  await expect(page.getByRole("row")).toHaveCount(5)
  await row.getByRole("button").click()
  await page.getByRole("button", { name: "حذف" }).click()
  await dialog(page).getByRole("button", { name: "حذف الحساب" }).click()
  await expect(page.getByText("لا حساب يطابق البحث")).toBeVisible()
})

test("wizard step 2: a bank is renamed, a reserved code stays, and the review is recorded", async ({
  browser,
}) => {
  const page = await (await sessionFor(browser, FM)).newPage()
  await page.goto("/accounts/")
  await page.getByRole("button", { name: /11103/ }).click()
  await page.getByLabel("الاسم", { exact: true }).fill("بنك الخليج، فرع الجامعة")
  await page.getByRole("button", { name: "حفظ التعديل" }).click()
  await expect(page.getByRole("button", { name: /11103 بنك الخليج، فرع الجامعة/ })).toBeVisible()
  // R49: تعديل حساب قائم لا يمس موازنة سنة اعتُمدت، والشاشة تقول ذلك تحت حقل البند.
  await page.getByRole("button", { name: /54201/ }).click()
  await expect(page.getByText(/وسرى التغيير من موازنة السنة التالية/)).toBeVisible()
  // حساب من الشجرة الأصلية لا يُحذف، وحساب النظام لا يُعطَّل.
  await expect(page.getByRole("button", { name: "حذف" })).toHaveCount(0)
  await page.getByRole("button", { name: /31102/ }).click()
  await expect(page.getByRole("button", { name: "تعطيل الحساب" })).toHaveCount(0)

  // اللوحة ظاهرة عند اختيار حساب في آخر الشجرة، بالعرض الأساسي وبما دونه.
  for (const width of [1440, 1024]) {
    await page.setViewportSize({ width, height: 900 })
    await page.getByRole("button", { name: width === 1440 ? /54109/ : /54207/ }).click()
    await expect(page.getByLabel("الاسم", { exact: true })).toBeInViewport()
  }
  await page.setViewportSize({ width: 1440, height: 900 })

  // الطيّ.
  await page.getByRole("button", { name: "طيّ النقدية والبنوك" }).click()
  await expect(page.getByRole("button", { name: /11103/ })).toHaveCount(0)
  await page.getByRole("button", { name: "فتح النقدية والبنوك" }).click()
  await expect(page.getByRole("button", { name: /11103/ })).toBeVisible()

  await page.goto("/setup/")
  await page.getByRole("button", { name: "أقرّ بالمراجعة" }).click()
  await dialog(page).getByRole("button", { name: "تسجيل المراجعة" }).click()
  await expect(page.getByText("أُقرّت المراجعة في")).toBeVisible()
  await page.goto("/")
  await expect(page.getByRole("heading", { name: "لوحة التحكم" })).toBeVisible()
  await expect(page.getByText("الإعداد المالي لم يكتمل")).toHaveCount(0)
})

test("template and policy changes wait for the dean", async ({ browser }) => {
  const fm = await (await sessionFor(browser, FM)).newPage()
  const dean = await (await sessionFor(browser, DEAN)).newPage()

  await fm.goto("/budget-items/")
  await fm.getByRole("button", { name: "طلب بند جديد" }).click()
  await dialog(fm).getByLabel("القسم").selectOption({ label: "الخدمات" })
  await dialog(fm).getByLabel("اسم البند").fill("بند الاختبار")
  await dialog(fm).getByRole("button", { name: "إرسال الطلب" }).click()
  await expect(dialog(fm)).toBeHidden()
  await expect(fm.getByText("بند الاختبار")).toHaveCount(0)

  await fm.goto("/financial-policy/")
  await fm.getByRole("button", { name: "طلب تغيير" }).click()
  await dialog(fm).getByLabel("حد التنبيه عند اقتراب السقف").fill("0.90")
  await dialog(fm).getByRole("button", { name: "إرسال الطلب" }).click()
  await expect(dialog(fm)).toBeHidden()
  await expect(fm.getByText("من \u206680%\u2069 إلى \u206690%\u2069")).toBeVisible()
  await expect(fm.getByRole("button", { name: "طلب تغيير" })).toBeDisabled()

  await dean.goto("/confirmations/")
  for (const [text, title] of [
    ["بند الاختبار", "تأكيد قالب الموازنة"],
    ["حد التنبيه", "تأكيد السياسة المالية"],
  ] as const) {
    const item = dean.getByRole("listitem").filter({ hasText: text })
    await item.getByRole("button", { name: "تأكيد" }).click()
    await dialog(dean).getByRole("button", { name: title }).click()
    await expect(dialog(dean)).toBeHidden()
    await expect(item).toHaveCount(0)
  }

  await fm.goto("/budget-items/")
  await expect(fm.getByRole("row").filter({ hasText: "بند الاختبار" })).toContainText("2-46")
  await fm.goto("/financial-policy/")
  await expect(fm.getByText("90%", { exact: true })).toBeVisible()
})

test("a similar payee is shown before a second one is added", async ({ browser }) => {
  const page = await (await sessionFor(browser, CLERK)).newPage()
  await page.goto("/payees/")
  const add = async (name: string) => {
    await page.getByRole("button", { name: "مستفيد جديد" }).click()
    await dialog(page).getByLabel("الاسم", { exact: true }).fill(name)
    await dialog(page).getByRole("button", { name: "إضافة المستفيد" }).click()
  }
  await add("أحمد مصطفى علي")
  await expect(dialog(page)).toBeHidden()
  await add("احمد مصطفي")
  await expect(dialog(page).getByText("أسماء متشابهة في السجل:")).toBeVisible()
  await expect(dialog(page).getByRole("listitem")).toHaveText(["أحمد مصطفى علي"])
  const submit = dialog(page).getByRole("button", { name: "إضافة المستفيد" })
  await expect(submit).toBeDisabled()
  await dialog(page).getByLabel("ليس أياً من هؤلاء، هذا شخص آخر").check()
  await submit.click()
  await expect(dialog(page)).toBeHidden()
  await expect(page.getByRole("row")).toHaveCount(3)
})

test("test_R31_sysadmin_reaches_no_phase2_screen_or_data", async ({ browser }) => {
  const page = await (await sessionFor(browser, SYSADMIN)).newPage()
  await page.goto("/")
  const sidebar = page.getByRole("navigation", { name: "القائمة الرئيسية" })
  await expect(sidebar).toBeVisible()
  for (const label of ["شجرة الحسابات", "السنوات والفترات", "السياسة المالية", "المستفيدون"]) {
    await expect(sidebar.getByText(label)).toHaveCount(0)
  }
  for (const path of ["accounts", "fiscal-years", "budget-items", "payees", "financial-setup"]) {
    expect((await get(page, `/api/${path}/`)).status, path).toBe(403)
  }
  await page.goto("/accounts/")
  await expect(page.getByText("ليست لديك صلاحية لهذه الشاشة.")).toBeVisible()
})

test("test_R69_offline_edit_keeps_the_text_and_disables_saving", async ({ browser }) => {
  const context = await sessionFor(browser, FM)
  const page = await context.newPage()
  await page.goto("/accounts/")
  await page.getByRole("button", { name: /11102/ }).click()
  await page.getByLabel("الاسم", { exact: true }).fill("اسم لم يُحفظ")
  await context.setOffline(true)
  await page.getByRole("button", { name: /الإشعارات/ }).click()
  await page.keyboard.press("Escape")
  const save = page.getByRole("button", { name: "حفظ التعديل" })
  await expect(save).toBeDisabled()
  await expect(save).toHaveAttribute("aria-describedby", /.+/)
  await expect(page.getByLabel("الاسم", { exact: true })).toHaveValue("اسم لم يُحفظ")
  let writes = 0
  page.on("request", (request) => {
    if (request.method() !== "GET") writes += 1
  })
  await context.setOffline(false)
  await page.getByRole("button", { name: "إعادة المحاولة" }).first().click()
  await expect(save).toBeEnabled()
  expect(writes).toBe(0)
  await context.close()
})

test.describe("شاشات المرحلة 2 في الوضعين", () => {
  const screens: [string, string, string][] = [
    [FM, "/setup/", "معالج الإعداد المالي"],
    [FM, "/accounts/", "شجرة الحسابات"],
    [FM, "/budget-items/", "بنود الموازنة"],
    [FM, "/years/", "السنوات والفترات"],
    [FM, "/financial-policy/", "السياسة المالية"],
    [CLERK, "/payees/", "المستفيدون"],
  ]
  for (const mode of ["light", "dark"] as const) {
    test(`test_R66_R67_phase2_screens_${mode}`, async ({ browser }) => {
      for (const [username, path, heading] of screens) {
        const context = await sessionFor(browser, username)
        const page = await context.newPage()
        await page.goto(path)
        await expect(page.getByRole("heading", { name: heading, level: 1 })).toBeVisible()
        await page.evaluate((m) => document.documentElement.setAttribute("data-theme", m), mode)
        await expect(page.locator("[aria-busy=true]")).toHaveCount(0)
        const row =
          path === "/accounts/"
            ? page.getByRole("row", { name: /54201/ })
            : page.locator("tbody tr").first()
        if (await row.count()) await row.click()
        await page.evaluate(() => Promise.all(document.getAnimations().map((a) => a.finished)))
        const { size, sample } = await minFontSize(page)
        expect(size, `${path}: أصغر نص: ${sample}`).toBeGreaterThanOrEqual(14)
        const result = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa"]).analyze()
        expect(
          result.violations.map(
            (v) => `${path} ${v.id}: ${v.nodes.map((n) => n.target.join(" ")).join(", ")}`
          )
        ).toEqual([])
        const name = path.replaceAll("/", "")
        await page.screenshot({ path: `test-results/phase2-${name}-${mode}.png` })
        await context.close()
      }
    })
  }
})
