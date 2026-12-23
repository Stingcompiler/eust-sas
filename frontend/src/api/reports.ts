/**
 * التقارير ولوحة التحكم (القسم 18). التقرير يصل مبنياً من الخادم: أعمدته وصفوفه وروابط أرقامه،
 * فلا حساب هنا (R64)، والتصدير من البنية نفسها.
 */
import { keepPreviousData, useQuery } from "@tanstack/react-query"

import { apiRequest } from "@/api/client"
import type { components } from "@/api/schema"

type Schemas = components["schemas"]
export type Report = Schemas["Report"]
export type ReportGroup = Schemas["ReportGroup"]
export type ReportFilter = Schemas["ReportField"]
export type ReportTable = Schemas["ReportTable"]
export type ReportColumn = Schemas["ReportColumn"]
export type ReportCell = Schemas["ReportCell"]
export type ReportRow = Schemas["ReportRow"]
export type ReportTile = Schemas["ReportTile"]
export type ValueKind = Schemas["ReportValueKindEnum"]
export type Dashboard = Schemas["Dashboard"]
export type DashboardCard = Schemas["DashboardCard"]

const reportsRoot = ["reports"] as const

export const useReportCatalog = () =>
  useQuery({
    queryKey: [...reportsRoot, "catalog"],
    queryFn: ({ signal }) => apiRequest<ReportGroup[]>("/api/reports/catalog/", { signal }),
  })

const withQuery = (path: string, query: string) => (query ? `${path}?${query}` : path)

/** يُحسب لحظة السؤال (R8)، فيُقرأ عند كل فتح. السابق يبقى ظاهراً حتى يصل الجديد. */
export const useReport = (report: string, query: string) =>
  useQuery({
    queryKey: [...reportsRoot, "view", report, query],
    queryFn: ({ signal }) =>
      apiRequest<Report>(withQuery(`/api/reports/view/${report}/`, query), { signal }),
    staleTime: 0,
    placeholderData: keepPreviousData,
  })

export const exportHref = (report: string, query: string) =>
  withQuery(`/api/reports/export/${report}/`, query)

export const useDashboard = () =>
  useQuery({
    queryKey: [...reportsRoot, "dashboard"],
    queryFn: ({ signal }) => apiRequest<Dashboard>("/api/dashboard/", { signal }),
    staleTime: 0,
  })
