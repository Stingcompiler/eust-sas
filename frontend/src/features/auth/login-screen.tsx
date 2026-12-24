"use client"

import * as React from "react"

import { useOrgPublic } from "@/api/auth"
import { AuthLayout } from "@/components/shell/auth-layout"
import { Dialog, DialogContent, DialogTrigger } from "@/components/ui/dialog"
import { SignIn, type SignInStep } from "@/features/auth/sign-in"
import { nextPage } from "@/lib/session"
import { useInstall } from "@/lib/pwa/install"
import { activateUpdate, subscribeUpdate, updateAvailable } from "@/lib/pwa/update"

function finish(): void {
  // تحميل كامل: يبدأ الهيكل بجلسة جديدة، ويُفعَّل أي تحديث منتظر.
  window.location.assign(nextPage(window.location.search, window.location.origin))
}

function InstallLink() {
  const { mode, install } = useInstall()
  if (mode === "none") return null
  const linkClass = "text-sm text-text-secondary underline underline-offset-4 hover:text-text"
  if (mode === "prompt") {
    return (
      <button type="button" className={linkClass} onClick={install}>
        تثبيت التطبيق على هذا الجهاز
      </button>
    )
  }
  return (
    <Dialog>
      <DialogTrigger className={linkClass}>تثبيت التطبيق على هذا الجهاز</DialogTrigger>
      <DialogContent title="تثبيت التطبيق">
        <ol className="flex list-decimal flex-col gap-2 ps-5 text-base">
          <li>اضغط زر المشاركة في المتصفح.</li>
          <li>من زر المشاركة اختر: إضافة إلى الشاشة الرئيسية.</li>
        </ol>
        <p className="text-sm text-text-muted">الدخول في التطبيق المثبَّت مستقل عن المتصفح.</p>
      </DialogContent>
    </Dialog>
  )
}

const HEADINGS: Record<SignInStep, { title: string; description?: string }> = {
  password: { title: "تسجيل الدخول", description: "ادخل بحسابك الذي أنشأه لك مدير النظام." },
  totp: { title: "التحقق بخطوتين", description: "خطوة أخيرة قبل الدخول." },
  totp_setup: { title: "ربط تطبيق المصادقة" },
}

/** شاشة الدخول (قالب ز): هوية المؤسسة، وبجانبها النموذج ثم خطوة رمز التحقق. */
export function LoginScreen() {
  const [step, setStep] = React.useState<SignInStep>("password")
  const org = useOrgPublic()

  const update = React.useSyncExternalStore(subscribeUpdate, updateAvailable, () => false)
  React.useEffect(() => {
    // عند شاشة الدخول يُفعَّل التحديث المنتظر دون سؤال (R70)، متى عُرف أنه ينتظر.
    if (update) activateUpdate(undefined, { force: true })
  }, [update])

  return (
    <AuthLayout
      org={org.data ?? (org.isError ? { name: "", logo: "" } : undefined)}
      {...HEADINGS[step]}
      wide={step === "totp_setup"}
      footer={<InstallLink />}
    >
      <SignIn onStep={setStep} onDone={finish} />
    </AuthLayout>
  )
}
