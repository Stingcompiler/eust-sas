/**
 * اختبارات قبول المرحلة 4 في المتصفح (WORK_ORDER 21): الأرصدة الافتتاحية، سند الصرف من إعداده إلى
 * صرفه وطباعته، صندوق الوارد، والانقطاع. تعمل بعد المرحلة 2 على قاعدتها.
 */
import AxeBuilder from "@axe-core/playwright"
import { expect, test, type Browser, type Page, type Request } from "@playwright/test"

import { lightToken, minFontSize, PDF_FILE, review, sessionFor } from "./helpers"
import { approveElsewhere, seedEmployee, seedRoute, seedVouchers, stepsOf } from "./seed"

const [CLERK, VICE, DEAN, FM, AUDITOR, TREASURER, REVENUE] = [
  "e2e_clerk",
  "e2e_vice",
  "e2e_dean",
  "e2e_fm",
  "e2e_auditor",
  "e2e_treasurer",
  "e2e_revenue",
]

test.beforeAll(() => {
  seedRoute()
  seedEmployee()
})

const dialog = (page: Page) => page.getByRole("dialog")
const open = async (browser: Browser, username: string, path: string) => {
  const context = await sessionFor(browser, username)
  const page = await context.newPage()
  await page.goto(path)
  return page
}
const button = (page: Page, name: string) => page.getByRole("button", { name, exact: true })
const saveButton = (page: Page) => page.getByRole("button", { name: /^حفظ مسودة/ })
const submitButton = (page: Page) => page.getByRole("button", { name: "إرسال للاعتماد" })
const header = (page: Page) =>
  page.getByRole("main").getByRole("banner").or(page.locator("main header").first())
const line = (page: Page, field: string, no = 1) => page.getByLabel(`${field}، السطر ${no}`)
const path = (page: Page) => page.getByRole("list", { name: "مسار الاعتماد" }).first()
const today = async (page: Page) =>
  page.evaluate(async () => {
    const me = (await (await fetch("/api/auth/me/")).json()) as { today: string }
    return me.today.split("-").reverse().join("/")
  })

/** يكتب سطراً بلوحة المفاتيح وحدها: الرمز، ثم Enter لاختياره، ثم المبلغ. */
async function typeLine(page: Page, code: string, amount: string, no = 1) {
  await line(page, "الحساب", no).click()
  await page.keyboard.type(code)
  await expect(page.getByRole("listbox").getByRole("option").first()).toContainText(code)
  await page.keyboard.press("Enter")
  await line(page, "الإجمالي", no).fill(amount)
}

// قبل اختبار المعالج: يبدأ بلا قيد وينتهي بلا قيد.
test("test_R48_opening_balances_deleted_and_entered_again_elsewhere_are_not_saved_over", async ({
  browser,
}) => {
  const revisions: number[] = []
  const enter = async (on: Page, amount: string, shown: string) => {
    await line(on, "الحساب", 1).fill("11104")
    await on.keyboard.press("Enter")
    await line(on, "الرصيد", 1).fill(amount)
    const saved = on.waitForResponse((reply) => reply.request().method() === "PUT")
    await button(on, "حفظ الأرصدة").click()
    const body = (await (await saved).json()) as { voucher: { id: number; revision: number } }
    revisions.push(body.voucher.revision)
    await expect(on.getByText(shown).first()).toBeVisible()
    return body.voucher.id
  }
  const remove = async (on: Page, id: number) => {
    await on.goto(`/vouchers/view/?id=${id}`)
    await button(on, "حذف المسودة").click()
    await dialog(on).getByRole("button", { name: "حذف المسودة نهائياً" }).click()
    await expect(on).not.toHaveURL(/vouchers\/view/)
  }

  const page = await open(browser, FM, "/setup/")
  const first = await enter(page, "1000", "1,000.00")
  const other = await open(browser, FM, "/vouchers/")
  await remove(other, first)
  await other.goto("/setup/")
  const second = await enter(other, "9000", "9,000.00")
  // القيد الجديد يحمل رقم مراجعة المحذوف: لا يميّزه إلا معرّفه.
  expect(second).not.toBe(first)
  expect(revisions[1]).toBe(revisions[0])

  // الأولى ما زالت على القيد المحذوف: حفظها لا يمحو 9,000، ويُعرض الفرق.
  await line(page, "الرصيد", 1).fill("1500")
  await button(page, "حفظ الأرصدة").click()
  const conflict = page.getByRole("region", { name: "عُدّلت المسودة من نافذة أخرى" })
  await expect(conflict.getByRole("row", { name: /السطر 1: الرصيد/ })).toContainText(
    /1,500\.00\s*9,000\.00/
  )
  await other.reload()
  await expect(line(other, "الرصيد", 1)).toHaveValue("9,000.00")

  // بعد أن رأت الفرق تحفظ على القيد القائم.
  await button(page, "إبقاء ما كتبته هنا").click()
  await button(page, "حفظ الأرصدة").click()
  await expect(page.getByText("1,500.00").first()).toBeVisible()
  await expect(conflict).toHaveCount(0)
  await remove(other, second)
})

