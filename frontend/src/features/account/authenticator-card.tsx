"use client"

import * as React from "react"
import { useQueryClient } from "@tanstack/react-query"

import { authApi, queryKeys, type TotpSetup } from "@/api/auth"
import { errorMessage, fieldErrors } from "@/api/client"
import { useWriteMutation } from "@/api/mutation"
import { useCurrentUser } from "@/components/shell/app-shell"
import { useOfflineReason } from "@/components/shell/connection"
import { Button } from "@/components/ui/button"
import { Card } from "@/components/ui/card"
import { Dialog, DialogContent, DialogTrigger } from "@/components/ui/dialog"
import { DisabledReason, InlineMessage } from "@/components/ui/feedback"
import { Field, Input } from "@/components/ui/field"
import { LinkSteps, TokenForm, TokenInput } from "@/features/auth/totp-link"

/** كلمة المرور، ورمز التطبيق الحالي إن وُجد: جلسة متروكة مفتوحة لا تكفي لتغيير التحقق. */
function ProveOwner({ linked, onReady }: { linked: boolean; onReady: (s: TotpSetup) => void }) {
  const offline = useOfflineReason()
  const [password, setPassword] = React.useState("")
  const [token, setToken] = React.useState("")
  const begin = useWriteMutation({
    mutationFn: () => authApi.beginTotpChange({ current_password: password, token }),
    onSuccess: onReady,
  })
  const errors = fieldErrors(begin.error)
  return (
    <form
      method="post"
      className="flex flex-col gap-4"
      onSubmit={(event) => {
        event.preventDefault()
        begin.mutate(undefined)
      }}
    >
      <Field label="كلمة المرور الحالية" error={errors.current_password?.[0]}>
        {(props) => (
          <Input
            {...props}
            required
            dir="ltr"
            type="password"
            autoComplete="current-password"
            value={password}
            onChange={(event) => setPassword(event.target.value)}
          />
        )}
      </Field>
      {linked ? (
        <Field
          label="رمز التطبيق الحالي"
          error={errors.token?.[0]}
          hint="من التطبيق المربوط الآن. إن فقدت هاتفك فاطلب من مدير النظام إعادة ضبط التحقق."
        >
          {(props) => <TokenInput {...props} value={token} onChange={setToken} />}
        </Field>
      ) : null}
      {begin.error ? (
        <InlineMessage tone="danger">{errorMessage(begin.error)}</InlineMessage>
      ) : null}
      <DisabledReason reason={offline}>
        <Button type="submit" loading={begin.isPending}>
          متابعة
        </Button>
      </DisabledReason>
    </form>
  )
}

/** تطبيق المصادقة لصاحب الحساب (السؤال 266): ربط أول، أو نقل إلى تطبيق أو هاتف آخر. */
export function AuthenticatorCard() {
  const queryClient = useQueryClient()
  const linked = useCurrentUser().totp_enabled
  const [open, setOpen] = React.useState(false)
  const [setup, setSetup] = React.useState<TotpSetup | null>(null)
  const [done, setDone] = React.useState(false)
  return (
    <Card title="تطبيق المصادقة">
      <div className="flex flex-col items-start gap-3">
        <p className="text-sm text-text-muted">
          {linked
            ? "حسابك مربوط بتطبيق مصادقة، ويُطلب رمزه عند كل دخول."
            : "حسابك غير مربوط. الربط يحميه ولو عرف غيرك كلمة مرورك، ويُطلب رمز التطبيق بعده عند كل دخول."}{" "}
          يعمل مع <bdi>Microsoft Authenticator</bdi> و<bdi>Google Authenticator</bdi> وأمثالهما.
        </p>
        <Dialog
          open={open}
          onOpenChange={(next) => {
            setOpen(next)
            setSetup(null)
            if (next) setDone(false)
          }}
        >
          <DialogTrigger asChild>
            <Button variant="secondary">{linked ? "تغيير التطبيق أو الهاتف" : "ربط تطبيق"}</Button>
          </DialogTrigger>
          <DialogContent
            title={linked ? "تغيير تطبيق المصادقة" : "ربط تطبيق مصادقة"}
            description={
              linked && setup
                ? "التطبيق السابق يعمل حتى تؤكد الجديد، ثم يتوقف ويخرج حسابك من الأجهزة الأخرى."
                : undefined
            }
          >
            {setup ? (
              <>
                <LinkSteps setup={setup} />
                <TokenForm
                  submitLabel="تأكيد الربط"
                  submit={authApi.confirmTotpSetup}
                  onDone={(me) => {
                    queryClient.setQueryData(queryKeys.me, me)
                    setDone(true)
                    setOpen(false)
                    setSetup(null)
                  }}
                />
              </>
            ) : (
              <ProveOwner linked={linked} onReady={setSetup} />
            )}
          </DialogContent>
        </Dialog>
        {done ? (
          <InlineMessage tone="success">رُبط التطبيق. رمزه مطلوب عند دخولك القادم.</InlineMessage>
        ) : null}
      </div>
    </Card>
  )
}
