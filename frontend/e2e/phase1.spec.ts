/**
 * اختبارات قبول المرحلة 1 في المتصفح (WORK_ORDER 21): معالج الإعداد، تأكيد العميد،
 * الإنابة، حدود الاطلاع. تعمل بالترتيب على قاعدة بيانات فارغة: المعالج ينشئ العميد أولاً.
 */
import AxeBuilder from "@axe-core/playwright"
import { expect, test, type Page } from "@playwright/test"

import {
  expectNoAccess,
  PDF_FILE,
  VIEWER,
  login,
  minFontSize,
  password,
  review,
  sessionFor,
} from "./helpers"
import { seedStaff } from "./seed"

const SYSADMIN = "e2e_sysadmin"
const DEAN = "e2e_dean"
const FM = "e2e_fm"
const FM_DEPUTY = "e2e_fm_deputy"
const NEW_PASSWORD = "Changed-pass-86420"

test.describe.configure({ mode: "serial" })

let financialAttachment = 0

/** طلب من الصفحة نفسها بجلستها ورمز CSRF، كما ترسله الواجهة. */
async function api(page: Page, method: string, path: string, body?: unknown) {
  return page.evaluate(
    async ([m, p, b]) => {
      const token = /csrftoken=([^;]+)/.exec(document.cookie)?.[1] ?? ""
      const response = await fetch(p as string, {
        method: m as string,
        headers: { "Content-Type": "application/json", "X-CSRFToken": token },
        body: b === undefined ? undefined : JSON.stringify(b),
      })
      const text = await response.text()
      return { status: response.status, body: text ? JSON.parse(text) : null }
    },
    [method, path, body] as const
  )
}

const dialog = (page: Page) => page.getByRole("dialog")

test("test_R31_dashboard_of_a_new_system_leads_the_admin_to_the_wizard", async ({ browser }) => {
  const context = await sessionFor(browser, SYSADMIN)
  const page = await context.newPage()
  await page.goto("/")
  const main = page.getByRole("main")
  await expect(main.getByRole("heading", { name: "تقدّم الإعداد" })).toBeVisible()
  await expect(main.getByText("الخطوة التالية")).toHaveCount(1)
  await expect(main.getByRole("listitem").filter({ hasText: "المستخدمون وأدوارهم" })).toContainText(
    "لم تبدأ"
  )
  await expect(main.getByRole("listitem").filter({ hasText: "أدوار توقيع شاغرة" })).toContainText(
    "المدير المالي"
  )
  await expect(main.getByRole("listitem").filter({ hasText: "عامل المهام" })).toContainText("متوقف")
  await review(page, "phase1-admin-dashboard-new")

  // الهاتف: البطاقات تحت بعضها ولا تمرير أفقياً.
  await page.setViewportSize({ width: 390, height: 844 })
  const spill = await page.evaluate(
    () => document.documentElement.scrollWidth - document.documentElement.clientWidth
  )
  expect(spill).toBeLessThanOrEqual(0)
  await page.screenshot({
    path: `test-results/${process.env.E2E_LANE ?? "run"}-admin-dashboard-phone.png`,
    fullPage: true,
  })
  await page.setViewportSize({ width: 1440, height: 900 })

  await main.getByRole("link", { name: "بيانات المؤسسة" }).click()
  await expect(page.getByRole("heading", { name: "معالج الإعداد" })).toBeVisible()
  await context.close()
})

