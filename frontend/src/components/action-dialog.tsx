"use client"

import * as React from "react"

import { errorMessage } from "@/api/client"
import { useOfflineReason } from "@/components/shell/connection"
import { Button, type ButtonVariant } from "@/components/ui/button"
import {
  Dialog,
  DialogClose,
  DialogContent,
  DialogFooter,
  DialogTrigger,
} from "@/components/ui/dialog"
import { DisabledReason, InlineMessage } from "@/components/ui/feedback"

type Mutation = {
  mutate: (variables: undefined, options?: { onSuccess?: () => void }) => void
  isPending: boolean
  error: unknown
  reset: () => void
}

/**
 * مربع تأكيد إجراء (DESIGN_SYSTEM 7.1): يذكر ما سيحدث، وزر التأكيد يسمّي الفعل.
 * يُغلق بعد رد الخادم وحده، والخطأ يظهر داخله. الأزرار معطَّلة عند الانقطاع بسببها (R69).
 */
export function ActionDialog({
  trigger,
  triggerFor,
  triggerVariant = "secondary",
  title,
  description,
  confirmLabel,
  mutation,
  children,
  canSubmit = true,
  disabledReason = null,
  onDone,
  open: controlled,
  onOpenChange,
}: {
  trigger?: string
  /** ما يقع عليه الفعل، يُقرأ ولا يُرى: زر يتكرر في كل صف باسم واحد لا يميّزه قارئ الشاشة. */
  triggerFor?: string
  triggerVariant?: ButtonVariant
  title: string
  description?: React.ReactNode
  confirmLabel: string
  mutation: Mutation
  children?: React.ReactNode
  canSubmit?: boolean
  /** سبب تعطيل زر الفتح نفسه (إنابة سارية مثلاً). */
  disabledReason?: string | null
  onDone?: () => void
  /** فتح يتحكم فيه الأب: مربع يبقى ولو اختفى الزر الذي فتحه. */
  open?: boolean
  onOpenChange?: (open: boolean) => void
}) {
  const [ownOpen, setOwnOpen] = React.useState(false)
  const open = controlled ?? ownOpen
  const setOpen = (next: boolean) => {
    setOwnOpen(next)
    onOpenChange?.(next)
  }
  const offline = useOfflineReason()
  return (
    <Dialog
      open={open}
      onOpenChange={(next) => {
        setOpen(next)
        if (!next) mutation.reset()
      }}
    >
      {trigger ? (
        <DisabledReason reason={disabledReason}>
          <DialogTrigger asChild>
            <Button
              variant={triggerVariant}
              aria-label={triggerFor ? `${trigger} ${triggerFor}` : undefined}
            >
              {trigger}
            </Button>
          </DialogTrigger>
        </DisabledReason>
      ) : null}
      <DialogContent title={title} description={description}>
        <form
          className="flex flex-col gap-4"
          onSubmit={(event) => {
            event.preventDefault()
            // المربع يُرسم خارج شجرة الصفحة، لكن الحدث يصعد في شجرة React إلى نموذج يحويه.
            event.stopPropagation()
            mutation.mutate(undefined, {
              onSuccess: () => {
                setOpen(false)
                onDone?.()
              },
            })
          }}
        >
          {children}
          {mutation.error ? (
            <InlineMessage tone="danger">{errorMessage(mutation.error)}</InlineMessage>
          ) : null}
          <DialogFooter>
            <DialogClose asChild>
              <Button variant="quiet" disabled={mutation.isPending}>
                إلغاء
              </Button>
            </DialogClose>
            <DisabledReason reason={offline}>
              <Button type="submit" loading={mutation.isPending} disabled={!canSubmit}>
                {confirmLabel}
              </Button>
            </DisabledReason>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}
