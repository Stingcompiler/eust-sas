/**
 * أي بند من قائمة المستخدم يفتح كل صفحة. القائمة تأتي من الخادم، فمن كتب عنوان صفحة ليست فيها يرى
 * «لا صلاحية» بدل شاشة فارغة. هذا عرض لا حماية: الصلاحية تُفحص في الـ API.
 *
 * `null` صفحة لكل من دخل: حسابه، أو ما يقف عنده هو وحده. ومن أناب غيره يقرأ طلبات منصبه وهي ليست في
 * قائمته. وما له أكثر من مفتاح يصل إليه أكثر من بند: من يقرأ المرتبات وحدها يفتح سند كشفها.
 * اختبار `page-access.test.ts` يفشل إن أُضيفت صفحة أو بند ولم يُكتب هنا.
 */
export const PAGE_KEYS: Record<string, readonly string[] | null> = {
  "/": null,
  "/account/": null,
  "/accounts/": ["accounts"],
  "/admin/access/": ["access"],
  "/admin/backups/": ["backups"],
  "/admin/settings/": ["settings"],
  "/admin/setup/": ["setup"],
  "/admin/users/": ["users"],
  "/assets/": ["assets"],
  "/audit/": ["audit"],
  "/banking/": ["banking"],
  "/banking/reconciliation/": ["banking"],
  "/budget-items/": ["budget-items"],
  "/budget/": ["budget"],
  "/budget/overruns/": ["overruns"],
  "/budget/report/": ["budget-report"],
  "/budget/reserve/": ["reserve"],
  "/closing/": ["closing"],
  "/confirmations/": null,
  "/currency/": ["currency"],
  "/custody/": ["custody"],
  "/custody/counts/": ["custody"],
  "/custody/statement/": ["custody"],
  "/deductions/": ["deductions"],
  "/deductions/due/": ["deductions-due"],
  "/delegations/": null,
  "/financial-policy/": ["financial-policy"],
  "/history/": ["history"],
  "/history/batch/": ["history"],
  "/inbox/": ["inbox"],
  "/leases/": ["leases"],
  "/ledger/": ["ledger"],
  "/payees/": ["payees"],
  "/payroll/": ["payroll"],
  "/payroll/advances/": ["advances"],
  "/payroll/employees/": ["employees"],
  "/payroll/allowances/": ["allowances"],
  "/payroll/grades/": ["staff-grades"],
  "/payroll/insurance/": ["payroll"],
  "/payroll/print/": ["payroll"],
  "/payroll/records/": ["payroll-records"],
  "/payroll/structure/": ["salary-structure"],
  "/payroll/view/": ["payroll"],
  "/receivables/": ["receivables"],
  "/reports/": ["reports"],
  "/reports/view/": ["reports"],
  "/reversals/": ["reversals"],
  "/reversals/request/": ["reversals"],
  "/reversals/view/": ["reversals", "payroll"],
  "/setup/": ["financial-setup"],
  "/vouchers/": ["vouchers"],
  "/vouchers/edit/": ["vouchers"],
  "/vouchers/print/": ["vouchers", "payroll"],
  "/vouchers/view/": ["vouchers", "payroll"],
  "/years/": ["years"],
}

export type NavKeys = readonly { items: readonly { key: string }[] }[]

/** يفتح المستخدم هذه الصفحة؟ مسار لا نعرفه ليس لنا أن نمنعه: صفحة «غير موجودة» تقول ذلك. */
export function canOpenPage(nav: NavKeys, path: string): boolean {
  const keys = PAGE_KEYS[path.endsWith("/") ? path : `${path}/`]
  if (!keys) return true
  return nav.some((group) => group.items.some((item) => keys.includes(item.key)))
}
