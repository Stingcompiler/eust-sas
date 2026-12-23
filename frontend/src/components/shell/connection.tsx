"use client"

import * as React from "react"
import { RefreshCwIcon, WifiOffIcon } from "lucide-react"

import { Button } from "@/components/ui/button"
import {
  getConnectionState,
  retryNow,
  subscribeConnection,
  type ConnectionState,
} from "@/lib/pwa/connection"
import { activateUpdate, subscribeUpdate, updateAvailable, hasDirtyForm } from "@/lib/pwa/update"

export const OFFLINE_REASON = "لا اتصال بالخادم"

export function useConnectionState(): ConnectionState {
  return React.useSyncExternalStore(subscribeConnection, getConnectionState, () => "online")
}

/** سبب تعطيل كل زر إجراء أثناء الانقطاع أو قبل اكتمال إعادة القراءة (R69). */
export function useOfflineReason(): string | null {
  return useConnectionState() === "online" ? null : OFFLINE_REASON
}

function useUpdateAvailable(): boolean {
  return React.useSyncExternalStore(subscribeUpdate, updateAvailable, () => false)
}

const barClass = "flex min-h-control items-center gap-3 px-content-x py-1 text-sm animate-fade"

/**
 * شريط الانقطاع أو شريط التحديث تحت الشريط العلوي (DESIGN_SYSTEM 16.4). لا يظهران معاً:
 * الانقطاع مقدَّم.
 */
export function StatusBars() {
  const connection = useConnectionState()
  const update = useUpdateAvailable()
  const [dirtyWarning, setDirtyWarning] = React.useState(false)

  if (connection !== "online") {
    return (
      <div role="status" className={`${barClass} bg-warning-soft text-warning-strong`}>
        <WifiOffIcon aria-hidden="true" className="size-icon shrink-0" strokeWidth={1.8} />
        <p className="flex-1">
          لا اتصال بالخادم. المعروض آخر ما حُمِّل، والإجراءات متوقفة حتى يعود الاتصال.
        </p>
        <Button variant="quiet" onClick={retryNow} className="text-warning-strong">
          إعادة المحاولة
        </Button>
      </div>
    )
  }

  if (update) {
    return (
      <div role="status" className={`${barClass} bg-primary-soft text-primary-strong`}>
        <RefreshCwIcon aria-hidden="true" className="size-icon shrink-0" strokeWidth={1.8} />
        <p className="flex-1">
          {dirtyWarning
            ? "في النموذج تغيير لم يُحفظ. احفظ المسودة ثم حدّث."
            : "صدرت نسخة جديدة من النظام."}
        </p>
        <Button
          variant="quiet"
          className="text-primary-strong"
          onClick={() => {
            if (hasDirtyForm()) setDirtyWarning(true)
            else activateUpdate()
          }}
        >
          تحديث الآن
        </Button>
      </div>
    )
  }

  return null
}

/** صفحة الانقطاع حين يُفتح التطبيق بلا اتصال (DESIGN_SYSTEM 16.4): بلا شريط جانبي وبلا بيانات. */
export function OfflineState({ onRetry }: { onRetry: () => void }) {
  return (
    <main className="flex min-h-dvh items-center justify-center bg-bg p-6">
      <section
        role="status"
        className="flex w-login max-w-full flex-col items-center gap-4 rounded-lg bg-surface p-8 text-center shadow-card dark:border dark:border-card-border dark:shadow-none"
      >
        {/* eslint-disable-next-line @next/next/no-img-element -- تصدير ثابت بلا تحسين صور */}
        <img src="/icons/icon.svg" alt="" width={64} height={64} className="rounded-md" />
        <h1 className="font-display text-xl font-bold">لا اتصال بالخادم</h1>
        <p className="text-base text-text-secondary">
          النظام لا يعمل بلا اتصال، ولا يحفظ بياناتك في هذا الجهاز. تحقق من الشبكة ثم أعد المحاولة.
        </p>
        <Button onClick={onRetry}>إعادة المحاولة</Button>
      </section>
    </main>
  )
}
