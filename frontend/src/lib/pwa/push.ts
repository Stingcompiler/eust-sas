/**
 * اشتراك هذا المتصفح في إشعارات الجهاز (السؤال 263).
 *
 * الاشتراك يحفظه المتصفح نفسه، ولا يُكتب شيء في تخزين الموقع. يبقى بعد تسجيل الخروج: التنبيه لا يقول
 * ما فيه، وفائدته أن يصل والنظام مغلق. وحين يدخل من الجهاز مستخدم آخر يُلغى ما كان لغيره.
 */
import { pushApi, type PushState } from "@/api/push"
import { isAppleMobile, isStandalone } from "@/lib/pwa/install"

/** ما يمنع الإشعارات في هذا المتصفح قبل أن يُسأل المستخدم. */
export type PushSupport = "ready" | "apple-install" | "unsupported" | "denied"
export type PushDevice = { support: PushSupport; subscribed: boolean }

/** المتصفح لم يصل إلى خدمة إشعاراته: محجوبة عن الشبكة، أو موقوفة في إعداداته. */
export class PushServiceError extends Error {}
export class PushDeniedError extends Error {}

export function pushSupport(): PushSupport {
  if (isAppleMobile() && !isStandalone()) return "apple-install"
  if (!("serviceWorker" in navigator) || !("PushManager" in window) || !("Notification" in window))
    return "unsupported"
  return Notification.permission === "denied" ? "denied" : "ready"
}

function encode(buffer: ArrayBuffer | null): string {
  const text = String.fromCharCode(...new Uint8Array(buffer ?? new ArrayBuffer(0)))
  return btoa(text).replaceAll("+", "-").replaceAll("/", "_").replaceAll("=", "")
}

function decode(text: string): Uint8Array<ArrayBuffer> {
  const raw = atob(text.replaceAll("-", "+").replaceAll("_", "/"))
  return Uint8Array.from(raw, (char) => char.charCodeAt(0))
}

/** بصمة العنوان كما يحسبها الخادم (core/push.py). */
async function fingerprint(endpoint: string): Promise<string> {
  const hash = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(endpoint))
  return Array.from(new Uint8Array(hash), (byte) => byte.toString(16).padStart(2, "0")).join("")
}

async function current(): Promise<PushSubscription | null> {
  if (!("serviceWorker" in navigator) || !("PushManager" in window)) return null
  const registration = await navigator.serviceWorker.getRegistration("/")
  return (await registration?.pushManager.getSubscription()) ?? null
}

async function isMine(subscription: PushSubscription, state: PushState): Promise<boolean> {
  const key = subscription.options.applicationServerKey
  return (
    // مفتاح الخادم تغيّر: الاشتراك القديم لا يصله شيء.
    (!state.public_key || !key || encode(key) === state.public_key) &&
    state.devices.includes(await fingerprint(subscription.endpoint))
  )
}

export async function readDevice(state: PushState): Promise<PushDevice> {
  const support = pushSupport()
  if (support !== "ready") return { support, subscribed: false }
  // بلا عامل خدمة (نسخة التطوير) لا يصل إشعار.
  if (!(await navigator.serviceWorker.getRegistration("/"))) {
    return { support: "unsupported", subscribed: false }
  }
  const subscription = await current()
  return { support, subscribed: subscription !== null && (await isMine(subscription, state)) }
}

/** يُستدعى من ضغطة المستخدم مباشرة: المتصفح لا يسأل عن الإذن إلا منها. */
export async function enablePush(state: PushState): Promise<void> {
  if ((await Notification.requestPermission()) !== "granted") throw new PushDeniedError()
  const registration = await navigator.serviceWorker.ready
  await (await registration.pushManager.getSubscription())?.unsubscribe()
  let subscription: PushSubscription
  try {
    subscription = await registration.pushManager.subscribe({
      userVisibleOnly: true,
      applicationServerKey: decode(state.public_key),
    })
  } catch {
    throw new PushServiceError()
  }
  try {
    await pushApi.subscribe({
      endpoint: subscription.endpoint,
      p256dh: encode(subscription.getKey("p256dh")),
      auth: encode(subscription.getKey("auth")),
    })
  } catch (error) {
    // الخادم لم يسجّله: لا يبقى في المتصفح اشتراك لا يعرفه أحد.
    await subscription.unsubscribe()
    throw error
  }
}

export async function disablePush(): Promise<void> {
  const subscription = await current()
  if (!subscription) return
  await pushApi.forget(subscription.endpoint)
  await subscription.unsubscribe()
}

/** عند الدخول: اشتراك بقي من مستخدم آخر على هذا الجهاز، أو أوقفه الخادم، يُلغى من المتصفح. */
export async function dropForeignPush(): Promise<void> {
  const subscription = await current()
  if (!subscription) return
  const state = await pushApi.state()
  if (state.enabled && !(await isMine(subscription, state))) await subscription.unsubscribe()
}
