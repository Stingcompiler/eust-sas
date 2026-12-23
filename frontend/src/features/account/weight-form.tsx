"use client"

import { useQueryClient } from "@tanstack/react-query"

import { authApi, queryKeys, type Me, type UiWeight } from "@/api/auth"
import { errorMessage } from "@/api/client"
import { useWriteMutation } from "@/api/mutation"
import { useCurrentUser } from "@/components/shell/app-shell"
import { useOfflineReason } from "@/components/shell/connection"
import { InlineMessage } from "@/components/ui/feedback"

const WEIGHTS: { value: UiWeight; label: string; effect: string }[] = [
  { value: "NORMAL", label: "عادي", effect: "وزن النظام المعتاد." },
  { value: "MEDIUM", label: "متوسط", effect: "أثقل بدرجة." },
  { value: "HEAVY", label: "عريض", effect: "أثقل بدرجتين، وأوضح لمن يتعبه الخط الرفيع." },
]

/** وزن الخط لصاحب الحساب وحده (السؤال 265). يظهر فور اختياره، ويعود كما كان إن لم يُحفظ. */
export function WeightForm() {
  const queryClient = useQueryClient()
  const offline = useOfflineReason()
  const current = useCurrentUser().ui_weight
  const show = (ui_weight: UiWeight) =>
    queryClient.setQueryData<Me>(queryKeys.me, (me) => (me ? { ...me, ui_weight } : me))
  const save = useWriteMutation({
    mutationFn: ({ next }: { next: UiWeight; before: UiWeight }) => authApi.setWeight(next),
    onSuccess: (data) => show(data.ui_weight),
    onError: (_error, { before }) => show(before),
  })
  return (
    <div className="flex flex-col gap-3">
      <p className="text-sm text-text-muted">
        يغيّر خط الشاشات في حسابك وحده، ويتبعك على أي جهاز تدخل منه. المطبوع لا يتغير.
      </p>
      <fieldset className="flex flex-col gap-2" disabled={offline !== null}>
        <legend className="sr-only">وزن الخط</legend>
        {WEIGHTS.map(({ value, label, effect }) => (
          <label
            key={value}
            className="flex cursor-pointer items-start gap-3 rounded-md border border-border-strong px-3 py-2 text-sm hover:border-border-hover hover:bg-surface-alt"
          >
            <input
              type="radio"
              name="ui-weight"
              aria-labelledby={`weight-${value}`}
              aria-describedby={`weight-effect-${value}`}
              className="mt-px size-icon shrink-0 accent-primary"
              checked={current === value}
              onChange={() => {
                // تعطيل الحقل أثناء الحفظ يُفقد لوحة المفاتيح مكانها، فيُتجاهل الاختيار حتى يصل الرد.
                if (save.isPending) return
                show(value)
                save.mutate({ next: value, before: current })
              }}
            />
            <span className="flex flex-col">
              <span id={`weight-${value}`} className="font-semibold">
                {label}
              </span>
              <span id={`weight-effect-${value}`} className="text-text-muted">
                {effect}
              </span>
            </span>
          </label>
        ))}
      </fieldset>
      {offline ? <InlineMessage tone="warning">{offline}</InlineMessage> : null}
      {save.error ? <InlineMessage tone="danger">{errorMessage(save.error)}</InlineMessage> : null}
    </div>
  )
}