test("setup wizard: org data, then the first dean by board decision without confirmation", async ({
  browser,
}) => {
  const context = await sessionFor(browser, SYSADMIN)
  const page = await context.newPage()
  await page.goto("/admin/setup/")
  await expect(page.getByRole("heading", { name: "معالج الإعداد" })).toBeVisible()

  await page.getByLabel("اسم المؤسسة").fill("كلية الاختبار")
  await page.getByLabel("اسم العملة الأساسية").fill("جنيه")
  await page.getByRole("button", { name: "حفظ بيانات المؤسسة" }).click()
  await expect(page.getByText("حُفظت بيانات المؤسسة.")).toBeVisible()

  // بلا قرار مرفق: الزر معطَّل بسببه.
  await expect(page.getByRole("button", { name: "إنشاء حساب العميد" })).toBeDisabled()
  await expect(page.getByText("أرفق قرار مجلس الأمناء أولاً.")).toBeVisible()
  await page.getByLabel("الاسم الكامل").fill("عميد الاختبار")
  await page.getByLabel("اسم المستخدم").fill(DEAN)
  await page.getByLabel("كلمة مرور مؤقتة").fill(password())
  // في الخطوة الأولى حقل الشعار، وهذا حقل القرار.
  await page.getByLabel("إرفاق ملف PDF أو صورة").setInputFiles(PDF_FILE)
  await expect(page.getByText(PDF_FILE.name)).toBeVisible()
  await page.getByRole("button", { name: "إنشاء حساب العميد" }).click()
  await expect(page.getByText("أُنشئ حساب العميد.")).toBeVisible()

  // الإنشاء الأول سارٍ بلا تأكيد، ومسجَّل.
  await page.goto("/admin/access/")
  const row = page.getByRole("row").filter({ hasText: "عميد الاختبار" })
  await expect(row.getByText("سارٍ")).toBeVisible()
  await expect(row.getByRole("link", { name: PDF_FILE.name })).toBeVisible()
  await page.goto("/login/")
  await context.close()

  financialAttachment = seedStaff().financialAttachment
})

/** صورة PNG بالمقاس المطلوب، تُرسم في المتصفح نفسه. */
async function picture(page: Page, width: number, height: number, color: string) {
  const data = await page.evaluate(
    ([w, h, fill]) => {
      const canvas = document.createElement("canvas")
      canvas.width = w as number
      canvas.height = h as number
      const pen = canvas.getContext("2d")!
      pen.fillStyle = fill as string
      pen.beginPath()
      pen.ellipse(
        canvas.width / 2,
        canvas.height / 2,
        (w as number) / 2,
        (h as number) / 2,
        0,
        0,
        7
      )
      pen.fill()
      return canvas.toDataURL("image/png").split(",")[1]!
    },
    [width, height, color] as const
  )
  return { name: "logo.png", mimeType: "image/png", buffer: Buffer.from(data, "base64") }
}

type AppManifest = { icons: { src: string; sizes: string }[] } & Record<string, unknown>

/** ملف التعريف وملفات أيقوناته كما تصل المتصفح، ومعها أيقونة Apple. */
async function appIcon(page: Page) {
  const manifest = (await (await page.request.get("/manifest.webmanifest")).json()) as AppManifest
  const files: Buffer[] = []
  for (const src of [...manifest.icons.map((icon) => icon.src), "/icons/apple-touch-icon.png"]) {
    const response = await page.request.get(src)
    expect(response.headers()["content-type"], src).toBe("image/png")
    files.push(await response.body())
  }
  const { icons, ...rest } = manifest
  return { icons: icons.map((icon) => icon.src), rest, files }
}

