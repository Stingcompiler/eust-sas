"use client"

import * as React from "react"

import { useOrgPublic } from "@/api/auth"
import { OrgLogo } from "@/components/org-logo"
import { Dialog, DialogContent, DialogTrigger } from "@/components/ui/dialog"
import { SignIn, type SignInStep } from "@/features/auth/sign-in"
import { nextPage } from "@/lib/session"
import { cn } from "@/lib/utils"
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

/** شاشة الدخول (قالب ز): كرت 400 في الوسط، ثم خطوة رمز التحقق. ربط التطبيق أعرض، ورأسه صف واحد. */
export function LoginScreen() {
  const [step, setStep] = React.useState<SignInStep>("password")
  const linking = step === "totp_setup"
  const org = useOrgPublic()

  const update = React.useSyncExternalStore(subscribeUpdate, updateAvailable, () => false)
  React.useEffect(() => {
    // عند شاشة الدخول يُفعَّل التحديث المنتظر دون سؤال (R70)، متى عُرف أنه ينتظر.
    if (update) activateUpdate(undefined, { force: true })
  }, [update])

  return (
    <main className="flex min-h-dvh flex-col items-center justify-center gap-4 bg-bg p-6 text-text">
      <section
        className={cn(
          "flex w-login max-w-full flex-col gap-6 rounded-lg bg-surface p-8 shadow-card dark:border dark:border-card-border dark:shadow-none",
          linking && "md:w-link"
        )}
      >
        <header
          className={cn(
            "flex flex-col items-center gap-3 text-center",
            linking && "md:flex-row md:gap-4 md:text-start"
          )}
        >
          {org.data?.logo ? (
            <OrgLogo src={org.data.logo} size="page" />
          ) : (
            // eslint-disable-next-line @next/next/no-img-element -- تصدير ثابت بلا تحسين صور
            <img src="/icons/icon.svg" alt="" className="size-logo-page rounded-md" />
          )}
          <div className="flex flex-col gap-1">
            <h1 className="font-display text-xl font-bold">{org.data?.name || "النظام المالي"}</h1>
            <p className="text-base text-text-secondary">
              {step === "password" ? "سجّل دخولك للمتابعة" : "التحقق بخطوتين"}
            </p>
          </div>
        </header>
        <SignIn onStep={setStep} onDone={finish} />
      </section>
      <InstallLink />
    </main>
  )
}
