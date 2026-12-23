import { ESLint } from "eslint"
import { describe, expect, it } from "vitest"

async function lintFile(path: string) {
  const eslint = new ESLint({ ignore: false })
  const [result] = await eslint.lintFiles([path])
  return (result?.messages ?? []).map((message) => message.ruleId)
}

describe("قواعد الفحص الخاصة", () => {
  it("test_R66_arbitrary_class_and_direct_color_fail_lint", async () => {
    const rules = await lintFile("lint-fixtures/violations.tsx")
    expect(
      rules.filter((rule) => rule === "local/tokens-only-classes").length
    ).toBeGreaterThanOrEqual(4)
    expect(rules).toContain("local/no-direct-color")
  })

  it("test_R64_number_parsing_outside_format_fails_lint", async () => {
    const rules = await lintFile("lint-fixtures/violations.tsx")
    expect(
      rules.filter((rule) => rule === "local/no-number-parsing").length
    ).toBeGreaterThanOrEqual(3)
    expect(rules).toContain("local/format-in-one-place")
  })

  it("test_R68_storage_outside_storage_module_fails_lint", async () => {
    const rules = await lintFile("lint-fixtures/violations.tsx")
    expect(rules).toContain("local/storage-in-one-place")
  })

  it("test_R69_use_mutation_outside_api_fails_lint", async () => {
    const rules = await lintFile("lint-fixtures/violations.tsx")
    expect(rules).toContain("local/mutation-in-api")
  })

  it("source tree passes the custom rules", async () => {
    const eslint = new ESLint()
    const results = await eslint.lintFiles(["src"])
    const errors = results.flatMap((result) =>
      result.messages.filter((m) => m.severity === 2).map((m) => `${result.filePath}: ${m.ruleId}`)
    )
    expect(errors).toEqual([])
  })
})
