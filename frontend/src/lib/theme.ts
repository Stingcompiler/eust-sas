/**
 * الوضع الفاتح والداكن (D50، DESIGN_SYSTEM 10).
 *
 * - الجذر يحمل data-theme بقيمة light أو dark، وهي تبدّل قيم الرموز.
 * - الاختيار يُحفظ في الحساب (User.ui_theme)، ونسخة منه في مفتاح التخزين الوحيد المسموح
 *   ليُطبَّق قبل الرسم في شاشة الدخول وقبل وصول رد الخادم.
 * - SYSTEM يتبع إعداد الجهاز.
 * - لون شريط النافذة (theme-color) قيمة --bg للوضع الفعلي (DESIGN_SYSTEM 16.2).
 */
import type { UiTheme } from "@/api/auth"
import { readPreference, THEME_KEY, writePreference } from "@/lib/storage"

export type ResolvedTheme = "light" | "dark"

const listeners = new Set<() => void>()

export function subscribeTheme(listener: () => void): () => void {
  listeners.add(listener)
  return () => listeners.delete(listener)
}

function systemTheme(): ResolvedTheme {
  return window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light"
}

export function storedTheme(): UiTheme {
  const value = readPreference(THEME_KEY)
  return value === "LIGHT" || value === "DARK" ? value : "SYSTEM"
}

export function resolveTheme(preference: UiTheme): ResolvedTheme {
  if (preference === "LIGHT") return "light"
  if (preference === "DARK") return "dark"
  return systemTheme()
}

export function currentTheme(): ResolvedTheme {
  return document.documentElement.dataset.theme === "dark" ? "dark" : "light"
}

function syncThemeColor(): void {
  const meta = document.querySelector('meta[name="theme-color"]')
  const bg = getComputedStyle(document.documentElement).getPropertyValue("--bg").trim()
  if (meta && bg) meta.setAttribute("content", bg)
}

export function applyTheme(preference: UiTheme): ResolvedTheme {
  const resolved = resolveTheme(preference)
  const root = document.documentElement
  root.dataset.theme = resolved
  writePreference(THEME_KEY, preference)
  syncThemeColor()
  for (const listener of listeners) listener()
  return resolved
}
