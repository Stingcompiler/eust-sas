"use client"

import { useRouter } from "next/navigation"

import { remit, useDeductionsDue, type DeductionDue } from "@/api/settlement"
import { useVoucherMutation } from "@/api/vouchers"
import { ActionDialog } from "@/components/action-dialog"
import { Amount, Code, DateText, MonthText } from "@/components/amount"
import { PageHeader } from "@/components/page"
import { QueryState } from "@/components/query-state"
import { SummaryTile, SummaryTiles } from "@/components/summary-tile"
import { Button } from "@/components/ui/button"
import { Card } from "@/components/ui/card"
import { EmptyState } from "@/components/ui/feedback"
import { td, tdEnd, th, thEnd } from "@/features/payroll/shared"
import { ReportLink } from "@/features/reports/shared"
import { editHref } from "@/features/vouchers/shared"
import { isZero } from "@/lib/format"

const monthValue = (year: number, month: number) => `${year}-${String(month).padStart(2, "0")}-01`

function Remit({ section }: { section: DeductionDue }) {
  const router = useRouter()
  const create = useVoucherMutation(
    () => remit(section.account.id),
    (data) => router.push(editHref(data.voucher))
  )
  return (
    <ActionDialog
      trigger="إنشاء سند توريد"
      triggerVariant="secondary"
      title={`توريد ${section.account.name}`}
      description="تُنشأ مسودة سند صرف بالرصيد غير المورَّد، بعد طرح ما هو في سندات لم تُصرف. تكملها وترسلها من شاشة السند."
      confirmLabel="إنشاء المسودة"
      mutation={create}
    />
  )
}

function Section({ section }: { section: DeductionDue }) {
  return (
    <Card
      title={section.account.name}
      actions={section.can_remit ? <Remit section={section} /> : null}
    >
      <div className="flex flex-col gap-3">
        <p className="text-sm text-text-secondary">
          <Code>{section.account.code}</Code> · غير المورَّد{" "}
          <Amount value={section.balance} className="font-bold" />
          {isZero(section.pending) ? null : (
            <>
              {" "}
              · في سندات توريد لم تُصرف <Amount value={section.pending} />
            </>
          )}
        </p>
        {section.months.length === 0 ? null : (
          <div className="overflow-x-auto">
            <table className="w-full table-wide border-collapse text-sm">
              <caption className="sr-only">{section.account.name} شهراً بشهر</caption>
              <thead>
                <tr className="bg-surface-alt text-text-muted">
                  <th scope="col" className={th}>
                    الشهر
                  </th>
                  {["استُقطع", "ورِّد", "الرصيد آخر الشهر"].map((label) => (
                    <th key={label} scope="col" className={thEnd}>
                      {label}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {section.months.map((row) => (
                  <tr key={`${row.year}-${row.month}`} className="border-b border-border">
                    <td className={td}>
                      <MonthText value={monthValue(row.year, row.month)} />
                    </td>
                    <td className={tdEnd}>
                      <Amount value={row.withheld} />
                    </td>
                    <td className={tdEnd}>
                      <Amount value={row.remitted} />
                    </td>
                    <td className={tdEnd}>
                      <Amount value={row.balance} className="font-semibold" />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </Card>
  )
}

/** الاستقطاعات غير المورَّدة (القسم 9.6، القالب ج): لكل جهة وشهر، ومنها سند التوريد. */
export function DeductionsDueScreen() {
  const query = useDeductionsDue()
  const data = query.data
  return (
    <div className="page-report">
      <PageHeader
        title="الاستقطاعات غير المورَّدة"
        description={
          data ? (
            <>
              ما استُقطع لحساب جهات خارجية ولم يُورَّد حتى <DateText value={data.as_of} />.
            </>
          ) : (
            "ما استُقطع لحساب جهات خارجية ولم يُورَّد بعد."
          )
        }
        actions={
          <>
            <ReportLink report="deductions-due" />
            <Button
              variant="secondary"
              className="print:hidden"
              disabled={!data}
              onClick={() => window.print()}
            >
              طباعة
            </Button>
          </>
        }
      />
      {!data ? (
        <Card>
          <QueryState query={query} />
        </Card>
      ) : data.sections.length === 0 ? (
        <Card>
          <EmptyState title="لا استقطاع ينتظر التوريد">
            يظهر هنا ما يُستقطع من السندات والمرتبات حتى يُورَّد إلى جهته.
          </EmptyState>
        </Card>
      ) : (
        <div className="flex flex-col gap-5">
          <SummaryTiles label="مجموع غير المورَّد">
            <SummaryTile
              label="غير المورَّد"
              value={<Amount value={data.total} />}
              hint="لكل الجهات"
            />
          </SummaryTiles>
          {data.sections.map((section) => (
            <Section key={section.account.id} section={section} />
          ))}
        </div>
      )}
    </div>
  )
}
