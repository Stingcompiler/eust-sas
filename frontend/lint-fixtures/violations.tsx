// ملف مخالفات متعمَّدة لاختبار قواعد الفحص (tests/lint-rules.test.ts). لا يُبنى ولا يُستورد.
import { useMutation } from "@tanstack/react-query"

export function Bad({ amount }: { amount: string }) {
  const total = Number(amount) + parseFloat(amount)
  const shown = total.toLocaleString()
  window.localStorage.setItem("draft", shown)
  useMutation({ mutationFn: async () => undefined })
  return (
    <div className="w-[13px] bg-red-500 text-xs duration-150" style={{ color: "#ff0000" }}>
      {+amount}
    </div>
  )
}
