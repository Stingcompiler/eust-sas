/**
 * اختبارات المرحلة 9 في المتصفح (WORK_ORDER 21): مطابقة البنك وإقفال الفترات، العمولة، العكس بعد
 * الصرف بحالاته الثلاث، العملة الأجنبية بمثال القسم 13.3، والتقارير الأربعة.
 */
import { expect, test, type Browser, type Locator, type Page } from "@playwright/test"

import { PDF_FILE, review, sessionFor } from "./helpers"
import {
  approveUntil,
  confirmElsewhere,
  payAll,
  seedBankMonth,
  seedOverrun,
  seedRoute,
  seedVouchers,
} from "./seed"

const [FM, CLERK, REVENUE, AUDITOR, TREASURER, VIEWER] = [
  "e2e_fm",
  "e2e_clerk",
  "e2e_revenue",
  "e2e_auditor",
  "e2e_treasurer",
  "e2e_viewer",
]
const USD = "\u206611105\u2069 خزينة العملة الأجنبية (دولار)"
const FC = "المبلغ بعملة USD، السطر 1"

let bank: { month: number; year: number }
let monthEnd: string

// مسارات بخمسة مستخدمين ومراجعة بالوضعين لكل شاشة: أطول من المهلة المعتادة.
test.describe.configure({ timeout: 90_000 })
test.beforeAll(() => {
  seedRoute()
  bank = seedBankMonth("5000000")
  const last = new Date(Date.UTC(bank.year, bank.month, 0)).getUTCDate()
  monthEnd = `${last}/${String(bank.month).padStart(2, "0")}/${bank.year}`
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
const attach = async (page: Page, name: string) => {
  await page.getByLabel("إرفاق مستند").setInputFiles(pdf(name))
  await expect(page.getByText(`${name}.pdf`)).toBeVisible()
}
const send = async (page: Page) => {
  await button(page, "إرسال للاعتماد").click()
  await expect(page.getByText(/أُرسل السند/)).toBeVisible()
  return Number(new URL(page.url()).searchParams.get("id"))
}
const pickAccount = async (page: Page, label: string, code: string) => {
  await page.getByLabel(label).fill(code)
  await expect(page.getByRole("listbox").getByRole("option").first()).toContainText(code)
  await page.keyboard.press("Enter")
}
/** بطاقة حساب البنك 11104 وصف شهره المطلوب. */
const bankCard = (page: Page) => page.getByRole("table", { name: /شهور مطابقة 11104/ })
const requestReversal = async (page: Page, id: number, kind: RegExp) => {
  await page.goto(`/vouchers/view/?id=${id}`)
  await page.getByRole("link", { name: "طلب عكس" }).click()
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("طلب عكس")
  await page.getByRole("radio", { name: kind }).check()
  await page.getByRole("checkbox", { name: /اختيار السطر 1/ }).check()
}
const submitRequest = async (page: Page) => {
  await button(page, "تقديم الطلب").click()
  await button(dialog(page), "أقدّم الطلب").click()
  await expect(page).toHaveURL(/\/reversals\/view\//)
  return Number(new URL(page.url()).searchParams.get("id"))
}
const approveReversal = async (browser: Browser, id: number, confirm = "أوافق على الطلب") => {
  for (const [who, label] of [
    [FM, "أوافق على الطلب"],
    [AUDITOR, confirm],
  ] as const) {
    const page = await open(browser, who, `/reversals/view/?id=${id}`)
    await button(page, "موافقة").click()
    await button(dialog(page), label).click()
    await expect(dialog(page)).toBeHidden()
    await expect(page.getByRole("status").filter({ hasText: /موافقتك|رُحّل/ })).toBeVisible()
    await page.close()
  }
}

// أول الاختبارات: ما بعده يبدأ مطابقة الشهور، فلا يبقى زر يُفحص.
test("test_R69_starting_a_month_stops_offline_with_the_reason", async ({ browser }) => {
  const page = await open(browser, CLERK, "/banking/")
  await expect(bankCard(page)).toBeVisible()
  const start = bankCard(page).getByRole("button", { name: /بدء مطابقة/ })
  // ضغطة المستخدم تكشف الانقطاع، ثم يُعطَّل الزر بسببه.
  await page.context().setOffline(true)
  await start.first().click()
  await expect(start.first()).toBeDisabled()
  await expect(page.locator("#banking-offline")).toBeVisible()
  await page.context().setOffline(false)
})

test("test_R41_a_finished_month_is_reconciled_with_its_charge_and_approved", async ({
  browser,
}) => {
  const fm = await open(browser, FM, "/years/")
  const periods = fm.getByRole("table", { name: `فترات السنة المالية ${bank.year}` })
  const period = periods.getByRole("row").nth(bank.month)
  await period.getByRole("button", { name: "إقفال" }).click()
  await button(dialog(fm), "إقفال الفترة").click()
  await expect(period).toContainText("مقفلة")
  await review(fm, "phase9-period-closed")
  // عمولة الشهر تُرحَّل بتاريخه، فيُعاد فتحه.
  await period.getByRole("button", { name: "إعادة فتح" }).click()
  await button(dialog(fm), "إعادة فتح الفترة").click()
  await expect(period).toContainText("مفتوحة")

  const page = await open(browser, CLERK, "/banking/")
  await expect(bankCard(page)).toBeVisible()
  // الشهر المعفى لا يُعرض إلا بطلبه.
  await expect(page.getByText("معفى")).toHaveCount(0)
  await review(page, "phase9-banking")
  // الحساب ذو الشهور المطلوبة أول القائمة.
  await button(page, "عرض كل الشهور").first().click()
  await expect(bankCard(page).getByText("معفى").first()).toBeVisible()
  await bankCard(page)
    .getByRole("button", { name: /بدء مطابقة/ })
    .last()
    .click()
  await expect(page).toHaveURL(/\/banking\/reconciliation\//)
  const rec = page.url()
  await page.getByLabel("رصيد الكشف في آخر الشهر").fill("4999500")
  await page.getByLabel("إرفاق ملف PDF أو صورة").setInputFiles(pdf("statement"))
  await expect(page.getByText("statement.pdf")).toBeVisible()
  await page.getByRole("checkbox", { name: /رسوم دراسية مودعة/ }).check()
  await expect(page.getByText("الأرقام لآخر حفظ")).toBeVisible()
  await button(page, "حفظ وحساب الفرق").click()
  await expect(page.getByText("حُفظت المطابقة")).toBeVisible()
  await expect(page.getByText(/فرق غير مفسَّر/).first()).toContainText("500.00")
  await review(page, "phase9-reconciliation-difference")

  // العمولة تُسجَّل من المطابقة، بحسابها وشهرها.
  await page.getByRole("link", { name: "تسجيل عمولة" }).click()
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("عمولة بنكية جديدة")
  await expect(page.getByLabel("مطابقة الشهر")).not.toHaveValue("")
  await page.getByLabel("تاريخ العمولة").fill(monthEnd)
  await page.getByLabel("مبلغ العمولة").fill("500")
  await page.getByLabel("البيان").fill("عمولة كشف الشهر")
  await attach(page, "charge-page")
  await expect(button(page, "إرسال للاعتماد")).toBeEnabled()
  await review(page, "phase9-charge-form")
  const charge = await send(page)

  // نافذة ثانية تعدّل المطابقة حين تُرحَّل العمولة عليها.
  const editing = await open(browser, CLERK, "/banking/")
  await editing.goto(rec)
  const balance = (on: Page) => on.getByLabel("رصيد الكشف في آخر الشهر")
  const deposit = (on: Page) => on.getByRole("checkbox", { name: /رسوم دراسية مودعة/ })
  const changed = editing.getByRole("region", { name: "تغيّرت المطابقة أثناء التعديل" })
  await expect(deposit(editing)).toBeChecked()
  await balance(editing).fill("4999400")
  const confirming = await open(browser, FM, `/vouchers/view/?id=${charge}`)
  await expect(confirming.getByText("مطابقة البنك").last()).toBeVisible()
  await button(confirming, "تأكيد").click()
  await button(dialog(confirming), "أؤكد وأرحّل").click()
  // نص النافذة نفسه يذكر الرقم، فلا تبدأ المراجعة قبل إغلاقها برد الخادم.
  await expect(dialog(confirming)).toBeHidden()
  await expect(confirming.getByText(/رُحّل|رقم/).first()).toBeVisible()
  await review(confirming, "phase9-charge-posted")

  // الحفظ مرفوض، وما كُتب باقٍ، والسطر الذي لم يُعرض يُعرض بعلامته.
  await button(editing, "حفظ وحساب الفرق").click()
  await expect(changed.getByRole("row", { name: /رصيد الكشف/ })).toContainText(
    /4,999,400\.00\s*4,999,500\.00/
  )
  await expect(changed.getByRole("row", { name: /عمولة كشف الشهر/ })).toContainText(
    /لم يكن معروضاً\s*ظهر في الكشف/
  )
  await expect(button(editing, "حفظ وحساب الفرق")).toBeDisabled()
  await review(editing, "phase9-reconciliation-changed")
  await button(editing, "إبقاء ما كتبته هنا").click()
  await expect(changed).toHaveCount(0)
  await expect(balance(editing)).toHaveValue("4,999,400.00")
  await expect(
    editing.getByRole("checkbox", { name: "ظهر في الكشف: عمولة كشف الشهر" })
  ).toBeChecked()
  await button(editing, "حفظ وحساب الفرق").click()
  await expect(editing.getByText("حُفظت المطابقة")).toBeVisible()

  // حفظ من نافذة أخرى: عرض ما في الخادم يترك ما كُتب هنا.
  await deposit(editing).uncheck()
  await page.goto(rec)
  await balance(page).fill("4999500")
  await button(page, "حفظ وحساب الفرق").click()
  await expect(page.getByText("حُفظت المطابقة")).toBeVisible()
  await button(editing, "حفظ وحساب الفرق").click()
  await expect(changed.getByRole("row", { name: /رسوم دراسية مودعة/ })).toContainText(
    /لم يظهر في الكشف\s*ظهر في الكشف/
  )
  await button(editing, "عرض ما في الخادم").click()
  await expect(deposit(editing)).toBeChecked()
  await expect(balance(editing)).toHaveValue("4,999,500.00")

  await page.goto(rec)
  await expect(page.getByRole("link", { name: "عمولة كشف الشهر" }).first()).toBeVisible()
  // عمولة سُجّلت من الكشف: يعلّمها الخادم عند تأكيدها.
  await expect(page.getByRole("checkbox", { name: "ظهر في الكشف: عمولة كشف الشهر" })).toBeChecked()
  await expect(page.getByText("بلا فرق")).toBeVisible()
  await fm.goto(rec)
  await button(fm, "اعتماد المطابقة").click()
  // إيداع رُحّل بتاريخ في الشهر والمربع مفتوح: الفرق ما زال صفراً، لكن السطر المعلَّق لم يُرَ.
  seedBankMonth("700", "إيداع متأخر لم يُرَ")
  await button(dialog(fm), "أعتمد المطابقة").click()
  await expect(dialog(fm).getByText(/رُحّل قيد على الحساب بعد أن فتحت المطابقة/)).toBeVisible()
  // قُرئت المطابقة من جديد خلف المربع، والضغطة الثانية لا تعتمد ما لم يُعرض.
  const unseen = fm.getByRole("checkbox", {
    name: "ظهر في الكشف: إيداع متأخر لم يُرَ",
    includeHidden: true,
  })
  await expect(unseen).toHaveCount(1)
  const second = fm.waitForResponse((reply) => reply.url().endsWith("/approve/"))
  await button(dialog(fm), "أعتمد المطابقة").click()
  expect((await second).status()).toBe(409)
  await review(fm, "phase9-reconciliation-unseen-line")
  await button(dialog(fm), "إلغاء").click()
  await expect(unseen).toBeVisible()
  await expect(fm.getByText("بلا فرق")).toBeVisible()
  await balance(editing).fill("1")
  await button(fm, "اعتماد المطابقة").click()
  await button(dialog(fm), "أعتمد المطابقة").click()
  await expect(fm.getByText(/اعتُمدت مطابقة/)).toBeVisible()
  await review(fm, "phase9-reconciliation-approved")
  // اعتُمدت أثناء التعديل: يُقال، ولا يُعرض ما لم يُحفظ كأنه منها.
  await button(editing, "حفظ وحساب الفرق").click()
  await expect(changed).toContainText("فلا يُحفظ عليها تعديل")
  await expect(button(editing, "إبقاء ما كتبته هنا")).toHaveCount(0)
  await review(editing, "phase9-reconciliation-approved-while-editing")
  await button(editing, "عرض ما في الخادم").click()
  await expect(changed).toHaveCount(0)
  await expect(editing.getByText("4,999,500.00").first()).toBeVisible()
  await fm.emulateMedia({ media: "print" })
  await expect(fm.getByRole("article", { name: "مذكرة التسوية المطبوعة" })).toBeVisible()
  await fm.screenshot({ path: "test-results/phase9-memo-print.png", fullPage: true })
  await fm.emulateMedia({ media: "screen" })
})

test("test_R33_R35_a_line_is_reclassified_once_after_two_approvals", async ({ browser }) => {
  const [id] = seedVouchers(["قرطاسية على حساب خطأ"], { signatures: 5 })
  payAll([id!])
  const page = await open(browser, CLERK, "/")
  await requestReversal(page, id!, /إعادة تصنيف/)
  await pickAccount(page, "الحساب الصحيح", "54203")
  await page.getByLabel("سبب العكس").fill("الحساب الصحيح غير ما كُتب")
  await review(page, "phase9-request-reclassify")
  const reversal = await submitRequest(page)

  const fm = await open(browser, FM, "/reversals/")
  await expect(fm.getByRole("checkbox", { name: "ما ينتظرني وحده" })).toBeChecked()
  await fm.getByRole("row", { name: /قرطاسية على حساب خطأ/ }).click()
  await expect(fm.getByRole("heading", { name: "إعادة تصنيف" })).toBeVisible()
  await review(fm, "phase9-reversals")
  await fm.close()
  await approveReversal(browser, reversal, "أوافق وأرحّل")
  await page.reload()
  await expect(page.getByRole("table", { name: "القيد العكسي" })).toContainText("54203")
  await page.goto(`/vouchers/view/?id=${id}`)
  await expect(page.getByText(/أُعيد تصنيفه إلى/)).toContainText("54203")
  await expect(page.getByRole("link", { name: "إعادة تصنيف" })).toBeVisible()
  await review(page, "phase9-voucher-reclassified")
  // إعادة واحدة لكل سطر.
  await page.goto(`/reversals/request/?id=${id}`)
  await page.getByRole("radio", { name: /إعادة تصنيف/ }).check()
  await expect(page.getByRole("checkbox", { name: /اختيار السطر 1/ })).toBeDisabled()
})

test("test_R34_part_of_a_payment_is_recovered_and_its_receipt_printed", async ({ browser }) => {
  const [id] = seedVouchers(["صرف زائد استُرد بعضه"], { signatures: 5 })
  payAll([id!])
  const page = await open(browser, CLERK, "/")
  await requestReversal(page, id!, /استُرد المال/)
  await page.getByLabel("المبلغ، السطر 1").fill("25000")
  await expect(page.getByText(/يستنفد حق استرداده/)).toBeVisible()
  await expect(button(page, "تقديم الطلب")).toBeDisabled()
  await page.getByLabel("الحساب الذي يستلم المبلغ").selectOption({ index: 1 })
  await page.getByLabel("سبب العكس").fill("صُرف أكثر من الفاتورة")
  await review(page, "phase9-request-recovered")
  const reversal = await submitRequest(page)
  await approveReversal(browser, reversal)

  const treasurer = await open(browser, TREASURER, `/reversals/view/?id=${reversal}`)
  await button(treasurer, "تأكيد الاستلام").click()
  await review(treasurer, "phase9-receive")
  await button(dialog(treasurer), "أؤكد الاستلام").click()
  await expect(treasurer.getByText(/إيصال الاستلام جاهز/)).toBeVisible()
  await review(treasurer, "phase9-recovered")
  await treasurer.emulateMedia({ media: "print" })
  const receipt = treasurer.getByRole("article", { name: "إيصال الاستلام المطبوع" })
  await expect(receipt).toContainText("25,000.00")
  await treasurer.screenshot({ path: "test-results/phase9-receipt-print.png", fullPage: true })
})

test("test_R34_money_not_recovered_becomes_a_receivable_with_its_age", async ({ browser }) => {
  const [id, other] = seedVouchers(["صرف خاطئ لم يعد", "سند يُسحب طلبه"], {
    signatures: 5,
    lines: [{ account: "54202", amount: "80000" }],
  })
  payAll([id!, other!])
  const page = await open(browser, CLERK, "/")
  await requestReversal(page, id!, /لم يُسترد/)
  await page.getByLabel("سبب العكس").fill("استلمه غير صاحبه")
  await page.getByLabel("من يُحمَّل الذمة").fill("احمد")
  await page
    .getByRole("option", { name: /[أا]حمد/ })
    .first()
    .click()
  await review(page, "phase9-request-debt")
  const reversal = await submitRequest(page)
  await approveReversal(browser, reversal, "أوافق وأرحّل")

  const fm = await open(browser, FM, "/receivables/")
  await expect(fm.getByRole("table").first()).toContainText("80,000.00")
  await review(fm, "phase9-receivables")

  await requestReversal(page, other!, /لم يُسترد/)
  await page.getByLabel("من يُحمَّل الذمة").fill("احمد")
  await page
    .getByRole("option", { name: /[أا]حمد/ })
    .first()
    .click()
  await page.getByLabel("سبب العكس").fill("قُدّم بالخطأ")
  await submitRequest(page)
  await button(page, "سحب الطلب").click()
  await dialog(page).getByLabel("سبب السحب").fill("السند صحيح")
  await button(dialog(page), "تأكيد السحب").click()
  await expect(page.getByText(/سُحب الطلب/)).toBeVisible()
  await review(page, "phase9-withdrawn")
})

test("test_R36_dollars_in_at_570_out_at_600_then_sold", async ({ browser }) => {
  const page = await open(browser, REVENUE, "/vouchers/edit/?type=RECEIPT")
  const today = (await page.evaluate(async () => (await fetch("/api/auth/me/")).json())) as {
    today: string
  }
  const day = today.today.split("-").reverse().join("/")
  await page.getByLabel("حساب القبض").selectOption({ label: USD })
  await page.getByLabel("تاريخ القبض").fill(day)
  await page.getByLabel("سعر صرف اليوم").fill("570")
  await page.getByLabel("طريقة القبض").selectOption({ index: 1 })
  await page.getByLabel(FC).fill("1000")
  await page.getByLabel("البيان").fill("رسوم طالب وافد")
  await expect(page.getByLabel("الحساب، السطر 1")).toHaveCount(0)
  await expect(page.getByRole("table", { name: /سطور السند/ })).toContainText("570,000.00")
  await review(page, "phase9-fc-receipt")
  const receipt = await send(page)
  confirmElsewhere(receipt)

  const clerk = await open(browser, CLERK, "/vouchers/edit/?type=PAYMENT")
  await clerk.getByLabel("حساب الصرف").selectOption({ label: USD })
  await clerk.getByLabel("سعر صرف اليوم").fill("600")
  await clerk.getByLabel("طريقة الدفع").selectOption({ index: 1 })
  await clerk.getByLabel("البيان").fill("استضافة الموقع")
  await pickAccount(clerk, "الحساب، السطر 1", "54209")
  await clerk.getByLabel(FC).fill("200")
  await attach(clerk, "hosting")
  const move = clerk
    .locator("section, div")
    .filter({ hasText: /^حركة العملة الأجنبية/ })
    .last()
  await expect(move).toContainText("570.00")
  await expect(move).toContainText("6,000.00")
  await review(clerk, "phase9-fc-payment")
  const payment = await send(clerk)
  approveUntil(payment, "TREASURER")
  payAll([payment])
  await clerk.reload()
  await expect(clerk.getByText(/القيد المرحَّل/)).toBeVisible()
  await review(clerk, "phase9-fc-paid")

  await clerk.goto("/currency/")
  await expect(clerk.getByRole("table", { name: "حسابات العملة الأجنبية" })).toContainText("800.00")
  await expect(clerk.getByRole("table", { name: "حسابات العملة الأجنبية" })).toContainText(
    "456,000.00"
  )
  await review(clerk, "phase9-treasury")
  await clerk.getByRole("link", { name: "تحويل إلى الجنيه" }).click()
  await expect(clerk.getByRole("heading", { level: 1 })).toHaveText("تحويل عملة جديد")
  await clerk.getByLabel("حساب العملة الأجنبية").selectOption({ label: USD })
  await clerk.getByLabel("سعر صرف اليوم").fill("650")
  await clerk.getByLabel("البيان").fill("بيع الدولار")
  await pickAccount(clerk, "الحساب المستلم، السطر 1", "11101")
  await clerk.getByLabel(FC).fill("800")
  await attach(clerk, "exchange")
  await expect(clerk.getByRole("table", { name: /سطور السند/ })).toContainText("520,000.00")
  await review(clerk, "phase9-fc-conversion")
  const sale = await send(clerk)
  approveUntil(sale, "TREASURER")
  const treasurer = await open(browser, TREASURER, `/vouchers/view/?id=${sale}`)
  await button(treasurer, "تنفيذ التحويل").click()
  await expect(dialog(treasurer).getByLabel("طريقة الدفع")).toHaveCount(0)
  await button(dialog(treasurer), "أكّد التحويل").click()
  await expect(treasurer.getByText(/برقم/).first()).toBeVisible()
})

test("deductions are remitted from the report, and overruns name their cause", async ({
  browser,
}) => {
  const page = await open(browser, CLERK, "/deductions/due/")
  await review(page, "phase9-deductions-due")
  await button(page, "إنشاء سند توريد").first().click()
  await button(dialog(page), "إنشاء المسودة").click()
  await expect(page).toHaveURL(/\/vouchers\/edit\/\?id=/)
  await expect(page.getByLabel("الإجمالي، السطر 1")).not.toHaveValue("")

  seedOverrun("900000500")
  const fm = await open(browser, FM, "/budget/overruns/")
  await expect(fm.getByRole("link", { name: /عمولة بنكية/ }).first()).toBeVisible()
  await review(fm, "phase9-overruns")
})

test("the vouchers screen offers the rarer types in a dialog", async ({ browser }) => {
  const page = await open(browser, CLERK, "/vouchers/")
  await button(page, "أنواع أخرى").click()
  await expect(dialog(page).getByRole("link", { name: /عمولة بنكية/ })).toBeVisible()
  await review(page, "phase9-more-types")
  await dialog(page)
    .getByRole("link", { name: /تحويل عملة/ })
    .click()
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("تحويل عملة جديد")
})

test("test_R52_the_viewer_sees_totals_only", async ({ browser }) => {
  const context = await browser.newContext()
  const page = await context.newPage()
  await page.goto("/login/")
  await page.getByLabel("اسم المستخدم").fill(VIEWER)
  await page.getByLabel("كلمة المرور").fill(process.env.E2E_PASSWORD ?? "")
  await page.getByRole("button", { name: "دخول" }).click()
  const nav = page.getByRole("navigation", { name: "القائمة الرئيسية" })
  await expect(nav.getByRole("link", { name: "العملة الأجنبية" })).toBeVisible()
  await expect(nav.getByRole("link", { name: "الذمم المدينة" })).toHaveCount(0)
  await expect(nav.getByRole("link", { name: "مطابقة البنك" })).toHaveCount(0)
  await page.goto("/receivables/")
  await expect(page.getByText(/ليست لديك صلاحية/)).toBeVisible()
})
