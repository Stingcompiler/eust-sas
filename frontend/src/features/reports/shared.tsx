"use client"

import Link from "next/link"

import { useReportCatalog } from "@/api/reports"
import { buttonClass } from "@/components/ui/button"

export const reportHref = (report: string, params: Record<string, string | number> = {}) => {
  const query = new URLSearchParams({ report })
  for (const [key, value] of Object.entries(params)) query.set(key, String(value))
  return `/reports/view/?${query.toString()}`
}

/** من شاشة عمل إلى تقريرها: هناك الطباعة والتصدير. يظهر لمن يعطيه الخادم هذا التقرير. */
export function ReportLink({
  report,
  params,
}: {
  report: string
  params?: Record<string, string | number>
}) {
  const { data } = useReportCatalog()
  if (!data?.some((group) => group.reports.some((row) => row.key === report))) return null
  return (
    <Link href={reportHref(report, params)} className={buttonClass("quiet", "print:hidden")}>
      للطباعة والتصدير
    </Link>
  )
}
