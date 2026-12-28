/**
 * ما كان يقطع عمل المستخدم (مراجعة تجربة الاستخدام، 24/12/2026): نص يضيع عند المغادرة، وجلسة تنتهي بلا
 * طريق إلى الدخول، ورابط يُنسى بعده، وبحث يُمسح، وموافقة بعيدة على الهاتف. يعمل بعد phase4.
 */
import { expect, request, test, type Browser, type Page } from "@playwright/test"

import { password, PDF_FILE, review, seededTotp, sessionFor } from "./helpers"
import { seedRoute, seedVouchers } from "./seed"

const [CLERK, VICE, FM] = ["e2e_clerk", "e2e_vice", "e2e_fm"]
const PHONE = { width: 390, height: 844 }

const open = async (browser: Browser, username: string, path: string) => {
  const page = await (await sessionFor(browser, username)).newPage()
  await page.goto(path)
  await expect(page.locator("main h1")).toBeVisible()
  return page
}
const button = (page: Page, name: string) => page.getByRole("button", { name, exact: true })
const menu = (page: Page) => page.getByRole("navigation", { name: "القائمة الرئيسية" })
const leaving = (page: Page) => page.getByRole("dialog", { name: "لم تحفظ ما كتبته" })
const expired = (page: Page) => page.getByRole("dialog", { name: "انتهت جلستك" })
const description = (page: Page) => page.getByLabel("البيان", { exact: true })

test.beforeAll(() => seedRoute())

/**
 * تنتهي الجلسة كما تنتهي بالخمول: الخادم لا يعرف صاحب الطلب. حذف الكوكي لا يكفي، فكل رد في الطريق
 * يعيده. فيصل كل طلب إلى الخادم بلا كوكي، ويعود رده هو، حتى الدخول الجديد. الجلسات الأخرى باقية.
 */
async function endSession(page: Page) {
  const anonymous = await request.newContext()
  let over = true
  await page.route("**/api/**", async (route) => {
    const call = route.request()
    if (/\/api\/auth\/(login|totp)\//.test(call.url())) {
      if (over) await page.context().clearCookies({ name: "sessionid" })
      over = false
    }
    if (!over) return route.continue()
    const response = await anonymous.fetch(call.url(), {
      method: call.method(),
      headers: { "content-type": "application/json" },
      data: call.postData() ?? undefined,
    })
    return route.fulfill({ response })
  })
}

async function signIn(page: Page, username: string) {
  await page.getByLabel("كلمة المرور").fill(password())
  await button(page, "دخول").click()
  // رمز الدخول الأول استُعمل، والخادم يرفضه مرة ثانية: رمز النافذة التالية مقبول قبل وقته بقليل.
  await page.getByLabel("رمز التحقق").fill(seededTotp(Date.now() + 30_000))
  await button(page, "تحقق ودخول").click()
  await expect(menu(page), username).toBeVisible()
}

test("unsaved work: a menu link and the back button ask before leaving", async ({ browser }) => {
  const page = await open(browser, CLERK, "/vouchers/")
  await page.getByRole("link", { name: "سند صرف جديد" }).click()
  await expect(page).toHaveURL(/vouchers\/edit/)
  // صفحة لم يُكتب فيها شيء لا تسأل.
  await page.goBack()
  await expect(page).toHaveURL(/\/vouchers\/$/)
  await page.getByRole("link", { name: "سند صرف جديد" }).click()
  await description(page).fill("نص لم يُحفظ بعد")

  await menu(page).getByRole("link", { name: "المستفيدون" }).click()
  await expect(leaving(page)).toBeVisible()
  await review(page, "journeys-leave")
  await button(page, "البقاء في الصفحة").click()
  await expect(description(page)).toHaveValue("نص لم يُحفظ بعد")

  // المسودة قد تُحفظ آلياً أثناء ما سبق، وما حُفظ لا يُسأل عنه: يُكتب قبل الرجوع مباشرة.
  await description(page).fill("نص ثانٍ لم يُحفظ")
  await page.evaluate(() => window.history.back())
  await expect(leaving(page)).toBeVisible()
  await expect(page).toHaveURL(/vouchers\/edit/)
  await page.keyboard.press("Escape")
  await expect(description(page)).toHaveValue("نص ثانٍ لم يُحفظ")

  // الرجوع بعد الموافقة يصل إلى الصفحة التي قبلها، لا إلى نسخة ثانية من النموذج.
  await description(page).fill("نص ثالث لم يُحفظ")
  await page.evaluate(() => window.history.back())
  await button(page, "المغادرة دون حفظ").click()
  await expect(page).toHaveURL(/\/vouchers\/$/)
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("السندات")
  await expect(leaving(page)).toHaveCount(0)
})

