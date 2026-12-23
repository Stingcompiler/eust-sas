/**
 * المنفذ الوحيد إلى تخزين المتصفح (R68، ARCHITECTURE 12.1).
 * المسموح مفتاح تفضيل العرض وحده. لا رد من الخادم، ولا اسم مستخدم، ولا مسودة.
 */

export const THEME_KEY = "ui-theme"

const ALLOWED_KEYS = new Set<string>([THEME_KEY])

function assertAllowed(key: string): void {
  if (!ALLOWED_KEYS.has(key)) throw new Error(`مفتاح تخزين غير مسموح: ${key}`)
}

export function readPreference(key: typeof THEME_KEY): string | null {
  assertAllowed(key)
  try {
    return window.localStorage.getItem(key)
  } catch {
    return null
  }
}

export function writePreference(key: typeof THEME_KEY, value: string): void {
  assertAllowed(key)
  try {
    window.localStorage.setItem(key, value)
  } catch {
    // التخزين معطَّل في المتصفح: الوضع يتبع الحساب عند الدخول التالي.
  }
}

/** لتحقق الاختبارات من أن التخزين لا يحوي إلا المسموح. */
export const allowedStorageKeys: ReadonlySet<string> = ALLOWED_KEYS
