"use client"

import * as React from "react"
import { Dialog } from "radix-ui"
import { MenuIcon } from "lucide-react"

/** من هذا العرض يظهر الشريط الجانبي نفسه (`xl`). */
const WIDE = "(min-width: 80rem)"

/**
 * القائمة درجاً على الشاشة الضيقة (DESIGN_SYSTEM 6.3). حوار حقيقي: التركيز يبقى داخله ويعود إلى
 * زره، وEscape يغلقه، وما وراءه لا يُقرأ.
 */
export function MenuDrawer({
  triggerClassName,
  children,
}: {
  triggerClassName: string
  children: (close: () => void) => React.ReactNode
}) {
  const [open, setOpen] = React.useState(false)
  React.useEffect(() => {
    if (!open) return
    // نافذة وُسّعت والدرج مفتوح: الشريط ظهر، فلا يبقى حوار خفي يعطّل الصفحة.
    const wide = window.matchMedia(WIDE)
    const close = () => {
      if (wide.matches) setOpen(false)
    }
    wide.addEventListener("change", close)
    return () => wide.removeEventListener("change", close)
  }, [open])
  return (
    <Dialog.Root open={open} onOpenChange={setOpen}>
      <Dialog.Trigger className={triggerClassName} aria-label="فتح القائمة">
        <MenuIcon aria-hidden="true" className="size-icon" strokeWidth={1.8} />
      </Dialog.Trigger>
      <Dialog.Portal>
        <Dialog.Content
          dir="rtl"
          aria-describedby={undefined}
          className="fixed inset-0 z-40 flex text-text print:hidden data-open:animate-fade"
        >
          <Dialog.Title className="sr-only">القائمة</Dialog.Title>
          {children(() => setOpen(false))}
          <Dialog.Close aria-label="إغلاق القائمة" className="flex-1 bg-inverse/40" />
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  )
}
