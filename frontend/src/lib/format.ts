/**
 * تنسيق المبلغ والتاريخ والنسبة في مكان واحد (D49، R65).
 * الأرقام لاتينية أياً كانت لغة المتصفح: نظام الترقيم مثبَّت `latn`.
 * لا عملية حسابية على مبلغ (R64): المبلغ نص من الخادم يُنسَّق كما هو.
 */

/** مبلغ من الخادم: نص بخانتين عشريتين. موسوم فلا يُخلط بنص عادي ولا يُحسب عليه. */
export type Money = string & { readonly __brand: "Money" }

/** تاريخ من الخادم بصيغة ISO (YYYY-MM-DD). */
export type IsoDate = string & { readonly __brand: "IsoDate" }

const MONEY_PATTERN = /^-?\d+(\.\d{1,6})?$/

export function asMoney(value: string): Money {
  if (!MONEY_PATTERN.test(value)) throw new Error(`مبلغ غير صالح: ${value}`)
  return value as Money
}

function groupThousands(digits: string): string {
  return digits.replace(/\B(?=(\d{3})+(?!\d))/g, ",")
}

/**
 * يعرض المبلغ بفاصل آلاف وخانتين عشريتين: `500,000.00`، والسالب `-800,000.00`.
 * يعمل على النص نفسه، فلا تقريب عائم ولا اعتماد على إعداد المتصفح.
 */
export function formatMoney(value: Money, options: { decimals?: boolean } = {}): string {
  const negative = value.startsWith("-")
  const [whole = "0", fraction = ""] = (negative ? value.slice(1) : value).split(".")
  const cents = (fraction + "00").slice(0, 2)
  const body = groupThousands(whole.replace(/^0+(?=\d)/, ""))
  const text = options.decimals === false ? body : `${body}.${cents}`
  return negative ? `-${text}` : text
}

/** YYYY-MM-DD إلى DD/MM/YYYY (R14). */
export function formatDate(value: IsoDate | string): string {
  const match = /^(\d{4})-(\d{2})-(\d{2})/.exec(value)
  if (!match) return value
  const [, year, month, day] = match
  return `${day}/${month}/${year}`
}

/**
 * وقت من الخادم إلى `DD/MM/YYYY HH:MM`. الخادم يكتبه بمنطقة المؤسسة (D46)، فيُعرض نصه كما هو:
 * لا تحويل بساعة الجهاز ولا بمنطقته.
 */
export function formatDateTime(value: string): string {
  const match = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})/.exec(value)
  if (!match) return value
  const [, year, month, day, hour, minute] = match
  return `${day}/${month}/${year} ${hour}:${minute}`
}

/** ما يُكتب بلوحة مفاتيح عربية يصير أرقاماً لاتينية: النظام كله بها (D49). */
export function latinDigits(text: string): string {
  return text
    .replace(/[\u0660-\u0669]/g, (digit) => String(digit.charCodeAt(0) - 0x0660))
    .replace(/[\u06f0-\u06f9]/g, (digit) => String(digit.charCodeAt(0) - 0x06f0))
    .replace(/\u066b/g, ".")
    .replace(/\u066c/g, ",")
}

/**
 * ما كُتب في حقل مبلغ إلى نص بخانتين كما ينتظره الخادم: `500,000` إلى `500000.00`. يعمل على النص،
 * فلا رقم عائم (R64). يعيد null لما ليس مبلغاً موجباً بخانتين على الأكثر.
 */
export function parseAmount(input: string): Money | null {
  const match = /^(\d{1,16})(?:\.(\d{0,2}))?$/.exec(latinDigits(input).replace(/[,\s]/g, ""))
  if (!match) return null
  const [, whole = "", fraction = ""] = match
  return `${whole.replace(/^0+(?=\d)/, "")}.${(fraction + "00").slice(0, 2)}` as Money
}

