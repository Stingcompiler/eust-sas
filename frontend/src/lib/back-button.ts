/**
 * زر الرجوع قبل موجّه الإطار. مستمعو `popstate` يعملون بترتيب تسجيلهم، ولا أثر لمرحلة الالتقاط، ومن
 * سبق وحده يستطيع أن يوقف الانتقال. فيُسجَّل مستمع واحد عند تحميل الملف من `providers.tsx`، قبل أن
 * يسجّل الموجّه مستمعه بعد أول رسم، وصاحب القرار (`LeaveGuard`) يأتي لاحقاً.
 */

type Handler = (event: PopStateEvent) => void
let handler: Handler | null = null

if (typeof window !== "undefined") {
  window.addEventListener("popstate", (event) => handler?.(event))
}

export function onBackButton(next: Handler): () => void {
  handler = next
  return () => {
    if (handler === next) handler = null
  }
}