test("wizard step 3: opening balances are entered, submitted, and confirmed by the auditor", async ({
  browser,
}) => {
  const page = await open(browser, FM, "/setup/")
  await line(page, "الحساب", 1).fill("11104")
  await page.keyboard.press("Enter")
  await line(page, "الرصيد", 1).fill("50000000")
  await button(page, "إضافة رصيد حساب آخر").click()
  await line(page, "الحساب", 2).fill("الخزينة الرئيسية")
  await page.keyboard.press("Enter")
  await line(page, "الرصيد", 2).fill("2,000,000")
  await button(page, "حفظ الأرصدة").click()
  await expect(page.getByText("52,000,000.00").first()).toBeVisible()
  await expect(page.getByText(/الفرق على\s*31101\s*دائن/)).toBeVisible()

  // سلفة قائمة قبل البدء: جدولها يساوي رصيدها، وإلا فلا إرسال (القسم 10.4).
  await button(page, "إضافة رصيد حساب آخر").click()
  await line(page, "الحساب", 3).fill("11301")
  await page.keyboard.press("Enter")
  await page.getByLabel("الموظف، السطر 3").fill("هاشم")
  await page.getByRole("option", { name: /هاشم الأمين/ }).click()
  await line(page, "الرصيد", 3).fill("40000")
  await button(page, "قسط").click()
  await page.getByLabel("مبلغ القسط 1، السطر 3").fill("20000")
  await button(page, "حفظ الأرصدة").click()
  await expect(page.getByText(/مجموع أقساط/).first()).toBeVisible()
  await expect(button(page, "إرسال للمراجع الداخلي")).toBeDisabled()
  await review(page, "phase4-opening-schedule")
  await page.getByLabel("حذف السطر 3").click()
  await button(page, "حفظ الأرصدة").click()
  await expect(page.getByText("52,040,000.00")).toHaveCount(0)

  // R48: نافذة أخرى حفظت 51 مليوناً، وهذه ما زالت على 50: لا إرسال ولا حفظ قبل رؤية الفرق.
  const conflict = (on: Page) => on.getByRole("region", { name: "عُدّلت المسودة من نافذة أخرى" })
  const other = await open(browser, FM, "/setup/")
  await expect(line(other, "الرصيد", 1)).toHaveValue("50,000,000.00")
  await line(other, "الرصيد", 1).fill("51000000")
  await button(other, "حفظ الأرصدة").click()
  await expect(other.getByText("53,000,000.00").first()).toBeVisible()
  await button(page, "إرسال للمراجع الداخلي").click()
  await dialog(page).getByRole("button", { name: "إرسال الأرصدة" }).click()
  await expect(dialog(page).getByText(/عُدّلت المسودة من نافذة أخرى/)).toBeVisible()
  await dialog(page).getByRole("button", { name: "إلغاء" }).click()
  await expect(conflict(page).getByRole("row", { name: /السطر 1: الرصيد/ })).toContainText(
    /50,000,000\.00\s*51,000,000\.00/
  )
  await expect(button(page, "إرسال للمراجع الداخلي")).toBeDisabled()
  await expect(line(page, "الرصيد", 1)).toHaveValue("50,000,000.00")
  await review(page, "phase4-opening-conflict")
  await button(page, "إبقاء ما كتبته هنا").click()
  await expect(button(page, "إرسال للمراجع الداخلي")).toBeDisabled()
  await button(page, "حفظ الأرصدة").click()
  await expect(page.getByText("52,000,000.00").first()).toBeVisible()

  // والأخرى صارت هي القديمة: حفظها لا يمحو، وتأخذ ما في الخادم.
  await line(other, "الرصيد", 1).fill("1")
  await button(other, "حفظ الأرصدة").click()
  await expect(conflict(other)).toContainText("50,000,000.00")
  await button(other, "عرض ما في الخادم").click()
  await expect(conflict(other)).toHaveCount(0)
  await expect(line(other, "الرصيد", 1)).toHaveValue("50,000,000.00")

  // مستند أُرفق من الأخرى يُرى قبل الإرسال، ولا يُظن في نافذته أن غيرها كتبه.
  await other.getByLabel("إرفاق مستند").setInputFiles(PDF_FILE)
  await expect(other.getByText(PDF_FILE.name)).toBeVisible()
  await expect(button(other, "إرسال للمراجع الداخلي")).toBeEnabled()
  await expect(conflict(other)).toHaveCount(0)
  await button(page, "إرسال للمراجع الداخلي").click()
  await dialog(page).getByRole("button", { name: "إرسال الأرصدة" }).click()
  await expect(dialog(page).getByText(/عُدّلت المسودة من نافذة أخرى/)).toBeVisible()
  await dialog(page).getByRole("button", { name: "إلغاء" }).click()
  await expect(conflict(page)).toContainText("لا فرق في الأرصدة")
  await expect(page.getByText(PDF_FILE.name)).toBeVisible()
  await button(page, "راجعتُ التغيير").click()

  // أرفقت هذه بعد حفظ من الأخرى لم تره: لا يُقبل التغيير قبل أن تُعرض صفوفه، ولو تأخرت قراءتها.
  await other.reload()
  await line(other, "الرصيد", 1).fill("51000000")
  await button(other, "حفظ الأرصدة").click()
  await expect(other.getByText("53,000,000.00").first()).toBeVisible()
  let release = () => {}
  const held = new Promise<void>((resolve) => (release = resolve))
  await page.route("**/api/financial-setup/opening/", async (route) => {
    await held
    await route.continue()
  })
  const attached = page.waitForResponse(
    (reply) => reply.url().endsWith("/attachments/") && reply.request().method() === "POST"
  )
  await page.getByLabel("إرفاق مستند").setInputFiles({ ...PDF_FILE, name: "second.pdf" })
  await attached
  await expect(page.getByText("second.pdf")).toBeVisible()
  await expect(button(page, "راجعتُ التغيير")).toHaveCount(0)
  release()
  await expect(conflict(page).getByRole("row", { name: /السطر 1: الرصيد/ })).toContainText(
    /50,000,000\.00\s*51,000,000\.00/
  )
  await page.unroute("**/api/financial-setup/opening/")
  await button(page, "إبقاء ما كتبته هنا").click()
  await button(page, "حفظ الأرصدة").click()
  await expect(page.getByText("52,000,000.00").first()).toBeVisible()

  // مرفق اختير والحفظ في الطريق: كتابتان من نافذة واحدة، لا تغيير من غيرها.
  await page.route("**/api/financial-setup/opening/", async (route) => {
    if (route.request().method() === "PUT") await new Promise((done) => setTimeout(done, 1500))
    await route.continue()
  })
  await line(page, "الرصيد", 2).fill("2500000")
  await button(page, "حفظ الأرصدة").click()
  await page.getByLabel("إرفاق مستند").setInputFiles({ ...PDF_FILE, name: "third.pdf" })
  await expect(page.getByText("third.pdf")).toBeVisible()
  await expect(page.getByText("52,500,000.00").first()).toBeVisible()
  await expect(button(page, "إرسال للمراجع الداخلي")).toBeEnabled()
  await expect(conflict(page)).toHaveCount(0)
  await page.unroute("**/api/financial-setup/opening/")

  // حفظ وصل وضاع رده: لا يُسأل صاحبه عن نفسه.
  await page.route(
    "**/api/financial-setup/opening/",
    async (route) => {
      await route.fetch()
      await route.abort("connectionreset")
    },
    { times: 1 }
  )
  await line(page, "الرصيد", 2).fill("3000000")
  await button(page, "حفظ الأرصدة").click()
  await expect(page.getByText(/انقطع الاتصال قبل وصول الرد/)).toBeVisible()
  await page.getByRole("button", { name: "إعادة المحاولة" }).first().click()
  await expect(page.getByText("53,000,000.00").first()).toBeVisible()
  await expect(conflict(page)).toHaveCount(0)
  // رصيد الخزينة الصحيح مليونان: يُرحَّل ناقصاً هنا، ويصححه الاختبار التالي.
  await line(page, "الرصيد", 2).fill("1500000")
  await button(page, "حفظ الأرصدة").click()
  await expect(page.getByText("51,500,000.00").first()).toBeVisible()

  await button(page, "إرسال للمراجع الداخلي").click()
  await dialog(page).getByRole("button", { name: "إرسال الأرصدة" }).click()
  await expect(page.getByText("القيد الافتتاحي ينتظر تأكيد المراجع الداخلي.")).toBeVisible()

  const auditor = await open(browser, AUDITOR, "/inbox/")
  await auditor.getByRole("button", { name: "الأرصدة الافتتاحية في تاريخ بدء التشغيل" }).click()
  await button(auditor, "تأكيد").click()
  await dialog(auditor).getByRole("button", { name: "أؤكد وأرحّل" }).click()
  await expect(auditor.getByText(/أُكّد السند ورُحّل برقم/)).toBeVisible()

  await page.reload()
  await expect(page.getByText("رُحّل القيد الافتتاحي، فلا تُعدَّل أرصدته.")).toBeVisible()
})

