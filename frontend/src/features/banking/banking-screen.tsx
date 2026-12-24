"use client"

import * as React from "react"
import Link from "next/link"
import { useRouter } from "next/navigation"

import {
  bankingApi,
  useBanking,
  useBankingMutation,
  type BankAccount,
  type Banking,
  type BankMonth,
} from "@/api/banking"
import { errorMessage } from "@/api/client"
import { Amount, Code } from "@/components/amount"
import { PageHeader } from "@/components/page"
import { QueryState } from "@/components/query-state"
import { useOfflineReason } from "@/components/shell/connection"
import { Button, buttonClass } from "@/components/ui/button"
import { Card } from "@/components/ui/card"
import { EmptyState, InlineMessage, StatusBadge } from "@/components/ui/feedback"
import { MONTH_TONE, monthOf, reconciliationHref } from "@/features/banking/shared"
import { td, tdEnd, th, thEnd } from "@/features/payroll/shared"
import { ReportLink } from "@/features/reports/shared"
import { formatCount } from "@/lib/format"

/** سنة تشغيل كاملة تظهر بشهورها المطلوبة. المعفى وما قبلها بطلبه، والمتأخر لا يُخفى أبداً. */
const SHOWN = 12

function MonthAction({
  account,
  month,
  canPrepare,
}: {
  account: BankAccount
  month: BankMonth
  canPrepare: boolean
}) {
  const router = useRouter()
  const offline = useOfflineReason()
  const start = useBankingMutation(
    () => bankingApi.open({ account: account.account.id, year: month.year, month: month.month }),
    (rec) => router.push(reconciliationHref(rec.id))
  )
  const name = `${monthOf(month)}، ${account.account.name}`
  if (month.reconciliation !== null) {
    return (
      <Link
        href={reconciliationHref(month.reconciliation)}
        aria-label={`فتح مطابقة ${name}`}
        className={buttonClass("secondary")}
      >
        {month.status === "DRAFT" && canPrepare ? "متابعة" : "عرض"}
      </Link>
    )
  }
  if (month.status === "EXEMPT") return <span className="text-text-muted">لا مطابقة له</span>
  if (!canPrepare) return <span className="text-text-muted">لم تبدأ</span>
  return (
    <div className="flex flex-col items-start gap-1">
      <Button
        variant="secondary"
        aria-label={`بدء مطابقة ${name}`}
        loading={start.isPending}
        disabled={Boolean(offline)}
        aria-describedby={offline ? "banking-offline" : undefined}
        onClick={() => start.mutate(undefined)}
      >
        بدء المطابقة
      </Button>
      {start.error ? (
        <p role="alert" className="text-sm text-danger dark:text-danger-strong">
          {errorMessage(start.error)}
        </p>
      ) : null}
    </div>
  )
}

