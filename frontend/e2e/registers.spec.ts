/**
 * اختبارات المرحلة 10 في المتصفح (WORK_ORDER 21): عقود الإيجار وتقريرها، بطاقات الأصول مع الأرصدة
 * الافتتاحية وسند الشراء، إعادة جهاز وتخفيض ثمن آخر، وفرق السجل في لوحة التحكم.
 */
import { expect, test, type Browser, type Locator, type Page } from "@playwright/test"

import { login, PDF_FILE, review, sessionFor } from "./helpers"
import {
  approveUntil,
  confirmElsewhere,
  payAll,
  payRent,
  seedLeases,
  seedRoute,
  shiftAssetCost,
} from "./seed"

const [FM, CLERK, REVENUE, AUDITOR, TREASURER] = [
  "e2e_fm",
  "e2e_clerk",
  "e2e_revenue",
  "e2e_auditor",
  "e2e_treasurer",
]
const TENANT = "بوفيه الساحة"

let term: ReturnType<typeof seedLeases>

test.describe.configure({ timeout: 90_000 })
test.beforeAll(() => {
  seedRoute()
  term = seedLeases()
})

const dialog = (page: Page) => page.getByRole("dialog")
const button = (scope: Page | Locator, name: string) =>
  scope.getByRole("button", { name, exact: true })
/** شارة المطابقة: رمزها جزء من نصها. */
const matched = (page: Page) => page.getByText(/^✓?\s*مطابق$/)
const shown = (iso: string) => iso.split("-").reverse().join("/")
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
const attach = async (page: Page, name: string) => {
  await page.getByLabel("إرفاق مستند").setInputFiles(pdf(name))
  await expect(page.getByText(`${name}.pdf`)).toBeVisible()
}
const send = async (page: Page) => {
  await button(page, "إرسال للاعتماد").click()
  await expect(page.getByText(/أُرسل السند/)).toBeVisible()
  return Number(new URL(page.url()).searchParams.get("id"))
}
const pickAccount = async (page: Page, no: number, code: string) => {
  await page.getByLabel(`الحساب، السطر ${no}`).fill(code)
  await expect(page.getByRole("listbox").getByRole("option").first()).toContainText(code)
  await page.keyboard.press("Enter")
}
const card = async (page: Page, no: number, line: number, name: string, cost: string) => {
  await page.getByLabel(`وصف الأصل، البطاقة ${no}، السطر ${line}`).fill(name)
  await page.getByLabel(`التكلفة، البطاقة ${no}، السطر ${line}`).fill(cost)
}

// أولها: الأرصدة الافتتاحية تُدخل مرة، ومنها أصل من سنة سابقة.
test("test_R40_opening_cards_equal_the_opening_balance", async ({ browser }) => {
  const page = await open(browser, FM, "/setup/")
  await pickAccount(page, 1, "12101")
  await page.getByLabel("الرصيد، السطر 1").fill("400000")
  await card(page, 1, 1, "خادم قديم", "300000")
  await page.getByLabel("تاريخ الاقتناء، البطاقة 1، السطر 1").fill("10/02/2020")
  await button(page, "حفظ الأرصدة").click()
  await expect(
    page
      .getByText(/مجموع/)
      .filter({ hasText: /بطاقات/ })
      .last()
  ).toBeVisible()
  await expect(button(page, "إرسال للمراجع الداخلي")).toBeDisabled()
  await button(page, "بطاقة").click()
  await card(page, 2, 1, "طابعة قديمة", "100000")
  await review(page, "phase10-opening-cards")
  await button(page, "حفظ الأرصدة").click()
  // حساب الأصل يلزمه مستند (القسم 6.3)، في الأرصدة الافتتاحية كذلك.
  await attach(page, "assets-inventory")
  await button(page, "إرسال للمراجع الداخلي").click()
  await button(dialog(page), "إرسال الأرصدة").click()
  await expect(page.getByText(/ينتظر تأكيد المراجع الداخلي/)).toBeVisible()
  await expect(page.getByRole("list", { name: "بطاقات الأصول" })).toContainText("خادم قديم")

  const auditor = await open(browser, AUDITOR, "/inbox/")
  await button(auditor, "الأرصدة الافتتاحية في تاريخ بدء التشغيل").click()
  await button(auditor, "تأكيد").click()
  await button(dialog(auditor), "أؤكد وأرحّل").click()
  await expect(auditor.getByText(/أُكّد السند ورُحّل برقم/)).toBeVisible()

  await page.goto("/assets/")
  await expect(matched(page)).toBeVisible()
  await expect(page.getByRole("row", { name: /خادم قديم/ })).toContainText("10/02/2020")
})

