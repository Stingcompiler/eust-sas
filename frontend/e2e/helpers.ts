import AxeBuilder from "@axe-core/playwright"
import jsQR from "jsqr"
import { createHmac } from "node:crypto"
import { readFileSync } from "node:fs"
import { join } from "node:path"

import {
  expect,
  type Browser,
  type BrowserContext,
  type Locator,
  type Page,
} from "@playwright/test"

export const VIEWER = "e2e_viewer"
export const ADMIN = "e2e_admin"

export function password(): string {
  const value = process.env.E2E_PASSWORD
  if (!value) throw new Error("E2E_PASSWORD غير مضبوط: شغّل الاختبارات بأمر make e2e")
  return value
}

export async function login(page: Page, username = VIEWER): Promise<void> {
  await page.goto("/login/")
  await page.getByLabel("اسم المستخدم").fill(username)
  await page.getByLabel("كلمة المرور").fill(password())
  await page.getByRole("button", { name: "دخول" }).click()
  await expect(page.getByRole("navigation", { name: "القائمة الرئيسية" })).toBeVisible()
}

/** قيمة رمز من design/tokens.css في الوضع الفاتح. */
export function lightToken(name: string): string {
  const css = readFileSync(join(import.meta.dirname, "..", "..", "design", "tokens.css"), "utf8")
  const block = css.slice(css.indexOf(":root {"), css.indexOf("}", css.indexOf(":root {")))
  const match = new RegExp(`${name}:\\s*([^;]+);`).exec(block)
  if (!match?.[1]) throw new Error(name)
  return match[1].trim()
}

/** أصغر حجم خط محسوب لكل عنصر فيه نص ظاهر. */
export async function minFontSize(page: Page): Promise<{ size: number; sample: string }> {
  return page.evaluate(() => {
    let size = Number.POSITIVE_INFINITY
    let sample = ""
    const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT)
    for (let node = walker.nextNode(); node; node = walker.nextNode()) {
      const text = node.textContent?.trim()
      const element = node.parentElement
      if (!text || !element) continue
      const style = getComputedStyle(element)
      const rect = element.getBoundingClientRect()
      if (style.visibility === "hidden" || style.display === "none" || rect.width === 0) continue
      if (element.closest(".sr-only")) continue
      const value = Number.parseFloat(style.fontSize)
      if (value < size) {
        size = value
        sample = text.slice(0, 40)
      }
    }
    return { size, sample }
  })
}

/** رمز TOTP من المفتاح (RFC 6238) لاختبار إعداد التحقق بخطوتين. */
export function totp(secretBase32: string, at = Date.now()): string {
  const alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567"
  let bits = ""
  for (const char of secretBase32.replace(/=+$/, "").toUpperCase()) {
    bits += alphabet.indexOf(char).toString(2).padStart(5, "0")
  }
  const bytes = Buffer.from(bits.match(/.{8}/g)!.map((byte) => Number.parseInt(byte, 2)))
  const counter = Buffer.alloc(8)
  counter.writeBigUInt64BE(BigInt(Math.floor(at / 1000 / 30)))
  const digest = createHmac("sha1", bytes).update(counter).digest()
  const offset = digest[digest.length - 1]! & 0xf
  const code = (digest.readUInt32BE(offset) & 0x7fffffff) % 1_000_000
  return code.toString().padStart(6, "0")
}

/** يقرأ رمز QR من صورته على الشاشة كما تقرؤه كاميرا الهاتف. */
export async function scanQr(target: Locator): Promise<string> {
  await target.scrollIntoViewIfNeeded()
  const image = (await target.screenshot()).toString("base64")
  const reader = await target.page().context().newPage()
  const { data, width, height } = await reader.evaluate(async (base64) => {
    const bytes = Uint8Array.from(atob(base64), (char) => char.charCodeAt(0))
    const bitmap = await createImageBitmap(new Blob([bytes], { type: "image/png" }))
    const canvas = new OffscreenCanvas(bitmap.width, bitmap.height)
    const drawing = canvas.getContext("2d")!
    drawing.drawImage(bitmap, 0, 0)
    const pixels = drawing.getImageData(0, 0, bitmap.width, bitmap.height)
    return { data: Array.from(pixels.data), width: bitmap.width, height: bitmap.height }
  }, image)
  await reader.close()
  // الرمز المعكوس يُرفض هنا: ليست كل التطبيقات تقرؤه.
  const found = jsQR(Uint8ClampedArray.from(data), width, height, {
    inversionAttempts: "dontInvert",
  })
  if (!found) throw new Error("لم يُقرأ رمز QR")
  return found.data
}

