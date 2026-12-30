/**
 * اختبارات المرحلة 7 في المتصفح (WORK_ORDER 21): الموظفون والهيكل بقراره، السلفة وأقساطها، سجلات
 * الشهر، وكشف المرتبات من توليده إلى صرفه بمثال القسم 10.5، وحدود من يراه.
 */
import { expect, test, type Browser, type Locator, type Page } from "@playwright/test"

import { login, PDF_FILE, review, sessionFor, VIEWER } from "./helpers"
import { approveUntil, seedEmployee, seedRoute, setOvertimeMode } from "./seed"

const [PAYROLL, CLERK, AUDITOR, TREASURER, REVENUE, FM, DEAN] = [
  "e2e_payclerk",
  "e2e_clerk",
  "e2e_auditor",
  "e2e_treasurer",
  "e2e_revenue",
  "e2e_fm",
  "e2e_dean",
]

test.describe.configure({ mode: "serial" })
test.beforeAll(() => {
  seedRoute()
  seedEmployee({ structure: true })
})

const dialog = (page: Page) => page.getByRole("dialog")
const button = (scope: Page | Locator, name: string) =>
  scope.getByRole("button", { name, exact: true })
/** الشارة رمز ثم نص. */
const badge = (scope: Page | Locator, text: string) =>
  scope.getByText(new RegExp(`^[✓!▲■]?${text}$`))
const open = async (browser: Browser, username: string, path: string) => {
  const context = await sessionFor(browser, username)
  const page = await context.newPage()
  await page.goto(path)
  await expect(page.getByRole("heading", { level: 1 })).toBeVisible()
  return page
}
const attach = async (scope: Page | Locator, name: string) => {
  await scope
    .getByLabel("إرفاق ملف PDF أو صورة")
    .setInputFiles({ ...PDF_FILE, name: `${name}.pdf`, buffer: Buffer.from(`%PDF-1.4 ${name}`) })
  await expect(scope.getByText(`${name}.pdf`)).toBeVisible()
}
const choose = async (scope: Page | Locator, page: Page, label: string, name: string) => {
  await scope.getByLabel(label, { exact: true }).fill(name)
  await page
    .getByRole("option", { name: new RegExp(name) })
    .first()
    .click()
}
/** يكتب الرمز وينتظر ظهوره في القائمة قبل Enter: قبل وصول الحسابات لا شيء يُختار. */
const pickAccount = async (page: Page, code: string) => {
  await page.getByLabel("الحساب، السطر 1").fill(code)
  await expect(page.getByRole("listbox").getByRole("option").first()).toContainText(code)
  await page.keyboard.press("Enter")
}
const deductions = (page: Page) => page.getByRole("table", { name: "استقطاعات الكشف بالموظفين" })
const matching = (page: Page) => page.getByRole("table", { name: "مطابقة الكشف بالموظفين" })
const person = (page: Page, name: string) =>
  matching(page).locator("tr", { has: page.locator("button[aria-expanded]", { hasText: name }) })
const thisMonth = (page: Page) =>
  page.evaluate(async () => {
    const me = (await (await fetch("/api/auth/me/")).json()) as { today: string }
    const [year, month] = me.today.split("-")
    return { iso: `${year}-${month}-01`, label: `${month}/${year}` }
  })

/** رقم السند من الخادم: أحدث سند من نوعه يراه المستخدم. */
const latest = (page: Page, type: string) =>
  page.evaluate(async (kind) => {
    const body = (await (await fetch(`/api/vouchers/?type=${kind}`)).json()) as {
      results: { id: number }[]
    }
    return body.results[0]?.id ?? 0
  }, type)

test("test_q295_academic_and_job_grades_are_made_without_amounts", async ({ browser }) => {
  const page = await open(browser, PAYROLL, "/payroll/grades/")
  for (const [name, add, list] of [
    ["السادسة", "درجة وظيفية جديدة", "الدرجات الوظيفية"],
    ["مساعد تدرس", "درجة علمية جديدة", "الدرجات العلمية"],
  ] as const) {
    await button(page, add).click()
    const box = dialog(page)
    await expect(box.getByRole("button", { name: "إضافة الدرجة" })).toBeDisabled()
    // الاسم والترتيب وحدهما: لا مبلغ في النموذج.
    await expect(box.getByRole("textbox")).toHaveCount(2)
    await box.getByLabel("اسم الدرجة").fill(name)
    if (name === "السادسة") await review(page, "phase7-grade-form")
    await box.getByRole("button", { name: "إضافة الدرجة" }).click()
    await expect(box).toBeHidden()
    await expect(page.getByRole("table", { name: list })).toContainText(name)
  }
  await page.getByRole("row", { name: /مساعد تدرس/ }).click()
  await page.getByLabel("اسم الدرجة").fill("مساعد تدريس")
  await button(page, "حفظ الدرجة").click()
  await expect(page.getByText("حُفظت الدرجة.")).toBeVisible()
  await expect(page.getByRole("table", { name: "الدرجات العلمية" })).toContainText("مساعد تدريس")
  await review(page, "phase7-grades")
})

