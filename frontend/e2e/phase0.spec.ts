/**
 * اختبارات قبول المرحلة 0 (WORK_ORDER 21) في المتصفح.
 */
import AxeBuilder from "@axe-core/playwright"
import { expect, test, type Page } from "@playwright/test"

import {
  ADMIN,
  lightToken,
  login,
  minFontSize,
  password,
  review,
  scanQr,
  totp,
  totpWindow,
  VIEWER,
} from "./helpers"

async function setMode(page: Page, mode: "light" | "dark") {
  const current = await page.locator("html").getAttribute("data-theme")
  if (current === mode) return
  const saved = page.waitForResponse((r) => r.url().includes("/api/auth/me/preferences/") && r.ok())
  await page
    .getByRole("button", { name: mode === "dark" ? "الوضع الداكن" : "الوضع الفاتح" })
    .click()
  await expect(page.locator("html")).toHaveAttribute("data-theme", mode)
  await saved
}

async function axe(page: Page) {
  const result = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa"]).analyze()
  return result.violations.map(
    (v) => `${v.id}: ${v.nodes.map((n) => n.target.join(" ")).join(", ")}`
  )
}

test.describe("الاتجاه والخط والوضعان", () => {
  for (const mode of ["light", "dark"] as const) {
    test(`test_R66_login_min_font_14_${mode}`, async ({ page }) => {
      await page.emulateMedia({ colorScheme: mode })
      await page.goto("/login/")
      await expect(page.locator("html")).toHaveAttribute("data-theme", mode)
      await expect(page.locator("html")).toHaveAttribute("dir", "rtl")
      await expect(page.locator("html")).toHaveAttribute("lang", "ar")
      await expect(page.getByRole("button", { name: "دخول" })).toBeEnabled()
      // الزر يتلوّن حين يعمل كود الصفحة. التباين يُقاس بعد أن يستقر لونه.
      await page.evaluate(() => Promise.all(document.getAnimations().map((a) => a.finished)))
      const { size, sample } = await minFontSize(page)
      expect(size, `أصغر نص: ${sample}`).toBeGreaterThanOrEqual(14)
      expect(await axe(page)).toEqual([])
      await page.screenshot({ path: `test-results/login-${mode}.png`, fullPage: true })
    })

    test(`test_R66_shell_min_font_14_${mode}`, async ({ page }) => {
      await login(page)
      await setMode(page, mode)
      await expect(page.getByRole("heading", { name: "لوحة التحكم" })).toBeVisible()
      const { size, sample } = await minFontSize(page)
      expect(size, `أصغر نص: ${sample}`).toBeGreaterThanOrEqual(14)
      expect(await axe(page)).toEqual([])
      await page.screenshot({ path: `test-results/shell-${mode}.png`, fullPage: true })
    })
  }

  test("test_R65_code_is_direction_isolated", async ({ page }) => {
    await login(page)
    const code = page.locator("header p .bidi-isolate").first()
    await expect(code).toHaveCSS("direction", "ltr")
    await expect(code).toHaveCSS("unicode-bidi", "isolate")
    await expect(code).toHaveText(/^\d{2}\/\d{2}\/\d{4}$/)
  })
})

test("the sign-in page fits every width, and shows what was typed only when asked", async ({
  page,
}) => {
  await page.goto("/login/")
  await expect(page.getByRole("button", { name: "دخول", exact: true })).toBeEnabled()
  await review(page, "login")
  const field = page.getByLabel("كلمة المرور")
  await field.fill("typed-here")
  await expect(field).toHaveAttribute("type", "password")
  const eye = page.getByRole("button", { name: "إظهار المكتوب" })
  await eye.click()
  await expect(field).toHaveAttribute("type", "text")
  await expect(field).toHaveValue("typed-here")
  await expect(eye).toHaveAttribute("aria-pressed", "true")
  await eye.click()
  await expect(field).toHaveAttribute("type", "password")
})

