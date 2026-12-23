import { describe, expect, it } from "vitest"

import {
  asMoney,
  formatDate,
  formatMoney,
  formatMonth,
  formatPercent,
  formatRate,
  installmentCount,
  monthName,
  parseDate,
  parsePercent,
  shiftMonth,
} from "@/lib/format"
import { allowedStorageKeys, THEME_KEY } from "@/lib/storage"

describe("التنسيق (D49، R14)", () => {
  it("formats money with grouping and two decimals from the string itself", () => {
    expect(formatMoney(asMoney("500000"))).toBe("500,000.00")
    expect(formatMoney(asMoney("-800000.5"))).toBe("-800,000.50")
    expect(formatMoney(asMoney("1234567.89"))).toBe("1,234,567.89")
    expect(formatMoney(asMoney("0.10"))).toBe("0.10")
    expect(formatMoney(asMoney("-800000"), { decimals: false })).toBe("-800,000")
  })

  it("keeps precision beyond float range", () => {
    expect(formatMoney(asMoney("12345678901234567.25"))).toBe("12,345,678,901,234,567.25")
  })

  it("rejects non-numeric money", () => {
    expect(() => asMoney("1e5")).toThrow()
    expect(() => asMoney("١٢٣")).toThrow()
  })

  it("test_R14_dates_are_day_first_both_ways", () => {
    expect(formatDate("2031-03-04")).toBe("04/03/2031")
    expect(parseDate("4/3/2031")).toBe("2031-03-04")
    expect(parseDate("31/02/2031")).toBeNull()
    expect(parseDate("2031-03-04")).toBeNull()
  })

  it("moves months across the year without touching the device clock", () => {
    expect(shiftMonth("2031-03-17", 0)).toBe("2031-03-01")
    expect(shiftMonth("2031-12-01", 1)).toBe("2032-01-01")
    expect(shiftMonth("2031-01-01", -13)).toBe("2029-12-01")
    expect(formatMonth("2031-03-01")).toBe("03/2031")
    expect(monthName("2031-03-01")).toBe("مارس 2031")
    expect([1, 2, 3, 12].map(installmentCount)).toEqual(["قسط واحد", "قسطان", "3 أقساط", "12 قسطاً"])
  })

  it("formats percent with one decimal in latin digits", () => {
    expect(formatPercent("62.94")).toBe("62.9%")
  })

  it("test_R36_a_rate_keeps_every_digit_that_carries_value", () => {
    expect(formatRate("600.000000")).toBe("600.00")
    expect(formatRate("2650.125000")).toBe("2,650.125")
    expect(formatRate("0.001234")).toBe("0.001234")
    expect(formatRate("570")).toBe("570.00")
  })

  it("reads a typed percentage as text, not as a number", () => {
    expect(parsePercent("8")).toBe("8")
    expect(parsePercent(" 7.5 % ")).toBe("7.5")
    expect(parsePercent("٧٫٢٥")).toBe("7.25")
    expect(parsePercent("-1")).toBeNull()
    expect(parsePercent("1.23456")).toBeNull()
    expect(parsePercent("")).toBeNull()
  })
})

describe("التخزين (R68)", () => {
  it("test_R68_only_theme_key_is_allowed", () => {
    expect([...allowedStorageKeys]).toEqual([THEME_KEY])
  })
})
