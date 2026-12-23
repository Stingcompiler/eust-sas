/**
 * قراءة رموز tokens.css وقت البناء (للخادم فقط: ملف التعريف ولون شريط النافذة).
 * القيم لا تُكتب بيد في الكود (ARCHITECTURE 12.2).
 */
import { readFileSync } from "node:fs"
import { join } from "node:path"

let cache: string | null = null

function tokensSource(): string {
  cache ??= readFileSync(join(process.cwd(), "src/styles/tokens.css"), "utf8")
  return cache
}

/** قيمة رمز في كتلة :root الأولى (الوضع الفاتح). */
export function lightToken(name: string): string {
  const source = tokensSource()
  const start = source.indexOf(":root {")
  const end = source.indexOf("}", start)
  const block = source.slice(start, end)
  const match = new RegExp(`${name}:\\s*([^;]+);`).exec(block)
  if (!match?.[1]) throw new Error(`الرمز ${name} غير موجود في tokens.css`)
  return match[1].trim()
}
