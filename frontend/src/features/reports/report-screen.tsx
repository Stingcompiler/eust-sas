"use client"

import * as React from "react"
import Link from "next/link"
import { usePathname, useRouter, useSearchParams } from "next/navigation"

import { fieldErrors } from "@/api/client"
import { exportHref, useReport, type Report, type ReportFilter } from "@/api/reports"
import { DateTimeText } from "@/components/amount"
import { PrintOrg } from "@/components/org-logo"
import { PageHeader } from "@/components/page"
import { QueryState } from "@/components/query-state"
import { useCurrentUser } from "@/components/shell/app-shell"
import { Button, buttonClass } from "@/components/ui/button"
import { Card } from "@/components/ui/card"
import { EmptyState } from "@/components/ui/feedback"
import { DownloadLink } from "@/features/payroll/shared"
import { ReportFilterField } from "@/features/reports/filters"
import { needsLandscape } from "@/features/reports/print-layout"
import { ReportTableView } from "@/features/reports/report-table"
import { ReportTiles } from "@/features/reports/value"
import { cn } from "@/lib/utils"

/** ترويسة الورقة (DESIGN_SYSTEM 8.1): المؤسسة والتقرير ومداه. على الشاشة يكفي رأس الصفحة. */
function PrintHeader({ report }: { report: Report }) {
  const { org } = useCurrentUser()
  return (
    <header className="hidden items-start justify-between gap-4 border-b-2 border-border-strong pb-4 print:flex">
      <PrintOrg org={org} />
      <div className="flex flex-col items-end gap-1">
        <p className="font-display text-xl font-bold">{report.title}</p>
        <p className="text-sm">{report.subtitle}</p>
      </div>
    </header>
  )
}

function Body({ report }: { report: Report }) {
  if (report.prompt) {
    return (
      <Card>
        <EmptyState title={report.prompt} />
      </Card>
    )
  }
  return (
    <>
      <ReportTiles label={`ملخص ${report.title}`} tiles={report.tiles} />
      {report.tables.map((table) => (
        <Card key={table.key} title={table.title} className="print:p-0">
          <ReportTableView table={table} />
        </Card>
      ))}
      {report.notes.length > 0 ? (
        <Card title="إيضاحات" className="break-inside-avoid print:p-0">
          <ol className="flex list-decimal flex-col gap-1 ps-5 text-sm text-text-secondary">
            {report.notes.map((note) => (
              <li key={note}>{note}</li>
            ))}
          </ol>
        </Card>
      ) : null}
      <footer className="hidden text-sm print:block">
        طُبع في <DateTimeText value={report.printed_at} /> · {report.printed_by}
      </footer>
    </>
  )
}

/**
 * عارض كل تقرير (القالب ج). المعاملات في الرابط: يُحفظ التقرير بمداه، والرجوع يعيد ما قبله.
 * `fixed` شاشة لتقرير واحد (دفتر الأستاذ)، وبدونه يُقرأ من `?report=`.
 */
export function ReportScreen({ fixed }: { fixed?: string }) {
  const search = useSearchParams()
  const report = fixed ?? search.get("report") ?? ""
  if (!/^[a-z-]+$/.test(report)) {
    return (
      <>
        <PageHeader title="التقارير" />
        <Card>
          <EmptyState title="لا تقرير بهذا العنوان">افتح التقرير من قائمة التقارير.</EmptyState>
        </Card>
      </>
    )
  }
  return <Viewer key={report} report={report} />
}

function Viewer({ report }: { report: string }) {
  const search = useSearchParams()
  const router = useRouter()
  const pathname = usePathname()
  const me = useCurrentUser()
  const params = new URLSearchParams(search)
  params.delete("report")
  const queryText = params.toString()
  const query = useReport(report, queryText)
  // الحقول تبقى حين يرفض الخادم قيمة، فتُصحَّح في مكانها.
  const [filters, setFilters] = React.useState<ReportFilter[]>([])
  const data = query.data
  if (data && !query.isPlaceholderData && data.filters !== filters) setFilters(data.filters)
  const errors = fieldErrors(query.error)

  const change = (changed: ReportFilter, value: string) => {
    const next = new URLSearchParams(search)
    const at = filters.indexOf(changed)
    filters.forEach((filter, index) => {
      // ما بعد المنتقي يتبعه: مستفيدو حساب ليسوا مستفيدي غيره.
      const stale = changed.kind === "pick" && filter.kind === "pick" && index > at
      const kept = filter === changed ? value : stale ? "" : (search.get(filter.key) ?? "")
      if (kept) next.set(filter.key, kept)
      else next.delete(filter.key)
    })
    router.replace(`${pathname}?${next.toString()}`, { scroll: false })
  }

  const hasCatalog = me.nav.some((group) => group.items.some((item) => item.key === "reports"))
  // الورقة بالعرض لما عرّفه الخادم عريضاً، ولما لا يتسع له السطر بأرقامه الفعلية.
  const landscape = data !== undefined && (data.wide || data.tables.some(needsLandscape))
  const ready = data !== undefined && !query.error && !data.prompt
  return (
    <article className={cn("flex flex-col gap-5", landscape && "page-report")}>
      <div className="print:hidden">
        <PageHeader
          title={data?.title ?? "تقرير"}
          description={data?.subtitle}
          actions={
            <>
              {data?.is_detail ? (
                <Button variant="quiet" onClick={() => router.back()}>
                  رجوع
                </Button>
              ) : hasCatalog ? (
                <Link href="/reports/" className={buttonClass("quiet")}>
                  كل التقارير
                </Link>
              ) : null}
              {ready ? (
                <DownloadLink href={exportHref(report, queryText)}>تصدير Excel</DownloadLink>
              ) : null}
              <Button variant="secondary" disabled={!ready} onClick={() => window.print()}>
                طباعة
              </Button>
            </>
          }
        />
        {filters.length > 0 ? (
          <Card>
            <div
              role="group"
              aria-label="خيارات التقرير"
              className="grid items-start gap-4 md:grid-cols-4"
            >
              {filters.map((filter) => (
                <ReportFilterField
                  key={filter.key}
                  filter={filter}
                  value={search.get(filter.key) ?? filter.value}
                  error={errors[filter.key]?.[0]}
                  onChange={(value) => change(filter, value)}
                />
              ))}
            </div>
          </Card>
        ) : null}
      </div>
      {data && !query.error ? (
        <div
          className="flex flex-col gap-5"
          aria-busy={query.isPlaceholderData || undefined}
          aria-live="polite"
        >
          <PrintHeader report={data} />
          <Body report={data} />
        </div>
      ) : (
        <Card>
          <QueryState query={query} />
        </Card>
      )}
    </article>
  )
}