test("a sign-in before the page's code arrives never puts the password in the address", async ({
  page,
}) => {
  const asked: string[] = []
  page.on("request", (request) => asked.push(`${request.method()} ${request.url()}`))
  await page.route("**/_next/**/*.js", (route) => route.abort())
  await page.goto("/login/")
  await page.getByLabel("اسم المستخدم").fill(VIEWER)
  await page.getByLabel("كلمة المرور").fill("not-a-real-one")
  await expect(page.getByRole("button", { name: "دخول" })).toBeDisabled()
  await page.getByLabel("كلمة المرور").press("Enter")
  // ولو أُرسل النموذج رغم ذلك فليس في العنوان.
  const sent = page.waitForRequest((request) => request.isNavigationRequest())
  await page.evaluate(() => document.querySelector("form")!.submit())
  expect((await sent).method()).toBe("POST")
  await page.waitForLoadState()
  expect(asked.filter((line) => line.includes("not-a-real-one"))).toEqual([])
  expect(page.url()).not.toContain("not-a-real-one")
})

test("theme choice is saved to the account and returns after a new login", async ({ browser }) => {
  const first = await browser.newContext({ colorScheme: "light" })
  const page = await first.newPage()
  await login(page)
  await setMode(page, "dark")
  await first.close()

  // جهاز آخر: تخزين فارغ وإعداد الجهاز فاتح. الوضع يأتي من الحساب.
  const second = await browser.newContext({ colorScheme: "light" })
  const other = await second.newPage()
  await login(other)
  await expect(other.locator("html")).toHaveAttribute("data-theme", "dark")
  await setMode(other, "light")
  await second.close()
})

/** ما يقرؤه تطبيق المصادقة من الرمز: عنوانه واسم الحساب والمفتاح. */
function readLink(link: string) {
  const url = new URL(link)
  expect(url.protocol + "//" + url.host).toBe("otpauth://totp")
  expect(url.searchParams.get("issuer")).toBeTruthy()
  // القيم التي تفترضها كل التطبيقات، وبعضها يتجاهل غيرها.
  expect(url.searchParams.get("algorithm")).toBe("SHA1")
  expect(url.searchParams.get("digits")).toBe("6")
  expect(url.searchParams.get("period")).toBe("30")
  return { account: decodeURIComponent(url.pathname), secret: url.searchParams.get("secret")! }
}

const qr = (page: Page) => page.getByRole("img", { name: "رمز ربط تطبيق المصادقة" })

/** الرمز وحقله وزره تُرى معاً على شاشة حاسوب محمول، بلا تمرير. */
async function fitsLaptop(page: Page, submit: string) {
  const before = page.viewportSize()!
  await page.setViewportSize({ width: 1280, height: 650 })
  for (const part of [
    qr(page),
    page.getByLabel("رمز التحقق"),
    page.getByRole("button", { name: submit }),
  ]) {
    await expect(part).toBeInViewport({ ratio: 1 })
  }
  await page.screenshot({ path: `test-results/link-laptop-${submit.length}.png` })
  await page.setViewportSize({ width: 390, height: 844 })
  await page.screenshot({ path: `test-results/link-phone-${submit.length}.png`, fullPage: true })
  await page.setViewportSize(before)
}

test("an authenticator app is linked by scanning, then changed from the account", async ({
  browser,
}) => {
  test.slow()
  const context = await browser.newContext()
  const page = await context.newPage()
  await page.goto("/login/")
  await page.getByLabel("اسم المستخدم").fill(ADMIN)
  await page.getByLabel("كلمة المرور").fill(password())
  await page.getByRole("button", { name: "دخول" }).click()
  await expect(page.getByText("دورك يتطلب التحقق بخطوتين")).toBeVisible()
  const first = readLink(await scanQr(qr(page)))
  expect(first.account).toContain(ADMIN)
  await fitsLaptop(page, "تفعيل التحقق والدخول")
  await page.getByText("لا يمكنك مسح الرمز").click()
  await expect(page.getByText(first.secret, { exact: true })).toBeVisible()
  await review(page, "authenticator-login")
  await totpWindow()
  await page.getByLabel("رمز التحقق").fill(totp(first.secret))
  await page.getByRole("button", { name: "تفعيل التحقق والدخول" }).click()
  await expect(page.getByRole("navigation", { name: "القائمة الرئيسية" })).toBeVisible()

  // من "حسابي": كلمة المرور ورمز التطبيق الحالي، ثم مسح الرمز بالتطبيق الجديد.
  await page.goto("/account/")
  await page.getByRole("button", { name: "تغيير التطبيق أو الهاتف" }).click()
  const box = page.getByRole("dialog")
  await box.getByLabel("كلمة المرور الحالية").fill(password())
  // الرمز لا يُقبل مرتين: التالي في نافذته المسموحة.
  await box.getByLabel("رمز التطبيق الحالي").fill(totp(first.secret, Date.now() + 30_000))
  await box.getByRole("button", { name: "متابعة" }).click()
  await expect(qr(page)).toBeVisible()
  const next = readLink(await scanQr(qr(page)))
  expect(next.secret).not.toBe(first.secret)
  await totpWindow()
  await box.getByLabel("رمز التحقق").fill(totp(next.secret))
  await box.getByRole("button", { name: "تأكيد الربط" }).click()
  await expect(box).toBeHidden()
  await expect(page.getByText("رُبط التطبيق")).toBeVisible()
  await context.close()

  // الدخول التالي بالتطبيق الجديد وحده.
  const later = await browser.newContext()
  const again = await later.newPage()
  await again.goto("/login/")
  await again.getByLabel("اسم المستخدم").fill(ADMIN)
  await again.getByLabel("كلمة المرور").fill(password())
  await again.getByRole("button", { name: "دخول" }).click()
  await again.getByLabel("رمز التحقق").fill(totp(next.secret, Date.now() + 30_000))
  await again.getByRole("button", { name: "تحقق ودخول" }).click()
  await expect(again.getByRole("navigation", { name: "القائمة الرئيسية" })).toBeVisible()
  await later.close()
})

