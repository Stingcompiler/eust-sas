import { describe, expect, it } from "vitest"

import type { Reconciliation, ReconciliationLine } from "@/api/banking"
import {
  editDifferences,
  editOf,
  editOnto,
  readBalance,
} from "@/features/banking/reconciliation-edit"

const line = (id: number, cleared = false) =>
  ({
    id,
    cleared,
    description: `سطر ${id}`,
    entry_number: id,
    entry_year: 2031,
  }) as ReconciliationLine
const file = (id: number) => ({ id, original_name: `${id}.pdf`, mime: "application/pdf", size: 1 })
const rec = (patch: Partial<Reconciliation> = {}) =>
  ({
    version: 1,
    statement_balance: "100.00",
    statement_file: file(1),
    lines: [line(1), line(2, true)],
    ...patch,
  }) as Reconciliation
const keys = (...args: Parameters<typeof editDifferences>) =>
  editDifferences(...args).map((row) => row.key)

describe("تعديل مطابقة تغيّرت في الخادم", () => {
  it("test_R41_an_overdrawn_statement_keeps_its_sign", () => {
    expect(readBalance("-1,250.5")).toEqual({ value: "-1250.50", bad: false })
    expect(readBalance(" ")).toEqual({ value: null, bad: false })
    expect(readBalance("abc")).toEqual({ value: null, bad: true })
  })

  it("test_R41_a_save_that_landed_leaves_no_difference", () => {
    const edit = { ...editOf(rec()), balance: "200", cleared: new Set([1]) }
    const now = rec({ version: 2, statement_balance: "200.00", lines: [line(1, true), line(2)] })
    expect(editDifferences(edit, now)).toEqual([])
  })

  it("test_R41_typed_marks_survive_and_an_unseen_line_keeps_the_server_mark", () => {
    const edit = { ...editOf(rec()), balance: "200", cleared: new Set([1]) }
    const now = rec({ version: 2, lines: [line(1), line(2, true), line(3, true), line(4)] })
    expect(keys(edit, now)).toEqual(["balance", "line-1", "line-2", "line-3", "line-4"])
    const kept = editOnto(edit, now)
    expect(kept.base.version).toBe(2)
    expect(kept.balance).toBe("200")
    expect([...kept.cleared]).toEqual([1, 3])
  })

  it("test_R41_a_line_that_left_the_reconciliation_is_shown_and_not_sent", () => {
    const now = rec({ version: 2, lines: [line(1)] })
    expect(keys(editOf(rec()), now)).toEqual(["line-2"])
    expect([...editOnto(editOf(rec()), now).cleared]).toEqual([])
  })

  it("test_R41_a_statement_file_not_replaced_here_follows_the_server", () => {
    const now = rec({ version: 2, statement_file: file(2) })
    const untouched = editOf(rec())
    expect(keys(untouched, now)).toEqual(["file"])
    expect(editOnto(untouched, now).file?.id).toBe(2)
    expect(editOnto({ ...untouched, file: null }, now).file?.id).toBe(2)
    expect(editOnto({ ...untouched, file: file(3) }, now).file?.id).toBe(3)
    expect(keys({ ...untouched, file: null }, rec({ version: 2 }))).toEqual([])
  })
})