/** نموذج سند كامل، والتركيز في آخر حقل منه: أول حفظ يبدأ حين يخرج التركيز، أي مع الضغطة نفسها. */
async function filledForm(browser: Browser, text: string) {
  const page = await open(browser, CLERK, "/vouchers/")
  const created: string[] = []
  page.on("request", (call) => {
    if (call.method() === "POST" && call.url().endsWith("/api/vouchers/")) {
      created.push(call.url())
    }
  })
  await page.getByRole("link", { name: "سند صرف جديد" }).click()
  await description(page).fill(text)
  await page.getByLabel("حساب الصرف").selectOption({ index: 1 })
  await page.getByLabel("طريقة الدفع").selectOption({ label: "نقداً" })
  await page.getByLabel("الحساب، السطر 1").click()
  await page.keyboard.type("54202")
  await expect(page.getByRole("listbox").getByRole("option").first()).toContainText("54202")
  await page.keyboard.press("Enter")
  await page.getByLabel("الإجمالي، السطر 1").fill("1000")
  return { page, created }
}

test("one click on save creates one draft, though leaving the field starts a save too", async ({
  browser,
}) => {
  const { page, created } = await filledForm(browser, "مسودة واحدة لضغطة واحدة")
  await page.getByRole("button", { name: /^حفظ مسودة/ }).click()
  await expect(page).toHaveURL(/edit\/\?id=\d+/)
  await page.waitForLoadState("networkidle")
  expect(created).toHaveLength(1)
})

