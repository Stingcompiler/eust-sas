"use client"

import * as React from "react"
import { Popover } from "radix-ui"

import { inputClass } from "@/components/ui/field"
import { matchesSearch } from "@/lib/arabic"
import { latinDigits } from "@/lib/format"
import { cn } from "@/lib/utils"

export type Option = { id: number; code?: string; name: string; note?: string }

/** رمز معزول الاتجاه داخل نص عادي (R65): الحقل نص بلا عناصر، فيُعزل بحرفي العزل. */
export function optionLabel(option: Option): string {
  return option.code ? `\u2066${option.code}\u2069 ${option.name}` : option.name
}

const SHOWN = 50

type Props<O extends Option> = {
  id?: string
  value: Option | null
  onChange: (value: O | null) => void
  options: O[]
  /** البحث في الخادم: يستقبل النص، و`options` نتيجته. بدونه تُصفّى القائمة هنا. */
  onSearch?: (text: string) => void
  loading?: boolean
  /** نص كُتب ولم يُختر من القائمة عند الخروج من الحقل. فارغ حين يُحل. */
  onUnresolved?: (text: string) => void
  /** سطر أخير في القائمة: إضافة سجل بالنص المكتوب. */
  create?: { label: (text: string) => string; onCreate: (text: string) => void }
  placeholder?: string
  empty?: string
  disabled?: boolean
  className?: string
  "aria-label"?: string
  "aria-invalid"?: boolean
  "aria-describedby"?: string
}

/**
 * منتقٍ ببحث فوري (DESIGN_SYSTEM 7.2) يعمل بلوحة المفاتيح وحدها: اكتب الرمز أو الاسم، ثم سهمان
 * و Enter. Enter والقائمة مغلقة يترك للنموذج (سطر جديد). التركيز يبقى في الحقل طوال الوقت.
 */
export function Combobox<O extends Option>({
  id,
  value,
  onChange,
  options,
  onSearch,
  loading = false,
  onUnresolved,
  create,
  placeholder,
  empty = "لا نتيجة. جرّب جزءاً من الاسم أو الرمز.",
  disabled,
  className,
  ...aria
}: Props<O>) {
  const listId = React.useId()
  // المختار يُعرض باسمه دائماً. الكتابة تلغي الاختيار فيظهر النص المكتوب.
  const [typed, setText] = React.useState<string | null>(null)
  const text = value ? null : typed
  const [open, setOpen] = React.useState(false)
  const [active, setActive] = React.useState(0)

  const query = text ?? ""
  const matches = (
    onSearch || !query.trim()
      ? options
      : options.filter((option) =>
          matchesSearch(`${option.code ?? ""} ${option.name}`, latinDigits(query))
        )
  ).slice(0, SHOWN)
  const offersCreate = Boolean(create && query.trim() && !loading)
  const count = matches.length + (offersCreate ? 1 : 0)
  const current = Math.min(active, Math.max(count - 1, 0))

  function choose(option: O) {
    onChange(option)
    onUnresolved?.("")
    setText(null)
    setOpen(false)
  }

  function pick(index: number) {
    const option = matches[index]
    if (option) choose(option)
    else if (offersCreate) {
      setOpen(false)
      create?.onCreate(query.trim())
    }
  }

  function leave() {
    setOpen(false)
    if (text === null) return
    const wanted = latinDigits(text).trim()
    if (!wanted) {
      setText(null)
      onUnresolved?.("")
      return
    }
    const exact = matches.find((option) => option.code === wanted || option.name === wanted)
    const only = !loading && matches.length === 1 ? matches[0] : undefined
    const resolved = exact ?? only
    if (resolved) choose(resolved)
    // ما كُتب يبقى ظاهراً ومعلَّماً، ولا يُحفظ السند دونه بصمت.
    else onUnresolved?.(text)
  }

  return (
    <Popover.Root open={open && !disabled} onOpenChange={setOpen}>
      <Popover.Anchor asChild>
        <input
          {...aria}
          id={id}
          type="text"
          role="combobox"
          aria-autocomplete="list"
          aria-expanded={open}
          aria-controls={open ? listId : undefined}
          aria-activedescendant={open && count > 0 ? `${listId}-${current}` : undefined}
          autoComplete="off"
          disabled={disabled}
          placeholder={placeholder}
          className={cn(inputClass, className)}
          value={text ?? (value ? optionLabel(value) : "")}
          onFocus={(event) => event.target.select()}
          onClick={() => setOpen(true)}
          onChange={(event) => {
            setText(event.target.value)
            setActive(0)
            setOpen(true)
            onSearch?.(event.target.value)
            if (value) onChange(null)
          }}
          onBlur={leave}
          onKeyDown={(event) => {
            if (event.key === "ArrowDown" || event.key === "ArrowUp") {
              event.preventDefault()
              if (!open) setOpen(true)
              else if (count > 0) {
                setActive((current + (event.key === "ArrowDown" ? 1 : count - 1)) % count)
              }
            } else if (event.key === "Enter" && open && count > 0) {
              event.preventDefault()
              event.stopPropagation()
              pick(current)
            } else if (event.key === "Escape" && open) {
              event.stopPropagation()
              setOpen(false)
            }
          }}
        />
      </Popover.Anchor>
      <Popover.Portal>
        <Popover.Content
          dir="rtl"
          align="start"
          sideOffset={4}
          onOpenAutoFocus={(event) => event.preventDefault()}
          onCloseAutoFocus={(event) => event.preventDefault()}
          // النقر في القائمة لا يأخذ التركيز من الحقل.
          onPointerDown={(event) => event.preventDefault()}
          className="z-50 combobox-list overflow-y-auto rounded-md border border-border-strong bg-surface p-1 text-sm text-text shadow-card"
        >
          {count > 0 ? (
            <ul id={listId} role="listbox" aria-label={aria["aria-label"] ?? "النتائج"}>
              {matches.map((option, index) => (
                <Row
                  key={option.id}
                  id={`${listId}-${index}`}
                  active={index === current}
                  onPick={() => pick(index)}
                >
                  {option.code ? (
                    <span className="font-semibold bidi-isolate">{option.code}</span>
                  ) : null}
                  <span className="flex-1">{option.name}</span>
                  {option.note ? <span className="text-text-muted">{option.note}</span> : null}
                </Row>
              ))}
              {offersCreate ? (
                <Row
                  id={`${listId}-${matches.length}`}
                  active={current === matches.length}
                  onPick={() => pick(matches.length)}
                >
                  <span className="font-semibold text-primary-strong">
                    {create?.label(query.trim())}
                  </span>
                </Row>
              ) : null}
            </ul>
          ) : (
            <p id={listId} className="px-3 py-2 text-text-muted">
              {loading ? "يُبحث في السجل…" : empty}
            </p>
          )}
        </Popover.Content>
      </Popover.Portal>
    </Popover.Root>
  )
}

function Row({
  id,
  active,
  onPick,
  children,
}: {
  id: string
  active: boolean
  onPick: () => void
  children: React.ReactNode
}) {
  const ref = React.useRef<HTMLLIElement>(null)
  React.useEffect(() => {
    if (active) ref.current?.scrollIntoView({ block: "nearest" })
  }, [active])
  return (
    <li
      ref={ref}
      id={id}
      role="option"
      aria-selected={active}
      onClick={onPick}
      className={cn(
        "flex cursor-pointer items-center gap-2 rounded-sm px-3 py-2",
        active ? "bg-row-selected" : "hover:bg-row-hover"
      )}
    >
      {children}
    </li>
  )
}
