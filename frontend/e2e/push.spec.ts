/**
 * تنبيهات العميد داخل النظام وعلى جهازه (السؤال 263)، وفصل استبدال العميد عن تعيين الموظفين (264).
 * خدمة إشعارات المتصفح لا تُستدعى في الاختبار: الاشتراك وهمي، والتنبيه يُسلَّم لعامل الخدمة الحقيقي.
 */
import { expect, test, type BrowserContext, type Page } from "@playwright/test"

import { password, review, sessionFor } from "./helpers"

const SYSADMIN = "e2e_sysadmin"
const DEAN = "e2e_dean"
const FM = "e2e_fm"
const NEWCOMER = "موظف للتنبيه"

test.describe.configure({ mode: "serial" })

const dialog = (page: Page) => page.getByRole("dialog")
const bell = (page: Page) => page.getByRole("banner").getByRole("button", { name: /^الإشعارات/ })
const requests = (page: Page) =>
  page
    .getByRole("navigation", { name: "القائمة الرئيسية" })
    .getByRole("link", { name: /طلبات تنتظر تأكيدي/ })

/** العدد المعروض، أو صفر إن لم تظهر شارة. */
async function shown(target: ReturnType<typeof bell>): Promise<number> {
  const text = (await target.innerText()).match(/\d+/)
  return text ? Number.parseInt(text[0], 10) : 0
}

async function unread(page: Page): Promise<number> {
  return page.evaluate(
    async () => ((await (await fetch("/api/notifications/")).json()) as { unread: number }).unread
  )
}

/** متصفح يقبل الاشتراك دون الوصول إلى خدمته. الاشتراك يبقى بعد إعادة التحميل كما في المتصفح. */
async function fakePushService(context: BrowserContext, name: string): Promise<void> {
  await context.grantPermissions(["notifications"])
  await context.addInitScript((device) => {
    const KEY = "e2e-push"
    const make = async (serverKey: ArrayBuffer) => {
      const pair = await crypto.subtle.generateKey({ name: "ECDH", namedCurve: "P-256" }, true, [
        "deriveBits",
      ])
      const point = await crypto.subtle.exportKey("raw", pair.publicKey)
      const text = (buffer: ArrayBuffer) => Array.from(new Uint8Array(buffer)).join()
      localStorage.setItem(KEY, JSON.stringify({ point: text(point), server: text(serverKey) }))
    }
    const bytes = (text: string) => Uint8Array.from(text.split(",").map(Number)).buffer
    const read = () => {
      const saved = localStorage.getItem(KEY)
      if (!saved) return null
      const { point, server } = JSON.parse(saved) as { point: string; server: string }
      return {
        endpoint: `https://fcm.googleapis.com/fcm/send/${device}`,
        options: { applicationServerKey: bytes(server), userVisibleOnly: true },
        getKey: (key: string) => (key === "auth" ? new Uint8Array(16).buffer : bytes(point)),
        unsubscribe: async () => {
          localStorage.removeItem(KEY)
          return true
        },
      }
    }
    PushManager.prototype.getSubscription = async () => read() as unknown as PushSubscription
    PushManager.prototype.subscribe = async (options) => {
      await make((options?.applicationServerKey as Uint8Array<ArrayBuffer>).buffer)
      return read() as unknown as PushSubscription
    }
    Object.defineProperty(Notification, "permission", { get: () => "granted" })
    Notification.requestPermission = async () => "granted"
  }, name)
}

async function settled(page: Page): Promise<void> {
  await page.evaluate(() => navigator.serviceWorker.ready)
}

