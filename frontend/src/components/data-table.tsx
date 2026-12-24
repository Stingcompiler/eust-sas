"use client"

import * as React from "react"

import { errorMessage } from "@/api/client"
import { Button } from "@/components/ui/button"
import { EmptyState, InlineMessage, Skeleton } from "@/components/ui/feedback"
import { cn } from "@/lib/utils"

export type Column<T> = {
  key: string
  header: string
  cell: (row: T) => React.ReactNode
  /** أعمدة الأرقام بمحاذاة النهاية، والنص بمحاذاة البداية (DESIGN_SYSTEM 7.4). */
  align?: "start" | "end"
  className?: string
}

type PagedQuery<T> = {
  data?: { pages: { results: T[] }[] }
  isPending: boolean
  error: unknown
  refetch: () => unknown
  hasNextPage: boolean
  isFetchingNextPage: boolean
  fetchNextPage: () => unknown
}

/** صفوف كل الصفحات المحمَّلة من استعلام بترقيم المؤشر. */
export function rowsOf<T>(query: { data?: { pages: { results: T[] }[] } }): T[] {
  return query.data?.pages.flatMap((page) => page.results) ?? []
}

/** استعلام يعيد صفوفه كلها مرة واحدة، بالشكل الذي ينتظره الجدول. */
export function onePage<T>(
  query: { isPending: boolean; error: unknown; refetch: () => unknown },
  rows: T[] | undefined
): PagedQuery<T> {
  return {
    data: rows ? { pages: [{ results: rows }] } : undefined,
    isPending: query.isPending,
    error: query.error,
    refetch: query.refetch,
    hasNextPage: false,
    isFetchingNextPage: false,
    fetchNextPage: () => undefined,
  }
}

/**
 * الجدول (DESIGN_SYSTEM 7.4): عنصر table حقيقي، خطوط أفقية، وحالاته الثلاث الإلزامية:
 * فارغ، يُحمَّل، خطأ مع إعادة المحاولة.
 */
export function DataTable<T>({
  caption,
  columns,
  query,
  rows,
  rowKey,
  empty,
  selected,
  onSelect,
  opener = columns[0]?.key,
}: {
  caption: string
  columns: Column<T>[]
  query: PagedQuery<T>
  /** صفوف مصفّاة من الاستعلام نفسه. تُحسب من كل الصفحات إن لم تُمرَّر. */
  rows?: T[]
  rowKey: (row: T) => string | number
  empty: { title: string; hint?: string }
  selected?: string | number | null
  onSelect?: (row: T) => void
  /**
   * العمود الذي يحمل زر فتح الصف، الأول إن لم يُسمَّ: الصف يُفتح من لوحة المفاتيح لا بالنقر وحده.
   * `null` لجدول في صفه رابط أو زر يفتح الشيء نفسه.
   */
  opener?: string | null
}) {
  const shown = rows ?? rowsOf(query)

  if (query.isPending) {
    return (
      <div className="flex flex-col gap-2" aria-busy="true">
        <Skeleton className="h-row w-full" />
        <Skeleton className="h-row w-full" />
        <Skeleton className="h-row w-full" />
      </div>
    )
  }
  if (query.error) {
    return (
      <div className="flex flex-col items-start gap-3">
        <InlineMessage tone="danger">{errorMessage(query.error)}</InlineMessage>
        <Button variant="secondary" onClick={() => void query.refetch()}>
          إعادة المحاولة
        </Button>
      </div>
    )
  }
  if (shown.length === 0) return <EmptyState title={empty.title}>{empty.hint}</EmptyState>

  return (
    <div className="flex flex-col gap-3">
      <div className="overflow-x-auto">
        <table className="w-full border-collapse text-sm">
          <caption className="sr-only">{caption}</caption>
          <thead>
            <tr className="bg-surface-alt text-text-muted">
              {columns.map((column) => (
                <th
                  key={column.key}
                  scope="col"
                  className={cn(
                    "px-3 py-2 font-semibold whitespace-nowrap",
                    column.align === "end" ? "text-end" : "text-start"
                  )}
                >
                  {column.header}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {shown.map((row) => {
              const key = rowKey(row)
              const isSelected = selected === key
              return (
                <tr
                  key={key}
                  aria-selected={onSelect ? isSelected : undefined}
                  onClick={onSelect ? () => onSelect(row) : undefined}
                  className={cn(
                    "border-b border-border transition-colors duration-hover",
                    onSelect && "cursor-pointer",
                    isSelected ? "bg-row-selected" : "hover:bg-row-hover"
                  )}
                >
                  {columns.map((column, index) => (
                    <td
                      key={column.key}
                      className={cn(
                        "px-3 py-2 align-middle",
                        isSelected && index === 0 && "row-marker",
                        column.align === "end" ? "text-end" : "text-start",
                        column.className
                      )}
                    >
                      {onSelect && column.key === opener ? (
                        // بلا معالج: نقرته، ومثلها Enter والمسافة، تصعد إلى الصف.
                        <button
                          type="button"
                          aria-pressed={isSelected}
                          className="cursor-pointer rounded-sm text-start"
                        >
                          {column.cell(row)}
                        </button>
                      ) : (
                        column.cell(row)
                      )}
                    </td>
                  ))}
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>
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
  )
}

/** خلية بسطرين: اسم وتحته وصف بلون ثانوي. */
export function TwoLine({ title, sub }: { title: React.ReactNode; sub?: React.ReactNode }) {
  return (
    <span className="flex flex-col">
      <span className="font-semibold">{title}</span>
      {sub ? <span className="text-text-muted">{sub}</span> : null}
    </span>
  )
}