test("test_R67_admin_sets_the_institution_logo_from_the_settings", async ({ browser }) => {
  const context = await sessionFor(browser, SYSADMIN)
  const page = await context.newPage()
  await page.goto("/admin/settings/")
  await expect(page.getByText("لا شعار بعد")).toBeVisible()
  const plain = await appIcon(page)
  const shown = page.locator('nav[aria-label="القائمة الرئيسية"] img')
  await expect(shown).toHaveCount(0)

  // ما ليس صورة يُرفض قبل رفعه، بسببه.
  await page.getByLabel("رفع الشعار").setInputFiles(PDF_FILE)
  await expect(page.getByText("تعذّرت قراءة الصورة.")).toBeVisible()

  // صورة كبيرة تُصغَّر في المتصفح ولا تُقص.
  await page.getByLabel("رفع الشعار").setInputFiles(await picture(page, 1500, 1000, "#1f7a4d"))
  await expect(page.getByText("حُفظ الشعار.")).toBeVisible()
  await expect(shown).toBeVisible()
  const size = () =>
    shown.evaluate((img: HTMLImageElement) => [img.naturalWidth, img.naturalHeight])
  await expect.poll(size).toEqual([512, 341])
  const first = await shown.getAttribute("src")

  // أيقونة التطبيق تُرسم منه بكل مقاساتها، وبقية ملف التعريف كما بناها الإعداد (السؤال 273).
  const branded = await appIcon(page)
  expect(branded.rest).toEqual(plain.rest)
  const version = first!.split("?")[1]!
  expect(branded.icons).toEqual(plain.icons.map((src) => `${src}?${version}`))
  branded.files.forEach((file, index) => expect(file.equals(plain.files[index]!)).toBe(false))
  await expect(page.getByAltText("أيقونة التطبيق الحالية")).toHaveAttribute(
    "src",
    `/icons/icon-192.png?${version}`
  )

  // المتصفح نفسه يقرأ ملف التعريف الجديد بلا خطأ، من صفحة يديرها عامل الخدمة.
  await page.reload()
  await page.evaluate(() => navigator.serviceWorker.ready)
  const browserView = await (await context.newCDPSession(page)).send("Page.getAppManifest")
  expect(browserView.errors).toEqual([])
  expect(browserView.data).toContain(version)

  // شاشة الدخول تعرضه لمن لم يدخل بعد.
  const visitor = await (await browser.newContext()).newPage()
  await visitor.goto("/login/")
  await expect(visitor.locator(`img[src="${first}"]`)).toBeVisible()
  await review(visitor, "login-logo")

  await page.getByRole("button", { name: "إزالة الشعار" }).click()
  await dialog(page).getByRole("button", { name: "إزالة الشعار" }).click()
  await expect(dialog(page)).toBeHidden()
  await expect(shown).toHaveCount(0)
  expect(await appIcon(page)).toEqual(plain)

  // يبقى لبقية الاختبارات: كل شاشة ومطبوع بعده يُراجع والشعار فيه.
  await page.getByLabel("رفع الشعار").setInputFiles(await picture(page, 600, 600, "#8a1538"))
  await expect.poll(size).toEqual([512, 512])
  expect(await shown.getAttribute("src")).not.toBe(first)
  await visitor.context().close()
  await context.close()
})

test("test_R32_role_is_not_effective_until_the_dean_confirms", async ({ browser }) => {
  // فيه انتظار سؤال دوري كل نصف دقيقة.
  test.setTimeout(90_000)
  const admin = await (await sessionFor(browser, SYSADMIN)).newPage()
  await admin.goto("/admin/users/")
  await admin.getByRole("button", { name: "مستخدم جديد" }).click()
  await dialog(admin).getByLabel("الاسم الكامل").fill("معدّ جديد")
  await dialog(admin).getByLabel("اسم المستخدم").fill("e2e_payroll")
  await dialog(admin).getByLabel("كلمة مرور مؤقتة").fill(password())
  await dialog(admin).getByRole("button", { name: "إنشاء الحساب" }).click()
  await expect(dialog(admin)).toBeHidden()
  await expect(admin.getByRole("row").filter({ hasText: "معدّ جديد" })).toContainText("بلا دور")

  await admin.goto("/admin/access/")
  await admin.getByRole("button", { name: "طلب إسناد دور" }).click()
  await dialog(admin).getByLabel("المستخدم").selectOption({ label: "معدّ جديد" })
  // ما شُغل من الأدوار الفردية لا يُعرض للإسناد ثانية، وما يحمله أكثر من مستخدم يبقى (R33).
  const offered = dialog(admin).getByLabel("الدور").locator("option")
  await expect(offered.filter({ hasText: "موظف المصروفات" })).toHaveCount(1)
  await expect(offered.filter({ hasText: "المدير المالي" })).toHaveCount(0)
  await dialog(admin).getByLabel("الدور").selectOption({ label: "معدّ الرواتب" })
  await dialog(admin).getByRole("button", { name: "إرسال الطلب" }).click()
  await expect(dialog(admin)).toBeHidden()
  await expect(admin.getByRole("row").filter({ hasText: "معدّ جديد" })).toContainText(
    "بانتظار التأكيد"
  )
  // ومن طُلب له دور لا يعود إلى القائمة.
  await admin.getByRole("button", { name: "طلب إسناد دور" }).click()
  await expect(
    dialog(admin).getByLabel("المستخدم").locator("option", { hasText: "معدّ جديد" })
  ).toHaveCount(0)
  await admin.keyboard.press("Escape")

  // صاحب الحساب يدخل بكلمته المؤقتة: يغيّرها أولاً، ثم يجد نفسه بلا دور.
  const userContext = await browser.newContext()
  const user = await userContext.newPage()
  await user.goto("/login/")
  await user.getByLabel("اسم المستخدم").fill("e2e_payroll")
  await user.getByLabel("كلمة المرور").fill(password())
  await user.getByRole("button", { name: "دخول" }).click()
  await expect(user.getByRole("heading", { name: "غيّر كلمة المرور المؤقتة" })).toBeVisible()
  expect((await api(user, "GET", "/api/delegations/")).body.code).toBe("PASSWORD_CHANGE_REQUIRED")
  // خطوة من الدخول: لا قائمة جانبية لا يُفتح منها شيء.
  await expect(user.getByRole("navigation", { name: "القائمة الرئيسية" })).toHaveCount(0)
  await review(user, "phase1-temporary-password")
  await user.getByLabel("كلمة المرور الحالية").fill(password())
  await user.getByLabel("كلمة المرور الجديدة").fill(NEW_PASSWORD)
  await user.getByLabel("أعد كتابتها").fill(NEW_PASSWORD)
  await user.getByRole("button", { name: "تغيير كلمة المرور" }).click()
  await expect(user.getByRole("heading", { name: "لوحة التحكم" })).toBeVisible()
  const sidebar = user.getByRole("navigation", { name: "القائمة الرئيسية" })
  await expect(sidebar).toContainText("بلا دور")
  // لا لوحة فارغة: يعرف ما ينتظره.
  await expect(user.getByText("حسابك ينتظر دوره")).toBeVisible()
  await review(user, "phase1-no-role")

  // العميد يؤكد من شاشته.
  const dean = await (await sessionFor(browser, DEAN)).newPage()
  await dean.goto("/confirmations/")
  const item = dean.getByRole("listitem").filter({ hasText: "معدّ جديد" })
  await expect(item).toContainText("معدّ الرواتب")
  await item.getByRole("button", { name: "تأكيد" }).click()
  await dialog(dean).getByRole("button", { name: "تأكيد إسناد دور" }).click()
  await expect(dialog(dean)).toBeHidden()
  await expect(dean.getByText("لا شيء ينتظر تأكيدك")).toBeVisible()

  // دون إعادة تحميل: صفحته تسأل كل نصف دقيقة.
  await expect(sidebar).toContainText("معدّ الرواتب", { timeout: 40_000 })
  await expect(user.getByText("حسابك ينتظر دوره")).toHaveCount(0)
  await userContext.close()
})