/** السؤال 291: القيد المرحَّل يُعكس كله ويُرحَّل الصحيح معه، بعد أن يرى كل موقّع الفرق. */
test("test_q291_posted_opening_balances_are_corrected_by_reversal_and_stay_documented", async ({
  browser,
}) => {
  const page = await open(browser, FM, "/setup/")
  const editor = page.getByRole("region", { name: "تصحيح الأرصدة الافتتاحية", exact: true })
  const reason = editor.getByLabel("سبب التصحيح")
  await button(page, "تصحيح الأرصدة الافتتاحية").click()
  await expect(reason).toBeFocused()
  await expect(line(page, "الرصيد", 1)).toHaveValue("50,000,000.00")
  await expect(line(page, "الرصيد", 2)).toHaveValue("1,500,000.00")

  // ترك تصحيح كُتب ولم يُحفظ يسأل أولاً.
  await line(page, "الرصيد", 2).fill("2000000")
  await button(page, "ترك التصحيح").click()
  await dialog(page).getByRole("button", { name: "البقاء في التصحيح" }).click()
  await expect(line(page, "الرصيد", 2)).toHaveValue("2,000,000.00")

  // بلا سبب، ثم بسبب لا يشرح شيئاً: لا يُحفظ.
  await button(page, "حفظ التصحيح").click()
  await expect(editor.getByText("اكتب سبب التصحيح: ما الخطأ في القيد المرحَّل.")).toBeVisible()
  await reason.fill("خطأ")
  await button(page, "حفظ التصحيح").click()
  await expect(reason).toHaveAttribute("aria-invalid", "true")
  await reason.fill("رصيد الخزينة الرئيسية أُدخل ناقصاً عن محضر الجرد")
  await button(page, "حفظ التصحيح").click()

  const changes = (on: Page) => on.getByRole("table", { name: "الأرصدة قبل التصحيح وبعده" })
  const cash = (on: Page) => changes(on).getByRole("row").filter({ hasText: "11101" })
  await expect(cash(page)).toContainText(/1,500,000\.00\s*2,000,000\.00\s*500,000\.00/)
  await expect(changes(page).getByRole("row").filter({ hasText: "11104" })).toContainText(
    "بلا تغيير"
  )

  // نافذة أخرى غيّرت السبب وحده: يُعرض الفرق قبل أن يُحفظ فوقه.
  const other = await open(browser, FM, "/setup/")
  await other.getByLabel("سبب التصحيح").fill("رصيد الخزينة الرئيسية أُدخل ناقصاً خمسمئة ألف")
  await button(other, "حفظ التصحيح").click()
  await expect(button(other, "حفظ التصحيح")).toBeDisabled()
  await line(page, "الرصيد", 2).fill("2100000")
  await button(page, "حفظ التصحيح").click()
  const conflict = page.getByRole("region", { name: "عُدّل التصحيح من نافذة أخرى" })
  await expect(conflict.getByRole("row", { name: /سبب التصحيح/ })).toContainText("خمسمئة ألف")
  await button(page, "عرض ما في الخادم").click()
  await expect(conflict).toHaveCount(0)
  await expect(line(page, "الرصيد", 2)).toHaveValue("2,000,000.00")

  // لا إرسال بلا مرفق.
  const send = button(page, "إرسال للمراجع الداخلي")
  await expect(send).toBeDisabled()
  await page.getByLabel("إرفاق مستند").setInputFiles(PDF_FILE)
  await expect(send).toBeEnabled()
  await expect(conflict).toHaveCount(0)
  await review(page, "phase4-opening-correction")
  const submit = async () => {
    await send.click()
    await dialog(page).getByRole("button", { name: "إرسال التصحيح" }).click()
    await expect(editor.getByText("في الاعتماد")).toBeVisible()
  }
  await submit()
  await expect(button(page, "تصحيح الأرصدة الافتتاحية")).toHaveCount(0)

  // المراجع يرى الفرق في صندوقه، ويعيده بسبب يقرؤه المدير المالي حيث يصحح.
  const title = "رصيد الخزينة الرئيسية أُدخل ناقصاً خمسمئة ألف"
  const auditor = await open(browser, AUDITOR, "/inbox/")
  const changed = (on: Page) => on.getByRole("list", { name: "ما يغيّره التصحيح" })
  await auditor.getByRole("button", { name: title }).click()
  await expect(changed(auditor).getByRole("listitem").filter({ hasText: "11101" })).toContainText(
    /1,500,000\.00.*2,000,000\.00.*500,000\.00/
  )
  await expect(changed(auditor)).not.toContainText("11104")
  await review(auditor, "phase4-opening-correction-inbox")
  await button(auditor, "إرجاع بسبب").click()
  await dialog(auditor).getByLabel("سبب الإرجاع").fill("أرفق محضر جرد الخزينة")
  await dialog(auditor).getByRole("button", { name: "إرجاع السند" }).click()
  await expect(auditor.getByText(/أُعيد السند إلى/)).toBeVisible()

  await page.reload()
  await expect(editor.getByText(/أرفق محضر جرد الخزينة/)).toBeVisible()
  await page.getByLabel("إرفاق مستند").setInputFiles({ ...PDF_FILE, name: "count.pdf" })
  await expect(page.getByText("count.pdf")).toBeVisible()
  await submit()

  await auditor.goto("/inbox/")
  await auditor.getByRole("button", { name: title }).click()
  await button(auditor, "موافقة").click()
  await dialog(auditor).getByRole("button", { name: "أوافق على السند" }).click()
  await expect(auditor.getByText(/سُجلت موافقتك/)).toBeVisible()

  // العميد لا يفتح المعالج: الفرق أمامه في السند نفسه، والقيد المرحَّل ما زال سارياً.
  const dean = await open(browser, DEAN, "/inbox/")
  await dean.getByRole("button", { name: title }).click()
  await dean.getByRole("link", { name: "عرض السند كاملاً ومرفقاته" }).click()
  await expect(cash(dean)).toContainText(/1,500,000\.00\s*2,000,000\.00\s*500,000\.00/)
  await review(dean, "phase4-opening-correction-view")
  await button(dean, "تأكيد").click()
  await expect(dialog(dean)).toContainText("ويُعكس معه")
  await dialog(dean).getByRole("button", { name: "أؤكد وأرحّل" }).click()
  await expect(dean.getByText(/ورُحّل برقم .* وعُكس القيد الافتتاحي السابق/)).toBeVisible()

  // القيد الجديد هو الساري، والمعكوس باقٍ بقيد عكسه وما حل محله وسببه.
  await page.reload()
  await expect(page.getByText("52,000,000.00").first()).toBeVisible()
  const reversed = page.getByRole("list", { name: "قيود افتتاحية عُكست" }).getByRole("listitem")
  await expect(reversed).toHaveCount(1)
  await expect(reversed).toContainText("51,500,000.00")
  await expect(reversed).toContainText("معكوس")
  await expect(reversed).toContainText(title)
  await expect(button(page, "تصحيح الأرصدة الافتتاحية")).toBeVisible()
  await review(page, "phase4-opening-reversed")
  await reversed.getByRole("link").first().click()
  await expect(page.getByRole("heading", { name: "عكس القيد الافتتاحي" })).toBeVisible()
  await page
    .getByRole("link", { name: /^السند/ })
    .last()
    .click()
  await expect(header(page)).toContainText("مرحَّل")
})

