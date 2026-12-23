"use client"

import { useReceivables, type Receivables } from "@/api/settlement"
import { Amount, Code, DateText } from "@/components/amount"
import { PageHeader } from "@/components/page"
import { QueryState } from "@/components/query-state"
import { SummaryTile, SummaryTiles } from "@/components/summary-tile"
import { Button } from "@/components/ui/button"
import { Card } from "@/components/ui/card"
import { EmptyState } from "@/components/ui/feedback"
import { td, tdEnd, th, thEnd } from "@/features/payroll/shared"
import { ReportLink } from "@/features/reports/shared"
import { cn } from "@/lib/utils"

function Section({ section }: { section: Receivables["sections"][number] }) {
  return (
    <Card title={section.account.name}>
      {section.rows.length === 0 ? (
        <p className="text-sm text-text-muted">لا ذمم قائمة على هذا الحساب.</p>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full table-wide border-collapse text-sm">
            <caption className="sr-only">{section.account.name}</caption>
            <thead>
              <tr className="bg-surface-alt text-text-muted">
                <th scope="col" className={th}>
                  على من
                </th>
                <th scope="col" className={th}>
                  منذ
                </th>
                <th scope="col" className={thEnd}>
                  العمر بالأيام
                </th>
                <th scope="col" className={thEnd}>
                  الرصيد
                </th>
              </tr>
            </thead>
            <tbody>
              {section.rows.map((row) => (
                <tr key={row.payee.id} className="border-b border-border">
                  <td className={td}>{row.payee.name}</td>
                  <td className={td}>{row.since ? <DateText value={row.since} /> : null}</td>
                  <td className={tdEnd}>
                    {row.age_days !== null ? <Code>{String(row.age_days)}</Code> : null}
                  </td>
                  <td className={tdEnd}>
                    <Amount value={row.balance} />
                  </td>
                </tr>
              ))}
            </tbody>
            <tfoot>
              <tr className="border-t-2 border-border-strong font-bold">
                <th scope="row" colSpan={3} className={cn(td, "text-start font-bold")}>
                  المجموع
                </th>
                <td className={tdEnd}>
                  <Amount value={section.total} />
                </td>
              </tr>
            </tfoot>
          </table>
        </div>
      )}
    </Card>
  )
}

/** الذمم المدينة بأعمارها (الشاشة 14، القالب ج): الصرف الخاطئ والسلف. */
export function ReceivablesScreen() {
  const query = useReceivables()
  const data = query.data
  return (
    <div className="page-report">
      <PageHeader
        title="الذمم المدينة"
        description={
          data ? (
            <>
              ما على الأفراد للكلية حتى <DateText value={data.as_of} />. يُسدَّد بسند قبض على حساب
              الذمة.
            </>
          ) : (
            "ما على الأفراد للكلية، وعمر كل ذمة."
          )
        }
        actions={
          <>
            <ReportLink report="receivables" />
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
          <EmptyState title="لا ذمم قائمة">
            تظهر الذمة هنا حين يُصرف مبلغ خطأ ولا يُسترد، أو تُصرف سلفة.
          </EmptyState>
        </Card>
      ) : (
        <div className="flex flex-col gap-5">
          <SummaryTiles label="مجموع الذمم">
            {data.sections.map((section) => (
              <SummaryTile
                key={section.account.id}
                label={section.account.name}
                value={<Amount value={section.total} />}
                hint={<Code>{section.account.code}</Code>}
              />
            ))}
            <SummaryTile
              label="مجموع الذمم"
              value={<Amount value={data.total} />}
              hint="على كل الأفراد"
            />
          </SummaryTiles>
          {data.sections.map((section) => (
            <Section key={section.account.id} section={section} />
          ))}
          <p className="text-sm text-text-muted">
            العمر من تاريخ أقدم مبلغ لم يُسدَّد. السداد يُخصم من الأقدم.
          </p>
        </div>
      )}
    </div>
  )
}