function totpFromKey(key: Buffer, at = Date.now()): string {
  const counter = Buffer.alloc(8)
  counter.writeBigUInt64BE(BigInt(Math.floor(at / 1000 / 30)))
  const digest = createHmac("sha1", key).update(counter).digest()
  const offset = digest[digest.length - 1]! & 0xf
  const code = (digest.readUInt32BE(offset) & 0x7fffffff) % 1_000_000
  return code.toString().padStart(6, "0")
}

/** رمز التحقق للحسابات التي جُهّز جهازها بمفتاح هذا التشغيل. */
export function seededTotp(at = Date.now()): string {
  const key = process.env.E2E_TOTP_KEY
  if (!key) throw new Error("E2E_TOTP_KEY غير مضبوط")
  return totpFromKey(Buffer.from(key, "hex"), at)
}

/**
 * ينتظر نافذة رمز جديدة إن أوشكت الحالية أن تنتهي. رمز يصل بعد نافذته يُقبل، لكن الخادم يحفظ أن ساعة
 * صاحبه متأخرة، فيرفض بعده رمز النافذة التالية الذي تستعمله اختبارات الدخول الثاني.
 */
export async function totpWindow(): Promise<void> {
  const left = 30_000 - (Date.now() % 30_000)
  if (left < 5_000) await new Promise((done) => setTimeout(done, left + 100))
}

const sessions = new Map<string, Awaited<ReturnType<BrowserContext["storageState"]>>>()

/**
 * سياق متصفح بدخول مكتمل لحساب بتحقق بخطوتين. يدخل من الشاشة مرة واحدة لكل حساب ثم يعيد جلسته:
 * الخادم يرفض استعمال رمز التحقق نفسه مرتين، والاختبارات تدخل بالحساب نفسه مراراً في الدقيقة.
 */
export async function sessionFor(browser: Browser, username: string): Promise<BrowserContext> {
  const saved = sessions.get(username)
  if (saved) return browser.newContext({ storageState: saved })
  const context = await browser.newContext()
  const page = await context.newPage()
  await page.goto("/login/")
  await page.getByLabel("اسم المستخدم").fill(username)
  await page.getByLabel("كلمة المرور").fill(password())
  await page.getByRole("button", { name: "دخول" }).click()
  await totpWindow()
  await page.getByLabel("رمز التحقق").fill(seededTotp())
  await page.getByRole("button", { name: /تحقق|دخول/ }).click()
  await expect(page.getByRole("navigation", { name: "القائمة الرئيسية" })).toBeVisible()
  sessions.set(username, await context.storageState())
  await page.close()
  return context
}

/** ملف PDF صغير لحقول الإرفاق. */
export const PDF_FILE = {
  name: "board-decision.pdf",
  mimeType: "application/pdf",
  buffer: Buffer.from("%PDF-1.4\n% e2e board decision\n"),
}

/** مسارات متوازية تصوّر الشاشة نفسها ببيانات مختلفة: لكل مسار مجلده. */
const SHOTS =
  process.env.E2E_SHOTS === "lane" ? `test-results/${process.env.E2E_LANE}` : "test-results"

/** ما يصل إليه من يعمل بلوحة المفاتيح أو بقارئ الشاشة: صف يُفتح فيه زر أو رابط، وأزرار الجدول بأسماء مختلفة. */
async function reviewControls(page: Page, name: string): Promise<void> {
  const { closed, repeated } = await page.evaluate(() => {
    // زر فتح الصف اسمه محتوى خليته، وقد يتكرر: عقدان لمستأجر واحد.
    const repeatedIn = (table: Element) => {
      const names = [...table.querySelectorAll<HTMLElement>("button:not([aria-pressed])")]
        .filter((el) => el.checkVisibility())
        .map((el) => el.getAttribute("aria-label") ?? el.innerText.trim())
      return names.filter((label, index) => names.indexOf(label) !== index)
    }
    return {
      closed: [...document.querySelectorAll("main tr[aria-selected]")]
        .filter((row) => !row.querySelector("button, a[href]"))
        .map((row) => row.textContent),
      repeated: [...document.querySelectorAll("main table")].flatMap(repeatedIn),
    }
  })
  expect(closed, `${name}: صف لا يُفتح إلا بالفأرة`).toEqual([])
  expect(repeated, `${name}: أزرار باسم واحد في جدول`).toEqual([])
}