test("payment voucher: full path from keyboard entry to payment and print", async ({ browser }) => {
  const clerk = await open(browser, CLERK, "/vouchers/")
  await clerk.getByRole("link", { name: "سند صرف جديد" }).click()
  await expect(clerk.getByRole("heading", { name: "سند صرف جديد", level: 1 })).toBeVisible()
  await clerk.getByLabel("البيان").fill("مكافأة لجنة الامتحانات")
  await clerk
    .getByLabel("حساب الصرف")
    .selectOption({ label: "\u206611104\u2069 بنك فيصل الإسلامي" })
  await clerk.getByLabel("طريقة الدفع").selectOption({ label: "شيك" })
  await typeLine(clerk, "52202", "300000")
  // المستفيد يُضاف من السند نفسه.
  await line(clerk, "المستفيد").fill("سارة عبد الرحمن")
  await clerk.getByRole("option", { name: "إضافة «سارة عبد الرحمن» إلى المستفيدين" }).click()
  await dialog(clerk).getByRole("button", { name: "إضافة المستفيد" }).click()
  await expect(dialog(clerk)).toBeHidden()
  await expect(line(clerk, "المستفيد")).toHaveValue("سارة عبد الرحمن")

  // Enter لسطر جديد، والتركيز في حسابه.
  await line(clerk, "الإجمالي").press("Enter")
  await expect(line(clerk, "الحساب", 2)).toBeFocused()
  await clerk.keyboard.type("مكافآت القبول")
  await clerk.keyboard.press("Enter")
  await line(clerk, "المستفيد", 2).fill("أحمد مصطفى")
  await clerk.getByRole("option", { name: /^أحمد مصطفى علي/ }).click()
  await line(clerk, "الإجمالي", 2).fill("200000.5")
  await line(clerk, "الإجمالي", 2).blur()
  await expect(line(clerk, "الإجمالي", 2)).toHaveValue("200,000.50")

  // المجموع والقيد من الخادم.
  await expect(clerk.getByRole("table", { name: "سطور السند" }).locator("tfoot")).toContainText(
    "500,000.50"
  )
  const entry = clerk.getByRole("table", { name: "القيد المتوقع" })
  // دمغة على كل مستفيد من صافيه (المرحلة 5).
  await expect(entry.getByRole("row").filter({ hasText: "11104" })).toContainText("499,998.50")
  await expect(clerk.getByText("متوازن")).toBeVisible()

  // الحفظ التلقائي بعد الخروج من الحقل، ثم المسار من الخادم.
  await expect(clerk.getByText("المسودة محفوظة في الخادم.")).toBeVisible()
  await expect(clerk).toHaveURL(/\/vouchers\/edit\/\?id=\d+/)
  await expect(path(clerk).getByRole("listitem")).toHaveCount(7)
  await expect(path(clerk).getByRole("listitem").first()).toContainText("أنت · الآن")

  // مرفق مكافأة إلزامي: سبب التعطيل تحت الزر حتى يُرفق.
  await expect(submitButton(clerk)).toBeDisabled()
  await expect(clerk.getByText(/يلزمه مرفق/)).toBeVisible()
  await clerk.getByLabel("إرفاق مستند").setInputFiles(PDF_FILE)
  await expect(clerk.getByRole("list", { name: "المرفقات" })).toContainText(PDF_FILE.name)
  await expect(submitButton(clerk)).toBeEnabled()
  await submitButton(clerk).click()
  await expect(clerk).toHaveURL(/\/vouchers\/view\/\?id=\d+/)
  await expect(clerk.getByText(/أُرسل السند، وهو الآن عند/)).toBeVisible()
  const url = new URL(clerk.url())
  const view = url.pathname + url.search

  // نقر الإشعار يفتح السند نفسه.
  const vice = await open(browser, VICE, "/")
  await vice.getByRole("button", { name: /الإشعارات/ }).click()
  await dialog(vice).getByRole("link").first().click()
  await expect(vice).toHaveURL(new RegExp(`${view.replace(/[?/]/g, "\\$&")}$`))

  const approve = async (page: Page) => {
    await button(page, "موافقة").click()
    await dialog(page).getByRole("button", { name: "أوافق على السند" }).click()
    await expect(page.getByText(/سُجلت موافقتك/)).toBeVisible()
    await expect(button(page, "موافقة")).toHaveCount(0)
  }
  await approve(vice)
  await approve(await open(browser, DEAN, view))
  // الوكيل يوقّع النسخة نفسها في محطة ثانية: إجراء جديد بمفتاح جديد.
  await vice.reload()
  await approve(vice)
  await approve(await open(browser, FM, view))
  await approve(await open(browser, AUDITOR, view))

  const treasurer = await open(browser, TREASURER, "/inbox/")
  await treasurer.getByRole("button", { name: "مكافأة لجنة الامتحانات" }).click()
  await button(treasurer, "صرف").click()
  const paid = await today(treasurer)
  await expect(dialog(treasurer).getByLabel("تاريخ الصرف")).toHaveValue(paid)
  await dialog(treasurer).getByLabel("رقم الشيك أو مرجع التحويل (اختياري)").fill("CH-2-17")
  await dialog(treasurer).getByRole("button", { name: "أكّد الصرف" }).click()
  await expect(treasurer.getByText(/صُرف السند برقم/)).toBeVisible()

  await clerk.goto(view)
  await expect(clerk.getByRole("table", { name: "قيد السند" })).toContainText("500,000.50")
  await expect(path(clerk).locator('[data-state="DONE"]')).toHaveCount(7)
  await clerk.getByRole("link", { name: "نسخة للطباعة" }).click()
  const sheet = clerk.getByRole("article", { name: "السند المطبوع" })
  await expect(sheet).toContainText("CH-2-17")
  await expect(sheet.getByRole("region", { name: "التوقيعات" }).locator("> div")).toHaveCount(7)
  await expect(sheet).toContainText("أمين الخزينة للاختبار")

  // المطبوع: لا شريط ولا أزرار، وفاتح ولو كانت الشاشة داكنة.
  await clerk.getByRole("button", { name: "الوضع الداكن" }).click()
  await expect(clerk.locator("html")).toHaveAttribute("data-theme", "dark")
  expect(await clerk.evaluate(() => getComputedStyle(document.documentElement).colorScheme)).toBe(
    "dark"
  )
  await clerk.emulateMedia({ media: "print" })
  await expect(clerk.getByRole("navigation", { name: "القائمة الرئيسية" })).toBeHidden()
  await expect(button(clerk, "طباعة")).toBeHidden()
  expect(await clerk.evaluate(() => getComputedStyle(document.documentElement).colorScheme)).toBe(
    "light"
  )
  await clerk.screenshot({ path: "test-results/phase4-print.png", fullPage: true })
})

