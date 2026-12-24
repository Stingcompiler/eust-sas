"use client"

import * as React from "react"

import { authApi, useOrgPublic, type LoginResponse, type TotpSetup } from "@/api/auth"
import { ApiError, errorMessage as errorText } from "@/api/client"
import { useWriteMutation } from "@/api/mutation"
import { useOfflineReason } from "@/components/shell/connection"
import { Button } from "@/components/ui/button"
import { Dialog, DialogContent, DialogTrigger } from "@/components/ui/dialog"
import { DisabledReason, InlineMessage } from "@/components/ui/feedback"
import { Field, Input } from "@/components/ui/field"
import { LinkApp, TokenForm } from "@/features/auth/totp-link"
import { cn } from "@/lib/utils"
import { useInstall } from "@/lib/pwa/install"
import { activateUpdate, subscribeUpdate, updateAvailable } from "@/lib/pwa/update"

type Step = "password" | "totp" | "totp_setup"

function finish(): void {
  // تحميل كامل: يبدأ الهيكل بجلسة جديدة، ويُفعَّل أي تحديث منتظر.
  // eslint-disable-next-line @next/next/no-location-assign-relative-destination
  window.location.assign("/")
}

function PasswordStep({ onNext }: { onNext: (result: LoginResponse) => void }) {
  const offline = useOfflineReason()
  const [username, setUsername] = React.useState("")
  const [password, setPassword] = React.useState("")
  const login = useWriteMutation({
    mutationFn: () => authApi.login(username.trim(), password),
    onSuccess: onNext,
  })
  const fieldErrors = login.error instanceof ApiError ? login.error.fields : {}
  // الصفحة تصل قبل كودها. ضغطة قبله يرسلها المتصفح بنفسه ويكتب كلمة المرور في العنوان، فالزر معطَّل
  // حتى يعمل الكود، و method="post" يبقيها خارج العنوان مهما حدث.
  const ready = React.useSyncExternalStore(
    () => () => {},
    () => true,
    () => false
  )
  return (
    <form
      method="post"
      className="flex flex-col gap-4"
      onSubmit={(event) => {
        event.preventDefault()
        login.mutate(undefined)
      }}
    >
      <Field label="اسم المستخدم" error={fieldErrors.username?.[0]}>
        {(props) => (
          <Input
            {...props}
            name="username"
            autoComplete="username"
            required
            dir="ltr"
            value={username}
            onChange={(event) => setUsername(event.target.value)}
          />
        )}
      </Field>
      <Field label="كلمة المرور" error={fieldErrors.password?.[0]}>
        {(props) => (
          <Input
            {...props}
            name="password"
            type="password"
            autoComplete="current-password"
            required
            dir="ltr"
            value={password}
            onChange={(event) => setPassword(event.target.value)}
          />
        )}
      </Field>
      {login.error ? <InlineMessage tone="danger">{errorText(login.error)}</InlineMessage> : null}
      <DisabledReason reason={offline}>
        <Button type="submit" loading={login.isPending} disabled={!ready} className="w-full">
          دخول
        </Button>
      </DisabledReason>
    </form>
  )
}

function TotpSetupStep() {
  const [setup, setSetup] = React.useState<TotpSetup | null>(null)
  const begin = useWriteMutation({ mutationFn: authApi.beginTotpSetup, onSuccess: setSetup })
  const { mutate } = begin
  React.useEffect(() => mutate(undefined), [mutate])

  if (!setup) {
    return begin.error ? (
      <InlineMessage tone="danger">{errorText(begin.error)}</InlineMessage>
    ) : (
      <p className="text-sm text-text-secondary">يُجهَّز رمز الربط…</p>
    )
  }
  return (
    <div className="flex flex-col gap-4">
      <p className="text-base text-text-secondary">
        دورك يتطلب التحقق بخطوتين. اربط حسابك بتطبيق مصادقة في هاتفك مرة واحدة.
      </p>
      <LinkApp
        setup={setup}
        submitLabel="تفعيل التحقق والدخول"
        submit={authApi.confirmTotpSetup}
        onDone={finish}
      />
    </div>
  )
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
  const [step, setStep] = React.useState<Step>("password")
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
          {/* eslint-disable-next-line @next/next/no-img-element -- تصدير ثابت بلا تحسين صور */}
          <img src="/icons/icon.svg" alt="" width={64} height={64} className="rounded-md" />
          <div className="flex flex-col gap-1">
            <h1 className="font-display text-xl font-bold">{org.data?.name || "النظام المالي"}</h1>
            <p className="text-base text-text-secondary">
              {step === "password" ? "سجّل دخولك للمتابعة" : "التحقق بخطوتين"}
            </p>
          </div>
        </header>
        {step === "password" ? (
          <PasswordStep
            onNext={(result) => {
              if (result.next === "TOTP") setStep("totp")
              else if (result.next === "TOTP_SETUP") setStep("totp_setup")
              else finish()
            }}
          />
        ) : null}
        {step === "totp" ? (
          <TokenForm submitLabel="تحقق ودخول" submit={authApi.verifyTotp} onDone={finish} />
        ) : null}
        {linking ? <TotpSetupStep /> : null}
      </section>
      <InstallLink />
    </main>
  )
}
