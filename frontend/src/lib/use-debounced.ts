"use client"

import * as React from "react"

/** القيمة بعد أن تثبت مدة `delay`: للبحث والمعاينة، فلا طلب مع كل حرف. */
export function useDebounced<T>(value: T, delay: number): T {
  const [settled, setSettled] = React.useState(value)
  React.useEffect(() => {
    const timer = setTimeout(() => setSettled(value), delay)
    return () => clearTimeout(timer)
  }, [value, delay])
  return settled
}