test("submit waits for the server: badge and station stay until the reply, and failure keeps the form", async ({
  browser,
}) => {
  const [id] = seedVouchers(["أدوات مكتبية للقبول"], { submit: false })
  const page = await open(browser, CLERK, `/vouchers/edit/?id=${id}`)
  await expect(submitButton(page)).toBeEnabled()
  await expect(header(page)).toContainText("مسودة")
  const before = await path(page).innerHTML()

  let release = () => {}
  const held = new Promise<void>((resolve) => (release = resolve))
  await page.route("**/submit/", async (route) => {
    await held
    await route.abort("connectionreset")
  })
  await submitButton(page).click()
  const sending = page.getByRole("button", { name: "جارٍ الإرسال" })
  await expect(sending).toBeDisabled()
  await expect(saveButton(page)).toBeDisabled()
  await expect(header(page)).toContainText("مسودة")
  expect(await path(page).innerHTML()).toBe(before)

  release()
  await expect(
    page.getByText("انقطع الاتصال قبل وصول الرد. راجع حالة السند قبل أن تعيد الإرسال.")
  ).toBeVisible()
  await expect(page.getByLabel("البيان")).toHaveValue("أدوات مكتبية للقبول")
  await expect(line(page, "الإجمالي")).toHaveValue("125,000.00")
  await expect(header(page)).toContainText("مسودة")
  await page.unroute("**/submit/")
  await page.getByRole("button", { name: "إعادة المحاولة" }).first().click()
  await expect(submitButton(page)).toBeEnabled()
  await submitButton(page).click()
  await expect(page.getByText(/أُرسل السند، وهو الآن عند/)).toBeVisible()
  await expect(header(page)).toContainText("في الاعتماد")
})

test("test_R69_offline_form_keeps_input_and_inbox_approve_is_disabled", async ({ browser }) => {
  const [draft] = seedVouchers(["صيانة مكيفات القاعة"], { submit: false })
  const page = await open(browser, CLERK, `/vouchers/edit/?id=${draft}`)
  await expect(submitButton(page)).toBeEnabled()
  const context = page.context()
  await context.setOffline(true)
  await page.getByLabel("البيان").fill("صيانة مكيفات القاعة الكبرى")
  await line(page, "الإجمالي").fill("130000")
  for (const target of [saveButton(page), submitButton(page)]) {
    await expect(target).toBeDisabled()
    const reason = await target.getAttribute("aria-describedby")
    await expect(page.locator(`[id="${reason}"]`)).toHaveText("لا اتصال بالخادم")
  }
  await expect(page.getByLabel("البيان")).toHaveValue("صيانة مكيفات القاعة الكبرى")

  // بعد العودة: الحفظ التلقائي يحفظ ما في النموذج الآن، لا طلباً قديماً.
  const bodies: string[] = []
  page.on("request", (request) => {
    if (request.method() === "PUT") bodies.push(request.postData() ?? "")
  })
  await line(page, "الإجمالي").fill("140000")
  await context.setOffline(false)
  await page.getByRole("button", { name: "إعادة المحاولة" }).first().click()
  await expect(submitButton(page)).toBeEnabled()
  await line(page, "الإجمالي").blur()
  await expect(page.getByText("المسودة محفوظة في الخادم.")).toBeVisible()
  expect(bodies).toHaveLength(1)
  expect(bodies[0]).toContain("140000.00")

  seedVouchers(["قرطاسية المكتبة", "صيانة طابعات"])
  const vice = await open(browser, VICE, "/inbox/")
  await vice.getByLabel("تحديد قرطاسية المكتبة").check()
  await vice.getByRole("button", { name: "قرطاسية المكتبة" }).click()
  await expect(button(vice, "موافقة على المحدد")).toBeEnabled()
  const writes: string[] = []
  const reads: string[] = []
  vice.on("request", (request) => {
    ;(request.method() === "GET" ? reads : writes).push(new URL(request.url()).pathname)
  })
  await vice.context().setOffline(true)
  await vice.getByRole("button", { name: /الإشعارات/ }).click()
  await vice.keyboard.press("Escape")
  await expect(button(vice, "موافقة على المحدد")).toBeDisabled()
  await button(vice, "موافقة").click()
  await expect(dialog(vice).getByRole("button", { name: "أوافق على السند" })).toBeDisabled()
  await expect(dialog(vice).getByText("لا اتصال بالخادم")).toBeVisible()
  await vice.keyboard.press("Escape")

  // عند العودة لا يخرج اعتماد من نفسه، وتُقرأ الحالة قبل تفعيل الأزرار.
  reads.length = 0
  await vice.context().setOffline(false)
  await vice.getByRole("button", { name: "إعادة المحاولة" }).first().click()
  await expect(button(vice, "موافقة على المحدد")).toBeEnabled()
  expect(reads).toContain("/api/inbox/")
  expect(reads.some((item) => /^\/api\/vouchers\/\d+\/$/.test(item))).toBe(true)
  expect(writes.filter((item) => /approve|pay/.test(item))).toEqual([])

  // الموافقة الجماعية بعدها بفعل المستخدم.
  await vice.getByLabel("تحديد صيانة طابعات").check()
  await button(vice, "موافقة على المحدد").click()
  await dialog(vice).getByRole("button", { name: "أوافق على المحدد" }).click()
  await expect(
    vice.getByText("سُجلت موافقتك على سندان").or(vice.getByText(/سُجلت موافقتك على/))
  ).toBeVisible()
  await expect(vice.getByLabel("تحديد صيانة طابعات")).toHaveCount(0)
})