test("test_R34_delegation_suspends_the_principal_until_he_ends_it", async ({ browser }) => {
  const fm = await (await sessionFor(browser, FM)).newPage()
  const deputy = await (await sessionFor(browser, FM_DEPUTY)).newPage()
  await fm.goto("/delegations/")
  const today = (await api(fm, "GET", "/api/auth/me/")).body.today as string

  // النائب خارج إنابة مفعَّلة لا ينفّذ شيئاً.
  await deputy.goto("/")
  await expect(deputy.getByText("حساب نائب خامل")).toBeVisible()
  const idle = await api(deputy, "PUT", "/api/financial-policy/", { go_live_date: today })
  expect(idle.status).toBe(403)
  expect(idle.body.code).toBe("DEPUTY_IDLE")

  await fm.getByRole("button", { name: "طلب إنابة" }).click()
  await expect(dialog(fm).getByLabel("النائب")).toHaveValue("نائب المدير المالي")
  await dialog(fm).getByLabel("السبب").fill("إجازة سنوية")
  await dialog(fm).getByRole("button", { name: "إرسال طلب الإنابة" }).click()
  await expect(dialog(fm)).toBeHidden()
  await expect(fm.getByRole("row").filter({ hasText: "إجازة سنوية" })).toContainText(
    "بانتظار التأكيد"
  )
  // مطلوبة لم تؤكَّد: النائب ما زال خاملاً، والأصيل يوقّع.
  expect((await api(deputy, "PUT", "/api/financial-policy/", { go_live_date: today })).status).toBe(
    403
  )

  const dean = await (await sessionFor(browser, DEAN)).newPage()
  await dean.goto("/confirmations/")
  const item = dean.getByRole("listitem").filter({ hasText: "إجازة سنوية" })
  await item.getByRole("button", { name: "تأكيد" }).click()
  await dialog(dean).getByRole("button", { name: "تأكيد إنابة" }).click()
  await expect(dialog(dean)).toBeHidden()

  // خلالها: الأصيل لا ينفّذ، والنائب ينفّذ.
  await fm.reload()
  await expect(fm.getByText("توقيعك معطَّل")).toBeVisible()
  const suspended = await api(fm, "PUT", "/api/financial-policy/", { go_live_date: today })
  expect(suspended.status).toBe(403)
  expect(suspended.body.code).toBe("DELEGATION_ACTIVE")
  await deputy.reload()
  await expect(deputy.getByText("تنوب عن المدير المالي للاختبار")).toBeVisible()
  expect((await api(deputy, "PUT", "/api/financial-policy/", { go_live_date: today })).status).toBe(
    200
  )

  // الأصيل ينهيها، فيعود توقيعه ويعود النائب خاملاً.
  await fm.getByRole("button", { name: "إنهاء الإنابة" }).click()
  await dialog(fm).getByRole("button", { name: "إنهاء الإنابة" }).click()
  await expect(dialog(fm)).toBeHidden()
  await expect(fm.getByText("توقيعك معطَّل")).toBeHidden()
  await expect(fm.getByRole("row").filter({ hasText: "إجازة سنوية" })).toContainText("منتهية")
  expect((await api(fm, "PUT", "/api/financial-policy/", { go_live_date: today })).status).toBe(200)
  await deputy.reload()
  await expect(deputy.getByText("حساب نائب خامل")).toBeVisible()
  expect((await api(deputy, "PUT", "/api/financial-policy/", { go_live_date: today })).status).toBe(
    403
  )
})

