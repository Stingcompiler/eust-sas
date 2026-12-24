import * as React from "react"
import { EyeIcon, EyeOffIcon } from "lucide-react"

import { cn } from "@/lib/utils"

/**
 * الحقل (DESIGN_SYSTEM 7.1): تسمية 14 بوزن 600 فوق الحقل بـ 4، حقل بارتفاع 40 وإطار وزوايا 12،
 * ورسالة الخطأ تحته بلون الخطر مربوطة بـ aria-describedby.
 */
type FieldProps = {
  label: string
  error?: string
  hint?: string
  children: (props: {
    id: string
    "aria-invalid": boolean | undefined
    "aria-describedby": string | undefined
  }) => React.ReactNode
}

export function Field({ label, error, hint, children }: FieldProps) {
  const id = React.useId()
  const messageId = `${id}-message`
  const message = error ?? hint
  return (
    <div className="flex flex-col gap-1">
      <label htmlFor={id} className="text-sm font-semibold text-text-secondary">
        {label}
      </label>
      {children({
        id,
        "aria-invalid": error ? true : undefined,
        "aria-describedby": message ? messageId : undefined,
      })}
      {message ? (
        <p
          id={messageId}
          className={cn(
            "text-sm",
            error ? "text-danger dark:text-danger-strong" : "text-text-muted"
          )}
        >
          {message}
        </p>
      ) : null}
    </div>
  )
}

export const inputClass =
  "h-control w-full rounded-md border border-border-strong bg-field px-3 text-sm text-text transition-colors duration-state ease-standard placeholder:text-text-muted hover:border-border-hover focus-visible:border-primary focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary aria-invalid:border-danger disabled:bg-neutral-soft disabled:text-text-muted"

export function Input({ className, ...props }: React.ComponentProps<"input">) {
  return <input className={cn(inputClass, className)} {...props} />
}

/**
 * كلمة المرور بزر يُظهر المكتوب ويخفيه. النص من اليسار، فالزر في الطرف الآخر عند تسميته.
 * اسم الزر بلا عبارة "كلمة المرور": الحقل وحده يحمل اسمها لقارئ الشاشة.
 */
export function PasswordInput({ className, ...props }: React.ComponentProps<"input">) {
  const [shown, setShown] = React.useState(false)
  const Icon = shown ? EyeOffIcon : EyeIcon
  return (
    <div className="relative">
      <Input
        {...props}
        type={shown ? "text" : "password"}
        dir="ltr"
        spellCheck={false}
        autoCapitalize="none"
        className={cn("ps-3 pe-control", className)}
      />
      <button
        type="button"
        aria-label="إظهار المكتوب"
        aria-pressed={shown}
        className="absolute inset-y-0 start-0 inline-flex w-control items-center justify-center rounded-md text-text-secondary hover:text-text"
        onClick={() => setShown(!shown)}
      >
        <Icon aria-hidden="true" className="size-icon" strokeWidth={1.8} />
      </button>
    </div>
  )
}

export function Select({ className, ...props }: React.ComponentProps<"select">) {
  return <select className={cn(inputClass, className)} {...props} />
}

export function Textarea({ className, ...props }: React.ComponentProps<"textarea">) {
  return <textarea rows={3} className={cn(inputClass, "h-auto py-2", className)} {...props} />
}

/** خانة اختيار بنصها. النص يذكر الأثر. */
export function Checkbox({
  label,
  className,
  ...props
}: Omit<React.ComponentProps<"input">, "type"> & { label: string }) {
  return (
    <label className={cn("flex items-center gap-2 text-sm", className)}>
      <input type="checkbox" className="size-icon shrink-0 accent-primary" {...props} />
      {label}
    </label>
  )
}