test("test_R69_dropped_approval_resent_by_the_user_runs_once_with_the_same_key", async ({
  browser,
}) => {
  const [lost, executed] = seedVouchers(["نقل أثاث المعمل", "طباعة لوائح الكلية"])
  const page = await open(browser, VICE, `/vouchers/view/?id=${lost}`)
  const keys: (string | undefined)[] = []
  const note = (request: Request) => keys.push(request.headers()["idempotency-key"])

  // الطلب لم يصل: يعيده المستخدم بعد العودة بالمفتاح نفسه، ولو أُغلق المربع بينهما.
  await page.route("**/approve/", async (route) => {
    note(route.request())
    await route.abort("connectionreset")
  })
  await button(page, "موافقة").click()
  await dialog(page).getByRole("button", { name: "أوافق على السند" }).click()
  await expect(dialog(page).getByText(/انقطع الاتصال قبل وصول الرد/)).toBeVisible()
  await page.keyboard.press("Escape")
  await page.unroute("**/approve/")
  page.on("request", (request) => {
    if (request.url().endsWith("/approve/")) note(request)
  })
  await page.getByRole("button", { name: "إعادة المحاولة" }).first().click()
  await button(page, "موافقة").click()
  await dialog(page).getByRole("button", { name: "أوافق على السند" }).click()
  await expect(page.getByText(/سُجلت موافقتك/)).toBeVisible()
  expect(keys).toHaveLength(2)
  expect(keys[0]).toMatch(/^[0-9a-f-]{36}$/)
  expect(keys[1]).toBe(keys[0])
  expect(stepsOf(lost!)).toEqual(["PREPARER", "VICE_DEAN_1"])

  // الطلب نُفِّذ وضاع رده: يُعاد من المربع المفتوح بالمفتاح نفسه، فيعود الرد المحفوظ ولا يتكرر.
  await page.goto(`/vouchers/view/?id=${executed}`)
  let sent: Request | null = null
  await page.route("**/approve/", async (route) => {
    sent = route.request()
    await route.fetch()
    await route.abort("connectionreset")
  })
  await button(page, "موافقة").click()
  await dialog(page).getByRole("button", { name: "أوافق على السند" }).click()
  await expect(dialog(page).getByText(/انقطع الاتصال قبل وصول الرد/)).toBeVisible()
  await page.unroute("**/approve/")
  // إعادة القراءة بعد العودة تعرض ما حدث فعلاً: السند تجاوز محطته، ولا زر موافقة يُضغط ثانية.
  await page.keyboard.press("Escape")
  await expect(dialog(page)).toBeHidden()
  await page.getByRole("button", { name: "إعادة المحاولة" }).first().click()
  await expect(path(page).locator('[data-state="CURRENT"]')).toContainText("العميد")
  await expect(button(page, "موافقة")).toHaveCount(0)
  const replay = await page.evaluate(
    async ([url, key, body, token]) => {
      const response = await fetch(url!, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "Idempotency-Key": key!,
          "X-CSRFToken": token!,
        },
        body: body!,
      })
      return response.status
    },
    [
      sent!.url(),
      sent!.headers()["idempotency-key"]!,
      sent!.postData()!,
      sent!.headers()["x-csrftoken"]!,
    ]
  )
  expect(replay).toBe(200)
  expect(stepsOf(executed!)).toEqual(["PREPARER", "VICE_DEAN_1"])
})

test("inbox: bulk approval reports each voucher, and one that moved on is refused alone", async ({
  browser,
}) => {
  const [moved, still] = seedVouchers(["كتب للمكتبة المركزية", "أرفف للمخزن"])
  const vice = await open(browser, VICE, "/inbox/")
  await vice.getByLabel("تحديد كتب للمكتبة المركزية").check()
  await vice.getByLabel("تحديد أرفف للمخزن").check()
  approveElsewhere(VICE, moved!)
  await button(vice, "موافقة على المحدد").click()
  await dialog(vice).getByRole("button", { name: "أوافق على المحدد" }).click()
  await expect(vice.getByText(/سُجلت موافقتك على سند واحد/)).toBeVisible()
  await expect(
    vice.getByRole("listitem").filter({ hasText: /^كتب للمكتبة المركزية:/ })
  ).toBeVisible()
  await expect(vice.getByLabel("تحديد كتب للمكتبة المركزية")).toHaveCount(0)
  expect(stepsOf(moved!)).toEqual(["PREPARER", "VICE_DEAN_1"])
  expect(stepsOf(still!)).toEqual(["PREPARER", "VICE_DEAN_1"])
})

test("inbox: returned voucher goes back to its preparer with the reason", async ({ browser }) => {
  seedVouchers(["شراء كراسي القاعة"])
  const vice = await open(browser, VICE, "/inbox/")
  await vice.getByRole("button", { name: "شراء كراسي القاعة" }).click()
  await button(vice, "إرجاع بسبب").click()
  const send = dialog(vice).getByRole("button", { name: "إرجاع السند" })
  await expect(send).toBeDisabled()
  await dialog(vice).getByLabel("سبب الإرجاع").fill("ينقص عرض سعر ثالث")
  await send.click()
  await expect(vice.getByText(/أُعيد السند إلى/)).toBeVisible()

  const clerk = await open(browser, CLERK, "/inbox/")
  await clerk.getByRole("button", { name: "شراء كراسي القاعة" }).click()
  await clerk.getByRole("link", { name: "تعديل وإرسال" }).click()
  await expect(clerk.getByText(/ينقص عرض سعر ثالث/)).toBeVisible()
  await submitButton(clerk).click()
  await expect(clerk.getByText(/أُرسل السند، وهو الآن عند/)).toBeVisible()
  await expect(clerk.getByRole("heading", { name: "نسخ السند" })).toBeVisible()
  await clerk.getByRole("button", { name: "عرض", exact: true }).first().click()
  await expect(clerk.getByText(/حُسبت في/)).toBeVisible()
})