function AccountCard({ row, data }: { row: BankAccount; data: Banking }) {
  const [all, setAll] = React.useState(false)
  const months = all
    ? row.months
    : row.months.filter((month, i) => month.status !== "EXEMPT" && (i < SHOWN || month.overdue))
  const hidden = row.months.length - months.length
  const name = `${row.account.code} ${row.account.name}`
  return (
    <Card
      title={`\u2066${row.account.code}\u2069 ${row.account.name}`}
      actions={
        row.overdue > 0 ? (
          <StatusBadge tone="danger">
            شهور متأخرة: <Code>{formatCount(row.overdue)}</Code>
          </StatusBadge>
        ) : (
          <StatusBadge tone="success">لا شهر متأخراً</StatusBadge>
        )
      }
    >
      <p className="pb-3 text-sm text-text-secondary">
        رصيد الدفاتر الآن <Amount value={row.book_balance} className="font-semibold" />
        {row.is_active ? null : " · الحساب معطَّل"}
      </p>
      {row.months.length === 0 ? (
        <EmptyState title="لا شهور تشغيل بعد">
          تبدأ المطابقة من شهر بدء التشغيل الذي يحدده معالج الإعداد المالي.
        </EmptyState>
      ) : months.length === 0 ? (
        <p className="text-sm text-text-muted">لا شهر يحتاج مطابقة: لم يكن للحساب رصيد ولا حركة.</p>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full border-collapse text-sm">
            <caption className="sr-only">{`شهور مطابقة ${name}`}</caption>
            <thead>
              <tr className="bg-surface-alt text-text-muted">
                <th scope="col" className={th}>
                  الشهر
                </th>
                <th scope="col" className={thEnd}>
                  رصيد أوله
                </th>
                <th scope="col" className={thEnd}>
                  رصيد آخره
                </th>
                <th scope="col" className={th}>
                  الحالة
                </th>
                <th scope="col" className={th}>
                  المطابقة
                </th>
              </tr>
            </thead>
            <tbody>
              {months.map((month) => (
                <tr key={month.period} className="border-b border-border">
                  <th scope="row" className={`${td} text-start font-semibold whitespace-nowrap`}>
                    {monthOf(month)}
                  </th>
                  <td className={tdEnd}>
                    <Amount value={month.opening} />
                  </td>
                  <td className={tdEnd}>
                    <Amount value={month.closing} />
                  </td>
                  <td className={td}>
                    <span className="flex flex-wrap gap-2">
                      <StatusBadge tone={MONTH_TONE[month.status]}>
                        {month.status_label}
                      </StatusBadge>
                      {month.overdue ? <StatusBadge tone="danger">متأخرة</StatusBadge> : null}
                    </span>
                  </td>
                  <td className={td}>
                    <MonthAction account={row} month={month} canPrepare={data.can_prepare} />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {hidden > 0 ? (
        <div className="flex justify-center pt-3">
          <Button variant="secondary" onClick={() => setAll(true)}>
            عرض كل الشهور
          </Button>
        </div>
      ) : null}
    </Card>
  )
}

/** مطابقة البنك (الشاشة 12): كل حساب بشهوره وحالة مطابقة كل شهر، كما يحسبها الخادم. */
export function BankingScreen() {
  const query = useBanking()
  const offline = useOfflineReason()
  const data = query.data
  const needsMonths = (row: BankAccount) => row.months.some((month) => month.status !== "EXEMPT")
  const active = data?.accounts.filter(needsMonths) ?? []
  const quiet = data?.accounts.filter((row) => !needsMonths(row)) ?? []
  return (
    <>
      <PageHeader
        title="مطابقة البنك"
        description="كل شهر فيه رصيد أو حركة يُطابَق بكشف البنك، ويُعتمد بالترتيب من الأقدم."
        actions={<ReportLink report="bank" />}
      />
      {!data ? (
        <Card>
          <QueryState query={query} />
        </Card>
      ) : (
        <div className="flex flex-col gap-5">
          {offline ? (
            <p id="banking-offline" className="text-sm text-danger dark:text-danger-strong">
              {offline}
            </p>
          ) : null}
          {data.can_approve ? (
            <InlineMessage tone="info">
              تفتح مطابقة أعدّها موظف المصروفات ثم تعتمدها. ما بدأ منها يظهر في حالة «مسودة».
            </InlineMessage>
          ) : null}
          {data.accounts.length === 0 ? (
            <Card>
              <EmptyState title="لا حساب بنك">
                تُضاف حسابات البنوك من شجرة الحسابات بنوع «بنك».
              </EmptyState>
            </Card>
          ) : (
            // حساب بلا شهر مطلوب سطران: يشارك غيره الصف، ولا يفصل بين جداول الشهور.
            <>
              {active.map((row) => (
                <AccountCard key={row.account.id} row={row} data={data} />
              ))}
              {quiet.length > 0 ? (
                <div className="card-grid">
                  {quiet.map((row) => (
                    <AccountCard key={row.account.id} row={row} data={data} />
                  ))}
                </div>
              ) : null}
            </>
          )}
        </div>
      )}
    </>
  )
}