test("a lease is confirmed, its rent received, and two unpaid months are overdue", async ({
  browser,
}) => {
  const page = await open(browser, REVENUE, "/leases/")
  await expect(page.getByText("لا عقود بعد")).toBeVisible()
  await button(page, "عقد جديد").click()
  const form = page.getByRole("dialog", { name: "عقد إيجار جديد" })
  await form.getByLabel("المستأجر").fill(TENANT)
  await page.getByRole("option", { name: /إضافة/ }).click()
  await button(page.getByRole("dialog", { name: "مستفيد جديد" }), "إضافة المستفيد").click()
  await expect(form.getByLabel("المستأجر")).toHaveValue(TENANT)
  await form.getByLabel("المكان").fill("كافتيريا المبنى الشرقي")
  await page.getByRole("option", { name: /إضافة/ }).click()
  await button(page.getByRole("dialog", { name: "مكان جديد" }), "إضافة المكان").click()
  await expect(form.getByLabel("المكان")).toHaveValue("كافتيريا المبنى الشرقي")
  await form.getByLabel("الإيجار الشهري").fill("50000")
  await form.getByLabel("يوم الاستحقاق من الشهر").fill("1")
  await form.getByLabel("بداية العقد").fill(shown(term.start))
  await form.getByLabel("نهاية العقد").fill(shown(term.start))
  await form.getByLabel("التأمين (اختياري)").fill("100000")
  await form.getByLabel("إرفاق ملف PDF أو صورة").setInputFiles(pdf("lease"))
  await expect(form.getByText("lease.pdf")).toBeVisible()
  await button(form, "إرسال العقد للتأكيد").click()
  await expect(form.getByText("نهاية العقد بعد بدايته.").first()).toBeVisible()
  await form.getByLabel("نهاية العقد").fill(shown(term.end))
  await review(page, "phase10-lease-form")
  await button(form, "إرسال العقد للتأكيد").click()
  await expect(form).toBeHidden()
  await expect(button(page, "سحب العقد")).toBeVisible()

  const lease = (await page.evaluate(async () => (await fetch("/api/leases/")).json())) as {
    rows: { id: number }[]
  }
  const id = lease.rows[0]!.id
  const fm = await open(browser, FM, `/leases/?id=${id}`)
  await review(fm, "phase10-lease-pending")
  await button(fm, "تأكيد العقد").click()
  await button(dialog(fm), "أؤكد العقد").click()
  await expect(dialog(fm)).toBeHidden()
  await expect(button(fm, "تأكيد العقد")).toHaveCount(0)

  // العقد يملأ المستأجر، والشهر يملأ الباقي من إيجاره.
  await page.goto("/vouchers/edit/?type=RECEIPT")
  await page.getByLabel("حساب القبض").selectOption({ index: 1 })
  await page.getByLabel("تاريخ القبض").fill(
    await page.evaluate(async () => {
      const me = (await (await fetch("/api/auth/me/")).json()) as { today: string }
      return me.today.split("-").reverse().join("/")
    })
  )
  await page.getByLabel("طريقة القبض").selectOption({ index: 1 })
  await page.getByLabel("البيان").fill("إيجار وتأمين")
  await pickAccount(page, 1, "41202")
  await page.getByLabel("عقد الإيجار، السطر 1").selectOption({ index: 1 })
  await expect(page.getByLabel("المستفيد، السطر 1")).toHaveValue(TENANT)
  await page.getByLabel("الشهر المدفوع عنه، السطر 1").selectOption({ index: 1 })
  await expect(page.getByLabel("الإجمالي، السطر 1")).toHaveValue("50,000.00")
  await button(page, "سطر جديد").click()
  await pickAccount(page, 2, "21102")
  await page.getByLabel("عقد الإيجار، السطر 2").selectOption({ index: 1 })
  await page.getByLabel("الإجمالي، السطر 2").fill("100000")
  await attach(page, "rent")
  await expect(button(page, "إرسال للاعتماد")).toBeEnabled()
  await review(page, "phase10-rent-receipt")
  const receipt = await send(page)
  await expect(page.getByRole("table", { name: "سطور السند" })).toContainText(
    /كافتيريا المبنى الشرقي/
  )
  await review(page, "phase10-rent-view")
  confirmElsewhere(receipt)
  payRent(id, term.months.slice(1, 4))

  await page.goto(`/leases/?id=${id}`)
  const row = page.getByRole("row", { name: new RegExp(TENANT) })
  await expect(row).toContainText("300,000.00")
  await expect(row).toContainText("200,000.00")
  await expect(row).toContainText("شهران")
  await expect(page.getByRole("table", { name: "شهور العقد المستحقة" })).toBeVisible()
  await review(page, "phase10-leases")

  // الشروط تتغير بعقد جديد يُلغي القائم، ويُرفض بسبب.
  await button(page, "عقد جديد يُلغي هذا").click()
  const next = dialog(page)
  await next.getByLabel("الإيجار الشهري").fill("60000")
  await next.getByLabel("بداية العقد").fill(shown(term.end))
  await next.getByLabel("نهاية العقد").fill(shown(term.end).replace(/\d{4}$/, (y) => `${+y + 1}`))
  await next.getByLabel("إرفاق ملف PDF أو صورة").setInputFiles(pdf("lease-2"))
  await expect(next.getByText("lease-2.pdf")).toBeVisible()
  await button(next, "إرسال العقد للتأكيد").click()
  await expect(next).toBeHidden()
  await fm.goto("/leases/")
  await fm.getByRole("row", { name: /بانتظار المدير المالي/ }).click()
  await button(fm, "رفض").click()
  await dialog(fm).getByLabel("سبب الرفض").fill("الإيجار غير المتفق عليه")
  await button(dialog(fm), "أرفض العقد").click()
  await expect(dialog(fm)).toBeHidden()
  await expect(fm.getByText(/سبب الرفض/)).toBeVisible()
  await review(fm, "phase10-lease-rejected")
})

