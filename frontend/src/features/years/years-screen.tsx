"use client"

import Link from "next/link"

import { financeApi, useFinanceMutation, useFiscalYears, type FiscalYear } from "@/api/finance"
import { ActionDialog } from "@/components/action-dialog"
import { Code, DateText } from "@/components/amount"
import { PageHeader } from "@/components/page"
import { QueryState } from "@/components/query-state"
import { useCurrentUser } from "@/components/shell/app-shell"
import { buttonClass } from "@/components/ui/button"
import { Card } from "@/components/ui/card"
import { EmptyState, StatusBadge } from "@/components/ui/feedback"
import { closingHref, linkClass, YEAR_TONE } from "@/features/closing/shared"

function NextYear({ year }: { year: number }) {
  const create = useFinanceMutation(() => financeApi.createNextYear())
  return (
    <ActionDialog
      trigger="إنشاء السنة القادمة"
      triggerVariant="primary"
      title={`إنشاء السنة المالية ${year}`}
      description="تُنشأ بفتراتها الاثنتي عشرة مفتوحة، ولا يُصرف فيها قبل اعتماد موازنتها. إن لم تُنشأ هنا ينشئها النظام في يومها الأول."
      confirmLabel="إنشاء السنة"
      mutation={create}
    />
  )
}

type Period = FiscalYear["periods"][number]

/** R11: المدير المالي يقفل الشهر، ويعيد فتحه لقيد بتاريخه الفعلي. */
function PeriodAction({ period, year }: { period: Period; year: number }) {
  const close = period.status === "OPEN"
  const change = useFinanceMutation(() =>
    financeApi.periodAction(period.id, close ? "close" : "reopen")
  )
  const name = `${period.month}/${year}`
  return (
    <ActionDialog
      trigger={close ? "إقفال" : "إعادة فتح"}
      triggerFor={name}
      triggerVariant="quiet"
      title={`${close ? "إقفال فترة" : "إعادة فتح فترة"} \u2066${name}\u2069`}
      description={
        close
          ? "لا يُرحَّل بعدها قيد بتاريخ في هذا الشهر حتى يُعاد فتحه."
          : "يصير الترحيل بتاريخ في هذا الشهر ممكناً. قيد على حساب بنك فيه يعيد مطابقاته المعتمدة مسودة من شهره فصاعداً."
      }
      confirmLabel={close ? "إقفال الفترة" : "إعادة فتح الفترة"}
      mutation={change}
    />
  )
}

/** السنوات والفترات (الشاشة 19). إقفال السنة نفسها في شاشته. */
export function YearsScreen() {
  const me = useCurrentUser()
  const query = useFiscalYears()
  const data = query.data
  return (
    <>
      <PageHeader
        title="السنوات والفترات"
        description={
          data?.go_live_date ? (
            <>
              بدء التشغيل <DateText value={data.go_live_date} />. الفترات السابقة لشهر البدء مقفلة
              وتبقى مقفلة.
            </>
          ) : (
            "السنة المالية هي السنة الميلادية، وكل شهر فترة."
          )
        }
        actions={data?.next_year ? <NextYear year={data.next_year} /> : null}
      />
      {!data ? (
        <Card>
          <QueryState query={query} />
        </Card>
      ) : data.years.length === 0 ? (
        <Card>
          <EmptyState title="لا سنة مالية بعد">
            تُنشأ السنة الأولى حين يحدد المدير المالي تاريخ بدء التشغيل في معالج الإعداد.
          </EmptyState>
          {me.acting_role === "FINANCE_MANAGER" ? (
            <div className="flex justify-center">
              <Link href="/setup/" className={buttonClass("primary")}>
                فتح المعالج
              </Link>
            </div>
          ) : null}
        </Card>
      ) : (
        <div className="flex flex-col gap-5">
          {data.years.map((year) => (
            <Card
              key={year.id}
              title={`السنة المالية ${year.year}`}
              actions={
                <span className="flex flex-wrap items-center gap-3">
                  {year.end_date < me.today ? (
                    <Link href={closingHref(year.year)} className={`${linkClass} text-sm`}>
                      الإقفال السنوي
                    </Link>
                  ) : null}
                  <StatusBadge tone={YEAR_TONE[year.status]}>{year.status_label}</StatusBadge>
                </span>
              }
            >
              <div className="overflow-x-auto">
                <table className="w-full border-collapse text-sm">
                  <caption className="sr-only">{`فترات السنة المالية ${year.year}`}</caption>
                  <thead>
                    <tr className="bg-surface-alt text-text-muted">
                      {[
                        "الفترة",
                        "من",
                        "إلى",
                        "الحالة",
                        ...(data.may_manage_periods ? ["إجراء"] : []),
                      ].map((header) => (
                        <th key={header} scope="col" className="px-3 py-2 text-start font-semibold">
                          {header}
                        </th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {year.periods.map((period) => (
                      <tr key={period.id} className="border-b border-border">
                        <td className="px-3 py-2 font-semibold">
                          <Code>{period.month}</Code>
                        </td>
                        <td className="px-3 py-2">
                          <DateText value={period.start_date} />
                        </td>
                        <td className="px-3 py-2">
                          <DateText value={period.end_date} />
                        </td>
                        <td className="px-3 py-2">
                          <StatusBadge tone={period.status === "OPEN" ? "success" : "neutral"}>
                            {period.status_label}
                          </StatusBadge>
                        </td>
                        {data.may_manage_periods ? (
                          <td className="px-3 py-1">
                            {year.status === "CLOSED" ||
                            (data.go_live_date && period.end_date < data.go_live_date) ? null : (
                              <PeriodAction period={period} year={year.year} />
                            )}
                          </td>
                        ) : null}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </Card>
          ))}
        </div>
      )}
    </>
  )
}