test("a role request reaches the dean as numbers on the bell, the menu and the tab", async ({
  browser,
}) => {
  const dean = await (await sessionFor(browser, DEAN)).newPage()
  await dean.goto("/")
  await expect(requests(dean)).toBeVisible()
  const alerts = await unread(dean)
  await expect.poll(() => shown(bell(dean))).toBe(alerts)
  const waiting = await shown(requests(dean))

  const admin = await (await sessionFor(browser, SYSADMIN)).newPage()
  await admin.goto("/admin/users/")
  await admin.getByRole("button", { name: "مستخدم جديد" }).click()
  await dialog(admin).getByLabel("الاسم الكامل").fill(NEWCOMER)
  await dialog(admin).getByLabel("اسم المستخدم").fill("e2e_alerted")
  await dialog(admin).getByLabel("كلمة مرور مؤقتة").fill(password())
  await dialog(admin).getByRole("button", { name: "إنشاء الحساب" }).click()
  await expect(dialog(admin)).toBeHidden()

  await admin.goto("/admin/access/")
  await admin.getByRole("button", { name: "طلب إسناد دور" }).click()
  await dialog(admin).getByLabel("المستخدم").selectOption({ label: NEWCOMER })
  // العميد ليس في قائمة الأدوار، ولا يُطلب قرار مجلس لتعيين موظف.
  const options = dialog(admin).getByLabel("الدور").locator("option")
  await expect(options.filter({ hasText: "قراءة فقط" })).toHaveCount(1)
  const roles = await options.allTextContents()
  expect(roles).not.toContain("العميد")
  await expect(dialog(admin).getByText("قرار مجلس الأمناء", { exact: true })).toHaveCount(0)
  await dialog(admin).getByLabel("الدور").selectOption({ label: "قراءة فقط" })
  await dialog(admin).getByRole("button", { name: "إرسال الطلب" }).click()
  await expect(dialog(admin)).toBeHidden()

  await dean.reload()
  await expect.poll(() => shown(bell(dean))).toBe(alerts + 1)
  await expect.poll(() => shown(requests(dean))).toBe(waiting + 1)
  await expect(dean).toHaveTitle(new RegExp(`^\\(${alerts + 1}\\) \\D`))
  await expect(bell(dean)).toHaveAccessibleName(/جديدة/)
  await review(dean, "push-counters")

  // الانتقال داخل النظام لا يمحو العدد من العنوان، والتأكيد ينقص عدّاد الطلبات وحده.
  await requests(dean).click()
  await expect(dean.getByRole("heading", { level: 1 })).toBeVisible()
  await expect(dean).toHaveTitle(new RegExp(`^\\(${alerts + 1}\\) \\D`))
  const item = dean.getByRole("listitem").filter({ hasText: NEWCOMER })
  await item.getByRole("button", { name: "تأكيد" }).click()
  await dialog(dean).getByRole("button", { name: "تأكيد إسناد دور" }).click()
  await expect(dialog(dean)).toBeHidden()
  await expect.poll(() => shown(requests(dean))).toBe(waiting)

  // ضغطة واحدة تصفّر الجرس وعنوان اللسان.
  await bell(dean).click()
  await dialog(dean).getByRole("button", { name: "تعليم الكل مقروءاً" }).click()
  await expect(dialog(dean).getByRole("button", { name: "تعليم الكل مقروءاً" })).toHaveCount(0)
  await dean.keyboard.press("Escape")
  await expect.poll(() => shown(bell(dean))).toBe(0)
  await expect(dean).toHaveTitle(/^\D/)
})

test("test_D38_replacing_the_dean_is_an_action_of_its_own", async ({ browser }) => {
  const admin = await (await sessionFor(browser, SYSADMIN)).newPage()
  await admin.goto("/admin/access/")
  await review(admin, "push-access")
  await admin.getByRole("button", { name: "استبدال العميد" }).click()
  await expect(dialog(admin)).toContainText("للعميد وحده لا لبقية الموظفين")
  await expect(dialog(admin).getByText("قرار مجلس الأمناء", { exact: true })).toBeVisible()
  await expect(dialog(admin).getByRole("button", { name: "طلب الاستبدال" })).toBeDisabled()
  await review(admin, "push-replace-dean")
})

test("the dean turns alerts on for the device, tries them, and a second user clears them", async ({
  browser,
}) => {
  const context = await sessionFor(browser, DEAN)
  await fakePushService(context, "dean")
  const page = await context.newPage()
  await page.goto("/")
  await settled(page)
  await bell(page).click()
  const control = dialog(page).getByRole("region", { name: "تنبيهات هذا الجهاز" })
  await expect(control).toContainText("بلا اسم ولا مبلغ")
  await review(page, "push-device-off")
  await control.getByRole("button", { name: "تفعيل التنبيهات" }).click()
  await expect(control).toContainText("التنبيهات مفعّلة على هذا الجهاز")
  await control.getByRole("button", { name: "إرسال تجربة" }).click()
  await expect(control).toContainText("أُرسلت التجربة")
  await review(page, "push-device-on")
  await page.setViewportSize({ width: 390, height: 844 })
  await page.screenshot({ path: `test-results/${process.env.E2E_LANE ?? "run"}-push-phone.png` })
  await page.setViewportSize({ width: 1440, height: 900 })

  await page.reload()
  await settled(page)
  await bell(page).click()
  await expect(control).toContainText("التنبيهات مفعّلة على هذا الجهاز")

  // الجهاز نفسه يدخل منه مستخدم آخر: اشتراك العميد يُلغى من المتصفح.
  const other = await sessionFor(browser, FM)
  await fakePushService(other, "dean")
  const saved = await page.evaluate(() => localStorage.getItem("e2e-push"))
  const fm = await other.newPage()
  await fm.goto("/login/")
  await fm.evaluate((value) => localStorage.setItem("e2e-push", value ?? ""), saved)
  await fm.goto("/")
  await expect.poll(() => fm.evaluate(() => localStorage.getItem("e2e-push"))).toBeNull()
  await other.close()

  await control.getByRole("button", { name: "إيقافها" }).click()
  await expect(control.getByRole("button", { name: "تفعيل التنبيهات" })).toBeVisible()
  const left = await page.evaluate(
    async () => ((await (await fetch("/api/push/")).json()) as { devices: string[] }).devices
  )
  expect(left).toEqual([])
  await context.close()
})

