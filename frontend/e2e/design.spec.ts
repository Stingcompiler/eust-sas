/**
 * المقاسات والحركة والأرقام في الهيكل (TOOLING 3.4، DESIGN_SYSTEM 3، 4، 9).
 */
import { expect, test } from "@playwright/test"

import { login } from "./helpers"

for (const mode of ["light", "dark"] as const) {
  test(`shell computed sizes follow tokens (${mode})`, async ({ page }) => {
    await page.emulateMedia({ colorScheme: mode })
    await login(page)
    const sizes = await page.evaluate(() => {
      const box = (selector: string) => document.querySelector(selector)!.getBoundingClientRect()
      const style = (selector: string) => getComputedStyle(document.querySelector(selector)!)
      return {
        sidebar: box('nav[aria-label="القائمة الرئيسية"]').width,
        topbar: box("main")!.top,
        navItem: box('nav[aria-label="القائمة الرئيسية"] a').height,
        title: style("h1").fontSize,
        titleFont: style("h1").fontFamily,
        body: style("body").fontSize,
        numeric: style("html").fontVariantNumeric,
      }
    })
    expect(sizes.sidebar).toBe(248)
    expect(sizes.topbar).toBe(60)
    expect(sizes.navItem).toBe(40)
    expect(sizes.title).toBe("24px")
    expect(sizes.titleFont).toContain("Noto Kufi Arabic")
    expect(sizes.body).toBe("15px")
    expect(sizes.numeric).toContain("tabular-nums")
  })
}

test("test_R67_reduced_motion_leaves_no_running_animation", async ({ page }) => {
  await page.emulateMedia({ reducedMotion: "reduce" })
  await login(page)
  const running = await page.evaluate(
    () => document.getAnimations().filter((a) => a.playState === "running").length
  )
  expect(running).toBe(0)
})

test("test_R65_ar_SD_browser_shows_latin_digits", async ({ page }) => {
  await login(page)
  const text = await page.locator("main").innerText()
  expect(text).not.toMatch(/[\u0660-\u0669\u06F0-\u06F9]/)
  expect(text).toMatch(/\d{2}\/\d{2}\/\d{4}/)
})

test("test_R65_code_keeps_order_inside_arabic_sentence", async ({ page }) => {
  await page.goto("/login/")
  // عنصر في الصفحة الحقيقية بالصنف نفسه الذي يُخرجه مكوّن Code.
  const box = await page.evaluate(() => {
    const p = document.createElement("p")
    p.innerHTML =
      'البند <span class="bidi-isolate">2-17</span> والمبلغ <span class="bidi-isolate">-800,000.00</span> تجاوز'
    document.querySelector("main")!.append(p)
    const spans = [...p.querySelectorAll("span")]
    return spans.map((span) => {
      const range = document.createRange()
      range.selectNodeContents(span.firstChild!)
      const rects = [...range.getClientRects()]
      return {
        text: span.textContent,
        direction: getComputedStyle(span).direction,
        pieces: rects.length,
      }
    })
  })
  for (const item of box) {
    expect(item.direction).toBe("ltr")
    expect(item.pieces).toBe(1)
  }
  const first = page.locator("main p span").first()
  const charX = await first.evaluate((span) => {
    const node = span.firstChild!
    const at = (i: number) => {
      const r = document.createRange()
      r.setStart(node, i)
      r.setEnd(node, i + 1)
      return r.getBoundingClientRect().x
    }
    return { two: at(0), seven: at(3) }
  })
  // "2" يسبق "17" بصرياً من اليسار إلى اليمين.
  expect(charX.two).toBeLessThan(charX.seven)
})
