import { describe, expect, it } from "vitest"

import type { ReportTable, ValueKind } from "@/api/reports"
import { needsLandscape, printedParts } from "@/features/reports/print-layout"

const table = (columns: [string, ValueKind, string][]): ReportTable => ({
  key: "t",
  title: "جدول",
  empty: "",
  columns: columns.map(([label, kind], index) => ({ key: String(index), label, kind })),
  rows: [
    {
      style: "",
      indent: 0,
      cells: columns.map(([, , value]) => ({ value, href: null, tone: "" })),
    },
  ],
  footer: null,
})
const code: [string, ValueKind, string] = ["الرمز", "code", "54202"]
const name: [string, ValueKind, string] = ["الحساب", "text", "أدوات مكتبية"]
const month = (value: string): [string, ValueKind, string] => ["12/2031", "money", value]

describe("تقسيم التقرير المطبوع", () => {
  it("جدول ضيق يبقى جزءاً واحداً على الورقة بالطول", () => {
    const narrow = table([code, name, month("500000.00")])
    expect(needsLandscape(narrow)).toBe(false)
    expect(printedParts(narrow)).toEqual([[0, 1, 2]])
  })

  it("السنة كلها تُقسم ويتكرر الرمز والاسم، ولا يضيع عمود ولا يتكرر رقم", () => {
    const year = table([code, name, ...Array.from({ length: 13 }, () => month("12500000.00"))])
    const parts = printedParts(year)
    expect(parts.length).toBeGreaterThan(1)
    for (const part of parts) expect(part.slice(0, 2)).toEqual([0, 1])
    expect(parts.flatMap((part) => part.slice(2))).toEqual(
      Array.from({ length: 13 }, (_, index) => index + 2)
    )
  })
})
