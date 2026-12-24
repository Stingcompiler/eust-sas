"use client"

import * as React from "react"
import Link from "next/link"
import { useRouter } from "next/navigation"

import { errorMessage } from "@/api/client"
import { historyApi, useHistoryBatches, useHistoryMutation, type HistoryBatch } from "@/api/history"
import { Amount, Code, DateTimeText } from "@/components/amount"
import { AttachButton, FileName } from "@/components/attachment"
import { DataTable, onePage, type Column } from "@/components/data-table"
import { PageHeader } from "@/components/page"
import { Card } from "@/components/ui/card"
import { BatchStatus, batchHref, Count } from "@/features/history/shared"

const XLSX = ".xlsx,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

const COLUMNS: Column<HistoryBatch>[] = [
  {
    key: "file",
    header: "الملف",
    cell: (row) => (
      <Link
        href={batchHref(row.id)}
        className="font-semibold text-primary-strong underline-offset-2 hover:underline"
      >
        <FileName name={row.file.original_name} />
      </Link>
    ),
  },
  {
    key: "year",
    header: "السنة",
    cell: (row) => (row.year === null ? "—" : <Code>{row.year}</Code>),
  },
  { key: "status", header: "الحالة", cell: (row) => <BatchStatus batch={row} /> },
  {
    key: "waiting",
    header: "تحتاج مراجعة",
    align: "end",
    cell: (row) => <Count value={row.waiting} />,
  },
  { key: "ready", header: "جاهزة", align: "end", cell: (row) => <Count value={row.ready} /> },
  {
    key: "total",
    header: "مجموع الجاهز",
    align: "end",
    cell: (row) => <Amount value={row.total} />,
  },
  {
    key: "uploaded",
    header: "رفعه",
    cell: (row) => (
      <span className="flex flex-col">
        {row.uploaded_by}
        <DateTimeText value={row.uploaded_at} className="self-start text-text-muted" />
      </span>
    ),
  },
]

/** البيانات التاريخية (الشاشة 20): دفعات سنوات ما قبل النظام، للمقارنة وحدها (R50). */
export function HistoryScreen() {
  const router = useRouter()
  const query = useHistoryBatches()
  const upload = useHistoryMutation(historyApi.upload, (batch) => router.push(batchHref(batch.id)))
  return (
    <>
      <PageHeader
        title="البيانات التاريخية"
        description="مصروفات سنة سبقت النظام، من ملف Excel. تظهر في عمود المقارنة وحده، ولا تدخل الدفاتر ولا رصيداً ولا متاحاً."
      />
      <div className="flex flex-col gap-5">
        {query.data?.can_upload ? (
          <Card title="رفع ملف سنة">
            <div className="flex flex-col gap-3">
              <p className="text-sm text-text-secondary">
                ملف xlsx فيه ورقة لكل شهر: عمود للتاريخ، وعمود للبيان، وعمود لكل بند. بعد الرفع تُعرض
                الأوراق لتتأكد من أعمدتها قبل أن تُقرأ.
              </p>
              <AttachButton
                label="رفع ملف Excel"
                accept={XLSX}
                onFile={(file) => upload.mutate(file)}
                pending={upload.isPending}
                error={errorMessage(upload.error)}
              />
            </div>
          </Card>
        ) : null}
        <Card title="الدفعات">
          <DataTable
            caption="دفعات البيانات التاريخية"
            columns={COLUMNS}
            query={onePage(query, query.data?.batches)}
            rowKey={(row) => row.id}
            empty={{
              title: "لا بيانات تاريخية بعد",
              hint: "عمود السنة السابقة يظهر في الموازنة بعد نشر أول دفعة.",
            }}
          />
        </Card>
      </div>
    </>
  )
}
