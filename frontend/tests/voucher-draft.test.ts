import { afterEach, describe, expect, it, vi } from "vitest"

import { ApiError, ConnectionLostError } from "@/api/client"
import { voucherApi, type PreviewIssue, type Voucher } from "@/api/vouchers"
import {
  emptyDraft,
  fieldKey,
  issuesByField,
  newLine,
  snapshotOf,
  withOnlyAccount,
  withCustodian,
} from "@/features/vouchers/draft"
import { attachmentChanges, differencesOf } from "@/features/vouchers/draft-diff"
import { latinDigits, parseAmount, parseRate } from "@/lib/format"
import { resetConnectionForTests } from "@/lib/pwa/connection"

const account = (id: number) => ({ id, code: String(id), name: "حساب" })

describe("مسودة السند", () => {
  it("test_R64_amounts_go_to_the_server_as_the_typed_text", () => {
    expect(parseAmount("500,000")).toBe("500000.00")
    expect(parseAmount("12345678901234.5")).toBe("12345678901234.50")
    expect(parseAmount("007.10")).toBe("7.10")
    for (const bad of ["", "-5", "1.234", "1e5", "abc", "1.2.3"])
      expect(parseAmount(bad)).toBeNull()
    expect(parseRate("2,650.125")).toBe("2650.125")
    expect(parseRate("1.1234567")).toBeNull()
  })

  it("test_R65_arabic_keyboard_digits_become_latin", () => {
    expect(latinDigits("١٢٥٬٠٠٠٫٥٠")).toBe("125,000.50")
    expect(parseAmount("١٢٥٬٠٠٠٫٥")).toBe("125000.50")
  })

  it("test_R14_effective_date_is_read_day_first", () => {
    const draft = { ...emptyDraft("RECEIPT"), date: "4/3/2031" }
    expect(snapshotOf(draft).body.effective_date).toBe("2031-03-04")
    expect(snapshotOf({ ...draft, date: "03/31/2031" }).errors.effective_date).toBeTruthy()
    // تاريخ الصرف يحدده أمين الخزينة، فلا يُرسل من المُعدّ.
    expect(snapshotOf({ ...draft, type: "PAYMENT" }).body.effective_date).toBeNull()
  })

  it("skips empty rows and keeps server line numbers tied to the visible rows", () => {
    const [first, blank, last] = [newLine(), newLine(), newLine()]
    const shot = snapshotOf({
      ...emptyDraft("PAYMENT"),
      lines: [
        { ...first, account: account(1), amount: "10" },
        blank,
        { ...last, account: account(2), amount: "20" },
      ],
    })
    expect(shot.errors).toEqual({})
    expect(shot.body.lines).toHaveLength(2)
    expect(fieldKey("lines.2.payee", null, shot.rows)).toBe(`${last.key}.payee`)
    const issue: PreviewIssue = {
      code: "PAYEE_REQUIRED",
      field: "payee",
      line: 2,
      message: "يلزمه مستفيد",
      blocks_save: false,
    }
    expect(issuesByField([issue], shot.rows)[`${last.key}.payee`]).toBe(issue)
  })

  it("never drops an amount silently when its account was not chosen", () => {
    const line = { ...newLine(), amount: "10" }
    const shot = snapshotOf({ ...emptyDraft("PAYMENT"), lines: [line] })
    expect(shot.errors[`${line.key}.account`]).toBeTruthy()
  })

  it("an advance takes its single account once writing starts, and sends its schedule", () => {
    const empty = { ...emptyDraft("ADVANCE"), installments: "3", firstMonth: "2031-04-01" }
    const loans = { id: 9, code: "11301", name: "سلف العاملين" }
    // سطر لم يُكتب فيه شيء يبقى فارغاً، فلا تصير المسودة الجديدة متغيّرة.
    expect(snapshotOf(withOnlyAccount(empty, loans)).body.lines).toEqual([])
    const typed = { ...empty, lines: [{ ...newLine(), amount: "100000" }] }
    const { body, errors } = snapshotOf(withOnlyAccount(typed, loans))
    expect(errors).toEqual({})
    expect(body.lines?.[0]).toMatchObject({ account: 9, amount: "100000.00" })
    expect(body.advance_installments).toBe(3)
    expect(body.advance_first_month).toBe("2031-04-01")
    expect(snapshotOf({ ...typed, installments: "2.5" }).errors.advance_installments).toBeTruthy()
    // نوع آخر لا يرسل الأقساط ولو كُتبت قبل تبديل النوع.
    const payment = snapshotOf({ ...typed, type: "PAYMENT" }).body
    expect(payment.advance_installments).toBeNull()
    expect(payment.advance_first_month).toBeNull()
  })

  it("test_D42_links_go_only_with_the_account_that_needs_them", () => {
    const linked = { ...newLine(), amount: "10", advance: 5, order: 6 }
    const sent = (type: "RECEIPT" | "PAYMENT", code: string) =>
      snapshotOf({
        ...emptyDraft(type),
        lines: [{ ...linked, account: { id: 1, code, name: "حساب" } }],
      }).body.lines?.[0]
    expect(sent("RECEIPT", "11301")).toMatchObject({ staff_advance: 5, overtime_order: null })
    expect(sent("PAYMENT", "52204")).toMatchObject({ staff_advance: null, overtime_order: 6 })
    expect(sent("PAYMENT", "54202")).toMatchObject({ staff_advance: null, overtime_order: null })
  })

  it("test_D42_a_written_off_advance_names_its_advance", () => {
    const line = { ...newLine(), credit: "10", advance: 5 }
    const draft = {
      ...emptyDraft("JOURNAL"),
      purpose: "WRITE_OFF" as const,
      lines: [{ ...line, account: { id: 1, code: "11301", name: "سلف" } }],
    }
    expect(snapshotOf(draft).body.lines?.[0]).toMatchObject({ staff_advance: 5, credit: "10.00" })
  })

  it("test_R36_foreign_money_goes_in_its_currency_with_the_rate", () => {
    const dollars = { currency: "USD", rate: "570", cash: "7" }
    const line = { ...newLine(), foreign: "1,000" }
    // قبض: دائنه 21201 ويكتبه الخادم، فلا يُطلب حساب.
    const receipt = snapshotOf({ ...emptyDraft("RECEIPT"), ...dollars, lines: [line] })
    expect(receipt.errors).toEqual({})
    expect(receipt.body.fx_rate).toBe("570")
    expect(receipt.body.lines?.[0]).toMatchObject({ account: null, fc_amount: "1000.00" })
    expect(receipt.body.lines?.[0]).not.toHaveProperty("amount")
    // صرف: مبلغ بلا حساب لا يضيع بصمت.
    const payment = snapshotOf({ ...emptyDraft("PAYMENT"), ...dollars, lines: [line] })
    expect(payment.errors[`${line.key}.account`]).toBeTruthy()
    const sale = { ...line, account: account(11101) }
    const conversion = snapshotOf({ ...emptyDraft("FC_CONVERSION"), ...dollars, lines: [sale] })
    expect(conversion.errors).toEqual({})
    expect(conversion.body.payment_method).toBe("")
    const bad = snapshotOf({ ...emptyDraft("RECEIPT"), ...dollars, rate: "5.1234567" })
    expect(bad.errors.fx_rate).toBeTruthy()
    // السعر لا يُرسل مع حساب بالجنيه.
    expect(snapshotOf({ ...emptyDraft("RECEIPT"), rate: "570" }).body.fx_rate).toBeNull()
  })

  it("test_R41_a_bank_charge_carries_its_month_and_its_own_date", () => {
    const draft = {
      ...emptyDraft("BANK_CHARGE"),
      cash: "4",
      reconciliation: "12",
      date: "30/11/2031",
      lines: [{ ...newLine(), amount: "250" }],
    }
    const charges = { id: 8, code: "54208", name: "عمولات بنكية" }
    const { body, errors } = snapshotOf(withOnlyAccount(draft, charges))
    expect(errors).toEqual({})
    expect(body).toMatchObject({
      reconciliation: 12,
      effective_date: "2031-11-30",
      payment_method: "",
    })
    expect(body.lines?.[0]).toMatchObject({ account: 8, amount: "250.00" })
    expect(snapshotOf({ ...draft, type: "RECEIPT" }).body.reconciliation).toBeNull()
  })

  it("a custody issue is one line on the custodian's own account, for one purpose", () => {
    const holder = { id: 3, name: "أمين", payee: 8, account: account(11201) }
    const blank = { ...emptyDraft("CUSTODY_ISSUE"), ceiling: "5,000,000", replenishes: "9" }
    const typed = { ...blank, lines: [{ ...newLine(), amount: "100" }] }
    // مبلغ بلا أمين لا يضيع بصمت.
    expect(snapshotOf(typed).errors.custodian).toBeTruthy()
    const draft = { ...typed, ...withCustodian(typed, holder), replenishes: "9" }
    const { body, errors } = snapshotOf(draft)
    expect(errors).toEqual({})
    expect(body.lines).toHaveLength(1)
    expect(body.lines?.[0]).toMatchObject({ account: 11201, payee: 8, amount: "100.00" })
    expect(body).toMatchObject({ new_custody_ceiling: "5000000.00", replenishes: null })
    expect(snapshotOf({ ...draft, issueFor: "REPLENISH" }).body).toMatchObject({
      new_custody_ceiling: null,
      replenishes: 9,
      cash_returned: null,
    })
  })

  it("a settlement sends a cash account only with returned cash, and never a method", () => {
    const draft = {
      ...emptyDraft("CUSTODY_SETTLEMENT"),
      custodian: "3",
      cash: "7",
      method: "CASH" as const,
    }
    expect(snapshotOf(draft).body).toMatchObject({
      custodian: 3,
      cash_account: null,
      cash_returned: null,
      payment_method: "",
    })
    expect(snapshotOf({ ...draft, returned: "0" }).body.cash_account).toBeNull()
    expect(snapshotOf({ ...draft, returned: "250" }).body).toMatchObject({
      cash_account: 7,
      cash_returned: "250.00",
    })
    expect(snapshotOf({ ...draft, returned: "x" }).errors.cash_returned).toBeTruthy()
    expect(snapshotOf({ ...draft, type: "PAYMENT", returned: "250" }).body).toMatchObject({
      custodian: null,
      cash_returned: null,
    })
  })

  it("sends only what the voucher type accepts", () => {
    const filled = {
      ...emptyDraft("TRANSFER"),
      method: "CASH" as const,
      cash: "7",
      lateEntry: true,
      lines: [{ ...newLine(), account: account(1), amount: "10", debit: "99" }],
    }
    const transfer = snapshotOf(filled).body
    expect(transfer).toMatchObject({ payment_method: "", cash_account: 7, late_entry: false })
    const journal = snapshotOf({ ...filled, type: "JOURNAL", purpose: "WRITE_OFF" }).body
    expect(journal).toMatchObject({ cash_account: null, payment_method: "" })
    expect(journal.lines?.[0]).toMatchObject({ debit: "99.00", credit: null })
    expect(journal.lines?.[0]).not.toHaveProperty("amount")
  })
})

