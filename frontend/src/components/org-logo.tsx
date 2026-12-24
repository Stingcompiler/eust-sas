import { cn } from "@/lib/utils"

const SIZES = {
  bar: "size-logo-bar p-1",
  /** لوحة الدخول: صغير فوق النموذج، وكبير بجانبه. */
  brand: "size-logo-bar p-1 xl:size-logo-page",
  page: "size-logo-page p-1",
  preview: "size-logo-preview p-2",
} as const

/**
 * شعار المؤسسة في مربع أبيض في الوضعين (DESIGN_SYSTEM 13)، كاملاً بلا قص. زينة بجانب الاسم.
 * يأتي من الخادم في كل فتح ولا يُحفظ في الجهاز.
 */
export function OrgLogo({
  src,
  size = "bar",
  className,
}: {
  src: string
  size?: keyof typeof SIZES
  className?: string
}) {
  if (!src) return null
  return (
    <span
      className={cn(
        "inline-flex shrink-0 items-center justify-center rounded-md bg-qr-paper",
        SIZES[size],
        className
      )}
    >
      {/* eslint-disable-next-line @next/next/no-img-element -- تصدير ثابت بلا تحسين صور */}
      <img src={src} alt="" className="size-full object-contain" />
    </span>
  )
}

/** ترويسة الورقة المطبوعة (DESIGN_SYSTEM 8.1): الشعار ثم اسم المؤسسة. */
export function PrintOrg({ org }: { org: { name: string; logo: string } }) {
  return (
    <div className="flex items-center gap-3">
      <OrgLogo src={org.logo} size="page" />
      <p className="font-display text-md font-bold">{org.name}</p>
    </div>
  )
}