test("test_q295_the_structure_is_written_by_grade_and_approved_by_the_finance_manager", async ({
  browser,
}) => {
  const clerk = await open(browser, PAYROLL, "/payroll/structure/")
  const cell = (name: string) => clerk.getByRole("textbox", { name, exact: true })
  const send = async (ref: string) => {
    await clerk.getByLabel("رقم القرار").fill(ref)
    // المستند إلزامي.
    await expect(button(clerk, "مراجعة وإرسال")).toBeDisabled()
    await attach(clerk, "scale-decision")
    if (ref === "هـ/1") await review(clerk, "phase7-structure-edit")
    await button(clerk, "مراجعة وإرسال").click()
    await expect(dialog(clerk).getByText(/لا يتغير مرتب أحد الآن/)).toBeVisible()
    if (ref === "هـ/1") await review(clerk, "phase7-structure-send")
    await dialog(clerk).getByRole("button", { name: "إرسال للاعتماد" }).click()
    await expect(clerk.getByText("أُرسل الهيكل إلى المدير المالي.")).toBeVisible()
  }
  await button(clerk, "تعديل الهيكل").click()
  // البدلات ليست من عمل معدّ الرواتب.
  await expect(cell("طبيعة عمل، السادسة")).toHaveCount(0)
  await cell("مرتب، السادسة").fill("100000")
  await cell("مرتب، مساعد تدريس").fill("ألف")
  await expect(button(clerk, "مراجعة وإرسال")).toBeDisabled()
  await cell("مرتب، مساعد تدريس").fill("35000")
  await cell("غلاء معيشة، مساعد تدريس").fill("20000")
  await send("هـ/1")
  await expect(button(clerk, "اعتماد")).toHaveCount(0)
  await expect(button(clerk, "تعديل الهيكل")).toHaveCount(0)

  // المدير المالي يصل من طلباته إلى المبالغ، ويُرجع بسبب، ولا خانة عنده لمبلغ.
  const manager = await open(browser, FM, "/confirmations/")
  await expect(manager.getByText("قرار هـ/1")).toBeVisible()
  await manager.getByRole("link", { name: "مراجعة المبالغ" }).click()
  const waiting = (ref: string) => manager.getByRole("table", { name: `مبالغ القرار ${ref}` })
  await expect(waiting("هـ/1").getByRole("row", { name: /السادسة/ })).toContainText("100,000.00")
  await expect(manager.locator("main input")).toHaveCount(0)
  await review(manager, "phase7-structure-request")
  await button(manager, "إرجاع").click()
  await dialog(manager).getByLabel("سبب الإرجاع").fill("مرتب مساعد التدريس أربعون ألفاً")
  await dialog(manager).getByRole("button", { name: "إرجاع الطلب" }).click()
  await expect(waiting("هـ/1")).toHaveCount(0)

  // التصحيح يبدأ من مبالغ الطلب المُرجع.
  await clerk.reload()
  await expect(clerk.getByText(/أربعون ألفاً/)).toBeVisible()
  await button(clerk, "تعديل الهيكل").click()
  await expect(cell("مرتب، السادسة")).toHaveValue("100,000.00")
  await cell("مرتب، مساعد تدريس").fill("40000")
  await send("هـ/2")

  await manager.reload()
  await button(manager, "اعتماد").click()
  await dialog(manager).getByRole("button", { name: "اعتماد الهيكل" }).click()
  await expect(waiting("هـ/2")).toHaveCount(0)
  await expect(
    manager.getByRole("table", { name: "الدرجات العلمية" }).getByRole("row", { name: /مساعد/ })
  ).toContainText("60,000.00")
  await button(manager, "عرض").click()
  await expect(manager.getByText("scale-decision.pdf")).toBeVisible()
  // الدرجات وحدها: اسم الموظف الذي مرتبه معتمد لا يظهر هنا.
  await expect(manager.locator("main")).not.toContainText("هاشم")
  await review(manager, "phase7-structure")
})

