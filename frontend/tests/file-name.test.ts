import { describe, expect, it } from "vitest"

import { fileNameParts } from "@/lib/arabic"

const ltr = (name: string) =>
  fileNameParts(name)
    .filter((part) => part.ltr)
    .map((part) => part.text)

describe("اسم الملف في سطر عربي", () => {
  it("test_R65_file_name_keeps_its_year_and_extension_together", () => {
    expect(ltr("مصروفات 2025.xlsx")).toEqual(["2025.xlsx"])
    expect(ltr("كشف-2025 (1).pdf")).toEqual(["2025 (1).pdf"])
    expect(ltr("مصروفات.xlsx")).toEqual(["xlsx"])
    expect(ltr("board decision 2.pdf")).toEqual(["board decision 2.pdf"])
    expect(ltr("محضر")).toEqual([])
  })

  it("لا حرف يسقط من الاسم", () => {
    for (const name of ["مصروفات 2025.xlsx", " (2) scan_01 قرار 7.pdf ", "أ1ب2.c", ""]) {
      expect(
        fileNameParts(name)
          .map((part) => part.text)
          .join("")
      ).toBe(name)
    }
  })
})