test("receipt, transfer and manual journal forms reach the server through their own rules", async ({
  browser,
}) => {
  const revenue = await open(browser, REVENUE, "/vouchers/edit/?type=RECEIPT")
  const day = await today(revenue)
  await revenue.getByLabel("تاريخ القبض").fill(day)
  await revenue.getByLabel("البيان").fill("رسوم دراسية نقداً")
  await revenue
    .getByLabel("حساب القبض")
    .selectOption({ label: "\u206611101\u2069 الخزينة الرئيسية" })
  await revenue.getByLabel("طريقة القبض").selectOption({ label: "نقداً" })
  await typeLine(revenue, "41101", "75000")
  await submitButton(revenue).click()
  await expect(revenue.getByText(/أُرسل السند، وهو الآن عند/)).toBeVisible()
  const treasurer = await open(browser, TREASURER, "/inbox/")
  await treasurer.getByRole("button", { name: "رسوم دراسية نقداً" }).click()
  await button(treasurer, "تأكيد").click()
  await dialog(treasurer).getByRole("button", { name: "أؤكد وأرحّل" }).click()
  await expect(treasurer.getByText(/أُكّد السند ورُحّل برقم/)).toBeVisible()

  const clerk = await open(browser, CLERK, "/vouchers/edit/?type=TRANSFER")
  await clerk.getByLabel("البيان").fill("تغذية الخزينة")
  await clerk
    .getByLabel("الحساب المحوَّل منه")
    .selectOption({ label: "\u206611104\u2069 بنك فيصل الإسلامي" })
  await line(clerk, "الحساب المستلم").fill("11101")
  await clerk.keyboard.press("Enter")
  await line(clerk, "المبلغ").fill("1000000")
  await expect(button(clerk, "سطر جديد")).toHaveCount(0)
  await submitButton(clerk).click()
  await expect(clerk.getByText(/أُرسل السند، وهو الآن عند/)).toBeVisible()

  // تصحيح الحساب النقدي: الأصل بالبحث، والقيد يتوازن قبل إرساله.
  const fm = await open(browser, FM, "/vouchers/edit/")
  await fm.getByLabel("غرض القيد").selectOption({ label: "تصحيح حساب نقدي" })
  await fm.getByLabel("تاريخ القيد").fill(day)
  await fm.getByLabel("البيان").fill("القبض دخل البنك لا الخزينة")
  await fm.getByLabel("السند الأصلي").fill("رسوم دراسية نقداً")
  await fm.getByRole("option", { name: /رسوم دراسية نقداً/ }).click()
  await line(fm, "الحساب", 1).fill("11104")
  await fm.keyboard.press("Enter")
  await line(fm, "مدين", 1).fill("75000")
  await line(fm, "الحساب", 2).fill("11101")
  await fm.keyboard.press("Enter")
  await line(fm, "دائن", 2).fill("70000")
  await expect(fm.getByText(/القيد غير متوازن/).first()).toBeVisible()
  await line(fm, "دائن", 2).fill("75000")
  await expect(fm.getByText(/(^|✓\s*)متوازن$/)).toBeVisible()
  await expect(submitButton(fm)).toBeDisabled()
  await fm.getByLabel("إرفاق مستند").setInputFiles(PDF_FILE)
  await submitButton(fm).click()
  await expect(fm.getByText(/أُرسل السند، وهو الآن عند/)).toBeVisible()
})

test("finance manager merges a duplicate payee into the one that stays", async ({ browser }) => {
  const page = await open(browser, FM, "/payees/")
  await page.getByRole("row").filter({ hasText: "احمد مصطفي" }).click()
  await button(page, "دمج في سجل آخر").click()
  await dialog(page).getByLabel("السجل الذي يبقى").fill("أحمد مصطفى علي")
  await page.getByRole("option", { name: /أحمد مصطفى علي/ }).click()
  await dialog(page).getByRole("button", { name: "دمج السجلين" }).click()
  await expect(dialog(page)).toBeHidden()
  await expect(button(page, "دمج في سجل آخر")).toHaveCount(0)
})

test("test_R14_R65_dates_day_first_and_digits_latin_in_a_sudanese_browser", async ({ browser }) => {
  const page = await open(browser, CLERK, "/vouchers/")
  expect(await page.evaluate(() => navigator.language)).toBe("ar-SD")
  await expect(page.locator("tbody tr").first()).toBeVisible()
  await expect(page.getByRole("cell", { name: await today(page) }).first()).toBeVisible()
  expect(await page.locator("body").innerText()).not.toMatch(/[\u0660-\u0669\u06f0-\u06f9]/)
  // كل مبلغ ورمز وتاريخ ورقم سند في الجدول داخل عنصر معزول الاتجاه.
  const loose = await page.evaluate(() => {
    const found: string[] = []
    const walker = document.createTreeWalker(document.querySelector("table")!, NodeFilter.SHOW_TEXT)
    for (let node = walker.nextNode(); node; node = walker.nextNode()) {
      const text = node.textContent ?? ""
      if (/\d[\d,./-]*\d/.test(text) && !node.parentElement?.closest(".bidi-isolate"))
        found.push(text)
    }
    return found
  })
  expect(loose).toEqual([])

  // الترتيب على الشاشة من اليسار داخل جملة عربية: الرمز، والتاريخ، والمبلغ السالب.
  const order = await page.evaluate(() => {
    const p = document.createElement("p")
    const parts = ["2-17", "04/03/2031", "-800,000.00"]
    p.append("البند ")
    parts.forEach((part) => {
      const span = document.createElement("span")
      span.className = "bidi-isolate"
      span.textContent = part
      p.append(span, " ثم ")
    })
    document.querySelector("main")!.prepend(p)
    return [...p.querySelectorAll("span")].map((span) => {
      const node = span.firstChild!
      const at = [...span.textContent!].map((char, index) => {
        const range = document.createRange()
        range.setStart(node, index)
        range.setEnd(node, index + 1)
        return { char, left: range.getBoundingClientRect().left }
      })
      return at
        .sort((a, b) => a.left - b.left)
        .map((item) => item.char)
        .join("")
    })
  })
  expect(order).toEqual(["2-17", "04/03/2031", "-800,000.00"])

  await page.goto("/vouchers/edit/?type=PAYMENT")
  await typeLine(page, "54202", "١٢٥٠٠٠")
  await line(page, "الإجمالي").blur()
  await expect(line(page, "الإجمالي")).toHaveValue("125,000.00")
  const revenue = await open(browser, REVENUE, "/vouchers/edit/?type=RECEIPT")
  await revenue.getByLabel("تاريخ القبض").fill("4/3/2031")
  await revenue.getByLabel("تاريخ القبض").blur()
  await expect(revenue.getByLabel("تاريخ القبض")).toHaveValue("04/03/2031")
  await revenue.getByLabel("تاريخ القبض").fill("31/02/2031")
  await revenue.getByLabel("تاريخ القبض").blur()
  await expect(revenue.getByText("اكتب التاريخ بصيغة يوم/شهر/سنة.").first()).toBeVisible()
})

