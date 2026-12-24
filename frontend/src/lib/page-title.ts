"use client"

import * as React from "react"

/**
 * عنوان لسان المتصفح: `(غير المقروء) عنوان الصفحة - اسم التطبيق`.
 * الصفحة تكتب عنوانها من رأسها، والهيكل يكتب العدد، فيُجمعان هنا في موضع واحد.
 */
let page = ""
let unread = 0
const listeners = new Set<() => void>()

/** اسم التطبيق: العنوان كما وضعه التخطيط الجذري قبل أول كتابة هنا. */
let appName: string | undefined

function render(): void {
  appName ??= document.title
  const title = [page, appName].filter(Boolean).join(" - ")
  document.title = unread > 0 ? `(${unread}) ${title}` : title
}

/** تكتبه PageHeader، فلا تُنسى صفحة ولا يختلف العنوانان. */
export function usePageTitle(title: string): void {
  React.useEffect(() => {
    page = title
    render()
    listeners.forEach((listener) => listener())
    return () => {
      page = ""
      render()
      listeners.forEach((listener) => listener())
    }
  }, [title])
}

/** عدد غير المقروء في عنوان اللسان: يُرى والمستخدم في لسان آخر. */
export function useTitleCount(count: number): void {
  React.useEffect(() => {
    unread = count
    render()
    return () => {
      unread = 0
      render()
    }
  }, [count])
}

function subscribe(listener: () => void): () => void {
  listeners.add(listener)
  return () => {
    listeners.delete(listener)
  }
}

/** عنوان الصفحة المفتوحة: لمسار صفحة ليست في القائمة. */
export function useCurrentPageTitle(): string {
  return React.useSyncExternalStore(
    subscribe,
    () => page,
    () => ""
  )
}
