import Link from "next/link"

import { buttonClass } from "@/components/ui/button"

/** مسار غير معروف. عامل الخدمة يجيب به أي تنقل لا يعرفه (ARCHITECTURE 12.3). */
export default function NotFound() {
  return (
    <main className="flex min-h-dvh items-center justify-center bg-bg p-6 text-text">
      <section className="flex w-login max-w-full flex-col items-center gap-4 rounded-lg bg-surface p-8 text-center shadow-card dark:border dark:border-card-border dark:shadow-none">
        <h1 className="font-display text-xl font-bold">الصفحة غير موجودة</h1>
        <p className="text-base text-text-secondary">الرابط لا يقابل شاشة في النظام.</p>
        <Link href="/" className={buttonClass("primary")}>
          العودة إلى لوحة التحكم
        </Link>
      </section>
    </main>
  )
}
