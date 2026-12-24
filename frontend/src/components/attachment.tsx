"use client"

import * as React from "react"
import { FileTextIcon, PaperclipIcon, XIcon } from "lucide-react"

import { uploadAttachment, type AttachmentRef } from "@/api/access"
import { errorMessage } from "@/api/client"
import { useWriteMutation } from "@/api/mutation"
import { Code } from "@/components/amount"
import { useOfflineReason } from "@/components/shell/connection"
import { Spinner } from "@/components/ui/button"
import { fileNameParts } from "@/lib/arabic"
import { formatFileSize } from "@/lib/format"
import { cn } from "@/lib/utils"

/** اسم الملف كما كتبه صاحبه، بترتيب يُقرأ في سطر عربي. */
export function FileName({ name }: { name: string }) {
  return (
    <bdi dir="rtl">
      {fileNameParts(name).map((part, index) =>
        part.ltr ? (
          <bdi key={index} dir="ltr">
            {part.text}
          </bdi>
        ) : (
          part.text
        )
      )}
    </bdi>
  )
}

/**
 * رابط مرفق: يفتح من /files/<id>/ والخادم يفحص الصلاحية في كل طلب (R52). لا يُحفظ في الجهاز.
 */
export function AttachmentLink({
  attachment,
}: {
  attachment: Pick<AttachmentRef, "id" | "original_name">
}) {
  return (
    <a
      href={`/files/${attachment.id}/`}
      target="_blank"
      rel="noreferrer"
      className="inline-flex items-center gap-1 font-semibold text-primary-strong underline-offset-2 hover:underline"
    >
      <FileTextIcon aria-hidden="true" className="size-icon-inline shrink-0" strokeWidth={1.8} />
      <span className="truncate">
        <FileName name={attachment.original_name} />
      </span>
    </a>
  )
}

/**
 * حقل إرفاق ملف واحد (DESIGN_SYSTEM 7.2): زر بإطار متقطع، ثم صف باسم الملف بعد رفعه.
 * يُرفع عند اختياره، ويُمرَّر رقمه للطلب.
 */
export function AttachmentInput({
  label,
  value,
  onChange,
  error,
}: {
  label: string
  value: AttachmentRef | null
  onChange: (attachment: AttachmentRef | null) => void
  error?: string
}) {
  const id = React.useId()
  const offline = useOfflineReason()
  const upload = useWriteMutation({ mutationFn: uploadAttachment, onSuccess: onChange })
  const message = error ?? errorMessage(upload.error) ?? (value ? null : offline)
  return (
    <div className="flex flex-col gap-1">
      <span className="text-sm font-semibold text-text-secondary">{label}</span>
      {value ? (
        <div className="flex h-control items-center justify-between gap-2 rounded-md border border-border-strong bg-field px-3 text-sm">
          <span className="truncate">
            <FileName name={value.original_name} />
          </span>
          <button
            type="button"
            aria-label="إزالة المرفق"
            className="inline-flex items-center text-text-secondary hover:text-text"
            onClick={() => onChange(null)}
          >
            <XIcon aria-hidden="true" className="size-icon" strokeWidth={1.8} />
          </button>
        </div>
      ) : (
        <label
          htmlFor={id}
          className={cn(
            "flex h-control cursor-pointer items-center justify-center gap-2 rounded-md border border-dashed border-border-strong text-sm font-semibold text-text-secondary transition-colors duration-hover hover:border-border-hover hover:bg-surface-alt",
            (offline || upload.isPending) && "cursor-not-allowed bg-neutral-soft text-text-muted"
          )}
        >
          {upload.isPending ? (
            <Spinner />
          ) : (
            <PaperclipIcon aria-hidden="true" className="size-icon" strokeWidth={1.8} />
          )}
          إرفاق ملف PDF أو صورة
        </label>
      )}
      {/* بعد الرفع لا حقل: تسميته هي الزر الذي حل اسم الملف محله. */}
      {value ? null : (
        <input
          id={id}
          type="file"
          accept="application/pdf,image/png,image/jpeg"
          className="sr-only"
          disabled={Boolean(offline) || upload.isPending}
          aria-describedby={message ? `${id}-message` : undefined}
          onChange={(event) => {
            const file = event.target.files?.[0]
            event.target.value = ""
            if (file) upload.mutate(file)
          }}
        />
      )}
      {message ? (
        <p id={`${id}-message`} className="text-sm text-danger dark:text-danger-strong">
          {message}
        </p>
      ) : null}
    </div>
  )
}

