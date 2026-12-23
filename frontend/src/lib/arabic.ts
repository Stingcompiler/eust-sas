/** تطبيع الحروف العربية للتصفية على الشاشة، بقاعدة الخادم نفسها (core/text.py). */
export function normalizeArabic(value: string): string {
  return value
    .replace(/[\u064b-\u065f\u0670\u0640]/g, "")
    .replace(/[أإآٱ]/g, "ا")
    .replace(/ة/g, "ه")
    .replace(/ى/g, "ي")
    .toLowerCase()
    .replace(/\s+/g, " ")
    .trim()
}

/** كل كلمة في البحث تظهر في النص. */
export function matchesSearch(text: string, search: string): boolean {
  const haystack = normalizeArabic(text)
  return normalizeArabic(search)
    .split(" ")
    .every((word) => haystack.includes(word))
}
