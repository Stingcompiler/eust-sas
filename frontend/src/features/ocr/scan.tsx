"use client"

import * as React from "react"
import Link from "next/link"

import { errorMessage } from "@/api/client"
import { useWriteMutation } from "@/api/mutation"
import { uploadDocument, useOcrDocument, type OcrDocument, type OcrFields } from "@/api/ocr"
import { Amount, Code, DateText, DateTimeText } from "@/components/amount"
import { AttachButton, AttachmentLink } from "@/components/attachment"
import { Button } from "@/components/ui/button"
import { InlineMessage, StatusBadge } from "@/components/ui/feedback"
import { voucherHref } from "@/features/vouchers/shared"

export type FieldName = keyof OcrFields

const LABELS: [FieldName, string][] = [
  ["date", "التاريخ"],
  ["amount", "المبلغ"],
  ["party", "الجهة"],
  ["description", "البيان"],
  ["doc_no", "رقم المستند"],
]

/** رفع مستند لقراءته، وحالته حتى تنتهي. */
export function useScan(onUploaded?: (document: OcrDocument) => void) {
  const [uploaded, setUploaded] = React.useState<OcrDocument | null>(null)
  const upload = useWriteMutation({
    mutationFn: uploadDocument,
    onSuccess: (document) => {
      setUploaded(document)
      onUploaded?.(document)
    },
  })
  const query = useOcrDocument(uploaded)
  return { document: uploaded ? (query.data ?? uploaded) : null, upload, readError: query.error }
}

function Duplicate({ document }: { document: OcrDocument }) {
  if (!document.duplicate) return null
  const { uploaded_at: at, vouchers } = document.duplicate
  return (
    <InlineMessage tone="warning">
      الملف نفسه رُفع من قبل في <DateTimeText value={at} />.
      {vouchers.length > 0 ? " وهو مرفق بـ: " : " تأكد أنه لم يُصرف."}
      {vouchers.map((voucher, index) => (
        <React.Fragment key={voucher.id}>
          {index > 0 ? "، " : null}
          <Link href={voucherHref(voucher.id)} className="font-bold underline underline-offset-2">
            {voucher.description || "سند بلا بيان"}
          </Link>{" "}
          <DateText value={voucher.date} />
        </React.Fragment>
      ))}
    </InlineMessage>
  )
}

/** الصورة بجانب النموذج. PDF يُفتح في لسان: الخادم يمنع عرضه داخل الصفحة. */
function Preview({ document }: { document: OcrDocument }) {
  const { file } = document
  return (
    <div className="flex flex-col gap-2 text-sm">
      {file.mime.startsWith("image/") ? (
        <a href={`/files/${file.id}/`} target="_blank" rel="noreferrer">
          {/* eslint-disable-next-line @next/next/no-img-element -- ملف محمي من الخادم، لا صورة من الواجهة. */}
          <img
            src={`/files/${file.id}/`}
            alt={`المستند ${file.original_name}`}
            className="scan-image rounded-md border border-border"
          />
        </a>
      ) : null}
      <AttachmentLink attachment={file} />
    </div>
  )
}

function Value({ name, value }: { name: FieldName; value: string }) {
  if (name === "amount") return <Amount value={value} className="font-semibold" />
  if (name === "date") return <DateText value={value} className="font-semibold" />
  if (name === "doc_no") return <Code className="font-semibold">{value}</Code>
  return <span className="font-semibold">{value}</span>
}

/**
 * ما قُرئ من المستند، حقلاً حقلاً. لا حقل يدخل النموذج إلا بزره (R16)، وما ثقته منخفضة معلَّم بلونه
 * ونصه. حقل لا موضع له في النموذج يُعرض بلا زر.
 */
function Suggestions({
  fields,
  names,
  onUse,
}: {
  fields: OcrFields
  names?: FieldName[]
  onUse: (name: FieldName, value: string) => (() => void) | null
}) {
  const rows = LABELS.flatMap(([name, label]) => {
    const found = fields[name]
    return found && (!names || names.includes(name)) ? [{ name, label, ...found }] : []
  })
  if (rows.length === 0) {
    return (
      <p className="text-sm text-text-muted">
        لم يُقرأ من المستند ما يفيد هنا. اكتب الحقول وأنت تراه.
      </p>
    )
  }
  return (
    <ul aria-label="ما قُرئ من المستند" className="flex flex-col divide-y divide-border text-sm">
      {rows.map((row) => {
        const use = onUse(row.name, row.value)
        return (
          <li key={row.name} className="flex items-center justify-between gap-3 py-2">
            <div className="flex min-w-0 flex-col items-start gap-1">
              <span className="text-text-muted">{row.label}</span>
              <Value name={row.name} value={row.value} />
              {row.low ? <StatusBadge tone="warning">غير واضح، راجعه</StatusBadge> : null}
            </div>
            {use ? (
              <Button variant="secondary" aria-label={`استعمال ${row.label}`} onClick={use}>
                استعمال
              </Button>
            ) : null}
          </li>
        )
      })}
    </ul>
  )
}

/** لوحة قراءة مستند: الرفع، ثم المستند وحالته، ثم اقتراحاته. */
export function ScanPanel({
  scan,
  names,
  onUse,
  reason,
  children,
}: {
  scan: ReturnType<typeof useScan>
  /** الحقول التي تفيد هذه الشاشة. الكل حين تغيب. */
  names?: FieldName[]
  /** ما يفعله زر الحقل، أو لا شيء حين لا موضع له. */
  onUse: (name: FieldName, value: string) => (() => void) | null
  reason?: string | null
  children?: React.ReactNode
}) {
  const { document, upload, readError } = scan
  return (
    <div className="flex flex-col gap-3">
      {document ? (
        <>
          <Preview document={document} />
          <Duplicate document={document} />
          {document.status === "QUEUED" ? (
            <p role="status" className="text-sm text-text-secondary">
              يُقرأ المستند. تستطيع أن تكمل الكتابة، وتظهر الاقتراحات هنا حين تنتهي قراءته.
            </p>
          ) : document.status === "FAILED" ? (
            <InlineMessage tone="warning">{document.error}</InlineMessage>
          ) : document.provider === "manual" ? (
            <p className="text-sm text-text-muted">
              القراءة الآلية غير مفعَّلة. اكتب الحقول وأنت ترى المستند.
            </p>
          ) : (
            <Suggestions fields={document.suggestions} names={names} onUse={onUse} />
          )}
          {readError ? (
            <InlineMessage tone="danger">{errorMessage(readError)}</InlineMessage>
          ) : null}
          {children}
        </>
      ) : (
        <p className="text-sm text-text-muted">
          ارفع صورة الفاتورة أو المستند، فيُقترح منها ما تكتبه. لا يُكتب شيء إلا بضغطك.
        </p>
      )}
      <AttachButton
        label={document ? "قراءة مستند آخر" : "قراءة مستند"}
        onFile={(file) => upload.mutate(file)}
        pending={upload.isPending}
        reason={reason}
        error={errorMessage(upload.error)}
      />
    </div>
  )
}
