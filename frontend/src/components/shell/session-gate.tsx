"use client"

import * as React from "react"
import { usePathname } from "next/navigation"
import { useQueryClient } from "@tanstack/react-query"

import { Dialog, DialogContent } from "@/components/ui/dialog"
import { SignIn } from "@/features/auth/sign-in"
import { hasDirtyForm } from "@/lib/pwa/update"
import { loginHref, noteSessionRenewed, sessionExpired, subscribeSession } from "@/lib/session"

export function toLogin(): void {
  window.location.replace(loginHref(`${window.location.pathname}${window.location.search}`))
}

/**
 * الجلسة انتهت والصفحة مفتوحة. إن كُتب فيها شيء يُدخل صاحبها من حوار فوقها ويبقى ما كتبه، ولا
 * يُعاد إرسال ما فشل (R69): يضغط الحفظ بنفسه. وإلا فشاشة الدخول، ولا تبقى بياناته على الشاشة.
 */
export function SessionGate({ username }: { username: string }) {
  const expired = React.useSyncExternalStore(subscribeSession, sessionExpired, () => false)
  const pathname = usePathname()
  const queryClient = useQueryClient()
  const typed = React.useRef(false)
  const [asking, setAsking] = React.useState(false)

  React.useEffect(() => {
    typed.current = false
    const mark = (event: Event) => {
      if (event.target instanceof Element && !event.target.closest("[data-sign-in]")) {
        typed.current = true
      }
    }
    window.addEventListener("input", mark)
    return () => window.removeEventListener("input", mark)
  }, [pathname])

  React.useEffect(() => {
    const decide = () => {
      if (!sessionExpired()) return
      if (typed.current || hasDirtyForm()) setAsking(true)
      else toLogin()
    }
    decide()
    return subscribeSession(decide)
  }, [])

  return (
    <Dialog open={expired && asking}>
      <DialogContent
        data-sign-in
        dismissible={false}
        title="انتهت جلستك"
        description="سجّل دخولك لتكمل من حيث وقفت. ما كتبته باقٍ في الصفحة، فاحفظه بعد الدخول."
      >
        <SignIn
          username={username}
          onDone={() => {
            setAsking(false)
            noteSessionRenewed()
            void queryClient.invalidateQueries()
          }}
        />
        <button
          type="button"
          className="self-start text-sm text-text-secondary underline underline-offset-4 hover:text-text"
          onClick={toLogin}
        >
          الدخول بحساب آخر
        </button>
      </DialogContent>
    </Dialog>
  )
}