test("test_R52_viewer_reads_aggregate_but_not_an_attachment_by_direct_link", async ({ page }) => {
  await login(page, VIEWER)
  expect((await api(page, "GET", "/api/reports/overview/")).status).toBe(200)
  const file = await page.request.get(`/files/${financialAttachment}/`)
  expect(file.status()).toBe(404)
  expect(file.headers()["cache-control"]).toBe("no-store")
  // لا بند إدارة في قائمته، ولا تُفتح شاشته لو كتب عنوانها.
  await expect(page.getByRole("link", { name: "المستخدمون" })).toHaveCount(0)
  await expectNoAccess(page, "/admin/users/", "/api/users/")
})

test("test_R31_sysadmin_writes_no_financial_table_and_sees_no_values", async ({ browser }) => {
  const admin = await (await sessionFor(browser, SYSADMIN)).newPage()
  await admin.goto("/audit/")
  const today = (await api(admin, "GET", "/api/auth/me/")).body.today as string
  const denied = await api(admin, "PUT", "/api/financial-policy/", { go_live_date: today })
  expect(denied.status).toBe(403)
  expect(denied.body.code).toBe("FINANCIAL_WRITE_DENIED")
  expect((await api(admin, "GET", "/api/reports/overview/")).status).toBe(403)
  expect((await admin.request.get(`/files/${financialAttachment}/`)).status()).toBe(404)

  // الحدث المالي يظهر له بنوعه ووقته وفاعله، بلا قيم.
  await admin.getByRole("row").filter({ hasText: "تحديد تاريخ بدء التشغيل" }).first().click()
  await expect(admin.getByText("قيمه خارج نطاق مدير النظام")).toBeVisible()
  await expect(admin.getByText("go_live_date")).toHaveCount(0)
  // وأحداث نطاقه بقيمها.
  await admin.getByRole("row").filter({ hasText: "طلب إسناد دور" }).first().click()
  await expect(admin.getByText("قيمه خارج نطاق مدير النظام")).toBeHidden()
  await expect(admin.getByText("بعد", { exact: true })).toBeVisible()

  // العميد يرى السجل كاملاً.
  const dean = await (await sessionFor(browser, DEAN)).newPage()
  await dean.goto("/audit/")
  await dean.getByRole("row").filter({ hasText: "تحديد تاريخ بدء التشغيل" }).first().click()
  await expect(dean.getByText("go_live_date").first()).toBeVisible()

  // لوحة Django admin: لمدير النظام وحده، ولا جدول مالي فيها.
  await admin.goto("/api/sys-panel/")
  await expect(admin.getByText("حالة النظام")).toBeVisible()
  const html = await admin.content()
  for (const forbidden of ["Journal", "Financial", "Audit", "Users"])
    expect(html).not.toContain(forbidden)
  await dean.goto("/api/sys-panel/")
  await expect(dean).toHaveURL(/\/login\/$/)
})