test("test_q293_the_payroll_clerk_puts_names_on_the_grades", async ({ browser }) => {
  const page = await open(browser, PAYROLL, "/payroll/employees/")
  for (const [name, no, category, grade] of [
    ["أحمد عثمان", "S-101", "موظف", "السابعة"],
    ["سارة الطيب", "S-102", "هيئة تدريس", "مساعد تدريس"],
  ] as const) {
    await button(page, "اسم جديد").click()
    const box = dialog(page)
    await box.getByLabel("الاسم").fill(name)
    await box.getByLabel("الرقم الوظيفي").fill(no)
    await box.getByLabel("تاريخ التعيين").fill("01/02/2020")
    // بلا درجة لا يُضاف أحد، وكل تصنيف يعرض درجاته وحدها.
    await expect(box.getByRole("button", { name: "إضافة الاسم" })).toBeDisabled()
    await box.getByLabel("التصنيف").selectOption({ label: category })
    await expect(box.getByLabel("الدرجة").locator("option")).toHaveCount(no === "S-101" ? 3 : 2)
    await box.getByLabel("الدرجة").selectOption({ label: grade })
    // ولا يُضاف بلا حالته الاجتماعية: منها علاواته وبديله النقدي.
    await expect(box.getByRole("button", { name: "إضافة الاسم" })).toBeDisabled()
    await box.getByLabel("الحالة الاجتماعية").selectOption({ label: "متزوج" })
    await expect(box.getByText("اسم غير مسجَّل: يُضاف إلى المستفيدين مع الموظف.")).toBeVisible()
    if (no === "S-101") await review(page, "phase7-employee-form")
    await box.getByRole("button", { name: "إضافة الاسم" }).click()
    await expect(box).toBeHidden()
    await expect(page.getByRole("table", { name: "العاملون" })).toContainText(name)
  }
  await page
    .getByRole("table", { name: "العاملون" })
    .getByRole("row", { name: /أحمد عثمان/ })
    .click()
  await page.locator("form").getByLabel("الدرجة").selectOption({ label: "السادسة" })
  await button(page, "حفظ التعديل").click()
  await expect(page.getByText("حُفظ التعديل.")).toBeVisible()
  await review(page, "phase7-employees")
})

test("test_q294_the_finance_manager_sets_items_and_allowances_by_a_decision", async ({
  browser,
}) => {
  const page = await open(browser, FM, "/payroll/allowances/")
  await button(page, "وظيفة جديدة").click()
  await dialog(page).getByLabel("اسم الوظيفة").fill("رئيس قسم")
  await dialog(page).getByRole("button", { name: "إضافة الوظيفة" }).click()
  await expect(dialog(page)).toBeHidden()
  await button(page, "بند جديد").click()
  await dialog(page).getByLabel("اسم البند").fill("بدل مخاطر")
  await review(page, "phase7-salary-item")
  await dialog(page).getByRole("button", { name: "إضافة البند" }).click()
  await expect(dialog(page)).toBeHidden()
  await expect(page.getByRole("table", { name: "بنود المرتب" })).toContainText("بدل مخاطر")

  await button(page, "تعديل البدلات").click()
  const cell = (name: string) => page.getByRole("textbox", { name, exact: true })
  await cell("طبيعة عمل، السادسة").fill("50000")
  await cell("طبيعة عمل، مساعد تدريس").fill("20000")
  await cell("أعباء رئيس قسم").fill("9000")
  await cell("بدل مخاطر، السابعة").fill("ألف")
  // اسم الدرجة يبقى ظاهراً عند آخر بند.
  await expect(
    page
      .getByRole("table", { name: "بدلات الدرجات الوظيفية" })
      .getByRole("rowheader", { name: "السابعة" })
  ).toBeInViewport({ ratio: 1 })
  await expect(button(page, "مراجعة وحفظ")).toBeDisabled()
  await cell("بدل مخاطر، السابعة").fill("5000")
  await page.getByLabel("رقم القرار").fill("ب/1")
  await expect(button(page, "مراجعة وحفظ")).toBeDisabled()
  await attach(page, "allowance-decision")
  await review(page, "phase7-allowances-edit")
  // الأثر قبل الحفظ: من له مرتب معتمد على الدرجة وحده.
  await button(page, "مراجعة وحفظ").click()
  await expect(dialog(page).getByText(/يتغير مرتب موظف واحد/)).toBeVisible()
  await expect(dialog(page)).toContainText("5,000.00")
  await review(page, "phase7-allowances-effect")
  await dialog(page).getByRole("button", { name: "إلغاء" }).click()
  await cell("بدل مخاطر، السابعة").fill("")
  await button(page, "مراجعة وحفظ").click()
  await expect(dialog(page).getByText(/لا يتغير مرتب أحد الآن/)).toBeVisible()
  await dialog(page).getByRole("button", { name: "حفظ القرار" }).click()
  await expect(page.getByText(/حُفظ قرار البدلات/)).toBeVisible()
  await expect(
    page
      .getByRole("table", { name: "بدلات الدرجات الوظيفية" })
      .getByRole("row", { name: /السادسة/ })
  ).toContainText("50,000.00")
  await review(page, "phase7-allowances")
  // معدّ الرواتب يقرؤها ولا يعدّلها.
  const clerk = await open(browser, PAYROLL, "/payroll/allowances/")
  await expect(clerk.getByRole("table", { name: "بنود المرتب" })).toBeVisible()
  await expect(button(clerk, "تعديل البدلات")).toHaveCount(0)
})

