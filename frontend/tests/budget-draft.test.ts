import { describe, expect, it } from "vitest"

import type { Budget, BudgetLine } from "@/api/budget"
import {
  lineKey,
  newRevenueRow,
  NO_EDITS,
  readEdits,
  revenueRows,
  rowErrors,
} from "@/features/budget/draft"
import {
  allWhole,
  formatFraction,
  isZero,
  itemCount,
  transferCount,
  voucherCount,
} from "@/lib/format"

const line = (id: number, ceiling = "0.00"): BudgetLine => ({
  item: { id, code: `2-${id}`, name: "بند", is_reserve: false, is_active: true },
  ceiling,
  pre_golive_actual: "0.00",
  pre_golive_transfer: "0.00",
  historical: "0.00",
})
const budget = (lines: BudgetLine[], revenue: Budget["revenue"] = []) =>
  ({
    year: 2031,
    document: null,
    revenue,
    chapters: [
      { no: 1, name: "ف", total: "0.00", sections: [{ id: 1, name: "ق", total: "0.00", lines }] },
    ],
  }) as unknown as Budget

describe("مسودة الموازنة", () => {
  it("test_R64_only_changed_lines_are_sent_as_typed_text", () => {
    const source = budget([line(1, "500000.00"), line(2)])
    const edits = {
      ...NO_EDITS,
      lines: { [lineKey(1, "ceiling")]: "500,000", [lineKey(2, "ceiling")]: "١٢٥٬٠٠٠٫٥" },
    }
    const shot = readEdits(source, edits)
    expect(shot.body.lines).toEqual([
      { item: 2, ceiling: "125000.50", pre_golive_actual: "0.00", pre_golive_transfer: "0.00" },
    ])
    expect(shot.dirty).toBe(true)
    expect(readEdits(source, NO_EDITS)).toMatchObject({ body: {}, dirty: false })
  })

  it("clears a ceiling when its field is emptied, and names what is not an amount", () => {
    const source = budget([line(1, "500000.00")])
    const cleared = readEdits(source, { ...NO_EDITS, lines: { [lineKey(1, "ceiling")]: "" } })
    expect(cleared.body.lines?.[0]?.ceiling).toBe("0.00")
    const bad = readEdits(source, { ...NO_EDITS, lines: { [lineKey(1, "ceiling")]: "12.345" } })
    expect(bad.errors[lineKey(1, "ceiling")]).toBeTruthy()
  })

  it("sends revenue whole, and leaves the foreign estimate for the server to compute", () => {
    const account = { id: 9, code: "41201", name: "إيراد" }
    const source = budget(
      [],
      [{ account, amount: "600000.00", fc_amount: "1000.00", fx_rate: "600.000000", currency: "" }]
    )
    const rows = revenueRows(source)
    expect(rows[0]).toMatchObject({
      amount: "",
      fcAmount: "1,000.00",
      rate: "600",
      computed: "600,000.00",
    })
    expect(readEdits(source, { ...NO_EDITS, revenue: rows }).dirty).toBe(false)
    const added = newRevenueRow({ account: { id: 10, name: "آخر" }, amount: "50" })
    const shot = readEdits(source, { ...NO_EDITS, revenue: [...rows, added] })
    expect(shot.body.revenue).toEqual([
      { account: 9, fc_amount: "1000.00", fx_rate: "600" },
      { account: 10, amount: "50.00" },
    ])
    const half = readEdits(source, { ...NO_EDITS, revenue: [{ ...added, amount: "", rate: "2" }] })
    expect(half.errors[added.key]).toContain("معاً")
  })

  it("puts a server error beside the row that was sent in that position", () => {
    const source = budget([line(1), line(2), line(3)])
    const shot = readEdits(source, {
      ...NO_EDITS,
      lines: { [lineKey(2, "ceiling")]: "5", [lineKey(3, "ceiling")]: "6" },
    })
    expect(rowErrors({ "lines.2": ["بند معطَّل."] }, shot)).toEqual({ "item-3": "بند معطَّل." })
  })
})

describe("صيغ الموازنة", () => {
  it("counts in Arabic, and shows a policy fraction as a percentage", () => {
    expect([1, 2, 5, 59].map(itemCount)).toEqual(["بند واحد", "بندان", "5 بنود", "59 بنداً"])
    expect([0, 2, 3].map(transferCount)).toEqual(["بلا مناقلات", "مناقلتان", "3 مناقلات"])
    expect(voucherCount(11)).toBe("11 سنداً")
    expect(formatFraction("0.8000")).toBe("80%")
    expect(formatFraction("0.8550")).toBe("85.5%")
  })

  it("reads whole and zero amounts from their text", () => {
    expect(allWhole(["10.00", "-5.00", "0.00"])).toBe(true)
    expect(allWhole(["10.00", "0.50"])).toBe(false)
    expect([isZero("0.00"), isZero("-0.00"), isZero("0.10")]).toEqual([true, true, false])
  })
})
