/**
 * بطاقات سطر الأصل الثابت كما يكتبها المُعدّ (R40)، في السند وفي الأرصدة الافتتاحية.
 * مجموعها يقارنه الخادم بمبلغ السطر، ولا جمع هنا (R64).
 */
import type { components } from "@/api/schema"
import { asMoney, formatDate, formatMoney, parseAmount, parseDate } from "@/lib/format"

type Schemas = components["schemas"]
export type AssetCard = Schemas["AssetCard"]
export type AssetCardWrite = Schemas["AssetCardWriteRequest"]

export type CardDraft = {
  key: string
  description: string
  cost: string
  serial: string
  location: string
  keeper: string
  /** في الأرصدة الافتتاحية وحدها. بطاقة الشراء تاريخها يوم الصرف. */
  acquired: string
}

let count = 0

export function newCard(patch: Partial<CardDraft> = {}): CardDraft {
  count += 1
  return {
    description: "",
    cost: "",
    serial: "",
    location: "",
    keeper: "",
    acquired: "",
    ...patch,
    key: `card-${count}`,
  }
}

export const cardsOf = (rows: AssetCard[]): CardDraft[] =>
  rows.map((row) =>
    newCard({
      description: row.description,
      cost: formatMoney(asMoney(row.cost)),
      serial: row.serial_no,
      location: row.location,
      keeper: row.keeper,
      acquired: row.acquired_on ? formatDate(row.acquired_on) : "",
    })
  )

const blank = (card: CardDraft) =>
  ![card.description, card.cost, card.serial, card.location, card.keeper, card.acquired].some(
    (text) => text.trim()
  )

/** البطاقات كما تُرسل، وأول ما لا يمكن إرساله منها. بطاقة لم يُكتب فيها شيء لا تُرسل. */
export function readCards(cards: CardDraft[]): { body: AssetCardWrite[]; error: string | null } {
  let error: string | null = null
  const body: AssetCardWrite[] = []
  cards.forEach((card, index) => {
    if (blank(card)) return
    const at = `البطاقة ${index + 1}`
    const cost = parseAmount(card.cost)
    const acquired = card.acquired.trim() ? parseDate(card.acquired) : null
    if (!card.description.trim()) error ??= `${at}: اكتب وصف الأصل.`
    else if (!cost) error ??= `${at}: اكتب التكلفة بأرقام وخانتين على الأكثر.`
    else if (card.acquired.trim() && !acquired) {
      error ??= `${at}: اكتب التاريخ بصيغة يوم/شهر/سنة.`
    }
    body.push({
      description: card.description.trim(),
      cost,
      serial_no: card.serial.trim(),
      location: card.location.trim(),
      keeper: card.keeper.trim(),
      acquired_on: acquired,
    })
  })
  return { body, error }
}