test("test_R30_salaries_change_only_when_the_finance_manager_approves_them", async ({
  browser,
}) => {
  const clerk = await open(browser, PAYROLL, "/payroll/employees/")
  const table = (page: Page) => page.getByRole("table", { name: "العاملون" })
  const total = (page: Page) => page.getByText(/مجموع مرتبات/).locator("..")
  await expect(table(clerk).getByRole("row", { name: /أحمد عثمان/ })).toContainText("لم يُرسل")
  const send = async (ref: string) => {
    await clerk.getByLabel("رقم القرار").fill(ref)
    // المستند إلزامي.
    await expect(button(clerk, "إرسال للاعتماد")).toBeDisabled()
    await attach(clerk, "structure-decision")
    if (ref === "ق/2") await review(clerk, "phase7-pay-send")
    await button(clerk, "إرسال للاعتماد").click()
    await dialog(clerk).getByRole("button", { name: "إرسال المرتبات" }).click()
    await expect(clerk.getByText("أُرسلت المرتبات إلى المدير المالي.")).toBeVisible()
  }
  await send("ق/2")
  await expect(button(clerk, "اعتماد")).toHaveCount(0)

  // المدير المالي يصل من طلباته إلى المبالغ، ويُرجع بسبب، ولا خانة عنده لمبلغ.
  const manager = await open(browser, FM, "/confirmations/")
  await expect(manager.getByText("قرار ق/2")).toBeVisible()
  await manager.getByRole("link", { name: "مراجعة المبالغ" }).click()
  const waiting = (ref: string) => manager.getByRole("table", { name: `مرتبات القرار ${ref}` })
  await expect(waiting("ق/2").getByRole("row", { name: /أحمد عثمان/ })).toContainText("150,000.00")
  await expect(manager.locator("main table input")).toHaveCount(0)
  await review(manager, "phase7-pay-request")
  await button(manager, "إرجاع").click()
  await dialog(manager).getByLabel("سبب الإرجاع").fill("رقم القرار غير صحيح")
  await dialog(manager).getByRole("button", { name: "إرجاع الطلب" }).click()
  await expect(waiting("ق/2")).toHaveCount(0)
  await expect(total(manager)).toContainText("40,000.00")

  await clerk.reload()
  await expect(clerk.getByText(/رقم القرار غير صحيح/)).toBeVisible()
  await send("ق/3")
  await manager.reload()
  await button(manager, "اعتماد").click()
  await dialog(manager).getByRole("button", { name: "اعتماد المرتبات" }).click()
  await expect(waiting("ق/3")).toHaveCount(0)
  await expect(table(manager).getByRole("row", { name: /أحمد عثمان/ })).toContainText("150,000.00")
  await expect(total(manager)).toContainText("270,000.00")
  await expect(manager.getByText("structure-decision.pdf")).toBeVisible()
  await button(manager, "عرض").click()
  await expect(manager.getByText("ق/1").last()).toBeVisible()
  await review(manager, "phase7-people-pay")
})

test("an advance is entered with its schedule, then paid at the last station", async ({
  browser,
}) => {
  const page = await open(browser, CLERK, "/vouchers/edit/?type=ADVANCE")
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("سلفة جديدة")
  await choose(page, page, "الموظف", "أحمد عثمان")
  await page.getByLabel("مبلغ السلفة").fill("100000")
  await page.getByLabel("عدد الأقساط").fill("3")
  const { iso } = await thisMonth(page)
  await page.getByLabel("شهر أول قسط").selectOption(iso)
  // القسط الأخير يأخذ الباقي، بحسبة الخادم.
  const schedule = page.getByRole("list", { name: "جدول الأقساط" })
  await expect(schedule.getByRole("listitem")).toHaveCount(3)
  await expect(schedule.getByRole("listitem").nth(0)).toContainText("33,333.33")
  await expect(schedule.getByRole("listitem").nth(2)).toContainText("33,333.34")

  await page.getByLabel("مبلغ السلفة").fill("40000")
  await page.getByLabel("عدد الأقساط").fill("2")
  await expect(schedule.getByRole("listitem")).toHaveCount(2)
  await expect(schedule.getByRole("listitem").nth(1)).toContainText("20,000.00")
  await page.getByLabel("حساب الصرف").selectOption({ index: 1 })
  await page.getByLabel("طريقة الدفع").selectOption({ index: 1 })
  await page.getByLabel("البيان").fill("سلفة أحمد عثمان")
  await page.getByLabel("إرفاق مستند").setInputFiles({
    ...PDF_FILE,
    name: "advance.pdf",
    buffer: Buffer.from("%PDF-1.4 advance"),
  })
  await expect(page.getByText("advance.pdf")).toBeVisible()
  await expect(button(page, "إرسال للاعتماد")).toBeEnabled()
  await review(page, "phase7-advance-form")
  await button(page, "إرسال للاعتماد").click()
  await expect(page.getByText(/أُرسل السند/)).toBeVisible()
  await review(page, "phase7-advance-voucher")

  const id = await latest(page, "ADVANCE")
  approveUntil(id, "TREASURER")
  const treasurer = await open(browser, TREASURER, `/vouchers/view/?id=${id}`)
  await button(treasurer, "صرف").click()
  await dialog(treasurer).getByRole("button", { name: "أكّد الصرف" }).click()
  await expect(treasurer.getByText(/صُرف السند برقم/)).toBeVisible()
})

