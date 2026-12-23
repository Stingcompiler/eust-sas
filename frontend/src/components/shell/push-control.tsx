"use client"

import * as React from "react"
import { useQuery, useQueryClient } from "@tanstack/react-query"

import { errorMessage } from "@/api/client"
import { useWriteMutation } from "@/api/mutation"
import { pushApi, pushKey, usePushState, type PushState } from "@/api/push"
import { useConnectionState } from "@/components/shell/connection"
import { Button } from "@/components/ui/button"
import { InlineMessage } from "@/components/ui/feedback"
import {
  PushDeniedError,
  PushServiceError,
  disablePush,
  enablePush,
  readDevice,
  type PushSupport,
} from "@/lib/pwa/push"

const BLOCKED: Record<Exclude<PushSupport, "ready">, string> = {
  "apple-install":
    "على أجهزة Apple تصل التنبيهات بعد التثبيت: افتح قائمة المشاركة في Safari، ثم «إضافة إلى الشاشة الرئيسية»، وافتح النظام من أيقونته.",
  unsupported: "هذا المتصفح لا يستقبل تنبيهات والنظام مغلق.",
  denied:
    "المتصفح يمنع تنبيهات هذا الموقع. اسمح بها من إعدادات الموقع بجانب العنوان، ثم أعد فتح الصفحة.",
}

function reason(error: Error): string {
  if (error instanceof PushDeniedError) return "لم يُسمح بالتنبيهات، فلم تُفعَّل."
  if (error instanceof PushServiceError)
    return "لم يصل المتصفح إلى خدمة تنبيهاته. قد تكون محجوبة عن هذه الشبكة أو موقوفة في إعداداته."
  return errorMessage(error) ?? "تعذر تنفيذ الطلب."
}

function DeviceControl({ state }: { state: PushState }) {
  const queryClient = useQueryClient()
  const offline = useConnectionState() !== "online"
  const device = useQuery({
    queryKey: [...pushKey, "device", state.public_key, state.devices.join()],
    queryFn: () => readDevice(state),
    staleTime: 0,
  })
  const refresh = () => queryClient.invalidateQueries({ queryKey: pushKey })
  const test = useWriteMutation({ mutationFn: () => pushApi.test() })
  const toggle = useWriteMutation({
    mutationFn: (on: boolean) => (on ? enablePush(state) : disablePush()),
    onMutate: () => test.reset(),
    onSettled: refresh,
  })
  if (!device.data) return null
  const { support, subscribed } = device.data
  const error = toggle.error ?? test.error
  return (
    <section
      aria-label="تنبيهات هذا الجهاز"
      className="flex flex-col gap-3 rounded-md bg-surface-alt p-3"
    >
      <div className="flex flex-col gap-1 text-sm">
        <p className="font-semibold">
          {subscribed ? "التنبيهات مفعّلة على هذا الجهاز" : "تنبيه على هذا الجهاز والنظام مغلق"}
        </p>
        <p className="text-text-secondary">
          {support === "ready"
            ? "التنبيه يقول إن شيئاً ينتظرك، بلا اسم ولا مبلغ، والتفاصيل داخل النظام."
            : BLOCKED[support]}
        </p>
      </div>
      {support === "ready" ? (
        <div className="flex flex-wrap gap-2">
          {subscribed ? (
            <>
              <Button
                variant="secondary"
                disabled={offline}
                loading={test.isPending}
                onClick={() => test.mutate(undefined)}
              >
                إرسال تجربة
              </Button>
              <Button
                variant="quiet"
                disabled={offline}
                loading={toggle.isPending}
                onClick={() => toggle.mutate(false)}
              >
                إيقافها
              </Button>
            </>
          ) : (
            <Button
              disabled={offline}
              loading={toggle.isPending}
              onClick={() => toggle.mutate(true)}
            >
              تفعيل التنبيهات
            </Button>
          )}
        </div>
      ) : null}
      {error ? <InlineMessage tone="danger">{reason(error)}</InlineMessage> : null}
      {test.isSuccess && subscribed ? (
        <InlineMessage tone="info">
          أُرسلت التجربة. إن لم تصل خلال دقيقتين فخدمة تنبيهات المتصفح محجوبة عن الشبكة، أو أوقف
          الجهاز تنبيهات المتصفح.
        </InlineMessage>
      ) : null}
    </section>
  )
}

/** تفعيل تنبيهات الجهاز، في رأس نافذة الإشعارات. لا يظهر إن لم يُضبط الخادم. */
export function PushControl() {
  const { data } = usePushState(useConnectionState() === "online")
  return data?.enabled ? <DeviceControl state={data} /> : null
}