test("test_R40_three_cards_enter_the_register_and_one_goes_back", async ({ browser }) => {
  const page = await open(browser, CLERK, "/vouchers/edit/?type=PAYMENT")
  await page.getByLabel("حساب الصرف").selectOption({ index: 1 })
  await page.getByLabel("طريقة الدفع").selectOption({ index: 1 })
  await page.getByLabel("البيان").fill("أجهزة المعمل")
  await pickAccount(page, 1, "12101")
  await page.getByLabel("الإجمالي، السطر 1").fill("600000")
  await card(page, 1, 1, "حاسوب محمول", "200000")
  await page.getByLabel("الموقع، البطاقة 1، السطر 1").fill("المعمل 1")
  await page.getByLabel("المسؤول، البطاقة 1، السطر 1").fill("أمين المعمل")
  await page.getByLabel("تكرار البطاقة 1، السطر 1").click()
  for (const no of [1, 2]) {
    await page.getByLabel(`الرقم التسلسلي، البطاقة ${no}، السطر 1`).fill(`SN-${no}`)
  }
  await attach(page, "devices")
  // بطاقتان لا تبلغان مبلغ السطر: لا إرسال.
  await expect(button(page, "إرسال للاعتماد")).toBeDisabled()
  await page.getByLabel("تكرار البطاقة 2، السطر 1").click()
  await page.getByLabel("الرقم التسلسلي، البطاقة 3، السطر 1").fill("SN-3")
  await expect(button(page, "إرسال للاعتماد")).toBeEnabled()
  await review(page, "phase10-purchase-form")
  const id = await send(page)
  await expect(page.getByRole("list", { name: "بطاقات الأصول" })).toContainText("SN-3")
  await review(page, "phase10-purchase-view")

  // قبل الترحيل لا تدخل السجل.
  await page.goto("/assets/")
  await expect(page.getByRole("row", { name: /SN-1/ })).toHaveCount(0)
  approveUntil(id, "TREASURER")
  payAll([id])
  await page.reload()
  await expect(matched(page)).toBeVisible()
  await page.getByRole("row", { name: /SN-3/ }).click()
  await button(page, "نقل أو تغيير الحالة").click()
  await dialog(page).getByLabel("الموقع").fill("المعمل 2")
  await dialog(page).getByLabel("الحالة").selectOption("DAMAGED")
  await button(dialog(page), "حفظ التغيير").click()
  await expect(dialog(page)).toBeHidden()
  await expect(page.getByText(/من المعمل 1 إلى المعمل 2/)).toBeVisible()
  await review(page, "phase10-assets")

  // الأول أُعيد، والثاني بقي وخُفِّض ثمنه.
  await page.goto(`/reversals/request/?id=${id}`)
  await page.getByRole("radio", { name: /استُرد المال/ }).check()
  await page.getByRole("checkbox", { name: /اختيار السطر 1/ }).check()
  await expect(page.getByText(/حدد ما أُعيد/)).toBeVisible()
  await page.getByLabel(/ما حدث للأصل: .*SN-1/).selectOption("RETURN")
  await page.getByLabel(/ما حدث للأصل: .*SN-2/).selectOption("PRICE_REDUCTION")
  await page.getByLabel(/المسترد من ثمنه: .*SN-2/).fill("20000")
  await page.getByLabel("الحساب الذي يستلم المبلغ").selectOption({ index: 1 })
  await page.getByLabel("سبب العكس").fill("جهاز معيب وآخر بثمن أقل")
  await review(page, "phase10-request-assets")
  await button(page, "تقديم الطلب").click()
  await button(dialog(page), "أقدّم الطلب").click()
  await expect(page).toHaveURL(/\/reversals\/view\//)
  const request = new URL(page.url()).searchParams.get("id")
  for (const who of [FM, AUDITOR]) {
    const signer = await open(browser, who, `/reversals/view/?id=${request}`)
    await button(signer, "موافقة").click()
    await button(dialog(signer), "أوافق على الطلب").click()
    await expect(dialog(signer)).toBeHidden()
    await signer.close()
  }
  const treasurer = await open(browser, TREASURER, `/reversals/view/?id=${request}`)
  await button(treasurer, "تأكيد الاستلام").click()
  await button(dialog(treasurer), "أؤكد الاستلام").click()
  await expect(treasurer.getByText(/إيصال الاستلام جاهز/)).toBeVisible()
  await expect(treasurer.getByRole("table", { name: "ما يُعكس" })).toContainText("220,000.00")
  await expect(treasurer.getByRole("table", { name: "ما يُعكس" })).toContainText("SN-1")
  await review(treasurer, "phase10-assets-recovered")

  await page.goto("/assets/")
  await expect(page.getByRole("row", { name: /SN-1/ })).toContainText("أُعيد للمورّد")
  await expect(page.getByRole("row", { name: /SN-2/ })).toContainText("180,000.00")
  await expect(matched(page)).toBeVisible()
  // حق كل بطاقة مرة: الثالثة وحدها بقي لها حق.
  await page.goto(`/reversals/request/?id=${id}`)
  await page.getByRole("radio", { name: /استُرد المال/ }).check()
  await page.getByRole("checkbox", { name: /اختيار السطر 1/ }).check()
  await expect(page.getByLabel(/ما حدث للأصل/)).toHaveCount(1)
  await expect(page.getByText("استُنفد استرداده")).toHaveCount(2)
  // سطر الأصل ينتقل إلى حساب أصل وحده، لا بعد استرداد منه.
  await page.getByRole("radio", { name: /إعادة تصنيف/ }).check()
  await expect(page.getByRole("checkbox", { name: /اختيار السطر 1/ })).toBeDisabled()

  const fm = await open(browser, FM, "/assets/")
  await fm.getByRole("row", { name: /SN-3/ }).click()
  await button(fm, "استبعاد").click()
  await dialog(fm).getByLabel("إرفاق ملف PDF أو صورة").setInputFiles(pdf("decision"))
  await expect(dialog(fm).getByText("decision.pdf")).toBeVisible()
  await review(fm, "phase10-dispose")
  await button(dialog(fm), "أستبعد الأصل").click()
  await expect(dialog(fm)).toBeHidden()
  await expect(fm.getByRole("link", { name: "decision.pdf" })).toBeVisible()
  // الاستبعاد بلا أثر محاسبي: المطابقة كما هي.
  await expect(matched(fm)).toBeVisible()
})

test("a register difference shows on the dashboard until it is fixed", async ({ browser }) => {
  const page = await open(browser, FM, "/")
  await expect(page.getByText("فرق في سجل الأصول")).toHaveCount(0)
  shiftAssetCost("5000")
  await page.reload()
  await expect(page.getByText("فرق في سجل الأصول")).toBeVisible()
  await expect(page.getByRole("table", { name: "مطابقة البطاقات بأرصدة الحسابات" })).toContainText(
    "5,000.00"
  )
  await review(page, "phase10-dashboard-difference")
  shiftAssetCost("-5000")
  await page.reload()
  await expect(page.getByText("صندوق الوارد").first()).toBeVisible()
  await expect(page.getByText("فرق في سجل الأصول")).toHaveCount(0)
})

test("test_R52_the_viewer_opens_neither_register", async ({ page }) => {
  await login(page)
  const nav = page.getByRole("navigation", { name: "القائمة الرئيسية" })
  for (const name of ["عقود الإيجار", "الأصول الثابتة"]) {
    await expect(nav.getByRole("link", { name })).toHaveCount(0)
  }
  await page.goto("/leases/")
  await expect(page.getByText(/ليست لديك صلاحية/)).toBeVisible()
  await page.goto("/assets/")
  await expect(page.getByText(/ليست لديك صلاحية/).first()).toBeVisible()
})
