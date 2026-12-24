"use client"

import * as React from "react"
import { usePathname, useRouter, useSearchParams } from "next/navigation"

import { Button } from "@/components/ui/button"
import { Dialog, DialogContent, DialogFooter } from "@/components/ui/dialog"
import { onBackButton } from "@/lib/back-button"
import { hasDirtyForm } from "@/lib/pwa/update"

/** رابط يغادر الصفحة في اللسان نفسه. التنزيل واللسان الجديد لا يضيّعان شيئاً. */
function leavingHref(event: MouseEvent): string | null {
  if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) {
    return null
  }
  const link = event.target instanceof Element ? event.target.closest("a") : null
  if (!link?.href || link.hasAttribute("download") || (link.target && link.target !== "_self")) {
    return null
  }
  const url = new URL(link.href)
  if (url.origin !== window.location.origin || /^\/(api|files)\//.test(url.pathname)) return null
  const page = `${url.pathname}${url.search}`
  return page === `${window.location.pathname}${window.location.search}` ? null : page
}

/**
 * سؤال قبل مغادرة صفحة فيها ما لم يُحفظ، برابط أو بزر الرجوع. المتصفح يسأل وحده عند إغلاق
 * اللسان وإعادة التحميل، ولا يسأل عند الانتقال داخل النظام.
 */
export function LeaveGuard() {
  const router = useRouter()
  const pathname = usePathname()
  const params = useSearchParams()
  const [leave, setLeave] = React.useState<{ go: () => void } | null>(null)
  const here = React.useRef<{ state: unknown; href: string } | null>(null)
  const allowed = React.useRef(false)

  React.useEffect(() => {
    here.current = { state: window.history.state, href: window.location.href }
    allowed.current = false
  }, [pathname, params])

  React.useEffect(() => {
    const onClick = (event: MouseEvent) => {
      if (!hasDirtyForm()) return
      const href = leavingHref(event)
      if (!href) return
      // Link لا ينتقل متى مُنع الحدث، وما يعمل معه عند الضغط (إغلاق القائمة) يعمل.
      event.preventDefault()
      setLeave({ go: () => router.push(href) })
    }
    const onBack = (event: PopStateEvent) => {
      if (allowed.current || !hasDirtyForm() || !here.current) return
      // العنوان تغيّر قبل الحدث: يُعاد إلى الصفحة، ولا يصل الحدث إلى الموجّه فلا تتبدل الشاشة.
      event.stopImmediatePropagation()
      window.history.pushState(here.current.state, "", here.current.href)
      setLeave({
        go: () => {
          allowed.current = true
          window.history.back()
        },
      })
    }
    // مرحلة الالتقاط: قبل أن يصل الضغط إلى الرابط.
    window.addEventListener("click", onClick, true)
    const release = onBackButton(onBack)
    return () => {
      window.removeEventListener("click", onClick, true)
      release()
    }
  }, [router])

  return (
    <Dialog open={leave !== null} onOpenChange={(open) => (open ? undefined : setLeave(null))}>
      <DialogContent
        title="لم تحفظ ما كتبته"
        description="إن غادرت هذه الصفحة الآن ضاع ما كتبته بعد آخر حفظ."
      >
        <DialogFooter>
          <Button
            variant="secondary"
            onClick={() => {
              setLeave(null)
              leave?.go()
            }}
          >
            المغادرة دون حفظ
          </Button>
          <Button onClick={() => setLeave(null)}>البقاء في الصفحة</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
