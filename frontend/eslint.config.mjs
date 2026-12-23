import { defineConfig, globalIgnores } from "eslint/config"
import nextVitals from "eslint-config-next/core-web-vitals"
import nextTs from "eslint-config-next/typescript"

import local from "./eslint-rules/index.mjs"

const localRules = {
  "local/tokens-only-classes": "error",
  "local/no-direct-color": "error",
  "local/no-number-parsing": "error",
  "local/format-in-one-place": "error",
  "local/storage-in-one-place": "error",
  "local/mutation-in-api": "error",
}

export default defineConfig([
  ...nextVitals,
  ...nextTs,
  {
    files: ["src/**/*.{ts,tsx}", "lint-fixtures/**/*.{ts,tsx}"],
    plugins: { local },
    rules: localRules,
  },
  globalIgnores([
    ".next/**",
    "out/**",
    "build/**",
    "next-env.d.ts",
    "src/api/schema.d.ts",
    "test-results/**",
    "playwright-report/**",
    // ملفات تحمل مخالفات عمداً، يفحصها اختبار القواعد وحده (tests/lint-rules.test.ts).
    "lint-fixtures/**",
  ]),
])
