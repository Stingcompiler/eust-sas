"use client"

import * as React from "react"
import { useQueryClient } from "@tanstack/react-query"

import { accessApi } from "@/api/access"
import { queryKeys } from "@/api/auth"
import { errorMessage, fieldErrors } from "@/api/client"
import { useWriteMutation } from "@/api/mutation"
import { useOfflineReason } from "@/components/shell/connection"
import { Button } from "@/components/ui/button"
import { DisabledReason, InlineMessage } from "@/components/ui/feedback"
import { Field, Input } from "@/components/ui/field"

/** تغيير كلمة المرور. إلزامي بعد كلمة مرور مؤقتة من مدير النظام، ومتاح دائماً من صفحة الحساب. */
export function PasswordForm() {
  const queryClient = useQueryClient()
  const offline = useOfflineReason()
  const [current, setCurrent] = React.useState("")
  const [next, setNext] = React.useState("")
  const [again, setAgain] = React.useState("")
  const change = useWriteMutation({
    mutationFn: () => accessApi.changePassword({ current_password: current, new_password: next }),
    onSuccess: (me) => {
      queryClient.setQueryData(queryKeys.me, me)
      setCurrent("")
      setNext("")
      setAgain("")
    },
  })
  const errors = fieldErrors(change.error)
  const mismatch = again !== "" && again !== next ? "الكلمتان لا تتطابقان." : undefined
  return (
    <form
      className="flex flex-col gap-4"
      onSubmit={(event) => {
        event.preventDefault()
        if (next === again) change.mutate(undefined)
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
            value={current}
            onChange={(e) => setCurrent(e.target.value)}
          />
        )}
      </Field>
      <Field
        label="كلمة المرور الجديدة"
        error={errors.new_password?.[0]}
        hint="12 حرفاً على الأقل، تجمع حروفاً وأرقاماً، وليست شائعة."
      >
        {(props) => (
          <Input
            {...props}
            required
            dir="ltr"
            type="password"
            autoComplete="new-password"
            value={next}
            onChange={(e) => setNext(e.target.value)}
          />
        )}
      </Field>
      <Field label="أعد كتابتها" error={mismatch}>
        {(props) => (
          <Input
            {...props}
            required
            dir="ltr"
            type="password"
            autoComplete="new-password"
            value={again}
            onChange={(e) => setAgain(e.target.value)}
          />
        )}
      </Field>
      {change.error ? (
        <InlineMessage tone="danger">{errorMessage(change.error)}</InlineMessage>
      ) : null}
      {change.isSuccess ? <InlineMessage tone="success">غُيّرت كلمة المرور.</InlineMessage> : null}
      <DisabledReason reason={offline}>
        <Button type="submit" loading={change.isPending} disabled={Boolean(mismatch)}>
          تغيير كلمة المرور
        </Button>
      </DisabledReason>
    </form>
  )
}
