/**
 * اختبارات المرحلة 5 في المتصفح (WORK_ORDER 21): شاشة قواعد الاستقطاع، واستقطاع السطر وصافيه، وما
 * يراه المستخدم حين تعيد حسبة يوم الصرف السند بنسخة جديدة. تعمل بعد المرحلة 2 على قاعدتها.
 */
import AxeBuilder from "@axe-core/playwright"
import { expect, test, type Browser, type Page } from "@playwright/test"

import { minFontSize, sessionFor } from "./helpers"
import { payTomorrow, reviseTomorrow, seedDeductions, seedRoute, seedVouchers } from "./seed"

const [CLERK, FM, AUDITOR, TREASURER] = ["e2e_clerk", "e2e_fm", "e2e_auditor", "e2e_treasurer"]
const PERSONAL = "دمغة المدفوعات للأفراد"
const TAX = "ضريبة الدخل الشخصي"
const REWARDS = [
  { account: "52202", amount: "300000", payee: "هالة إدريس محمد" },
  { account: "52202", amount: "200000", payee: "طارق النور علي" },
]

let recheck = 0
test.beforeAll(() => {
  seedRoute()
  seedDeductions()
})

const dialog = (page: Page) => page.getByRole("dialog")
const button = (page: Page, name: string) => page.getByRole("button", { name, exact: true })
const open = async (browser: Browser, username: string, path: string) => {
  const context = await sessionFor(browser, username)
  const page = await context.newPage()
  await page.goto(path)
  return page
}
/** تاريخ بعد يوم الخادم بعدد أيام، كما يُكتب في الحقل. */
const dayAfter = (page: Page, days: number) =>
  page.evaluate(async (count) => {
    const me = (await (await fetch("/api/auth/me/")).json()) as { today: string }
    const date = new Date(`${me.today}T00:00:00Z`)
    date.setUTCDate(date.getUTCDate() + count)
    return date.toISOString().slice(0, 10).split("-").reverse().join("/")
  }, days)
const ruleRow = (page: Page, name: string) =>
  page.getByRole("table", { name: "قواعد الاستقطاع" }).getByRole("row").filter({ hasText: name })

test("wizard step 4: rules are reviewed by the holder of the permission", async ({ browser }) => {
  const page = await open(browser, FM, "/setup/")
  await expect(
    page.getByRole("heading", { name: "4. قواعد الاستقطاع وشرائح الضريبة" })
  ).toBeVisible()
  await button(page, "أقرّ بمراجعة القواعد").click()
  await dialog(page).getByRole("button", { name: "تسجيل المراجعة" }).click()
  await expect(dialog(page)).toBeHidden()
  await expect(button(page, "أقرّ بمراجعة القواعد")).toHaveCount(0)
  await page.getByRole("link", { name: "قواعد الاستقطاع" }).last().click()
  await expect(page.getByRole("heading", { name: "قواعد الاستقطاع", level: 1 })).toBeVisible()
})

test("a new value takes effect from its date, and the effect is stated before saving", async ({
  browser,
}) => {
  ;[recheck = 0] = seedVouchers(["مكافأة لجنة المناقشات"], { signatures: 5, lines: REWARDS })
  const page = await open(browser, FM, "/deductions/")
  const row = ruleRow(page, PERSONAL)
  await expect(row).toContainText("1.00")
  await row.getByRole("button").click()
  await button(page, "تعديل القاعدة").click()
  await expect(dialog(page).getByText(/في مسار الاعتماد الآن/)).toBeVisible()
  const save = dialog(page).getByRole("button", { name: "حفظ النسخة" })
  await expect(save).toBeDisabled()
  await dialog(page).getByLabel("المبلغ").fill("5")
  const tomorrow = await dayAfter(page, 1)
  await dialog(page).getByLabel("تسري من").fill(tomorrow)
  await save.click()
  await expect(dialog(page)).toBeHidden()
  await expect(page.getByText("حُفظت النسخة الجديدة.")).toBeVisible()
  // القيمة اليوم كما هي، والقادمة بتاريخها.
  await expect(row).toContainText("1.00")
  await expect(row).toContainText(`تتغير في \u2066${tomorrow}\u2069`)
  await expect(page.getByRole("region", { name: "نسخة قادمة" })).toContainText("5.00")

  // نسخة ثانية بالتاريخ نفسه يرفضها الخادم، والمربع يبقى بما كُتب.
  await button(page, "تعديل القاعدة").click()
  await dialog(page).getByLabel("المبلغ").fill("7")
  await dialog(page).getByLabel("تسري من").fill(tomorrow)
  await save.click()
  await expect(dialog(page).getByRole("alert").first()).toBeVisible()
  await expect(dialog(page).getByLabel("المبلغ")).toHaveValue("7.00")
})

