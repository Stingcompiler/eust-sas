"use client"

import * as React from "react"
import { QRCodeSVG } from "qrcode.react"

import type { Me, TotpSetup } from "@/api/auth"
import { errorMessage } from "@/api/client"
import { useWriteMutation } from "@/api/mutation"
import { Code } from "@/components/amount"
import { useOfflineReason } from "@/components/shell/connection"
import { Button } from "@/components/ui/button"
import { DisabledReason, InlineMessage } from "@/components/ui/feedback"
import { Field, Input } from "@/components/ui/field"

/** حقل رمز التطبيق ذي الأرقام الستة. */
export function TokenInput({
  value,
  onChange,
  ...props
}: Omit<React.ComponentProps<typeof Input>, "value" | "onChange"> & {
  value: string
  onChange: (value: string) => void
}) {
  return (
    <Input
      {...props}
      name="token"
      inputMode="numeric"
      autoComplete="one-time-code"
      pattern="[0-9]{6}"
      maxLength={6}
      required
      dir="ltr"
      value={value}
      onChange={(event) => onChange(event.target.value)}
    />
  )
}

export function TokenForm({
  submitLabel,
  submit,
  onDone,
}: {
  submitLabel: string
  submit: (token: string) => Promise<Me>
  onDone: (me: Me) => void
}) {
  const offline = useOfflineReason()
  const [token, setToken] = React.useState("")
  const verify = useWriteMutation({ mutationFn: () => submit(token.trim()), onSuccess: onDone })
  return (
    <form
      method="post"
      className="flex flex-col gap-4"
      onSubmit={(event) => {
        event.preventDefault()
        verify.mutate(undefined)
      }}
    >
      <Field label="رمز التحقق" hint="ستة أرقام من تطبيق المصادقة في هاتفك.">
        {(props) => <TokenInput {...props} value={token} onChange={setToken} />}
      </Field>
      {verify.error ? (
        <InlineMessage tone="danger">{errorMessage(verify.error)}</InlineMessage>
      ) : null}
      <DisabledReason reason={offline}>
        <Button type="submit" loading={verify.isPending} className="w-full">
          {submitLabel}
        </Button>
      </DisabledReason>
    </form>
  )
}

/** الخطوات الثلاث في الهاتف. */
function LinkSteps() {
  return (
    <ol className="flex list-decimal flex-col gap-2 ps-5 text-base">
      <li>
        افتح تطبيق المصادقة في هاتفك وأضف حساباً جديداً.
        <ul className="flex flex-col gap-1 text-sm text-text-secondary">
          <li>
            في <bdi>Microsoft Authenticator</bdi> اختر «حساب آخر»، لا حساب العمل أو المدرسة.
          </li>
          <li>
            في <bdi>Google Authenticator</bdi> اضغط علامة + ثم مسح الرمز.
          </li>
        </ul>
      </li>
      <li>وجّه الكاميرا إلى هذا الرمز.</li>
      <li>اكتب الأرقام الستة التي تظهر في التطبيق.</li>
    </ol>
  )
}

/** الرمز، وتحته المفتاح المكتوب مطوياً. */
function LinkCode({ setup }: { setup: TotpSetup }) {
  const [copied, setCopied] = React.useState<boolean | null>(null)
  return (
    <div className="flex flex-col gap-4 md:w-qr">
      <div className="aspect-square w-qr max-w-full self-center rounded-md border border-border bg-qr-paper text-qr-ink">
        <QRCodeSVG
          value={setup.otpauth_url}
          title="رمز ربط تطبيق المصادقة"
          role="img"
          level="L"
          marginSize={4}
          fgColor="currentColor"
          bgColor="transparent"
          className="size-full"
        />
      </div>
      <details className="rounded-md bg-surface-alt p-3 text-sm">
        <summary className="cursor-pointer font-semibold text-text-secondary">
          لا يمكنك مسح الرمز، أو التطبيق على هذا الجهاز؟
        </summary>
        <div className="mt-2 flex flex-col items-start gap-2">
          <span className="text-text-secondary">
            اختر في التطبيق إدخال المفتاح يدوياً، ونوعه «حسب الوقت»:
          </span>
          <Code className="text-base font-semibold break-all whitespace-normal">
            {setup.secret}
          </Code>
          <Button
            variant="secondary"
            onClick={() => {
              navigator.clipboard.writeText(setup.secret).then(
                () => setCopied(true),
                () => setCopied(false)
              )
            }}
          >
            نسخ المفتاح
          </Button>
          <span aria-live="polite" className="text-text-secondary">
            {copied === null ? "" : copied ? "نُسخ المفتاح." : "تعذّر النسخ. حدّد المفتاح وانسخه."}
          </span>
          <a href={setup.otpauth_url} className="text-primary underline">
            فتح في تطبيق المصادقة على هذا الجهاز
          </a>
        </div>
      </details>
    </div>
  )
}

/**
 * ربط تطبيق مصادقة (السؤال 266): أي تطبيق يقرأ رمز TOTP القياسي. الرمز يُرسم في الصفحة نفسها،
 * فلا يصل المفتاح إلى خدمة خارجية.
 * على الشاشة العريضة الخطوات وحقل الرمز بجانب رمز QR، فيُرى الكل معاً. وعلى الهاتف عمود واحد بترتيب العمل.
 */
export function LinkApp({
  setup,
  ...form
}: { setup: TotpSetup } & React.ComponentProps<typeof TokenForm>) {
  return (
    <div className="grid link-grid grid-cols-1 gap-4 md:gap-x-8">
      <LinkSteps />
      <div className="md:col-start-2 md:row-span-2 md:row-start-1">
        <LinkCode setup={setup} />
      </div>
      <TokenForm {...form} />
    </div>
  )
}