test.describe("شاشات المرحلة 4 في الوضعين", () => {
  let draft = 0
  let waiting = 0
  test.beforeAll(() => {
    ;[draft = 0] = seedVouchers(["أدوات مكتبية لمكتب التسجيل"], { submit: false })
    ;[waiting = 0] = seedVouchers(["فاتورة صيانة المولد"], { signatures: 1 })
    seedVouchers(["أحبار طابعات المكتبة", "لوحات إرشادية للمباني"], { signatures: 1 })
  })

  for (const mode of ["light", "dark"] as const) {
    test(`test_R66_R67_phase4_screens_${mode}`, async ({ browser }) => {
      const screens: [string, string, string][] = [
        [CLERK, "form", `/vouchers/edit/?id=${draft}`],
        [CLERK, "new", "/vouchers/edit/?type=PAYMENT"],
        [DEAN, "inbox", "/inbox/"],
        [DEAN, "view", `/vouchers/view/?id=${waiting}`],
        [DEAN, "list", "/vouchers/"],
        [DEAN, "print", `/vouchers/print/?id=${waiting}`],
        [DEAN, "dashboard", "/"],
        [FM, "opening", "/setup/"],
      ]
      for (const [username, name, address] of screens) {
        const page = await open(browser, username, address)
        await expect(page.getByRole("heading", { level: 1 })).toBeVisible()
        await page.evaluate((m) => document.documentElement.setAttribute("data-theme", m), mode)
        await expect(page.locator("main [aria-busy=true]")).toHaveCount(0)
        if (name === "inbox") {
          await page.getByLabel("تحديد فاتورة صيانة المولد").first().check()
          await page.getByRole("button", { name: "فاتورة صيانة المولد" }).first().click()
          await expect(button(page, "موافقة")).toBeVisible()
        }
        if (name === "form") await expect(submitButton(page)).toBeEnabled()
        await page.evaluate(() => Promise.all(document.getAnimations().map((a) => a.finished)))
        const { size, sample } = await minFontSize(page)
        expect(size, `${name}: أصغر نص: ${sample}`).toBeGreaterThanOrEqual(14)
        const result = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa"]).analyze()
        expect(
          result.violations.map(
            (v) => `${name} ${v.id}: ${v.nodes.map((n) => n.target.join(" ")).join(", ")}`
          )
        ).toEqual([])
        // الشريط السفلي لاصق: ارتفاع يسع الصفحة كلها يصوّرها كما تُرى في آخرها.
        const height = await page.evaluate(() => document.documentElement.scrollHeight)
        await page.setViewportSize({ width: 1440, height: Math.max(900, height) })
        await page.mouse.move(0, 0)
        await page.screenshot({ path: `test-results/phase4-${name}-${mode}.png` })
        await page.context().close()
      }
    })

    test(`test_R67_voucher_screens_measure_as_the_design_system_${mode}`, async ({ browser }) => {
      for (const [username, address] of [
        [CLERK, `/vouchers/edit/?id=${draft}`],
        [DEAN, "/inbox/"],
      ] as const) {
        const context = await sessionFor(browser, username)
        const page = await context.newPage()
        await page.emulateMedia({ reducedMotion: "reduce", colorScheme: mode })
        await page.goto(address)
        await expect(page.getByRole("heading", { level: 1 })).toBeVisible()
        await expect(page.locator("main [aria-busy=true]")).toHaveCount(0)
        const running = await page.evaluate(
          () => document.getAnimations().filter((a) => a.playState === "running").length
        )
        expect(running).toBe(0)
        await page.evaluate((m) => document.documentElement.setAttribute("data-theme", m), mode)
        const measured = await page.evaluate(() => {
          const height = (selector: string) =>
            document.querySelector(selector)?.getBoundingClientRect().height ?? null
          const font = (selector: string) => {
            const node = document.querySelector(selector)
            return node ? getComputedStyle(node).fontSize : null
          }
          const root = getComputedStyle(document.documentElement)
          const token = (name: string) => {
            const probe = document.createElement("i")
            probe.style.backgroundColor = root.getPropertyValue(name)
            document.body.append(probe)
            const value = getComputedStyle(probe).backgroundColor
            probe.remove()
            return value
          }
          const color = (selector: string) => {
            const node = document.querySelector(selector)
            return node ? getComputedStyle(node).backgroundColor : null
          }
          return {
            sidebar: document
              .querySelector('nav[aria-label="القائمة الرئيسية"]')
              ?.getBoundingClientRect().width,
            topbar: height("header"),
            title: font("h1"),
            cardTitle: font("main section h2"),
            field: height("main input:not([type=file]):not([type=checkbox])"),
            cell: font("main tbody td"),
            row: height("main tbody tr"),
            surface: [color("main section"), token("--surface")],
            sidebarColor: [color('nav[aria-label="القائمة الرئيسية"]'), token("--sidebar-bg")],
          }
        })
        expect(`${measured.sidebar}px`).toBe(lightToken("--sidebar-width"))
        expect(`${measured.topbar}px`).toBe(lightToken("--topbar-height"))
        expect(measured.title).toBe("24px")
        expect(measured.cell).toBe("14px")
        expect(measured.row).toBeGreaterThanOrEqual(40)
        if (measured.field !== null)
          expect(`${measured.field}px`).toBe(lightToken("--control-height"))
        if (measured.cardTitle !== null) expect(measured.cardTitle).toBe("17px")
        expect(measured.surface[0]).toBe(measured.surface[1])
        expect(measured.sidebarColor[0]).toBe(measured.sidebarColor[1])
        await context.close()
      }
    })
  }
})