test("test_R69_rule_dialog_is_disabled_offline_and_sends_nothing_by_itself", async ({
  browser,
}) => {
  const page = await open(browser, FM, "/deductions/")
  await ruleRow(page, "دمغة المشتريات").getByRole("button").click()
  await button(page, "تعديل القاعدة").click()
  await dialog(page).getByLabel("المبلغ").fill("3")
  await dialog(page)
    .getByLabel("تسري من")
    .fill(await dayAfter(page, 1))
  const save = dialog(page).getByRole("button", { name: "حفظ النسخة" })
  await expect(save).toBeEnabled()
  const writes: string[] = []
  page.on("request", (request) => {
    if (request.method() !== "GET") writes.push(request.url())
  })
  // ضغطة المستخدم تكشف الانقطاع: ما كُتب يبقى، والزر يُعطَّل بسببه.
  await page.context().setOffline(true)
  await save.click()
  await expect(save).toBeDisabled()
  await expect(dialog(page).getByText("لا اتصال بالخادم")).toBeVisible()
  await expect(dialog(page).getByLabel("المبلغ")).toHaveValue("3.00")
  writes.length = 0
  await page.context().setOffline(false)
  await page.keyboard.press("Escape")
  await page.getByRole("button", { name: "إعادة المحاولة" }).first().click()
  await expect(button(page, "تعديل القاعدة")).toBeEnabled()
  await expect(ruleRow(page, "دمغة المشتريات")).not.toContainText("تتغير في")
  expect(writes).toEqual([])
})

test("tax brackets are entered contiguous, and a version that has not started is withdrawn", async ({
  browser,
}) => {
  const page = await open(browser, FM, "/deductions/")
  const row = ruleRow(page, TAX)
  await expect(row).toContainText("لم تُدخل")
  await expect(row).toContainText("معطَّلة")
  await row.getByRole("button").click()
  await button(page, "تعديل القاعدة").click()
  const box = dialog(page)
  await box.getByLabel("فوق، الشريحة 1").fill("1000")
  await box.getByRole("button", { name: "شريحة جديدة" }).click()
  await box.getByLabel("حتى، الشريحة 1").fill("5000")
  await box.getByLabel("النسبة، الشريحة 1").fill("5")
  // بداية الشريحة الثانية نهاية الأولى، ولا تُكتب.
  await expect(box.getByLabel("فوق، الشريحة 2")).toBeDisabled()
  await expect(box.getByLabel("فوق، الشريحة 2")).toHaveValue("5,000.00")
  await expect(box.getByLabel("حتى، الشريحة 2")).toBeDisabled()
  await box.getByLabel("النسبة، الشريحة 2").fill("٧.٥")
  await box.getByLabel("المبلغ الثابت، الشريحة 2").fill("200")
  await box.getByLabel("القاعدة مفعَّلة من تاريخ السريان").check()
  await box.getByLabel("تسري من").fill(await dayAfter(page, 10))
  await box.getByRole("button", { name: "حفظ النسخة" }).click()
  await expect(box).toBeHidden()
  const next = page.getByRole("region", { name: "نسخة قادمة" })
  await expect(next.getByRole("table", { name: "شرائح الضريبة" }).locator("tbody tr")).toHaveCount(
    2
  )
  await expect(next).toContainText("7.5")
  await expect(next).toContainText("بلا حد")

  await button(page, "سحب النسخة").click()
  await dialog(page).getByRole("button", { name: "سحب النسخة" }).click()
  await expect(page.getByText("سُحبت النسخة القادمة.")).toBeVisible()
  await expect(next).toHaveCount(0)
  await expect(row).toContainText("لم تُدخل")
})

