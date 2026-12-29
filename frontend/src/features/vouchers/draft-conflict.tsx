"use client"

import * as React from "react"

import type { Voucher } from "@/api/vouchers"
import { Amount, Code, DateText, MonthText } from "@/components/amount"
import { AttachmentLink } from "@/components/attachment"
import { Button } from "@/components/ui/button"
import { Card } from "@/components/ui/card"
import type { Difference, Shown } from "@/features/vouchers/draft-diff"

const TITLE = "عُدّلت المسودة من نافذة أخرى"
const INTRO =
  "حُفظت المسودة من نافذة أخرى بعد أن فتحتها هنا. لم يُحفظ ما في هذه النافذة ولم يُرسل. راجع الفرق، ثم احفظ أو أرسل."

function Value({ shown }: { shown: Shown | null }) {
  if (!shown) return <span className="text-text-muted">فارغ</span>
  if (shown.kind === "money") return <Amount value={shown.value} />
  if (shown.kind === "date") return <DateText value={shown.value} />
  if (shown.kind === "month") return <MonthText value={shown.value} />
  return shown.kind === "code" ? <Code>{shown.value}</Code> : shown.value
}

/**
 * المسودة حُفظت من نافذة أخرى بعد أن قرأتها هذه (القسم 8.3). ما كُتب هنا باقٍ في النموذج، ولا حفظ ولا
 * إرسال حتى يرى صاحبها الفرق ويختار.
 */
export function DraftConflict({
  differences,
  attachments = { added: [], removed: [] },
  note,
  title = TITLE,
  intro = INTRO,
  onTheirs,
  onMine,
}: {
  differences: Difference[]
  /** ما يُقال حين لا فرق يُعرض في الحقول. */
  note?: string
  attachments?: { added: Voucher["attachments"]; removed: Voucher["attachments"] }
  title?: string
  intro?: string
  onTheirs: () => void
  /** بدونه لا يُبقى ما كُتب هنا: لم يعد ما في الخادم يقبل تعديلاً. */
  onMine?: () => void
}) {
  const cell = "px-3 py-2 text-start align-top"
  return (
    <Card title={title} role="region" aria-label={title}>
      <div className="flex flex-col gap-4">
        <p role="alert" className="text-sm text-text-secondary">
          {intro}
        </p>
        {note && differences.length === 0 ? <p className="text-sm">{note}</p> : null}
        {differences.length > 0 ? (
          <div
            tabIndex={0}
            role="region"
            aria-label="الفرق بين النافذة والخادم"
            className="overflow-x-auto"
          >
            <table className="w-full border-collapse text-sm">
              <caption className="sr-only">الفرق بين النافذة والخادم</caption>
              <thead>
                <tr className="bg-surface-alt text-text-muted">
                  <th scope="col" className={`${cell} font-semibold`}>
                    الحقل
                  </th>
                  <th scope="col" className={`${cell} font-semibold`}>
                    في هذه النافذة
                  </th>
                  <th scope="col" className={`${cell} font-semibold`}>
                    في الخادم الآن
                  </th>
                </tr>
              </thead>
              <tbody>
                {differences.map((row) => (
                  <tr key={row.key} className="border-b border-border">
                    <th scope="row" className={`${cell} font-semibold`}>
                      {row.label}
                    </th>
                    {row.opaque ? (
                      <td colSpan={2} className={cell}>
                        مختلف بين النافذتين
                      </td>
                    ) : (
                      <>
                        <td className={cell}>
                          <Value shown={row.mine} />
                        </td>
                        <td className={cell}>
                          <Value shown={row.theirs} />
                        </td>
                      </>
                    )}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : null}
        {[
          { label: "مرفقات أُضيفت", files: attachments.added },
          { label: "مرفقات أُزيلت", files: attachments.removed },
        ].map(({ label, files }) =>
          files.length > 0 ? (
            <div key={label} className="flex flex-col gap-1 text-sm">
              <h3 className="font-semibold">{label}</h3>
              <ul className="flex flex-col gap-1">
                {files.map((file) => (
                  <li key={file.id}>
                    <AttachmentLink attachment={file} />
                  </li>
                ))}
              </ul>
            </div>
          ) : null
        )}
        <div className="flex flex-wrap gap-2">
          {differences.length > 0 ? (
            <>
              <Button onClick={onTheirs}>عرض ما في الخادم</Button>
              {onMine ? (
                <Button variant="secondary" onClick={onMine}>
                  إبقاء ما كتبته هنا
                </Button>
              ) : null}
            </>
          ) : (
            <Button onClick={onMine ?? onTheirs}>راجعتُ التغيير</Button>
          )}
        </div>
      </div>
    </Card>
  )
}
