import { readdirSync, readFileSync } from "node:fs"
import { join } from "node:path"
import { describe, expect, it } from "vitest"

import { canOpenPage, PAGE_KEYS, type NavKeys } from "@/lib/page-access"

const APP = join(import.meta.dirname, "../src/app/(app)")
const NAV = join(import.meta.dirname, "../../backend/core/nav.py")

const pages = readdirSync(APP, { recursive: true, encoding: "utf8" })
  .filter((file) => file.endsWith("page.tsx"))
  .map((file) => `/${file.replace(/page\.tsx$/, "")}`)
  .sort()

/** بنود القائمة كما كُتبت في الخادم: (المفتاح، الاسم، المسار، …). */
const items = [
  ...readFileSync(NAV, "utf8").matchAll(/\(\s*"([a-z-]+)",\s*"[^"]+",\s*"(\/[a-z/-]*)"/g),
].map(([, key, href]) => ({ key: key ?? "", href: href ?? "" }))

const nav = (...keys: string[]): NavKeys => [{ items: keys.map((key) => ({ key })) }]

describe("من يفتح الصفحة بعنوانها (السؤال 290)", () => {
  it("test_every_page_is_listed_and_no_other", () => {
    expect(pages.length).toBeGreaterThan(50)
    expect(Object.keys(PAGE_KEYS).sort()).toEqual(pages)
  })

  it("test_every_menu_item_opens_its_own_page", () => {
    expect(items.length).toBeGreaterThan(35)
    const known = new Set(items.map((item) => item.key))
    for (const { key, href } of items) {
      const keys = PAGE_KEYS[href]
      expect(keys === null || keys?.[0] === key, `${key} ${href}`).toBe(true)
      expect(canOpenPage(nav(key), href), href).toBe(true)
    }
    for (const keys of Object.values(PAGE_KEYS))
      for (const key of keys ?? []) expect(known, key).toContain(key)
  })

  it("test_a_page_outside_the_menu_does_not_open", () => {
    expect(canOpenPage(nav("dashboard", "accounts"), "/admin/users/")).toBe(false)
    expect(canOpenPage(nav("payroll"), "/payroll/records/")).toBe(false)
    expect(canOpenPage(nav("payroll"), "/payroll/records")).toBe(false)
    expect(canOpenPage(nav("payroll"), "/payroll/view/")).toBe(true)
    expect(canOpenPage(nav("payroll"), "/vouchers/view/")).toBe(true)
    expect(canOpenPage(nav("payroll"), "/vouchers/")).toBe(false)
    expect(canOpenPage(nav(), "/account/")).toBe(true)
  })
})