test("month records need a document, and explain the difference in the run", async ({
  browser,
}) => {
  const page = await open(browser, PAYROLL, "/payroll/records/")
  const form = page.locator("form")
  await choose(form, page, "الموظف", "سارة الطيب")
  await form.getByLabel("أيام الغياب").fill("2")
  await form.getByLabel("المبلغ الذي ينقص من المرتب").fill("4000")
  await expect(form.getByRole("button", { name: "تسجيل" })).toBeDisabled()
  await attach(form, "absence")
  await form.getByRole("button", { name: "تسجيل" }).click()
  await expect(form.getByText("سُجّل غياب باسم سارة الطيب.")).toBeVisible()
  const absences = page.getByRole("table", { name: "الغياب" })
  await expect(absences).toContainText("يومان")
  await expect(absences).toContainText("4,000.00")

  await form.getByLabel("نوع السجل").selectOption({ label: "عمل إضافي" })
  await choose(form, page, "الموظف", "هاشم الأمين")
  await form.getByLabel("رقم أمر العمل الإضافي").fill("ع/7")
  await form.getByLabel("المبلغ", { exact: true }).fill("3000")
  await attach(form, "overtime-order")
  await form.getByRole("button", { name: "تسجيل" }).click()
  await expect(page.getByRole("table", { name: "العمل الإضافي" })).toContainText("ع/7")
  await review(page, "phase7-records")

  // يُحذف السجل ويُدخل من جديد، ولا يُعدَّل.
  await absences.getByRole("button", { name: "حذف" }).click()
  await dialog(page).getByRole("button", { name: "حذف السجل" }).click()
  await expect(page.getByText("لا غياب مسجَّل في هذا الشهر.")).toBeVisible()
})

test("overtime paid by its own voucher is linked to its order", async ({ browser }) => {
  setOvertimeMode("SEPARATE_VOUCHER")
  try {
    const page = await open(browser, CLERK, "/vouchers/edit/?type=PAYMENT")
    await pickAccount(page, "52204")
    // اختيار الأمر يملأ صاحبه ومبلغه كما سُجّلا.
    await page.getByLabel("أمر العمل الإضافي، السطر 1").selectOption({ index: 1 })
    await expect(page.getByLabel("المستفيد، السطر 1")).toHaveValue("هاشم الأمين")
    const amount = page.getByLabel("الإجمالي، السطر 1")
    await expect(amount).toHaveValue("3,000.00")
    await amount.fill("3500")
    await page.getByLabel("البيان").fill("أجر عمل إضافي")
    const mismatch = page.locator('[data-field$=".payee"]').getByText(/لموظف آخر أو بمبلغ آخر/)
    await expect(mismatch).toBeVisible()
    await amount.fill("3000")
    await page.getByLabel("البيان").focus()
    await expect(mismatch).toHaveCount(0)
    // بعد الحفظ التلقائي يبقى رقم الأمر ظاهراً في سطره.
    const order = page.getByLabel("أمر العمل الإضافي، السطر 1").locator("option:checked")
    await expect(page.getByText(/حُفظت المسودة|المسودة محفوظة/).first()).toBeVisible()
    await expect(order).toContainText("ع/7")
    await review(page, "phase7-overtime-voucher")
  } finally {
    setOvertimeMode("IN_PAYROLL")
  }
})