/** سعر صرف حتى ست خانات، نصاً كما يُرسل. */
export function parseRate(input: string): string | null {
  const text = latinDigits(input).replace(/[,\s]/g, "")
  return /^\d{1,12}(\.\d{1,6})?$/.test(text) ? text : null
}

/** سعر صرف من الخادم بست خانات إلى أقصر نص يحمل قيمته، بخانتين على الأقل: `600.00`. */
export function formatRate(value: string): string {
  const [whole = "0", fraction = ""] = value.split(".")
  return `${groupThousands(whole)}.${fraction.replace(/0+$/, "").padEnd(2, "0")}`
}

/** نسبة مئوية من 0 إلى 999 بأربع خانات على الأكثر، نصاً كما تُرسل. حدّها في الخادم. */
export function parsePercent(input: string): string | null {
  const text = latinDigits(input).replace(/[%\s]/g, "")
  return /^\d{1,3}(\.\d{1,4})?$/.test(text) ? text : null
}

/** DD/MM/YYYY إلى YYYY-MM-DD بتحليل صريح، اليوم أولاً (R14). يعيد null لما لا يُفهم. */
export function parseDate(input: string): IsoDate | null {
  const match = /^\s*(\d{1,2})\s*\/\s*(\d{1,2})\s*\/\s*(\d{4})\s*$/.exec(latinDigits(input))
  if (!match) return null
  const [, d = "", m = "", y = ""] = match
  const day = d.padStart(2, "0")
  const month = m.padStart(2, "0")
  const probe = new Date(`${y}-${month}-${day}T00:00:00Z`)
  if (Number.isNaN(probe.getTime()) || probe.getUTCDate() !== Number(day)) return null
  return `${y}-${month}-${day}` as IsoDate
}

/**
 * الشرطتان أثناء الكتابة: لوحة الأرقام في iPhone لا شرطة فيها. `24122026` تصير `24/12/2026`.
 * ما كُتب بشرطته يبقى كما هو.
 */
export function slashDate(input: string): string {
  if (!/^[\d/]*$/.test(input)) return input
  return input.replace(/^(\d{2})(\d)/, "$1/$2").replace(/^(\d{1,2}\/\d{2})(\d)/, "$1/$2")
}

/** تاريخ اختياري كما كُتب: فارغ null، وما لا يُفهم undefined. */
export const optionalDate = (input: string): IsoDate | null | undefined =>
  input.trim() ? (parseDate(input) ?? undefined) : null

/** الشهور كما يستقبلها الخادم وكما تُقرأ. */
export const MONTHS = [
  "يناير",
  "فبراير",
  "مارس",
  "أبريل",
  "مايو",
  "يونيو",
  "يوليو",
  "أغسطس",
  "سبتمبر",
  "أكتوبر",
  "نوفمبر",
  "ديسمبر",
].map((name, index) => [String(index + 1), name] as const)

/** شهر من الخادم بأول يوم فيه إلى `MM/YYYY`. */
export function formatMonth(value: IsoDate | string): string {
  const match = /^(\d{4})-(\d{2})/.exec(value)
  return match ? `${match[2]}/${match[1]}` : value
}

/** أول يوم في شهر يبعد `count` شهراً عن تاريخ. حساب تقويم لا حساب مبلغ. */
export function shiftMonth(value: IsoDate | string, count: number): IsoDate {
  const match = /^(\d{4})-(\d{2})/.exec(value)
  if (!match) return value as IsoDate
  const index = Number(match[1]) * 12 + Number(match[2]) - 1 + count
  const year = Math.floor(index / 12)
  return `${year}-${String((index % 12) + 1).padStart(2, "0")}-01` as IsoDate
}

/** «مارس 2031»: لقائمة اختيار الشهر. */
export function monthName(value: IsoDate | string): string {
  const match = /^(\d{4})-(\d{2})/.exec(value)
  const name = match ? MONTHS[Number(match[2]) - 1]?.[1] : undefined
  return match && name ? `${name} ${match[1]}` : value
}