test("auditor reads the rules without editing, and the clerk does not reach them", async ({
  browser,
}) => {
  const auditor = await open(browser, AUDITOR, "/deductions/")
  await ruleRow(auditor, "دمغة السلفة").getByRole("button").click()
  await expect(auditor.getByText(/تُفعَّل وتُوقف من/)).toBeVisible()
  await expect(auditor.getByRole("heading", { name: "نسخ القاعدة" })).toBeVisible()
  await expect(button(auditor, "تعديل القاعدة")).toHaveCount(0)

  const clerk = await open(browser, CLERK, "/")
  const nav = clerk.getByRole("navigation", { name: "القائمة الرئيسية" })
  await expect(nav).toBeVisible()
  await expect(nav.getByRole("link", { name: "قواعد الاستقطاع" })).toHaveCount(0)
  expect(await clerk.evaluate(async () => (await fetch("/api/deduction-rules/")).status)).toBe(403)
})

test("voucher form shows each line's deduction and net from the server", async ({ browser }) => {
  const [personal, purchase] = [
    ...seedVouchers(["مكافأة لجنة القبول"], { submit: false, lines: REWARDS }),
    ...seedVouchers(["ورق تصوير للامتحانات"], { submit: false }),
  ]
  const page = await open(browser, CLERK, `/vouchers/edit/?id=${personal}`)
  const lines = page.getByRole("table", { name: "سطور السند" })
  await expect(lines.locator("tbody tr").first()).toContainText("299,999.00")
  await expect(lines.locator("tbody tr").nth(1)).toContainText("199,999.00")
  await expect(lines.locator("tfoot")).toContainText("499,998.00")
  await expect(page.getByLabel("الاستقطاعات والدمغة")).toContainText(/2\.00\s*من مستفيدَين/)

  // مبلغ لم يحسبه الخادم بعد لا يُعرض بجانبه صافٍ قديم.
  let release = () => {}
  const held = new Promise<void>((resolve) => (release = resolve))
  await page.route("**/vouchers/preview/", async (route) => {
    await held
    await route.continue()
  })
  await page.getByLabel("الإجمالي، السطر 1").fill("400000")
  await expect(lines.locator("tbody tr").first()).not.toContainText("299,999.00")
  release()
  await expect(lines.locator("tbody tr").first()).toContainText("399,999.00")

  // المشتريات: الدمغة على الكلية فوق المبلغ، وصافي المورد كاملاً.
  await page.goto(`/vouchers/edit/?id=${purchase}`)
  await expect(lines.locator("tfoot")).toContainText("125,000.00")
  await expect(page.getByLabel("الاستقطاعات والدمغة")).toContainText(
    /1\.00\s*على الكلية · حساب\s*54210/
  )
  await expect(page.getByRole("table", { name: "القيد المتوقع" })).toContainText("125,001.00")
})

test("test_R26_R48_changed_rule_opens_a_version_and_the_old_numbers_stay", async ({ browser }) => {
  // تنبيه قبل الصرف حين تكون القاعدة قد تغيّرت. الخادم يقرره، وهنا عرضه وحده.
  const treasurer = await open(browser, TREASURER, "/")
  await treasurer.route(`**/api/vouchers/${recheck}/`, async (route) => {
    const response = await route.fetch()
    await route.fulfill({ response, json: { ...(await response.json()), will_recheck: true } })
  })
  await treasurer.goto(`/vouchers/view/?id=${recheck}`)
  await expect(treasurer.getByText(/تغيّرت قاعدة استقطاع بعد إرسال هذا السند/)).toBeVisible()

  expect(payTomorrow(recheck)).toBe("IN_APPROVAL|FINANCE_MANAGER|2")
  const fm = await open(browser, FM, `/vouchers/view/?id=${recheck}`)
  const changes = fm.getByLabel("ما تغيّر")
  await expect(changes).toContainText("299,999.00")
  await expect(changes).toContainText("299,995.00")
  await expect(fm.getByText(/لا يُدفع الجديد قبل اعتماده/)).toBeVisible()
  // ما يعتمده أمامه أرقام النسخة الجديدة نفسها، في السطور والملخص والقيد.
  await expect(fm.getByRole("table", { name: "سطور السند" }).locator("tfoot")).toContainText(
    "499,990.00"
  )
  await expect(fm.getByRole("table", { name: "قيد السند" })).toContainText("499,990.00")
  await expect(button(fm, "موافقة")).toBeVisible()

  // النسخة الأولى بأرقامها القديمة.
  const versions = fm.getByRole("listitem").filter({ hasText: /^نسخة/ })
  await versions
    .filter({ hasText: /نسخة\s*1/ })
    .first()
    .getByRole("button", { name: "عرض" })
    .click()
  const frozen = fm.getByRole("list", { name: "استقطاعات النسخة" })
  await expect(frozen.getByRole("listitem")).toHaveCount(2)
  await expect(frozen.getByRole("listitem").first()).toContainText("1.00")
  await expect(fm.getByText(/حُسبت في/)).toContainText("499,998.00")

  await treasurer.unroute(`**/api/vouchers/${recheck}/`)
  await treasurer.reload()
  await expect(treasurer.getByRole("heading", { level: 1 })).toBeVisible()
  await expect(button(treasurer, "صرف")).toHaveCount(0)
})

