"use client"

import Link from "next/link"

import { useReportCatalog } from "@/api/reports"
import { PageHeader } from "@/components/page"
import { QueryState } from "@/components/query-state"
import { Card } from "@/components/ui/card"
import { EmptyState } from "@/components/ui/feedback"
import { reportHref } from "@/features/reports/shared"

/** قائمة التقارير التي يفتحها المستخدم، بمجموعاتها من الخادم (القسم 18). */
export function ReportCatalogScreen() {
  const query = useReportCatalog()
  return (
    <>
      <PageHeader
        title="التقارير"
        description="كل رقم مجمّع يفتح مكوّناته حتى السند. كل تقرير يُطبع ويُصدَّر إلى Excel."
      />
      {!query.data ? (
        <Card>
          <QueryState query={query} />
        </Card>
      ) : query.data.length === 0 ? (
        <Card>
          <EmptyState title="لا تقارير لحسابك">التقارير تتبع دورك وصلاحياتك.</EmptyState>
        </Card>
      ) : (
        <div className="grid items-start gap-5 xl:grid-cols-2">
          {query.data.map((group) => (
            <Card key={group.key} title={group.label}>
              <ul className="flex flex-col divide-y divide-border text-sm">
                {group.reports.map((report) => (
                  <li key={report.key} className="flex flex-col gap-1 py-3">
                    <Link
                      href={reportHref(report.key)}
                      className="self-start text-base font-semibold text-primary-strong underline-offset-2 hover:underline"
                    >
                      {report.title}
                    </Link>
                    <span className="text-text-secondary">{report.description}</span>
                  </li>
                ))}
              </ul>
            </Card>
          ))}
        </div>
      )}
    </>
  )
}
