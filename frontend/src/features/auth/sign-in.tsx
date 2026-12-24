"use client"

import * as React from "react"

import { authApi, type LoginResponse, type TotpSetup } from "@/api/auth"
import { ApiError, errorMessage as errorText } from "@/api/client"
import { useWriteMutation } from "@/api/mutation"
import { useOfflineReason } from "@/components/shell/connection"
import { Button } from "@/components/ui/button"
import { DisabledReason, InlineMessage } from "@/components/ui/feedback"
import { Field, Input } from "@/components/ui/field"
import { LinkApp, TokenForm } from "@/features/auth/totp-link"

export type SignInStep = "password" | "totp" | "totp_setup"

function PasswordStep({
  account,
  onNext,
}: {
  /** صاحب الجلسة التي انتهت. فارغ في شاشة الدخول. */
  account?: string
  onNext: (result: LoginResponse) => void
}) {
  const offline = useOfflineReason()
  const [username, setUsername] = React.useState(account ?? "")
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
            readOnly={account !== undefined}
            // للقراءة في حوار انتهاء الجلسة، فيبدأ التركيز بكلمة المرور.
            tabIndex={account === undefined ? undefined : -1}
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
      <p className="text-sm text-text-muted">
        نسيت كلمة المرور؟ اطلب من مدير النظام أن يعيّن لك كلمة مؤقتة.
      </p>
    </form>
  )
}

function TotpSetupStep({ onDone }: { onDone: () => void }) {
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
        onDone={onDone}
      />
    </div>
  )
}

/** خطوات الدخول كلها: لشاشة الدخول، ولحوار انتهاء الجلسة فوق صفحة فيها ما لم يُحفظ. */
export function SignIn({
  username,
  onStep,
  onDone,
}: {
  username?: string
  onStep?: (step: SignInStep) => void
  onDone: () => void
}) {
  const [step, setStep] = React.useState<SignInStep>("password")
  const move = (next: SignInStep) => {
    setStep(next)
    onStep?.(next)
  }
  if (step === "totp") {
    return <TokenForm submitLabel="تحقق ودخول" submit={authApi.verifyTotp} onDone={onDone} />
  }
  if (step === "totp_setup") return <TotpSetupStep onDone={onDone} />
  return (
    <PasswordStep
      account={username}
      onNext={(result) => {
        if (result.next === "TOTP") move("totp")
        else if (result.next === "TOTP_SETUP") move("totp_setup")
        else onDone()
      }}
    />
  )
}