test("test_R29_run_matches_the_worked_example_and_colours_what_is_unexplained", async ({
  browser,
}) => {
  const page = await open(browser, PAYROLL, "/payroll/")
  await button(page, "توليد كشف شهر").click()
  const { label, iso } = await thisMonth(page)
  await dialog(page).getByLabel("الشهر").selectOption({ label })
  await dialog(page).getByRole("button", { name: "توليد الكشف" }).click()
  await expect(page.getByRole("heading", { level: 1 })).toContainText(label)

  // القسم 10.5 مع قسط السلفة: صافي أحمد 121,999، والقسط لا يمس الإجمالي.
  await expect(person(page, "أحمد عثمان")).toContainText("150,000.00")
  await expect(person(page, "أحمد عثمان")).toContainText("121,999.00")
  await expect(person(page, "سارة الطيب")).toContainText("75,199.00")
  await expect(matching(page).getByText(/مطابق$/)).toHaveCount(3)
  // قسم لكل تصنيف بمجموعه.
  await expect(matching(page).getByRole("row", { name: /^مجموع الموظفين/ })).toContainText(
    "193,000.00"
  )
  await expect(matching(page).getByRole("row", { name: /^مجموع هيئة التدريس/ })).toContainText(
    "75,199.00"
  )
  await person(page, "أحمد عثمان").getByRole("button").click()
  await expect(page.getByRole("region", { name: "الصافي مقابل الإجمالي" })).toContainText(
    /20,000\.00/
  )
  // كل استقطاع باسمه في المعادلة، وبعموده في التفصيل دون فتح صف.
  await expect(page.getByRole("region", { name: "الصافي مقابل الإجمالي" })).toContainText(
    "دمغة المرتب"
  )
  const cells = deductions(page)
    .getByRole("row", { name: /أحمد عثمان/ })
    .getByRole("cell")
  await expect(cells).toHaveText([/8,000\.00/, /1\.00/, /20,000\.00/, /28,001\.00/])
  await person(page, "هاشم الأمين").getByRole("button").click()
  await expect(matching(page)).toContainText("overtime-order.pdf")

  // تعديل بلا سجل يظهر ملوّناً بمبلغه، وتزيله إعادة التوليد.
  await person(page, "أحمد عثمان")
    .locator("xpath=following-sibling::tr[1]")
    .getByRole("region", { name: "الاستحقاق" })
    .getByRole("button", { name: "تعديل" })
    .first()
    .click()
  await dialog(page).getByLabel("المبلغ في الكشف").fill("110000")
  await dialog(page).getByRole("button", { name: "حفظ المبلغ" }).click()
  await expect(badge(person(page, "أحمد عثمان"), "فرق غير مفسَّر")).toBeVisible()
  await expect(person(page, "أحمد عثمان")).toContainText("10,000.00")
  await expect(page.getByText(/فرق غير مفسَّر عند موظف واحد/)).toBeVisible()
  // عمود الفروق ظاهر بلا تمرير أفقي على شاشة مكتبية.
  expect(
    await matching(page).evaluate((table) => {
      const box = table.parentElement
      return box ? box.scrollWidth - box.clientWidth : -1
    })
  ).toBe(0)
  await review(page, "phase7-run-unexplained")
  await button(page, "إعادة التوليد").click()
  await dialog(page).getByRole("button", { name: "إعادة التوليد" }).click()
  await expect(page.getByText(/أُعيد توليد الكشف/)).toBeVisible()
  await expect(matching(page).getByText(/مطابق$/)).toHaveCount(3)

  // سجل بعد التوليد يجعله قديماً حتى يُعاد توليده.
  const records = await open(browser, PAYROLL, `/payroll/records/?month=${iso}`)
  const form = records.locator("form")
  await form.getByLabel("نوع السجل").selectOption({ label: "خصم أو إضافة" })
  await choose(form, records, "الموظف", "سارة الطيب")
  await form.getByLabel("السبب").fill("استرداد فاتورة هاتف")
  await form.getByLabel("المبلغ", { exact: true }).fill("5000")
  await attach(form, "phone-bill")
  await form.getByRole("button", { name: "تسجيل" }).click()
  await expect(records.getByRole("table", { name: "الخصوم والإضافات" })).toContainText("5,000.00")
  await page.reload()
  await expect(page.getByText(/الكشف قديم/)).toBeVisible()
  await expect(button(page, "إرسال للاعتماد")).toBeDisabled()
  await button(page, "إعادة التوليد").click()
  await dialog(page).getByRole("button", { name: "إعادة التوليد" }).click()
  await expect(page.getByText(/الكشف قديم/)).toHaveCount(0)
  await expect(person(page, "سارة الطيب")).toContainText("70,199.00")
  await expect(deductions(page)).toContainText("خصوم أخرى")
  await expect(deductions(page).getByRole("row", { name: /سارة الطيب/ })).toContainText("5,000.00")

  await page.getByLabel("حساب الصرف").selectOption({ index: 1 })
  await page.getByLabel("طريقة الدفع").selectOption({ index: 1 })
  await expect(page.getByText("في الكشف تغيير لم يُحفظ.")).toBeVisible()
  await button(page, "حفظ").click()
  await expect(page.getByText("في الكشف تغيير لم يُحفظ.")).toHaveCount(0)
  await expect(page.getByRole("table", { name: "قيد الكشف" })).toContainText("11301")
  await review(page, "phase7-run-draft")
  await button(page, "إرسال للاعتماد").click()
  await expect(page.getByText(/أُرسل الكشف/)).toBeVisible()
  await expect(page.getByLabel("حساب الصرف")).toHaveCount(0)
})

