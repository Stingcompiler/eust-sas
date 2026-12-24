import * as React from "react"

import { OrgLogo } from "@/components/org-logo"
import { cn } from "@/lib/utils"

/** محطات سند الصرف في المسار الكامل (أمر العمل 8.1)، مختصرة. وصف للنظام، لا بيانات منه. */
const PATH = ["الإعداد", "الموافقة", "التصديق", "المراجعة", "الصرف"]

/**
 * صفحات ما قبل الدخول (القالب ز): لوحة كحلية بهوية المؤسسة، وبجانبها ما يُطلب من المستخدم.
 * تحت 1280 تصير اللوحة شريطاً أعلى الصفحة. لا يظهر فيها شيء من بيانات النظام غير الاسم والشعار.
 */
export function AuthLayout({
  org,
  title,
  description,
  wide = false,
  bar,
  footer,
  children,
}: {
  /** غائب حتى يصل من الخادم، فلا يظهر اسم ثم يتبدّل. */
  org: { name: string; logo: string } | undefined
  title: string
  description?: React.ReactNode
  /** ربط تطبيق المصادقة: الخطوات بجانب الرمز. */
  wide?: boolean
  bar?: React.ReactNode
  footer?: React.ReactNode
  children: React.ReactNode
}) {
  return (
    <div className="flex min-h-dvh flex-col bg-surface text-text">
      {bar}
      <div className="auth-grid flex-1">
        <header className="flex flex-col bg-sidebar px-6 py-5 text-sidebar-text xl:justify-between xl:gap-8 xl:p-login-pad">
          <div className="flex min-h-logo-bar items-center gap-4 xl:my-auto xl:flex-col xl:items-start xl:gap-6">
            {/* بلا شعار أيقونة التطبيق، في المربع الأبيض نفسه لتظهر حافتها فوق الكحلي. */}
            <OrgLogo
              src={org?.logo || "/icons/icon.svg"}
              size="brand"
              className={org ? undefined : "invisible"}
            />
            <p className="flex min-w-0 flex-col xl:gap-2">
              <span className="font-display text-md font-bold xl:text-hero">
                {org ? org.name || "النظام المالي" : "\u00a0"}
              </span>
              {org?.name ? (
                <span className="text-sm text-sidebar-muted xl:text-md">النظام المالي</span>
              ) : null}
            </p>
            <div className="hidden w-full flex-col gap-4 border-t border-sidebar-divider pt-6 xl:flex">
              <p className="text-base text-sidebar-muted">مسار سند الصرف، من إعداده إلى صرفه:</p>
              <ol className="flex gap-3">
                {PATH.map((station) => (
                  <li key={station} className="flex flex-1 flex-col gap-2 text-sm font-semibold">
                    <span aria-hidden="true" className="h-bar rounded-pill bg-sidebar-muted" />
                    {station}
                  </li>
                ))}
              </ol>
            </div>
          </div>
          <p className="hidden text-sm text-sidebar-muted xl:block">
            للمستخدمين المصرَّح لهم. كل إجراء يُسجَّل باسم صاحبه.
          </p>
        </header>
        <main className="flex flex-col items-center px-6 py-8 md:justify-center xl:p-login-pad">
          <div
            className={cn(
              "my-auto flex w-login max-w-full flex-col gap-6",
              // على الهاتف يبدأ النموذج من أعلى، فلا تدفعه لوحة المفاتيح خارج الشاشة.
              "max-md:mt-0",
              wide && "md:w-link"
            )}
          >
            <div className="flex flex-col gap-1">
              <h1 className="font-display text-xl font-bold">{title}</h1>
              {description ? <p className="text-base text-text-secondary">{description}</p> : null}
            </div>
            {children}
          </div>
          {footer}
        </main>
      </div>
    </div>
  )
}