test.describe("شاشات المرحلة 5 في الوضعين", () => {
  let draft = 0
  let changed = 0
  test.beforeAll(() => {
    ;[draft = 0] = seedVouchers(["مكافأة لجنة الكنترول"], { submit: false, lines: REWARDS })
    ;[changed = 0] = seedVouchers(["مكافأة لجنة التحكيم"], { signatures: 5, lines: REWARDS })
    reviseTomorrow("STAMP_PERSONAL", "5")
    payTomorrow(changed)
  })
  for (const mode of ["light", "dark"] as const) {
    test(`test_R66_R67_phase5_screens_${mode}`, async ({ browser }) => {
      const screens: [string, string, string][] = [
        [FM, "rules", "/deductions/"],
        [FM, "edit", "/deductions/"],
        [FM, "brackets", "/deductions/"],
        [CLERK, "form", `/vouchers/edit/?id=${draft}`],
        [FM, "recheck", `/vouchers/view/?id=${changed}`],
        [FM, "inbox", "/inbox/"],
        [FM, "print", `/vouchers/print/?id=${changed}`],
        [FM, "setup", "/setup/"],
      ]
      for (const [username, name, address] of screens) {
        const page = await open(browser, username, address)
        await expect(page.getByRole("heading", { level: 1 })).toBeVisible()
        await page.evaluate((m) => document.documentElement.setAttribute("data-theme", m), mode)
        await expect(page.locator("main [aria-busy=true]")).toHaveCount(0)
        if (address === "/deductions/") {
          await ruleRow(page, name === "brackets" ? TAX : PERSONAL)
            .getByRole("button")
            .click()
          if (name !== "rules") await button(page, "تعديل القاعدة").click()
          if (name === "brackets") {
            await dialog(page).getByRole("button", { name: "شريحة جديدة" }).click()
          }
        }
        if (name === "inbox") {
          await page.getByRole("button", { name: "مكافأة لجنة التحكيم" }).click()
          await expect(button(page, "موافقة")).toBeVisible()
        }
        if (name === "form") await expect(page.getByLabel("الاستقطاعات والدمغة")).toBeVisible()
        await page.evaluate(() =>
          Promise.allSettled(document.getAnimations().map((a) => a.finished))
        )
        const { size, sample } = await minFontSize(page)
        expect(size, `${name}: أصغر نص: ${sample}`).toBeGreaterThanOrEqual(14)
        const result = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa"]).analyze()
        expect(
          result.violations.map(
            (v) => `${name} ${v.id}: ${v.nodes.map((n) => n.target.join(" ")).join(", ")}`
          )
        ).toEqual([])
        const height = await page.evaluate(() => document.documentElement.scrollHeight)
        await page.setViewportSize({ width: 1440, height: Math.max(900, height) })
        await page.mouse.move(0, 0)
        await page.screenshot({ path: `test-results/phase5-${name}-${mode}.png` })
        await page.context().close()
      }
    })
  }
})