test("the run passes its stations, is paid, and is printed and exported", async ({ browser }) => {
  const clerk = await open(browser, PAYROLL, "/payroll/")
  const id = await latest(clerk, "PAYROLL")
  approveUntil(id, "INTERNAL_AUDITOR")

  // المراجع يصل من صندوقه إلى الكشف بمطابقته، لا إلى سطور مجمَّعة.
  const auditor = await open(browser, AUDITOR, "/inbox/")
  await auditor
    .getByRole("button", { name: /مرتبات/ })
    .first()
    .click()
  const panel = auditor.getByRole("region", { name: "السند المحدد" })
  await panel.getByRole("link", { name: /فتح الكشف/ }).click()
  await expect(matching(auditor)).toBeVisible()
  await expect(auditor.getByText("structure-decision.pdf")).toBeVisible()
  await button(auditor, "موافقة").click()
  await dialog(auditor).getByRole("button", { name: "أوافق على السند" }).click()
  await expect(auditor.getByText(/سُجلت موافقتك/)).toBeVisible()

  const treasurer = await open(browser, TREASURER, "/payroll/")
  await treasurer
    .getByRole("link", { name: /^كشف \S*\d/ })
    .first()
    .click()
  await button(treasurer, "صرف").click()
  await dialog(treasurer).getByRole("button", { name: "أكّد الصرف" }).click()
  await expect(treasurer.getByText(/صُرف السند برقم/)).toBeVisible()
  await expect(treasurer.getByRole("heading", { name: "القيد المرحَّل" })).toBeVisible()
  await review(treasurer, "phase7-run-paid")
  await treasurer.goto("/payroll/")
  await review(treasurer, "phase7-runs")

  await clerk.reload()
  await clerk
    .getByRole("link", { name: /^كشف \S*\d/ })
    .first()
    .click()
  await clerk.getByRole("link", { name: "كشف التأمينات" }).click()
  const insurance = clerk.getByRole("table", { name: "كشف التأمينات بالموظفين" })
  // وعاء أحمد 100,000: حصته 8% وحصة الكلية 17%.
  await expect(insurance.getByRole("row", { name: /أحمد عثمان/ })).toContainText("25,000.00")
  await review(clerk, "phase7-insurance")
  await clerk.getByRole("link", { name: "كشف المرتبات", exact: true }).last().click()
  await clerk.getByRole("link", { name: "طباعة وتصدير" }).click()
  await expect(clerk.getByRole("table", { name: "كشف المرتبات بالموظفين" })).toContainText(
    "121,999"
  )
  await review(clerk, "phase7-run-print")
  await clerk.emulateMedia({ media: "print" })
  await clerk.screenshot({ path: "test-results/phase7-run-print-paper.png", fullPage: true })
  await clerk.pdf({ path: "test-results/phase7-run-print.pdf", preferCSSPageSize: true })
  await clerk.emulateMedia({ media: null })
  const download = clerk.waitForEvent("download")
  await clerk.getByRole("link", { name: "تصدير Excel" }).click()
  expect((await download).suggestedFilename()).toMatch(/^payroll-\d{4}-\d{2}\.xlsx$/)
})

test("an advance is deferred with a reason, then repaid from its last installment", async ({
  browser,
}) => {
  const page = await open(browser, PAYROLL, "/payroll/advances/")
  await page.getByRole("row", { name: /أحمد عثمان/ }).click()
  const schedule = page.getByRole("table", { name: "جدول الأقساط" })
  // قسط الشهر خُصم في كشفه، وبقي واحد.
  await expect(badge(schedule, "خُصم")).toBeVisible()
  await schedule.getByRole("button", { name: /^تأجيل القسط/ }).click()
  const box = dialog(page)
  await expect(box.getByRole("button", { name: "تأجيل القسط" })).toBeDisabled()
  await box.getByLabel("إلى شهر").selectOption({ index: 1 })
  await box.getByLabel("السبب").fill("ظرف طارئ بطلب الموظف")
  await attach(box, "defer-request")
  await review(page, "phase7-defer-form")
  await box.getByRole("button", { name: "تأجيل القسط" }).click()
  await expect(box).toBeHidden()
  await expect(schedule).toContainText("ظرف طارئ بطلب الموظف")
  await review(page, "phase7-advances")

  // السداد المباشر: السطر يُربط بسلفة صاحبه، ولا يتجاوز رصيدها (D42).
  const receipt = await open(browser, REVENUE, "/vouchers/edit/?type=RECEIPT")
  await pickAccount(receipt, "11301")
  await expect(receipt.getByLabel("السلفة المسدَّدة، السطر 1")).toBeDisabled()
  await choose(receipt, receipt, "المستفيد، السطر 1", "أحمد عثمان")
  await receipt.getByLabel("السلفة المسدَّدة، السطر 1").selectOption({ index: 1 })
  await receipt
    .getByLabel("المبلغ، السطر 1")
    .or(receipt.getByLabel("الإجمالي، السطر 1"))
    .fill("25000")
  await receipt.getByLabel("البيان").fill("سداد من سلفة")
  await expect(
    receipt.getByText(/أكبر من رصيد أحمد عثمان على 11301.*وهو 20,000\.00/).first()
  ).toBeVisible()
  await review(receipt, "phase7-repayment")
})

/** سطر قيد: حساب ومستفيد (إن لزم) ومبلغ في جانبه. */
const journalLine = async (
  page: Page,
  at: number,
  code: string,
  side: "مدين" | "دائن",
  amount: string
) => {
  await page.getByLabel(`الحساب، السطر ${at}`).fill(code)
  await expect(page.getByRole("listbox").getByRole("option").first()).toContainText(code)
  await page.keyboard.press("Enter")
  await page.getByLabel(`${side}، السطر ${at}`).fill(amount)
}

