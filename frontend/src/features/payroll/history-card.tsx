"use client"

import * as React from "react"
import type { InfiniteData, UseInfiniteQueryResult } from "@tanstack/react-query"

import type { Page } from "@/api/access"
import { rowsOf } from "@/components/data-table"
import { QueryState } from "@/components/query-state"
import { Button } from "@/components/ui/button"
import { Card } from "@/components/ui/card"
import { EmptyState } from "@/components/ui/feedback"

/** قرارات سابقة، تُقرأ حين تُفتح وحدها. */
export function HistoryCard<T>({
  title,
  hint,
  useRows,
  children,
}: {
  title: string
  hint: string
  useRows: (enabled: boolean) => UseInfiniteQueryResult<InfiniteData<Page<T>>>
  children: (rows: T[]) => React.ReactNode
}) {
  const [open, setOpen] = React.useState(false)
  const query = useRows(open)
  const rows = rowsOf(query)
  return (
    <Card
      title={title}
      actions={
        <Button variant="quiet" aria-expanded={open} onClick={() => setOpen(!open)}>
          {open ? "إخفاء" : "عرض"}
        </Button>
      }
    >
      {!open ? (
        <p className="text-sm text-text-muted">{hint}</p>
      ) : !query.data ? (
        <QueryState query={query} />
      ) : rows.length === 0 ? (
        <EmptyState title="لا قرارات بعد" />
      ) : (
        <div className="flex flex-col gap-3">
          {children(rows)}
          {query.hasNextPage ? (
            <Button
              variant="secondary"
              className="self-center"
              loading={query.isFetchingNextPage}
              onClick={() => void query.fetchNextPage()}
            >
              عرض المزيد
            </Button>
          ) : null}
        </div>
      )}
    </Card>
  )
}