test("submit right after an edit sends that edit, on the same draft", async ({ browser }) => {
  const { page, created } = await filledForm(browser, "سند واحد لضغطة إرسال واحدة")
  await page.getByLabel("إرفاق مستند").setInputFiles(PDF_FILE)
  await expect(button(page, "إرسال للاعتماد")).toBeEnabled()
  const checked = page.waitForResponse(/\/api\/vouchers\/preview\//)
  await description(page).fill("سند واحد لضغطة إرسال واحدة، معدّل")
  await checked
  await button(page, "إرسال للاعتماد").click()
  await expect(page).toHaveURL(/vouchers\/view\/\?id=\d+/)
  await expect(page.getByText("سند واحد لضغطة إرسال واحدة، معدّل").first()).toBeVisible()
  expect(created).toHaveLength(1)
  await page.goto("/vouchers/")
  await page.getByLabel("بحث").fill("سند واحد لضغطة إرسال واحدة")
  await expect(page.locator("main tbody tr")).toHaveCount(1)
})

// ---------- مسودة واحدة في نافذتين (المراجعة 02) ----------

test("a press on send while the draft is being autosaved is not lost", async ({ browser }) => {
  const { id, first, sent } = await twoWindows(browser, "إرسال أثناء الحفظ التلقائي")
  let saves = 0
  await first.route(`**/api/vouchers/${id}/`, async (route) => {
    if (route.request().method() === "PUT") {
      saves += 1
      await new Promise((resolve) => setTimeout(resolve, 800))
    }
    await route.continue()
  })
  await amount(first).fill("6500")
  // المعاينة وصلت والتركيز ما زال في الحقل: نزول الزر يُخرجه، فيحين الحفظ التلقائي قبل رفعه.
  await first.waitForResponse((reply) => reply.url().endsWith("/api/vouchers/preview/"))
  await expect(send(first)).toBeEnabled()
  await send(first).hover()
  await first.mouse.down()
  await first.waitForTimeout(120)
  await first.mouse.up()
  await expect(first).toHaveURL(`/vouchers/view/?id=${id}`)
  await expect(first.locator("main").getByText("6,500.00").first()).toBeVisible()
  expect(saves).toBe(1)
  expect(sent).toEqual([200])
})

const conflict = (page: Page) => page.getByRole("region", { name: "عُدّلت المسودة من نافذة أخرى" })
const amount = (page: Page) => page.getByLabel("الإجمالي، السطر 1")
const send = (page: Page) => button(page, "إرسال للاعتماد")
const saveDraft = (page: Page) => page.getByRole("button", { name: /^حفظ مسودة/ }).click()

/** النافذتان على المسودة نفسها، وما أُرسل من الأولى للاعتماد وردود الخادم عليه. */
async function twoWindows(browser: Browser, text: string) {
  const [id] = seedVouchers([text], { submit: false })
  const first = await open(browser, CLERK, `/vouchers/edit/?id=${id}`)
  const second = await open(browser, CLERK, `/vouchers/edit/?id=${id}`)
  const sent: number[] = []
  first.on("response", (reply) => {
    if (reply.url().endsWith("/submit/")) sent.push(reply.status())
  })
  for (const page of [first, second]) await expect(send(page)).toBeEnabled()
  return { id, first, second, sent }
}

/** تغيير يُحفظ من النافذة، ويصل رده. */
async function saveAmount(page: Page, value: string) {
  await amount(page).fill(value)
  const saved = page.waitForResponse((reply) => reply.request().method() === "PUT")
  await saveDraft(page)
  expect((await saved).status()).toBe(200)
  await expect(page.getByText("المسودة محفوظة في الخادم.")).toBeVisible()
}

test("test_R48_the_amount_sent_is_the_amount_on_the_screen", async ({ browser }) => {
  const { id, first, second, sent } = await twoWindows(browser, "سند في نافذتين")
  await saveAmount(second, "9000")

  // الأولى تعرض المبلغ القديم: إرسالها يُرفض، ولا يدخل السند الاعتماد.
  await expect(amount(first)).toHaveValue("125,000.00")
  await send(first).click()
  await expect(conflict(first)).toBeVisible()
  expect(sent).toEqual([409])
  await expect(first).toHaveURL(/vouchers\/edit/)
  await expect(first.locator("main header").first()).toContainText("مسودة")

  // ما في النافذة باقٍ، والفرق معروض، ولا إرسال قبل الاختيار.
  await expect(amount(first)).toHaveValue("125,000.00")
  await expect(conflict(first)).toContainText("125,000.00")
  await expect(conflict(first)).toContainText("9,000.00")
  await expect(send(first)).toBeDisabled()
  await review(first, "journeys-draft-conflict")

  await button(first, "عرض ما في الخادم").click()
  await expect(conflict(first)).toHaveCount(0)
  await expect(amount(first)).toHaveValue("9,000.00")
  await send(first).click()
  await expect(first).toHaveURL(`/vouchers/view/?id=${id}`)
  await expect(first.locator("main").getByText("9,000.00").first()).toBeVisible()
  expect(sent).toEqual([409, 200])
})

test("test_R48_an_attachment_added_elsewhere_is_seen_before_sending", async ({ browser }) => {
  const { id, first, second, sent } = await twoWindows(browser, "سند زاد مرفقه")
  await second.getByLabel("إرفاق مستند").setInputFiles({ ...PDF_FILE, name: "ثانٍ.pdf" })
  await expect(second.getByText("ثانٍ.pdf")).toBeVisible()

  await send(first).click()
  await expect(conflict(first)).toContainText("ثانٍ.pdf")
  expect(sent).toEqual([409])
  // لا فرق في الحقول، فلا اختيار بين نسختين.
  await expect(button(first, "إبقاء ما كتبته هنا")).toHaveCount(0)
  await button(first, "راجعتُ التغيير").click()
  await send(first).click()
  await expect(first).toHaveURL(`/vouchers/view/?id=${id}`)
  expect(sent).toEqual([409, 200])
})

test("test_R48_sending_while_a_save_is_on_its_way_sends_what_is_shown_once", async ({
  browser,
}) => {
  const { id, first, second, sent } = await twoWindows(browser, "سند أُرسل أثناء حفظه")
  let release = () => {}
  const held = new Promise<void>((resolve) => (release = resolve))
  await first.route(`**/api/vouchers/${id}/`, async (route) => {
    if (route.request().method() === "PUT") await held
    await route.continue()
  })
  const saving = first.waitForRequest((call) => call.method() === "PUT")
  await amount(first).fill("7000")
  await amount(first).blur()
  await saving
  await saveAmount(second, "9000")
  release()

  // حفظ الأولى خرج قبل حفظ الثانية ووصل بعده: لا يُكتب فوقه، ولا يُرسل.
  await expect(conflict(first)).toContainText("9,000.00")
  await expect(amount(first)).toHaveValue("7,000.00")
  expect(sent).toEqual([])
  await button(first, "إبقاء ما كتبته هنا").click()
  await expect(amount(first)).toHaveValue("7,000.00")
  await expect(send(first)).toBeEnabled()
  await send(first).click()
  await expect(first).toHaveURL(`/vouchers/view/?id=${id}`)
  await expect(first.locator("main").getByText("7,000.00").first()).toBeVisible()
  expect(sent).toEqual([200])
})

test("test_R69_a_draft_changed_while_offline_is_shown_on_return", async ({ browser }) => {
  const { first, second, sent } = await twoWindows(browser, "سند تغيّر أثناء الانقطاع")
  await first.context().setOffline(true)
  await amount(first).fill("6000")
  await expect(send(first)).toBeDisabled()
  await saveAmount(second, "9000")
  // العودة يكتشفها الشريط بنفسه، فتُقرأ المسودة من جديد.
  await first.context().setOffline(false)

  await expect(conflict(first)).toContainText("9,000.00", { timeout: 20_000 })
  await expect(amount(first)).toHaveValue(/^6,?000/)
  await expect(send(first)).toBeDisabled()
  expect(sent).toEqual([])
})

test("test_R69_a_save_whose_reply_was_lost_is_not_a_conflict_with_oneself", async ({ browser }) => {
  const { id, first, sent } = await twoWindows(browser, "سند ضاع رد حفظه")
  // يصل الحفظ إلى الخادم ولا يصل رده.
  await first.route(
    `**/api/vouchers/${id}/`,
    async (route) => {
      await route.fetch()
      await route.abort("connectionreset")
    },
    { times: 1 }
  )
  await amount(first).fill("8000")
  await saveDraft(first)
  await expect(first.getByText(/انقطع الاتصال قبل وصول الرد/)).toBeVisible()
  await first.getByRole("button", { name: "إعادة المحاولة" }).first().click()
  await expect(send(first)).toBeEnabled()
  await expect(conflict(first)).toHaveCount(0)
  await send(first).click()
  await expect(first).toHaveURL(`/vouchers/view/?id=${id}`)
  await expect(first.locator("main").getByText("8,000.00").first()).toBeVisible()
  expect(sent).toEqual([200])
})

test("session expired over unsaved work: sign in on the spot, and the text is still there", async ({
  browser,
}) => {
  const page = await open(browser, CLERK, "/vouchers/edit/?type=PAYMENT")
  await description(page).fill("سند يكمل بعد انتهاء الجلسة")
  await page.getByLabel("حساب الصرف").selectOption({ index: 1 })
  await page.getByLabel("طريقة الدفع").selectOption({ label: "نقداً" })
  await endSession(page)
  await page.getByRole("button", { name: /^حفظ مسودة/ }).click()
  await expect(expired(page)).toBeVisible()
  await expect(page.getByLabel("اسم المستخدم")).toHaveValue(CLERK)
  await expect(page.getByLabel("كلمة المرور")).toBeFocused()
  await signIn(page, CLERK)
  await expect(expired(page)).toHaveCount(0)
  await expect(description(page)).toHaveValue("سند يكمل بعد انتهاء الجلسة")
  // لا يُعاد إرسال ما فشل (R69): الحفظ بضغطة من صاحبه.
  await page.getByRole("button", { name: /^حفظ مسودة/ }).click()
  await expect(page).toHaveURL(/edit\/\?id=\d+/)
})

test("session expired over a typed form: the dialog reads well in both themes", async ({
  browser,
}) => {
  const page = await open(browser, VICE, "/account/")
  await page.getByLabel("كلمة المرور الحالية").first().fill("x")
  await endSession(page)
  await page.getByRole("button", { name: /^الإشعارات/ }).click()
  await expect(expired(page)).toBeVisible()
  await review(page, "journeys-expired")
})

test("session expired with nothing typed: login, then back to the same page", async ({
  browser,
}) => {
  const page = await open(browser, FM, "/reports/")
  await endSession(page)
  await menu(page).getByRole("link", { name: "السندات", exact: true }).click()
  await expect(page).toHaveURL(/\/login\/\?next=%2Fvouchers%2F$/)
  await page.getByLabel("اسم المستخدم").fill(FM)
  await signIn(page, FM)
  await expect(page).toHaveURL(/\/vouchers\/$/)
})

test("voucher list: filters survive opening a voucher, and the menu clears them", async ({
  browser,
}) => {
  seedVouchers(["مرشّح يبقى بعد الرجوع"])
  const page = await open(browser, CLERK, "/vouchers/")
  const search = page.getByLabel("بحث")
  await search.fill("يبقى بعد")
  await page.getByLabel("النوع").selectOption({ label: "سند صرف" })
  await expect(page).toHaveURL(/q=.+&type=PAYMENT/)
  await page.getByRole("link", { name: "مرشّح يبقى بعد الرجوع" }).click()
  await expect(page).toHaveURL(/vouchers\/view/)
  await page.goBack()
  await expect(search).toHaveValue("يبقى بعد")
  await expect(page.getByLabel("النوع")).toHaveValue("PAYMENT")
  await expect(page.locator("main tbody tr")).toHaveCount(1)
  await menu(page).getByRole("link", { name: "السندات", exact: true }).click()
  await expect(search).toHaveValue("")
  await expect(page).toHaveURL(/\/vouchers\/$/)
})

test("test_R67_phone_inbox_opens_the_voucher_with_its_approval_in_reach", async ({ browser }) => {
  seedVouchers(["هاتف 1", "هاتف 2", "هاتف 3", "هاتف 4", "هاتف 5", "هاتف 6"])
  const page = await open(browser, VICE, "/inbox/")
  await page.setViewportSize(PHONE)
  await page.getByRole("button", { name: "هاتف 1" }).click()
  const heading = page.getByRole("heading", { name: "هاتف 1" })
  await expect(heading).toBeInViewport()
  await expect(button(page, "موافقة")).toBeInViewport({ ratio: 1 })
  expect((await heading.boundingBox())!.y).toBeLessThan(PHONE.height / 4)
  await page.screenshot({ path: "test-results/journeys-phone.png" })
  await button(page, "العودة إلى القائمة").click()
  await expect(page.getByRole("button", { name: "هاتف 1" })).toBeInViewport()
})

test("dates: digits alone are enough on a phone keypad", async ({ browser }) => {
  const page = await open(browser, CLERK, "/vouchers/")
  await page.getByLabel("أُعدّ من تاريخ").pressSequentially("01012026")
  await expect(page.getByLabel("أُعدّ من تاريخ")).toHaveValue("01/01/2026")
  await expect(page).toHaveURL(/from=2026-01-01/)
})

test("notifications say when they arrived", async ({ browser }) => {
  const page = await open(browser, VICE, "/")
  await page.getByRole("button", { name: /^الإشعارات/ }).click()
  await expect(page.getByRole("dialog").getByRole("listitem").first()).toContainText(
    /\d{2}\/\d{2}\/\d{4} \d{2}:\d{2}/
  )
})