test("an optional role can link an app, and the code scans in both modes and on a phone", async ({
  page,
}) => {
  await login(page)
  await page.goto("/account/")
  await page.getByRole("button", { name: "ربط تطبيق" }).click()
  const box = page.getByRole("dialog")
  await box.getByLabel("كلمة المرور الحالية").fill("not-the-password")
  await box.getByRole("button", { name: "متابعة" }).click()
  await expect(box.getByText("كلمة المرور الحالية غير صحيحة.")).toBeVisible()
  await box.getByLabel("كلمة المرور الحالية").fill(password())
  await box.getByRole("button", { name: "متابعة" }).click()
  await expect(qr(page)).toBeVisible()
  await fitsLaptop(page, "تأكيد الربط")
  await review(page, "authenticator-account")
  for (const mode of ["light", "dark"]) {
    await page.evaluate((m) => document.documentElement.setAttribute("data-theme", m), mode)
    expect(readLink(await scanQr(qr(page))).account).toContain("e2e_viewer")
  }
  await page.setViewportSize({ width: 390, height: 844 })
  expect(readLink(await scanQr(qr(page))).account).toContain("e2e_viewer")
  await page.screenshot({ path: "test-results/authenticator-phone.png" })
})

test("unauthenticated shell redirects to login", async ({ page }) => {
  await page.goto("/")
  await expect(page).toHaveURL(/\/login\/$/)
})