test("what is left of an advance is written off, and its installments shrink", async ({
  browser,
}) => {
  test.setTimeout(60_000)
  const page = await open(browser, FM, "/vouchers/edit/?type=JOURNAL")
  await page.getByLabel("غرض القيد").selectOption({ label: "إعدام ذمة" })
  const today = await page.evaluate(
    async () => ((await (await fetch("/api/auth/me/")).json()) as { today: string }).today
  )
  await page.getByLabel("تاريخ القيد").fill(today.split("-").reverse().join("/"))
  await journalLine(page, 1, "54211", "مدين", "5000")
  await journalLine(page, 2, "11301", "دائن", "5000")
  await choose(page, page, "المستفيد، السطر 2", "أحمد عثمان")
  await page.getByLabel("السلفة المسدَّدة، السطر 2").selectOption({ index: 1 })
  await page.getByLabel("البيان").fill("إعدام جزء من سلفة أحمد")
  await page.getByLabel("إرفاق مستند").setInputFiles({
    ...PDF_FILE,
    name: "write-off.pdf",
    buffer: Buffer.from("%PDF-1.4 write-off"),
  })
  await expect(page.getByText("write-off.pdf")).toBeVisible()
  await expect(button(page, "إرسال للاعتماد")).toBeEnabled()
  await review(page, "phase9-write-off")
  await button(page, "إرسال للاعتماد").click()
  await expect(page.getByText(/أُرسل السند/)).toBeVisible()
  const id = await latest(page, "JOURNAL")

  const auditor = await open(browser, AUDITOR, `/vouchers/view/?id=${id}`)
  await button(auditor, "موافقة").click()
  await dialog(auditor).getByRole("button", { name: "أوافق على السند" }).click()
  await expect(dialog(auditor)).toBeHidden()
  const dean = await open(browser, DEAN, `/vouchers/view/?id=${id}`)
  await button(dean, "تأكيد").click()
  await dialog(dean)
    .getByRole("button", { name: /أكّد|أؤكد/ })
    .click()
  await expect(dean.getByRole("heading", { name: "القيد المرحَّل" })).toBeVisible()

  const clerk = await open(browser, PAYROLL, "/payroll/advances/")
  await clerk.getByRole("row", { name: /أحمد عثمان/ }).click()
  await expect(clerk.getByRole("table", { name: "جدول الأقساط" })).toContainText("15,000.00")
})

test("test_R59_one_employee_is_reversed_from_a_paid_run", async ({ browser }) => {
  test.setTimeout(60_000)
  const page = await open(browser, PAYROLL, "/payroll/")
  const id = await latest(page, "PAYROLL")
  await page
    .getByRole("link", { name: /^كشف \S*\d/ })
    .first()
    .click()
  await page.getByRole("link", { name: "طلب عكس" }).click()
  await expect(page).toHaveURL(new RegExp(`/reversals/request/\\?id=${id}`))
  // إعادة التصنيف لا تنطبق على كشف: الخادم يعرض الاسترداد بحالتيه وحدهما.
  await expect(page.getByRole("radio")).toHaveCount(2)
  await page.getByRole("radio", { name: /لم يُسترد/ }).check()
  await page.getByRole("checkbox", { name: "اختيار سارة الطيب" }).check()
  await page.getByLabel("سبب العكس").fill("صُرف المرتب مرتين")
  await expect(page.getByLabel("من يُحمَّل الذمة")).toHaveCount(0)
  await review(page, "phase9-request-payroll")
  await button(page, "تقديم الطلب").click()
  await button(dialog(page), "أقدّم الطلب").click()
  await expect(page).toHaveURL(/\/reversals\/view\//)
  const path = new URL(page.url()).pathname + new URL(page.url()).search
  for (const [who, confirm] of [
    [FM, "أوافق على الطلب"],
    [AUDITOR, "أوافق وأرحّل"],
  ] as const) {
    const signer = await open(browser, who, path)
    await button(signer, "موافقة").click()
    await button(dialog(signer), confirm).click()
    await expect(dialog(signer)).toBeHidden()
  }
  await page.reload()
  const entry = page.getByRole("table", { name: "القيد العكسي" })
  await expect(entry).toContainText("11303")
  await expect(entry).toContainText("70,199.00")
  await review(page, "phase9-reversed-payroll")
})

test("test_R52_payroll_opens_only_to_who_may_read_it", async ({ browser, page }) => {
  const treasurer = await open(browser, TREASURER, "/payroll/")
  const links = treasurer.getByRole("navigation", { name: "القائمة الرئيسية" })
  await expect(links.getByRole("link", { name: "كشف المرتبات" })).toBeVisible()
  await expect(links.getByRole("link", { name: "السلف" })).toHaveCount(0)
  await login(page, VIEWER)
  const nav = page.getByRole("navigation", { name: "القائمة الرئيسية" })
  await expect(nav.getByRole("link", { name: "كشف المرتبات" })).toHaveCount(0)
  await page.goto("/payroll/")
  await expect(page.getByRole("alert")).toBeVisible()
  expect(await page.evaluate(async () => (await fetch("/api/payroll/runs/")).status)).toBe(403)
})
