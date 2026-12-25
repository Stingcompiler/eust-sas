/**
 * انتهاء الجلسة أثناء العمل (القسم 17.1: 30 دقيقة بلا نشاط). أول رد 401 يعلنه عميل الطلبات هنا،
 * والهيكل يقرر: دخول في مكانه إن كُتب في الصفحة شيء، وإلا شاشة الدخول ثم العودة إلى الصفحة نفسها.
 */

type Listener = () => void
const listeners = new Set<Listener>()
let expired = false
let signingOut = false

function set(value: boolean): void {
  if (expired === value) return
  expired = value
  for (const listener of listeners) listener()
}

export function subscribeSession(listener: Listener): () => void {
  listeners.add(listener)
  return () => listeners.delete(listener)
}

export const sessionExpired = (): boolean => expired
export const noteUnauthenticated = (): void => {
  if (!signingOut) set(true)
}
export const noteSessionRenewed = (): void => set(false)

/**
 * خرج المستخدم بنفسه: طلب في الخلفية يُرفض أثناء الخروج ليس انتهاء جلسة، فلا يحمل من يدخل بعده
 * على الجهاز نفسه إلى صفحته. صفحة أعادها زر الرجوع تعود إلى حالها.
 */
export function noteSigningOut(): void {
  signingOut = true
  globalThis.addEventListener?.("pageshow", () => (signingOut = false), { once: true })
}

/**
 * الصفحة التي يعود إليها بعد الدخول من `?next=`. ما ليس صفحة من هذا الموقع يعيد "/": رابط أُرسل
 * إلى مستخدم لا ينقله بعد دخوله إلى موقع آخر.
 */
export function nextPage(search: string, origin: string): string {
  const wanted = new URLSearchParams(search).get("next") ?? ""
  if (!wanted.startsWith("/")) return "/"
  let url: URL
  try {
    url = new URL(wanted, origin)
  } catch {
    return "/"
  }
  if (url.origin !== origin || /^\/(api|files|login)(\/|$)/.test(url.pathname)) return "/"
  return `${url.pathname}${url.search}`
}

/** شاشة الدخول وفيها الصفحة المطلوبة. */
export function loginHref(page: string): string {
  return page === "/" ? "/login/" : `/login/?next=${encodeURIComponent(page)}`
}
