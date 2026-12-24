import { formatDate, latinDigits, parseDate } from "@/lib/format"
import type { IsoDate } from "@/lib/format"

/** مرشّحات قائمة السندات كما تُكتب في حقولها. */
export type ListFilters = {
  search: string
  type: string
  status: string
  mine: boolean
  from: string
  to: string
}

/** ما في الرابط إلى الحقول. قيمة لا تُعرف تُهمل: الرابط قد يُكتب باليد. */
export function readFilters(
  query: string,
  known: { types: readonly string[]; statuses: readonly string[] }
): ListFilters {
  const params = new URLSearchParams(query)
  const oneOf = (key: string, values: readonly string[]) => {
    const value = params.get(key) ?? ""
    return values.includes(value) ? value : ""
  }
  const date = (key: string) => {
    const value = params.get(key) ?? ""
    const text = /^\d{4}-\d{2}-\d{2}$/.test(value) ? formatDate(value as IsoDate) : ""
    return parseDate(text) ? text : ""
  }
  return {
    search: (params.get("q") ?? "").slice(0, 100),
    type: oneOf("type", known.types),
    status: oneOf("status", known.statuses),
    mine: params.get("mine") === "1",
    from: date("from"),
    to: date("to"),
  }
}

/** الحقول إلى الرابط، فيعيدها الرجوع من سند. الفارغ والتاريخ الذي لم يكتمل لا يُكتبان. */
export function writeFilters(filters: ListFilters): string {
  const params = new URLSearchParams()
  const put = (key: string, value: string) => {
    if (value) params.set(key, value)
  }
  put("q", latinDigits(filters.search).trim())
  put("type", filters.type)
  put("status", filters.status)
  put("mine", filters.mine ? "1" : "")
  put("from", parseDate(filters.from) ?? "")
  put("to", parseDate(filters.to) ?? "")
  return params.toString()
}