describe("مفتاح عدم التكرار (R69)", () => {
  afterEach(() => {
    vi.unstubAllGlobals()
    resetConnectionForTests()
  })

  function server(...replies: (() => Response | Promise<Response>)[]) {
    const keys: string[] = []
    vi.stubGlobal("document", { cookie: "csrftoken=x" })
    vi.stubGlobal(
      "fetch",
      async (_: string, init: { method: string; headers: Record<string, string> }) => {
        if (init.method === "GET") return new Response("{}", { status: 200 })
        keys.push(init.headers["Idempotency-Key"] ?? "")
        return replies.shift()!()
      }
    )
    return keys
  }
  const lost = () => Promise.reject(new TypeError("network"))
  const reply = (status: number, body: unknown) => () =>
    new Response(JSON.stringify(body), { status })

  it("test_R69_resend_after_a_lost_reply_carries_the_same_key", async () => {
    const keys = server(lost, reply(200, {}), reply(200, {}))
    await expect(voucherApi.approve(1, 1, "DEAN")).rejects.toBeInstanceOf(ConnectionLostError)
    await voucherApi.approve(1, 1, "DEAN")
    // وصل الرد: الإجراء التالي بمفتاح جديد.
    await voucherApi.approve(1, 1, "DEAN")
    expect(keys[1]).toBe(keys[0])
    expect(keys[2]).not.toBe(keys[1])
  })

  it("test_R69_second_station_of_the_same_signer_is_a_new_action", async () => {
    const keys = server(lost, reply(200, {}))
    await expect(voucherApi.approve(2, 1, "VICE_DEAN_1")).rejects.toThrow()
    await voucherApi.approve(2, 1, "VICE_DEAN_2")
    expect(keys[1]).not.toBe(keys[0])
  })

  it("test_R69_changed_body_or_refusal_takes_a_new_key", async () => {
    const keys = server(lost, reply(400, { code: "X", message: "رفض" }), reply(200, {}))
    await expect(voucherApi.pay(3, { version: 1 })).rejects.toThrow()
    await expect(voucherApi.pay(3, { version: 1, reference_no: "2" })).rejects.toBeInstanceOf(
      ApiError
    )
    await voucherApi.pay(3, { version: 1, reference_no: "2" })
    expect(new Set(keys).size).toBe(3)
  })
})