/** R67: الصفحة لا تتسع عن الشاشة على الهاتف، ولا عند تكبير 400% (320). ما يتسع يُمرَّر داخل وعائه. */
async function reviewNarrow(page: Page, name: string): Promise<void> {
  const overflow = () =>
    page.evaluate(() => {
      const root = document.documentElement
      if (root.scrollWidth <= root.clientWidth) return []
      return [...document.querySelectorAll("body *")]
        .filter((el) => el.getBoundingClientRect().left < -1)
        .filter((el) => !el.parentElement?.closest(".overflow-x-auto"))
        .map((el) => `${el.tagName}.${el.className}: ${el.textContent?.slice(0, 60)}`)
        .concat(`أعرض بـ ${root.scrollWidth - root.clientWidth}`)
    })
  for (const width of [375, 320]) {
    await page.setViewportSize({ width, height: 812 })
    // إعادة الرسم بعد تغيير المقاس تأخذ إطاراً أو أكثر. ما بقي بعد ثانيتين خطأ.
    await expect
      .poll(overflow, { message: `${name}: تمرير أفقي بعرض ${width}`, timeout: 2000 })
      .toEqual([])
  }
}

/** R66 و R67: لا نص دون 14، ولا مخالفة axe، ولقطة للمراجعة البصرية، بالوضعين. */
export async function review(page: Page, name: string): Promise<void> {
  const viewport = page.viewportSize() ?? { width: 1440, height: 900 }
  await expect(page.locator("main [aria-busy=true]")).toHaveCount(0)
  await reviewControls(page, name)
  await reviewNarrow(page, name)
  await page.setViewportSize(viewport)
  for (const mode of ["light", "dark"] as const) {
    await page.evaluate((m) => document.documentElement.setAttribute("data-theme", m), mode)
    await expect(page.locator("main [aria-busy=true]")).toHaveCount(0)
    // حركة عنصر ظهر للتو لا تُسجَّل قبل رسم إطاره.
    await page.evaluate(async () => {
      await new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done)))
      // المتصفح يوقف حركة ما داخل قسم مطوي، فلا تنتهي أبداً.
      const visible = document
        .getAnimations()
        .filter((a) => (a.effect as KeyframeEffect | null)?.target?.checkVisibility())
      await Promise.allSettled(visible.map((a) => a.finished))
    })
    const { size, sample } = await minFontSize(page)
    expect(size, `${name}: أصغر نص: ${sample}`).toBeGreaterThanOrEqual(14)
    // مبلغ بعشرات المليارات وبكسوره يبقى داخل مربعه، وبأعرض وزن يختاره المستخدم أيضاً (السؤال 265).
    for (const weight of [null, "heavy"]) {
      const { spilled, wide } = await page.evaluate((value) => {
        const root = document.documentElement
        const before = root.dataset.weight
        if (value) root.dataset.weight = value
        const tiles = [...document.querySelectorAll("main dl > div")]
        const result = {
          spilled: tiles
            .filter((el) => el.scrollWidth > el.clientWidth)
            .map((el) => el.textContent),
          wide: root.scrollWidth - root.clientWidth,
        }
        if (before) root.dataset.weight = before
        else delete root.dataset.weight
        return result
      }, weight)
      expect(spilled, `${name} ${weight ?? ""}: ما خرج من مربعه`).toEqual([])
      expect(wide, `${name} ${weight ?? ""}: تمرير أفقي في الصفحة`).toBeLessThanOrEqual(0)
    }
    const result = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa"]).analyze()
    expect(
      result.violations.map(
        (v) => `${name} ${mode} ${v.id}: ${v.nodes.map((n) => n.target.join(" ")).join(", ")}`
      )
    ).toEqual([])
    const height = await page.evaluate(() => document.documentElement.scrollHeight)
    await page.setViewportSize({ width: 1440, height: Math.max(900, height) })
    await page.screenshot({ path: `${SHOTS}/${name}-${mode}.png` })
    await page.setViewportSize(viewport)
  }
  await page.evaluate(() => document.documentElement.setAttribute("data-theme", "light"))
}

/**
 * صفحة ليست في قائمة المستخدم فُتحت بعنوانها (السؤال 290): الشاشة تقول "لا صلاحية"، والخادم يرفض
 * مسار بياناتها نفسه، فلا تكون الشاشة وحدها هي الحماية.
 */
export async function expectNoAccess(page: Page, path: string, data: string): Promise<void> {
  await page.goto(path)
  await expect(page.getByRole("heading", { level: 1 }), path).toHaveText("لا صلاحية لهذه الصفحة")
  expect((await page.request.get(data)).status(), data).toBe(403)
}
