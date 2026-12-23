import { describe, expect, it } from "vitest"

import { cardsOf, newCard, readCards } from "@/features/registers/cards"
import { emptyDraft, newLine, snapshotOf } from "@/features/vouchers/draft"
import { optionalDate } from "@/lib/format"

const card = (description: string, cost: string) => newCard({ description, cost })

describe("بطاقات الأصول وعقد السطر", () => {
  it("test_R40_cards_go_with_their_line_and_blank_ones_do_not", () => {
    const line = {
      ...newLine(),
      account: { id: 7, code: "12101", name: "أجهزة" },
      amount: "400,000",
      cards: [card("حاسوب", "200,000"), newCard(), card("طابعة", "٢٠٠٠٠٠")],
    }
    const shot = snapshotOf({ ...emptyDraft("PAYMENT"), lines: [line] })
    expect(shot.errors).toEqual({})
    expect(shot.body.lines?.[0]?.assets?.map((row) => row.cost)).toEqual(["200000.00", "200000.00"])
  })

  it("names the first card that cannot be sent", () => {
    expect(readCards([card("حاسوب", "10"), card("", "10")]).error).toContain("البطاقة 2")
    expect(readCards([card("حاسوب", "1.234")]).error).toContain("التكلفة")
    expect(readCards([{ ...card("حاسوب", "10"), acquired: "31/02/2030" }]).error).toContain(
      "التاريخ"
    )
  })

  it("reads saved cards back as they were typed", () => {
    const saved = {
      id: 1,
      description: "حاسوب",
      cost: "200000.00",
      serial_no: "SN-1",
      location: "المعمل",
      keeper: "",
      acquired_on: "2030-02-10",
      status: "PENDING" as const,
      status_label: "",
    }
    expect(readCards(cardsOf([saved])).body).toEqual([
      {
        description: "حاسوب",
        cost: "200000.00",
        serial_no: "SN-1",
        location: "المعمل",
        keeper: "",
        acquired_on: "2030-02-10",
      },
    ])
  })

  it("sends the lease and month only on the accounts that carry them", () => {
    const line = (code: string) => ({
      ...newLine(),
      account: { id: 1, code, name: "حساب" },
      amount: "50000",
      lease: { id: 9, name: "عقد" },
      month: "2031-03-01",
    })
    const lines = [line("41202"), line("21102"), line("41101")]
    const body = snapshotOf({ ...emptyDraft("RECEIPT"), lines }).body.lines ?? []
    expect(body.map((row) => [row.lease, row.rent_month])).toEqual([
      [9, "2031-03-01"],
      [9, null],
      [null, null],
    ])
  })

  it("test_R14_an_optional_date_is_empty_or_understood", () => {
    expect(optionalDate(" ")).toBeNull()
    expect(optionalDate("4/3/2031")).toBe("2031-03-04")
    expect(optionalDate("2031-03-04")).toBeUndefined()
  })
})