test("a blocked browser says what to do instead of a dead button", async ({ browser }) => {
  const context = await sessionFor(browser, DEAN)
  await context.addInitScript(() =>
    Object.defineProperty(Notification, "permission", { get: () => "denied" })
  )
  const page = await context.newPage()
  await page.goto("/")
  await settled(page)
  await bell(page).click()
  const control = dialog(page).getByRole("region", { name: "تنبيهات هذا الجهاز" })
  await expect(control).toContainText("اسمح بها من إعدادات الموقع")
  await expect(control.getByRole("button")).toHaveCount(0)
  await context.close()
})

type Shown = { title: string; dir?: string; lang?: string; tag?: string }
type WorkerProbe = ServiceWorkerGlobalScope & { shown: Shown[]; opened: string[] }

test("the service worker shows the alert that arrives, in Arabic, and opens its screen", async ({
  browser,
  baseURL,
}) => {
  const context = await sessionFor(browser, DEAN)
  const page = await context.newPage()
  const cdp = await context.newCDPSession(page)
  let registrationId = ""
  cdp.on("ServiceWorker.workerRegistrationUpdated", ({ registrations }) => {
    registrationId = registrations.find((r) => !r.isDeleted)?.registrationId ?? registrationId
  })
  await cdp.send("ServiceWorker.enable")
  await page.goto("/")
  await settled(page)
  await expect.poll(() => registrationId).not.toBe("")
  const worker = context.serviceWorkers()[0]
  if (!worker) throw new Error("لا عامل خدمة")
  // متصفح الاختبار بلا واجهة يرفض العرض، فيُسجَّل ما طلب العامل عرضه وفتحه.
  await worker.evaluate(() => {
    const scope = self as unknown as WorkerProbe
    scope.shown = []
    scope.opened = []
    scope.registration.showNotification = async (title, options) => {
      const { dir, lang, tag } = options ?? {}
      scope.shown.push({ title, dir, lang, tag })
    }
    scope.clients.openWindow = async (url) => {
      scope.opened.push(String(url))
      return null
    }
  })

  const origin = new URL(baseURL ?? "").origin
  const deliver = (data: string) =>
    cdp.send("ServiceWorker.deliverPushMessage", { origin, registrationId, data })
  await deliver(JSON.stringify({ text: "طلب ينتظر تأكيدك.", link: "/confirmations/" }))
  await deliver("not json")
  const arabic = { dir: "rtl", lang: "ar" }
  await expect
    .poll(() => worker.evaluate(() => (self as unknown as WorkerProbe).shown))
    .toEqual([
      { title: "طلب ينتظر تأكيدك.", tag: "/confirmations/", ...arabic },
      { title: "لديك إشعار جديد.", tag: "/", ...arabic },
    ])

  // الضغط يفتح شاشة التنبيه، ولا يفتح موقعاً آخر ولو جاء في الرسالة.
  await worker.evaluate(() => {
    for (const data of ["/confirmations/", "https://evil.example/x"]) {
      const click = Object.assign(new Event("notificationclick"), {
        notification: { close: () => undefined, data },
        waitUntil: () => undefined,
      })
      self.dispatchEvent(click)
    }
  })
  await expect
    .poll(() => worker.evaluate(() => (self as unknown as WorkerProbe).opened))
    .toContain(`${origin}/confirmations/`)
  const opened = await worker.evaluate(() => (self as unknown as WorkerProbe).opened)
  expect(opened.join()).not.toContain("evil")
  await context.close()
})
