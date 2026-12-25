import { describe, expect, it } from "vitest"

import { readFilters, writeFilters } from "@/features/vouchers/list-filters"
import { parseDate, slashDate } from "@/lib/format"
import {
  loginHref,
  nextPage,
  noteSessionRenewed,
  noteSigningOut,
  noteUnauthenticated,
  sessionExpired,
} from "@/lib/session"

const ORIGIN = "https://finance.example"

describe("العودة إلى الصفحة بعد الدخول", () => {
  it("returns to the page that was asked for, with its query", () => {
    const page = "/vouchers/view/?id=5"
    expect(nextPage(new URL(loginHref(page), ORIGIN).search, ORIGIN)).toBe(page)
    expect(loginHref("/")).toBe("/login/")
    expect(nextPage("", ORIGIN)).toBe("/")
  })

  it("never leaves this site, and never opens the login page or a file", () => {
    for (const next of [
      "https://evil.example/",
      "//evil.example/",
      "/\\evil.example/",
      "/\t/evil.example/",
      "javascript:alert(1)",
      "vouchers/",
      "/login/",
      "/login",
      "/api/auth/logout/",
      "/files/1",
    ]) {
      expect(nextPage(`?next=${encodeURIComponent(next)}`, ORIGIN), next).toBe("/")
    }
  })
})

describe("الخروج باختيار المستخدم", () => {
  it("is not an expired session, even when a background request is refused meanwhile", () => {
    noteUnauthenticated()
    expect(sessionExpired()).toBe(true)
    noteSessionRenewed()
    noteSigningOut()
    noteUnauthenticated()
    expect(sessionExpired()).toBe(false)
  })
})

describe("التاريخ من لوحة أرقام بلا شرطة (R14)", () => {
  /** كما يصل الحقل: حرفاً بعد حرف. */
  const type = (keys: string) => [...keys].reduce((text, key) => slashDate(text + key), "")

  it("adds the slashes while digits are typed", () => {
    expect(type("24122026")).toBe("24/12/2026")
    expect(parseDate(type("01022026"))).toBe("2026-02-01")
  })

  it("keeps slashes typed by hand, one-digit days, and pasted dates", () => {
    expect(type("24/12/2026")).toBe("24/12/2026")
    expect(type("1/2/2026")).toBe("1/2/2026")
    expect(slashDate("24122026")).toBe("24/12/2026")
    expect(slashDate("2026-12-24")).toBe("2026-12-24")
  })
})

describe("مرشّحات السندات في الرابط", () => {
  const known = { types: ["PAYMENT"], statuses: ["PAID"] }

  it("come back as they were typed", () => {
    const filters = {
      search: "قرطاسية & ورق",
      type: "PAYMENT",
      status: "PAID",
      mine: true,
      from: "01/02/2026",
      to: "",
    }
    expect(readFilters(writeFilters(filters), known)).toEqual(filters)
  })

  it("ignore what the list does not know, and unfinished dates", () => {
    const empty = { search: "", type: "", status: "", mine: false, from: "", to: "" }
    expect(readFilters("type=X&status=Y&from=2026-13-40&to=abc&mine=2", known)).toEqual(empty)
    expect(writeFilters({ ...empty, from: "01/02" })).toBe("")
  })
})
