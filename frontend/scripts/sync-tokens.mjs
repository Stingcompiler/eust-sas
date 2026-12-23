// ينسخ design/tokens.css إلى src/styles/tokens.css (TOOLING 3.2). المصدر الوحيد هو ملف design/.
// مع --check يفشل إن اختلفت النسخة عن المصدر.
import { readFileSync, writeFileSync, existsSync } from "node:fs"
import { dirname, resolve } from "node:path"
import { fileURLToPath } from "node:url"

const here = dirname(fileURLToPath(import.meta.url))
const source = resolve(here, "../../design/tokens.css")
const target = resolve(here, "../src/styles/tokens.css")
const header = "/* نسخة مولَّدة من design/tokens.css بأمر scripts/sync-tokens.mjs. لا تعدّلها هنا. */\n"
const wanted = header + readFileSync(source, "utf8")

if (process.argv.includes("--check")) {
  if (!existsSync(target) || readFileSync(target, "utf8") !== wanted) {
    console.error("src/styles/tokens.css لا يطابق design/tokens.css. شغّل: node scripts/sync-tokens.mjs")
    process.exit(1)
  }
} else {
  writeFileSync(target, wanted)
}
