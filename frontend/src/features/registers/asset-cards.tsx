"use client"

import * as React from "react"
import { CopyIcon, PlusIcon, Trash2Icon } from "lucide-react"

import { Amount, Code } from "@/components/amount"
import { AmountInput, DateInput } from "@/components/typed-inputs"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/field"
import { newCard, type CardDraft } from "@/features/registers/cards"

const iconButton =
  "inline-flex size-control items-center justify-center rounded-md text-text-secondary hover:bg-surface-alt hover:text-text"

/** بطاقات الأصول تحت سطرها (R40): بطاقة لكل جهاز، ومجموعها مبلغ السطر. */
export function AssetCardsEditor({
  cards,
  at,
  dated = false,
  error,
  onChange,
}: {
  cards: CardDraft[]
  /** السطر الذي تتبعه، لتسمية الحقول. */
  at: string
  /** أرصدة افتتاحية: لكل بطاقة تاريخ اقتنائها إن عُرف. */
  dated?: boolean
  error?: string
  onChange: (cards: CardDraft[]) => void
}) {
  const id = React.useId()
  const patch = (key: string, change: Partial<CardDraft>) =>
    onChange(cards.map((card) => (card.key === key ? { ...card, ...change } : card)))
  return (
    <fieldset
      className="flex min-w-0 flex-col items-start gap-2"
      aria-describedby={error ? id : undefined}
    >
      <legend className="pb-2 text-sm text-text-secondary">
        بطاقات الأصول: بطاقة لكل جهاز، ومجموع تكلفتها مبلغ السطر.
      </legend>
      {cards.map((card, index) => {
        const name = `البطاقة ${index + 1}، ${at}`
        return (
          <div key={card.key} className="flex w-full flex-wrap items-center gap-2">
            <div className="shared-row min-w-0 flex-1 gap-2">
              <Input
                aria-label={`وصف الأصل، ${name}`}
                placeholder="وصف الأصل"
                maxLength={300}
                value={card.description}
                onChange={(event) => patch(card.key, { description: event.target.value })}
              />
              <AmountInput
                aria-label={`التكلفة، ${name}`}
                placeholder="التكلفة"
                value={card.cost}
                onChange={(cost) => patch(card.key, { cost })}
              />
              <Input
                aria-label={`الرقم التسلسلي، ${name}`}
                placeholder="الرقم التسلسلي"
                maxLength={100}
                value={card.serial}
                onChange={(event) => patch(card.key, { serial: event.target.value })}
              />
              <Input
                aria-label={`الموقع، ${name}`}
                placeholder="الموقع"
                maxLength={200}
                value={card.location}
                onChange={(event) => patch(card.key, { location: event.target.value })}
              />
              <Input
                aria-label={`المسؤول، ${name}`}
                placeholder="المسؤول"
                maxLength={200}
                value={card.keeper}
                onChange={(event) => patch(card.key, { keeper: event.target.value })}
              />
              {dated ? (
                <DateInput
                  aria-label={`تاريخ الاقتناء، ${name}`}
                  placeholder="تاريخ الاقتناء"
                  value={card.acquired}
                  onChange={(acquired) => patch(card.key, { acquired })}
                />
              ) : null}
            </div>
            <div className="flex shrink-0">
              <button
                type="button"
                aria-label={`تكرار ${name}`}
                className={iconButton}
                onClick={() => {
                  const at = cards.indexOf(card) + 1
                  onChange([
                    ...cards.slice(0, at),
                    newCard({ ...card, serial: "" }),
                    ...cards.slice(at),
                  ])
                }}
              >
                <CopyIcon aria-hidden="true" className="size-icon" strokeWidth={1.8} />
              </button>
              <button
                type="button"
                aria-label={`حذف ${name}`}
                className={iconButton}
                onClick={() => onChange(cards.filter((item) => item.key !== card.key))}
              >
                <Trash2Icon aria-hidden="true" className="size-icon" strokeWidth={1.8} />
              </button>
            </div>
          </div>
        )
      })}
      {error ? (
        <p id={id} className="text-sm text-danger dark:text-danger-strong">
          {error}
        </p>
      ) : null}
      <Button variant="quiet" onClick={() => onChange([...cards, newCard()])}>
        <PlusIcon aria-hidden="true" className="size-icon" strokeWidth={1.8} />
        بطاقة
      </Button>
    </fieldset>
  )
}

type CardView = {
  description: string
  cost: string
  serial_no: string
  location: string
  keeper: string
  status?: string
  status_label?: string
}

/** البطاقات للقراءة تحت سطرها، على الشاشة وفي المطبوع. */
export function AssetCardList({ cards }: { cards: CardView[] }) {
  return (
    <ul aria-label="بطاقات الأصول" className="flex flex-col pt-1 text-text-secondary">
      {cards.map((card, index) => (
        <li key={index} className="flex flex-wrap items-baseline gap-x-2">
          <span>{card.description}</span>
          {card.serial_no ? <Code className="text-text-muted">{card.serial_no}</Code> : null}
          <Amount value={card.cost} />
          {[card.location, card.keeper].some(Boolean) ? (
            <span className="text-text-muted">
              {[card.location, card.keeper].filter(Boolean).join("، ")}
            </span>
          ) : null}
          {card.status_label && !["PENDING", "IN_USE"].includes(card.status ?? "") ? (
            <span className="font-semibold">{card.status_label}</span>
          ) : null}
        </li>
      ))}
    </ul>
  )
}