test.describe("التطبيق القابل للتثبيت", () => {
  test("manifest fields and colors come from tokens.css", async ({ request }) => {
    const response = await request.get("/manifest.webmanifest")
    expect(response.headers()["content-type"]).toContain("application/manifest+json")
    const manifest = await response.json()
    expect(manifest.name).toBeTruthy()
    expect(manifest.short_name).toBeTruthy()
    expect(manifest).toMatchObject({
      lang: "ar",
      dir: "rtl",
      display: "standalone",
      start_url: "/",
      scope: "/",
      id: "/",
    })
    const bg = lightToken("--bg")
    expect(manifest.theme_color).toBe(bg)
    expect(manifest.background_color).toBe(bg)
    const icons = manifest.icons as { sizes: string; purpose: string; src: string }[]
    expect(icons.some((i) => i.sizes === "192x192")).toBe(true)
    expect(icons.some((i) => i.sizes === "512x512" && i.purpose === "any")).toBe(true)
    expect(icons.some((i) => i.purpose === "maskable")).toBe(true)
    for (const icon of icons) expect((await request.get(icon.src)).ok()).toBe(true)
  })

  test("test_R68_api_responses_are_no_store_and_carry_build_id", async ({ request }) => {
    const response = await request.get("/api/healthz/")
    expect(response.headers()["cache-control"]).toContain("no-store")
    expect(response.headers()["x-build-id"]).toBeTruthy()
    expect(response.headers()["content-security-policy"]).toContain("worker-src 'self'")

    // كل صفحة ببصمات نصوصها وحدها، ولا بصمة في ردود الـ API.
    const policy = async (path: string) =>
      (await request.get(path)).headers()["content-security-policy"] ?? ""
    const [login, accounts] = [await policy("/login/"), await policy("/accounts/")]
    expect(login).toContain("'sha256-")
    expect(accounts).toContain("'sha256-")
    expect(login).not.toBe(accounts)
    expect(await policy("/api/healthz/")).not.toContain("'sha256-")
  })

  test("test_R68_device_holds_no_server_data", async ({ page }) => {
    await login(page)
    await page.evaluate(() => navigator.serviceWorker.ready)
    await page.reload()
    await expect(page.getByRole("heading", { name: "لوحة التحكم" })).toBeVisible()
    await page.getByRole("button", { name: /الإشعارات/ }).click()
    await page.keyboard.press("Escape")

    const state = await page.evaluate(async () => {
      const cached: string[] = []
      for (const name of await caches.keys()) {
        const cache = await caches.open(name)
        for (const request of await cache.keys()) cached.push(new URL(request.url).pathname)
      }
      const databases = "databases" in indexedDB ? await indexedDB.databases() : []
      return {
        cached,
        local: Object.keys(localStorage),
        session: Object.keys(sessionStorage),
        databases: databases.map((d) => d.name),
        controlled: Boolean(navigator.serviceWorker.controller),
      }
    })
    expect(state.controlled).toBe(true)
    expect(state.cached.length).toBeGreaterThan(0)
    expect(
      state.cached.filter((path) => path.startsWith("/api/") || path.startsWith("/files/"))
    ).toEqual([])
    expect(state.local.every((key) => key === "ui-theme")).toBe(true)
    expect(state.session).toEqual([])
    expect(state.databases).toEqual([])
  })

  test("test_R69_offline_open_shows_offline_state_on_any_route", async ({ page, context }) => {
    await login(page)
    await page.evaluate(() => navigator.serviceWorker.ready)
    await page.reload()
    await expect
      .poll(() => page.evaluate(() => Boolean(navigator.serviceWorker.controller)))
      .toBe(true)

    await context.setOffline(true)
    for (const path of ["/", "/?from=offline", "/vouchers/view/?id=17"]) {
      await page.goto(path)
      await expect(
        page.getByRole("heading", { name: /لا اتصال بالخادم|الصفحة غير موجودة/ })
      ).toBeVisible()
    }
    await page.goto("/")
    await expect(page.getByRole("heading", { name: "لا اتصال بالخادم" })).toBeVisible()
    await expect(page.getByRole("navigation", { name: "القائمة الرئيسية" })).toHaveCount(0)
    await page.goto("/login/")
    await expect(page.getByRole("button", { name: "دخول" })).toBeDisabled()
    await expect(page.getByText("لا اتصال بالخادم")).toBeVisible()
    await context.setOffline(false)
  })

  test("test_R69_connection_bar_disables_actions_and_clears_on_return", async ({
    page,
    context,
  }) => {
    // قراءة أولى ما زالت في الطريق تُدمج معها القراءة التالية، فلا يفشل طلب يكشف الانقطاع.
    const firstRead = page.waitForResponse("**/api/notifications/")
    await login(page)
    await (await firstRead).finished()
    await context.setOffline(true)
    // فتح الإشعارات يعيد قراءتها، فيفشل الطلب بخطأ شبكة ويظهر الشريط.
    await page.getByRole("button", { name: /الإشعارات/ }).click()
    await page.keyboard.press("Escape")
    const bar = page.getByRole("status").filter({ hasText: "لا اتصال بالخادم" })
    await expect(bar).toBeVisible()
    await expect(page.getByRole("button", { name: "تسجيل الخروج" })).toBeDisabled()
    await expect(page.getByRole("button", { name: /الوضع/ })).toBeDisabled()

    let writes = 0
    page.on("request", (request) => {
      if (request.method() !== "GET") writes += 1
    })
    await context.setOffline(false)
    await bar.getByRole("button", { name: "إعادة المحاولة" }).click()
    await expect(bar).toBeHidden()
    await expect(page.getByRole("button", { name: "تسجيل الخروج" })).toBeEnabled()
    // لا طلب كتابة خرج دون ضغطة من المستخدم.
    expect(writes).toBe(0)
  })
})