const PERCENT = new Intl.NumberFormat("en-US-u-nu-latn", {
  minimumFractionDigits: 1,
  maximumFractionDigits: 1,
  useGrouping: false,
})

/** نسبة من الخادم (نص مثل "62.94") بخانة واحدة: `62.9%`. */
export function formatPercent(value: string): string {
  return `${PERCENT.format(Number(value))}%`
}

/** حد السياسة كسراً من واحد (نص مثل "0.8000") يُعرض نسبة: `80%`. نسبة إعداد لا مبلغ. */
export function formatFraction(value: string): string {
  return formatPercent(String(Number(value) * 100)).replace(".0%", "%")
}

/** هل كل مبالغ العمود صحيحة بلا كسور؟ فتُعرض بلا خانتين عشريتين (DESIGN_SYSTEM 4.1). */
export function allWhole(values: string[]): boolean {
  return values.every((value) => /^-?\d+(\.0+)?$/.test(value))
}

/** هل المبلغ صفر؟ يُقرأ من نصه، فلا يُحوَّل إلى رقم (R64). */
export const isZero = (value: string): boolean => !/[1-9]/.test(value)

const INTEGER = new Intl.NumberFormat("en-US-u-nu-latn", { maximumFractionDigits: 0 })

/** عدد صحيح للعدّادات (الإشعارات، صندوق الوارد)، لا لمبلغ. */
export function formatCount(value: number): string {
  return INTEGER.format(value)
}

/**
 * معرّف أو عدد من قائمة أو حقل: أرقام صحيحة وحدها، وإلا null.
 * مبلغ الخادم بخانتين عشريتين فلا يمر من هنا (R64).
 */
export function parseInteger(value: string): number | null {
  return /^\d+$/.test(value) ? Number(value) : null
}

/** حجم ملف بالكيلوبايت أو الميغابايت، للعرض وحده. */
export function formatFileSize(bytes: number): { value: string; unit: string } {
  if (bytes < 1024 * 1024) return { value: formatCount(Math.max(1, bytes / 1024)), unit: "ك.ب" }
  return { value: PERCENT.format(bytes / (1024 * 1024)), unit: "م.ب" }
}

/** عمر السند عند محطته بالأيام كما حسبه الخادم. */
export function formatAge(days: number | null): string {
  if (days === null) return ""
  if (days <= 0) return "اليوم"
  if (days === 1) return "يوم واحد"
  if (days === 2) return "يومان"
  return `${formatCount(days)} ${days <= 10 ? "أيام" : "يوماً"}`
}

/** عدد ومعدوده بصيغته العربية: واحد، اثنان، من ثلاثة إلى عشرة، وما فوقها. */
function counted(count: number, [one, two, few, many]: [string, string, string, string]): string {
  if (count === 1) return one
  if (count === 2) return two
  return `${formatCount(count)} ${count >= 3 && count <= 10 ? few : many}`
}

export const voucherCount = (count: number) =>
  counted(count, ["سند واحد", "سندان", "سندات", "سنداً"])
export const itemCount = (count: number) => counted(count, ["بند واحد", "بندان", "بنود", "بنداً"])
export const employeeCount = (count: number) =>
  counted(count, ["موظف واحد", "موظفان", "موظفين", "موظفاً"])
export const installmentCount = (count: number) =>
  counted(count, ["قسط واحد", "قسطان", "أقساط", "قسطاً"])
export const monthCount = (count: number) => counted(count, ["شهر واحد", "شهران", "أشهر", "شهراً"])
export const dayCount = (count: number) => counted(count, ["يوم واحد", "يومان", "أيام", "يوماً"])
export const transferCount = (count: number) =>
  count === 0 ? "بلا مناقلات" : counted(count, ["مناقلة واحدة", "مناقلتان", "مناقلات", "مناقلة"])