type FileRow = AttachmentRef & { size: number }

/** مرفقات سند (DESIGN_SYSTEM 7.2): صف لكل ملف باسمه وحجمه، وزر إزالته لمن يعدّل السند. */
export function AttachmentList({
  attachments,
  onRemove,
  removing = false,
}: {
  attachments: FileRow[]
  onRemove?: (id: number) => void
  removing?: boolean
}) {
  const offline = useOfflineReason()
  return (
    <ul aria-label="المرفقات" className="flex flex-col gap-2 text-sm">
      {attachments.map((attachment) => {
        const size = formatFileSize(attachment.size)
        return (
          <li
            key={attachment.id}
            className="flex min-h-control items-center justify-between gap-3 rounded-md border border-border-strong px-3"
          >
            <span className="min-w-0 flex-1 truncate">
              <AttachmentLink attachment={attachment} />
            </span>
            <span className="shrink-0 text-text-muted">
              <Code>{size.value}</Code> {size.unit}
            </span>
            {onRemove ? (
              <button
                type="button"
                aria-label={`إزالة ${attachment.original_name}`}
                disabled={Boolean(offline) || removing}
                className="inline-flex items-center rounded-sm text-text-secondary hover:text-text disabled:cursor-not-allowed disabled:text-text-muted"
                onClick={() => onRemove(attachment.id)}
              >
                <XIcon aria-hidden="true" className="size-icon" strokeWidth={1.8} />
              </button>
            ) : null}
          </li>
        )
      })}
    </ul>
  )
}

/** زر الإرفاق بإطار متقطع. يسلّم الملف، والرفع والربط لمن يستعمله. */
export function AttachButton({
  label = "إرفاق مستند",
  accept = "application/pdf,image/png,image/jpeg",
  onFile,
  pending,
  reason,
  error,
}: {
  label?: string
  accept?: string
  onFile: (file: File) => void
  pending: boolean
  /** سبب التعطيل، غير الانقطاع. */
  reason?: string | null
  error?: string | null
}) {
  const id = React.useId()
  const offline = useOfflineReason()
  const blocked = offline ?? reason
  const message = error ?? blocked
  return (
    <div className="flex flex-col gap-1">
      <label
        htmlFor={id}
        className={cn(
          "flex h-control cursor-pointer items-center justify-center gap-2 rounded-md border border-dashed border-border-strong text-sm font-semibold text-text-secondary transition-colors duration-hover hover:border-border-hover hover:bg-surface-alt",
          (blocked || pending) && "cursor-not-allowed bg-neutral-soft text-text-muted"
        )}
      >
        {pending ? (
          <Spinner />
        ) : (
          <PaperclipIcon aria-hidden="true" className="size-icon" strokeWidth={1.8} />
        )}
        {label}
      </label>
      <input
        id={id}
        type="file"
        accept={accept}
        className="sr-only"
        disabled={Boolean(blocked) || pending}
        aria-describedby={message ? `${id}-message` : undefined}
        onChange={(event) => {
          const file = event.target.files?.[0]
          event.target.value = ""
          if (file) onFile(file)
        }}
      />
      {message ? (
        <p id={`${id}-message`} className="text-sm text-danger dark:text-danger-strong">
          {message}
        </p>
      ) : null}
    </div>
  )
}
