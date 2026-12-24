/**
 * اسم ملف بمقاطعه. الامتداد والأرقام اللاتينية مقطع يُقرأ من اليسار: في سطر عربي بلا عزل يظهر
 * "مصروفات 2025.xlsx" وامتداده قبل سنته.
 */
export function fileNameParts(name: string): { text: string; ltr: boolean }[] {
  return name
    .split(/(\(?[0-9A-Za-z](?:[^\u0600-\u06ff]*[0-9A-Za-z)])?)/)
    .map((text, index) => ({ text, ltr: index % 2 === 1 }))
    .filter((part) => part.text !== "")
}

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