describe("مسودة تغيّرت من نافذة أخرى", () => {
  const side = (patch: Partial<ReturnType<typeof emptyDraft>>) => {
    const draft = { ...emptyDraft("PAYMENT"), ...patch }
    return { draft, shot: snapshotOf(draft) }
  }
  const row = (amount: string, id = 1) => ({ ...newLine(), account: account(id), amount })
  const names = {
    cash_accounts: [],
    payment_methods: [{ value: "CASH" as const, label: "نقداً" }],
    purposes: [],
  }

  it("test_R48_shows_each_changed_field_with_both_values", () => {
    const mine = side({ description: "قرطاسية", method: "CASH", lines: [row("1000")] })
    const theirs = side({ description: "قرطاسية المكتبة", lines: [row("9,000.00"), row("5", 2)] })
    const found = differencesOf(mine, theirs, names)
    expect(found.map((item) => [item.label, item.mine?.value, item.theirs?.value])).toEqual([
      ["البيان", "قرطاسية", "قرطاسية المكتبة"],
      ["الطريقة", "نقداً", undefined],
      ["السطر 1: المبلغ", "1000.00", "9000.00"],
      ["السطر 2: الحساب", undefined, "\u20662\u2069 حساب"],
      ["السطر 2: المبلغ", undefined, "5.00"],
    ])
  })

  it("does not call spacing, a formatted amount or an empty row a difference", () => {
    const mine = side({ description: " صيانة  مكيف ", lines: [row("1000"), newLine()] })
    const theirs = side({ description: "صيانة مكيف", lines: [row("1,000.00")] })
    expect(differencesOf(mine, theirs, names)).toEqual([])
  })

  it("names the attachments added and removed since this window last read the draft", () => {
    const file = (id: number, removed = false) => ({
      id,
      original_name: `${id}.pdf`,
      mime: "application/pdf",
      size: 1,
      removed,
    })
    const voucher = (files: ReturnType<typeof file>[]) => ({ attachments: files }) as Voucher
    const found = attachmentChanges(
      voucher([file(1), file(2)]),
      voucher([file(1), file(2, true), file(3)])
    )
    expect(found.added.map((item) => item.id)).toEqual([3])
    expect(found.removed.map((item) => item.id)).toEqual([2])
  })
})