test("test_R52_a_page_outside_the_menu_says_so_and_asks_for_no_data", async ({ browser }) => {
  // السؤال 290: من كتب عنوان صفحة ليست في قائمته لا تُفتح له، ولا يُطلب من بياناتها شيء.
  const page = await (await sessionFor(browser, FM)).newPage()
  const asked: string[] = []
  page.on("request", (request) => asked.push(new URL(request.url()).pathname))
  for (const path of ["/admin/users/", "/admin/access/"]) {
    await page.goto(path)
    await expect(page.getByRole("heading", { level: 1 })).toHaveText("لا صلاحية لهذه الصفحة")
    await expect(page.locator("main")).not.toContainText("e2e_")
  }
  await page.waitForLoadState("networkidle")
  for (const path of ["users", "role-assignments", "permission-grants", "access/catalog"])
    expect(asked).not.toContain(`/api/${path}/`)
  expect((await page.request.get("/api/users/")).status()).toBe(403)

  for (const mode of ["light", "dark"] as const) {
    await page.evaluate((m) => document.documentElement.setAttribute("data-theme", m), mode)
    await page.evaluate(() => Promise.all(document.getAnimations().map((a) => a.finished)))
    expect((await minFontSize(page)).size).toBeGreaterThanOrEqual(14)
    const result = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa"]).analyze()
    expect(result.violations.map((v) => v.id)).toEqual([])
    await page.screenshot({ path: `test-results/phase1-no-access-${mode}.png`, fullPage: true })
  }
  await page.locator("main").getByRole("link", { name: "العودة إلى لوحة التحكم" }).click()
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("لوحة التحكم")
  // ما يخصه وحده يُفتح ولو لم يكن في القائمة.
  await page.goto("/account/")
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("حسابي")
})

test.describe("شاشات المرحلة 1 في الوضعين", () => {
  const screens: [string, string, string][] = [
    [SYSADMIN, "/admin/setup/", "معالج الإعداد"],
    [SYSADMIN, "/admin/users/", "المستخدمون"],
    [SYSADMIN, "/admin/access/", "الأدوار والصلاحيات"],
    [SYSADMIN, "/admin/settings/", "الإعدادات"],
    [SYSADMIN, "/delegations/", "الإنابة"],
    [SYSADMIN, "/audit/", "سجل التدقيق"],
    [DEAN, "/confirmations/", "طلبات تنتظر تأكيدي"],
    [DEAN, "/account/", "حسابي"],
  ]
  for (const mode of ["light", "dark"] as const) {
    test(`test_R66_R67_phase1_screens_${mode}`, async ({ browser }) => {
      for (const [username, path, heading] of screens) {
        const context = await sessionFor(browser, username)
        const page = await context.newPage()
        await page.goto(path)
        await expect(page.getByRole("heading", { name: heading, level: 1 })).toBeVisible()
        // الوضع يُضبط في الصفحة وحدها: تفضيل الحساب لا يُمس، فلا يتسرب إلى اختبار آخر.
        await page.evaluate((m) => document.documentElement.setAttribute("data-theme", m), mode)
        await expect(page.locator("[aria-busy=true]")).toHaveCount(0)
        const firstRow = page.locator("tbody tr").first()
        if (await firstRow.count()) await firstRow.click()
        // الألوان تنتقل بمدة الحالة عند تبديل الوضع: يُفحص التباين بعد أن تستقر.
        await page.evaluate(() => Promise.all(document.getAnimations().map((a) => a.finished)))
        const { size, sample } = await minFontSize(page)
        expect(size, `${path}: أصغر نص: ${sample}`).toBeGreaterThanOrEqual(14)
        const result = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa"]).analyze()
        expect(
          result.violations.map(
            (v) => `${path} ${v.id}: ${v.nodes.map((n) => n.target.join(" ")).join(", ")}`
          )
        ).toEqual([])
        const name = path.replaceAll("/", "-").replace(/^-|-$/g, "")
        await page.screenshot({ path: `test-results/phase1-${name}-${mode}.png`, fullPage: true })
        await context.close()
      }
    })
  }
})
