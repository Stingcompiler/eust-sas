/**
 * الإقفال السنوي في المتصفح (المرحلة 12، WORK_ORDER 21): شروطه وما يُعرض معها، الطلب والمراجعة
 * والتأكيد بأصحابها الثلاثة، الإقفال التكميلي، الإقفال النهائي، وسند انتقل إلى السنة الجديدة.
 *
 * آخر الملفات ترتيباً: يعيد إنشاء قاعدة التشغيل، ولا اختبار بعده يعتمد على ما قبلها.
 */
import { expect, test, type Browser, type Locator, type Page } from "@playwright/test"

import { PDF_FILE, review, sessionFor } from "./helpers"
import {
  adjustEndedYear,
  allowPaperEntry,
  approveDecember,
  seedEndedYear,
  signOnPaper,
} from "./seed-yearend"

const [FM, AUDITOR, DEAN, CLERK, TREASURER] = [
  "y_fm",
  "y_auditor",
  "y_dean",
  "y_clerk",
  "y_treasurer",
]

let year: number
let waiting: number

test.describe.configure({ mode: "serial", timeout: 90_000 })
test.beforeAll(async ({ request }) => {
  test.setTimeout(180_000)
  ;({ year, waiting } = seedEndedYear())
  // اتصالات الخادم بالقاعدة السابقة قُطعت معها: ينتظر حتى يجيب كل عامل من الجديدة.
  await expect
    .poll(async () => {
      const seen = await Promise.all(
        Array.from({ length: 8 }, () =>
          request.get("/api/org/public/").then((reply) => reply.status())
        )
      )
      return seen.every((status) => status < 500)
    })
    .toBe(true)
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
const closing = (browser: Browser, username: string) =>
  open(browser, username, `/closing/?year=${year}`)
const blockers = (page: Page) => page.getByRole("list", { name: "ما يمنع الإقفال" })
const entries = (page: Page) => page.getByRole("table", { name: "قيود الإقفال" })
const acknowledge = (page: Page) =>
  dialog(page)
    .getByRole("checkbox", { name: /اطّلعت على العهد/ })
    .check()

test("test_R37_an_unapproved_month_blocks_the_request_and_the_standing_notes_are_shown", async ({
  browser,
}) => {
  // بلا سنة في الرابط تُفتح السنة التي انتهت ولم تُقفل.
  const page = await open(browser, FM, "/")
  await page
    .getByRole("navigation", { name: "القائمة الرئيسية" })
    .getByRole("link", { name: "الإقفال السنوي" })
    .click()
  await expect(page.getByLabel("السنة المالية")).toHaveValue(String(year))
  await expect(blockers(page)).toContainText("مطابقات بنك لم تُعتمد")
  await expect(blockers(page)).toContainText("11104")
  await expect(blockers(page).getByRole("link", { name: "مطابقة البنك" })).toBeVisible()
  await expect(button(page, "طلب الإقفال المبدئي")).toBeDisabled()
  await expect(page.getByText("شروط الإقفال لم تكتمل. عالج ما يمنع أولاً.")).toBeVisible()
  // العهدة تُعرض بعمرها في آخر يوم ولا تمنع.
  const custody = page.getByRole("table", { name: "العهد القائمة وأعمارها" })
  await expect(custody.getByRole("row").nth(1)).toContainText("أمين العهدة")
  await expect(custody.getByRole("row").nth(1)).toContainText("250,000.00")
  await expect(page.getByRole("table", { name: "الاستقطاعات غير المورَّدة" })).toBeVisible()
  await expect(blockers(page)).toContainText("رصيد عملة أجنبية في آخر يوم من السنة")
  await expect(blockers(page)).toContainText("400.00")
  await expect(blockers(page)).toContainText("إدخالاً متأخراً بتاريخه")
  await review(page, "phase12-blocked")
  await page.context().close()
})

test("test_R37_a_late_conversion_is_entered_on_its_own_date_and_clears_the_blocker", async ({
  browser,
}) => {
  allowPaperEntry()
  const clerk = await open(browser, CLERK, "/vouchers/edit/?type=FC_CONVERSION")
  await expect(clerk.getByRole("heading", { level: 1 })).toHaveText("تحويل عملة جديد")
  const currency = clerk.getByLabel("حساب العملة الأجنبية")
  await currency.selectOption({ label: "\u206611105\u2069 خزينة العملة الأجنبية (دولار)" })
  await expect(clerk.getByLabel("سعر صرف اليوم")).toBeVisible()
  await clerk.getByLabel("إدخال متأخر لتحويل تم على الورق").check()
  await clerk.getByLabel("سعر الصرف يوم خروج المال").fill("570")
  await clerk.getByLabel("سبب الإدخال المتأخر").fill("حُوّل قبل نهاية السنة ولم يُسجَّل")
  await clerk.getByLabel("مرجع المستند الورقي").fill("تحويل-12")
  await clerk.getByLabel("البيان").fill("بيع باقي الدولار")
  await clerk.getByLabel("الحساب المستلم، السطر 1").fill("11101")
  await expect(clerk.getByRole("listbox").getByRole("option").first()).toContainText("11101")
  await clerk.keyboard.press("Enter")
  await clerk.getByLabel("المبلغ بعملة USD، السطر 1").fill("400")
  await clerk.getByLabel("إرفاق مستند").setInputFiles({ ...PDF_FILE, name: "signed-paper.pdf" })
  await expect(clerk.getByRole("list", { name: "المرفقات" })).toContainText("signed-paper.pdf")
  await expect(clerk.getByRole("table", { name: /سطور السند/ })).toContainText("228,000.00")
  await review(clerk, "phase12-late-conversion")
  await button(clerk, "إرسال للاعتماد").click()
  await expect(clerk).toHaveURL(/\/vouchers\/view\/\?id=\d+/)
  const id = Number.parseInt(new URL(clerk.url()).searchParams.get("id") ?? "", 10)
  await expect(clerk.getByText(/يوم خروجها الفعلي/)).toBeVisible()

  signOnPaper(id, `${year}-12-10`)
  const treasurer = await open(browser, TREASURER, `/vouchers/view/?id=${id}`)
  await button(treasurer, "تنفيذ التحويل").click()
  const confirm = button(dialog(treasurer), "أكّد التحويل")
  // لا تاريخ مفترض: يُكتب من الورقة.
  const date = dialog(treasurer).getByLabel("تاريخ الصرف")
  await expect(date).toHaveValue("")
  await expect(confirm).toBeDisabled()
  // بعد هذا التاريخ تحويل مرحَّل من الحساب نفسه: يُرفض بسببه عند الحقل (السؤال 232).
  await date.fill(`12/12/${year}`)
  await confirm.click()
  await expect(dialog(treasurer).getByText("بعده خروج مرحَّل من الحساب.")).toBeVisible()
  await review(treasurer, "phase12-late-date")
  await date.fill(`31/12/${year}`)
  await confirm.click()
  await expect(dialog(treasurer)).toBeHidden()
  await expect(treasurer.getByText(/القيد .*بتاريخ/).first()).toContainText(`31/12/${year}`)

  // زال مانع العملة، وبقيت المطابقة وحدها.
  const page = await closing(browser, FM)
  await expect(blockers(page)).toContainText("مطابقات بنك لم تُعتمد")
  await expect(blockers(page)).not.toContainText("رصيد عملة أجنبية")
  approveDecember()
  await page.reload()
  await expect(page.getByText("الشروط مكتملة، ولا شيء يمنع الإقفال.")).toBeVisible()
  await expect(button(page, "طلب الإقفال المبدئي")).toBeEnabled()
  await Promise.all([page, clerk, treasurer].map((each) => each.context().close()))
})

test("test_R37_every_kind_of_blocker_names_its_accounts_and_its_screen", async ({ browser }) => {
  const page = await open(browser, FM, "/")
  // شكل ما يعيده الخادم لبقية الموانع: كل مانع وحده مختبَر في الخلفية (test_conditions.py).
  await page.route(`**/api/closing/years/${year}/`, async (route) => {
    const reply = await route.fetch()
    const body = (await reply.json()) as Record<string, unknown>
    body.blockers = [
      {
        code: "FC_BALANCE_AT_YEAR_END",
        message: "رصيد بالعملة الأجنبية",
        details: {
          accounts: [
            {
              account: { id: 1, code: "11105", name: "خزينة العملة الأجنبية (دولار)" },
              currency: "USD",
              fc_balance: "1000.00",
              book_balance: "570000.00",
            },
          ],
        },
      },
      {
        code: "BUDGET_ITEM_NEGATIVE",
        message: "بنود متاحها سالب",
        details: {
          items: [{ item: { id: 1, code: "2-11", name: "المطبوعات" }, available: "-5500.00" }],
        },
      },
      {
        code: "EARLIER_YEAR_OPEN",
        message: `قبل ${year} سنة لم تُقفل`,
        details: { years: [year - 1] },
      },
      { code: "SOMETHING_NEW", message: "شرط جديد من الخادم", details: {} },
    ]
    await route.fulfill({ response: reply, json: body })
  })
  await page.goto(`/closing/?year=${year}`)
  await expect(blockers(page)).toContainText("1,000.00")
  await expect(blockers(page)).toContainText("5,500.00")
  await expect(blockers(page).getByRole("link", { name: "مناقلة من الاحتياط" })).toHaveAttribute(
    "href",
    `/budget/reserve/?year=${year}`
  )
  await expect(blockers(page).getByRole("link", { name: `إقفال سنة ${year - 1}` })).toBeVisible()
  // مانع لا تعرفه الشاشة يظهر برسالة الخادم.
  await expect(blockers(page)).toContainText("شرط جديد من الخادم")
  await review(page, "phase12-blockers")
  await page.context().close()
})

test("test_D30_a_returned_request_reaches_the_finance_manager_with_its_reason", async ({
  browser,
}) => {
  const fm = await closing(browser, FM)
  await button(fm, "طلب الإقفال المبدئي").click()
  const submit = button(dialog(fm), "تقديم الطلب")
  // لا طلب بلا تأكيد الاطّلاع.
  await expect(submit).toBeDisabled()
  await acknowledge(fm)
  // بلا اتصال لا يُرسل شيء ولا يُخزَّن (R69).
  await fm.context().setOffline(true)
  await submit.click()
  await expect(dialog(fm)).toBeVisible()
  await expect(submit).toBeDisabled()
  await fm.context().setOffline(false)
  await expect(submit).toBeEnabled({ timeout: 40_000 })
  await submit.click()
  await expect(dialog(fm)).toBeHidden()
  await expect(fm.getByText("وهو الآن عند المراجع الداخلي.")).toBeVisible()

  const auditor = await closing(browser, AUDITOR)
  await expect(button(auditor, "تمرير إلى العميد")).toBeVisible()
  await button(auditor, "إعادة بسبب").click()
  await expect(button(dialog(auditor), "إعادة الطلب")).toBeDisabled()
  await auditor.getByLabel("ما يُستكمل قبل الإقفال").fill("سوِّ العهدة القائمة أو اكتب سبب بقائها")
  await button(dialog(auditor), "إعادة الطلب").click()
  await expect(auditor.getByText("أُعيد الطلب إلى المدير المالي بسببه.")).toBeVisible()
  await expect(button(auditor, "تمرير إلى العميد")).toHaveCount(0)

  await fm.reload()
  await expect(
    fm.getByRole("status").filter({ hasText: "سوِّ العهدة القائمة أو اكتب سبب بقائها" })
  ).toBeVisible()
  await expect(button(fm, "طلب الإقفال المبدئي")).toBeEnabled()
  await Promise.all([fm.context().close(), auditor.context().close()])
})

test("test_D30_soft_close_passes_its_three_holders_and_posts_its_entries", async ({ browser }) => {
  const fm = await closing(browser, FM)
  await button(fm, "طلب الإقفال المبدئي").click()
  await acknowledge(fm)
  await button(dialog(fm), "تقديم الطلب").click()
  await expect(fm.getByText("وهو الآن عند المراجع الداخلي.")).toBeVisible()
  await expect(button(fm, "سحب الطلب")).toBeVisible()

  const auditor = await closing(browser, AUDITOR)
  await auditor.getByText("ما اطّلع عليه المدير المالي عند الطلب").first().click()
  await review(auditor, "phase12-review")
  await button(auditor, "تمرير إلى العميد").click()
  await button(dialog(auditor), "راجعته، يُمرَّر إلى العميد").click()
  await expect(auditor.getByText("والطلب الآن عند العميد.")).toBeVisible()

  const dean = await closing(browser, DEAN)
  await button(dean, "تأكيد الإقفال المبدئي").click()
  // ما سيحدث بأرقامه قبل التأكيد، كما تعرضها قوائم الخادم.
  const figures = dialog(dean).getByRole("definition")
  await expect(dialog(dean)).toContainText("الإيرادات")
  await expect(dialog(dean)).toContainText("باقي الاحتياط")
  await expect(figures.filter({ hasText: "750,000.00" })).toBeVisible()
  await expect(dialog(dean)).toContainText("لا رجعة في الإقفال بعد التأكيد.")
  await review(dean, "phase12-confirm")
  await button(dialog(dean), "أقفل السنة مبدئياً").click()
  await expect(dean.getByText(`أُقفلت سنة ${year} مبدئياً بالقيد`)).toBeVisible()
  await expect(entries(dean).getByRole("row")).toHaveCount(4)
  await expect(entries(dean)).toContainText("570,000.00")
  await expect(entries(dean)).toContainText("750,000.00")
  await review(dean, "phase12-soft-closed")
  await Promise.all([fm, auditor, dean].map((page) => page.context().close()))
})

test("test_R38_an_adjustment_shows_its_supplementary_closing_beside_the_first", async ({
  browser,
}) => {
  adjustEndedYear(year, "1250")
  const page = await closing(browser, FM)
  await expect(entries(page).getByRole("row")).toHaveCount(5)
  const extra = entries(page).getByRole("row").filter({ hasText: "تكميلي بعد القيد" })
  await expect(extra).toContainText("1,250.00")
  // رقم القيد يفتح سطوره.
  await extra.getByRole("link").first().click()
  await expect(page.getByRole("heading", { level: 1 })).toBeVisible()
  await expect(page.getByRole("table").first()).toContainText("31102")
  await page.context().close()
})

test("test_R38_final_close_needs_the_external_report_and_ends_every_action", async ({
  browser,
}) => {
  const fm = await closing(browser, FM)
  await button(fm, "طلب الإقفال النهائي").click()
  await acknowledge(fm)
  await expect(button(dialog(fm), "تقديم الطلب")).toBeDisabled()
  await dialog(fm)
    .getByLabel("إرفاق ملف PDF أو صورة")
    .setInputFiles({ ...PDF_FILE, name: "external-audit.pdf" })
  await expect(dialog(fm).getByText("external-audit.pdf")).toBeVisible()
  await button(dialog(fm), "تقديم الطلب").click()
  await expect(fm.getByText("وهو الآن عند المراجع الداخلي.")).toBeVisible()

  const auditor = await closing(browser, AUDITOR)
  await expect(auditor.getByRole("link", { name: "external-audit.pdf" })).toBeVisible()
  await button(auditor, "تمرير إلى العميد").click()
  await button(dialog(auditor), "راجعته، يُمرَّر إلى العميد").click()
  await expect(auditor.getByText("والطلب الآن عند العميد.")).toBeVisible()

  const dean = await closing(browser, DEAN)
  await button(dean, "تأكيد الإقفال النهائي").click()
  await button(dialog(dean), "أقفل السنة نهائياً").click()
  await expect(dean.getByText(`أُقفلت سنة ${year} نهائياً.`)).toBeVisible()
  await expect(dean.getByText("أُقفلت السنة بمرحلتيها.")).toBeVisible()
  await review(dean, "phase12-closed")

  // لا إجراء باقٍ لأحد، والفترات مقفلة في شاشتها بلا زر.
  await fm.reload()
  await expect(fm.getByText("أُقفلت السنة بمرحلتيها.")).toBeVisible()
  await expect(fm.getByRole("button", { name: /طلب الإقفال|سحب الطلب/ })).toHaveCount(0)
  await fm.goto("/years/")
  const periods = fm.getByRole("table", { name: `فترات السنة المالية ${year}` })
  await expect(periods).toBeVisible()
  await expect(periods.getByRole("button")).toHaveCount(0)
  await expect(fm.getByRole("link", { name: "الإقفال السنوي" }).last()).toHaveAttribute(
    "href",
    `/closing/?year=${year}`
  )
  await review(fm, "phase12-years")
  await Promise.all([fm, auditor, dean].map((page) => page.context().close()))
})

test("test_R39_a_voucher_carried_over_the_year_waits_for_the_auditor_and_shows_both_years", async ({
  browser,
}) => {
  const page = await open(browser, AUDITOR, `/vouchers/view/?id=${waiting}`)
  await expect(
    page.getByRole("status").filter({ hasText: `انتهت سنة ${year} قبل صرف السند` })
  ).toBeVisible()
  const path = page.getByRole("list", { name: "مسار الاعتماد" }).first()
  await expect(path.getByRole("listitem").filter({ hasText: "المراجع الداخلي" })).toHaveAttribute(
    "data-state",
    "CURRENT"
  )
  await review(page, "phase12-carried")
  await button(page, "موافقة").click()
  await dialog(page)
    .getByRole("button", { name: /أوافق|موافقة/ })
    .click()
  await expect(dialog(page)).toBeHidden()
  await expect(page.getByText("إعادة فحص بعد تغيّر السنة")).toBeVisible()
  await expect(page.getByText(`فُحص على موازنة سنة ${year}`)).toBeVisible()
  await expect(page.getByText(`فُحص على موازنة سنة ${year + 1}`)).toBeVisible()
  await page.context().close()
})

test("test_R52_the_screen_is_closed_to_those_who_do_not_read_vouchers_of_all", async ({
  browser,
}) => {
  const page = await closing(browser, CLERK)
  await expect(page.getByText("ليست لديك صلاحية لهذه الشاشة.")).toBeVisible()
  await expect(
    page
      .getByRole("navigation", { name: "القائمة الرئيسية" })
      .getByRole("link", { name: "الإقفال السنوي" })
  ).toHaveCount(0)
  await page.context().close()
})
