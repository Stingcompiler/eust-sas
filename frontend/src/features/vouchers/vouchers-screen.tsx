"use client"

import * as React from "react"
import Link from "next/link"
import { useSearchParams } from "next/navigation"

import {
  useVoucherOptions,
  useVouchers,
  type VoucherFilters,
  type VoucherOptions,
  type VoucherSummary,
} from "@/api/vouchers"
import { Amount, DateText } from "@/components/amount"
import { DataTable, type Column } from "@/components/data-table"
import { PageHeader } from "@/components/page"
import { DateInput } from "@/components/typed-inputs"
import { Button, buttonClass } from "@/components/ui/button"
import { Card } from "@/components/ui/card"
import { Dialog, DialogContent, DialogTrigger } from "@/components/ui/dialog"
import { Checkbox, Field, Input, Select } from "@/components/ui/field"
import { ListWithPanel } from "@/features/access-shared"
import { readFilters, writeFilters, type ListFilters } from "@/features/vouchers/list-filters"
import {
  newVoucherLabel,
  STATUS_LABELS,
  VoucherBadge,
  VoucherName,
  voucherHref,
} from "@/features/vouchers/shared"
import { VoucherPanel } from "@/features/vouchers/voucher-panel"
import { formatAge, latinDigits, parseDate } from "@/lib/format"
import { useDebounced } from "@/lib/use-debounced"
import { cn } from "@/lib/utils"

const SEARCH_DELAY_MS = 250

/** كل أنواع السندات، للترشيح. */
const TYPE_LABELS = {
  PAYMENT: "سند صرف",
  RECEIPT: "سند قبض",
  TRANSFER: "سند تحويل",
  ADVANCE: "سلفة",
  CUSTODY_ISSUE: "صرف عهدة",
  CUSTODY_SETTLEMENT: "تسوية عهدة",
  BANK_CHARGE: "عمولة بنكية",
  FC_CONVERSION: "تحويل عملة",
  PAYROLL: "كشف مرتبات",
  JOURNAL: "قيد يدوي",
}

const KNOWN = { types: Object.keys(TYPE_LABELS), statuses: Object.keys(STATUS_LABELS) }

const columns: Column<VoucherSummary>[] = [
  {
    key: "voucher",
    header: "السند",
    cell: (row) => (
      <div className="flex flex-col">
        <Link
          href={voucherHref(row.id)}
          className="font-semibold underline-offset-2 hover:underline"
          onClick={(event) => event.stopPropagation()}
        >
          {row.description}
        </Link>
        <span className="text-text-muted">
          <VoucherName voucher={row} /> · {row.created_by}
        </span>
      </div>
    ),
  },
  {
    key: "status",
    header: "الحالة",
    cell: (row) => <VoucherBadge status={row.status} label={row.status_label} />,
  },
  {
    key: "station",
    header: "عند",
    cell: (row) => (
      <div className="flex flex-col">
        <span>{row.current_station_label}</span>
        <span className="text-text-muted">{formatAge(row.age_days)}</span>
      </div>
    ),
  },
  {
    key: "date",
    header: "التاريخ",
    cell: (row) => <DateText value={row.effective_date ?? row.date} />,
  },
  {
    key: "net",
    header: "الصافي",
    align: "end",
    cell: (row) => <Amount value={row.net_total} />,
  },
]

/** أنواع أكثر من هذا تُجمع بعد أولها في نافذة واحدة، فلا يمتلئ رأس الشاشة أزراراً. */
const BUTTONS = 3

function NewVoucher({ types }: { types: VoucherOptions["types"] }) {
  const shown = types.length > BUTTONS ? types.slice(0, BUTTONS - 1) : types
  const more = types.slice(shown.length)
  const href = (type: string) => `/vouchers/edit/?type=${type}`
  return (
    <>
      {shown.map((row, index) => (
        <Link
          key={row.value}
          href={href(row.value)}
          className={buttonClass(index === 0 ? "primary" : "secondary")}
        >
          {newVoucherLabel(row.value, row.label)}
        </Link>
      ))}
      {more.length > 0 ? (
        <Dialog>
          <DialogTrigger asChild>
            <Button variant="secondary">أنواع أخرى</Button>
          </DialogTrigger>
          <DialogContent title="سند جديد" description="اختر نوع السند.">
            <ul className="grid gap-2 md:grid-cols-2">
              {more.map((row) => (
                <li key={row.value}>
                  <Link
                    href={href(row.value)}
                    className={cn(buttonClass("secondary"), "w-full justify-center")}
                  >
                    {newVoucherLabel(row.value, row.label)}
                  </Link>
                </li>
              ))}
            </ul>
          </DialogContent>
        </Dialog>
      ) : null}
    </>
  )
}

/** قائمة السندات (الشاشة 4، القالب ب). ما يظهر فيها يحدده الخادم بحسب الدور. */
export function VouchersScreen() {
  const [selected, setSelected] = React.useState<number | null>(null)
  const params = useSearchParams().toString()
  const [fields, setFields] = React.useState(() => readFilters(params, KNOWN))
  const change = (patch: Partial<ListFilters>) => setFields((old) => ({ ...old, ...patch }))
  const { search, type, status, mine, from, to } = fields
  const typed = latinDigits(search).trim()
  const settled = useDebounced(typed, SEARCH_DELAY_MS)
  const q = typed ? settled : ""
  const written = writeFilters({ ...fields, search: q })
  // الرابط تغيّر من خارج الحقول: "السندات" من القائمة تبدأ القائمة من أولها. ما كتبناه نحن يصل
  // متأخراً أحياناً، فيُقارن بما في العنوان الآن وبما كُتب، ولا يُمحى بحث لم يستقر بعد.
  const adopt = React.useEffectEvent((query: string) => {
    if (window.location.search.slice(1) === query && query !== written) {
      setFields(readFilters(query, KNOWN))
    }
  })
  // eslint-disable-next-line react-hooks/set-state-in-effect -- الرابط خارج React، ولا يُعرف ما فيه أثناء الرسم
  React.useEffect(() => adopt(params), [params])
  React.useEffect(() => {
    // في الرابط لا في الجهاز (R68)، وبلا خطوة في سجل المتصفح لكل حرف.
    if (window.location.search.slice(1) === written) return
    window.history.replaceState(null, "", written ? `?${written}` : window.location.pathname)
  }, [written])
  const filters: VoucherFilters = {
    type,
    status,
    mine,
    q,
    date_from: parseDate(from) ?? "",
    date_to: parseDate(to) ?? "",
  }
  const query = useVouchers(filters)
  const options = useVoucherOptions("", "")
  const types = options.data?.types ?? []
  const filtered = Object.values(filters).some(Boolean)
  const badDate = (text: string) =>
    text.trim() && !parseDate(text) ? "اكتب التاريخ بصيغة يوم/شهر/سنة." : undefined

  return (
    <>
      <PageHeader
        title="السندات"
        description="سندات الصرف والقبض والتحويل والسلف والقيود اليدوية، بحالتها ومن تقف عنده."
        actions={<NewVoucher types={types} />}
      />
      <ListWithPanel
        list={
          <Card>
            <div className="mb-4 grid gap-4 md:grid-cols-3">
              <Field label="بحث">
                {(props) => (
                  <Input
                    {...props}
                    type="search"
                    placeholder="رقم السند أو جزء من بيانه"
                    maxLength={100}
                    value={search}
                    onChange={(e) => change({ search: e.target.value })}
                  />
                )}
              </Field>
              <Field label="النوع">
                {(props) => (
                  <Select
                    {...props}
                    value={type}
                    onChange={(e) => change({ type: e.target.value })}
                  >
                    <option value="">كل الأنواع</option>
                    {Object.entries(TYPE_LABELS).map(([value, label]) => (
                      <option key={value} value={value}>
                        {label}
                      </option>
                    ))}
                  </Select>
                )}
              </Field>
              <Field label="الحالة">
                {(props) => (
                  <Select
                    {...props}
                    value={status}
                    onChange={(e) => change({ status: e.target.value })}
                  >
                    <option value="">كل الحالات</option>
                    {Object.entries(STATUS_LABELS).map(([value, label]) => (
                      <option key={value} value={value}>
                        {label}
                      </option>
                    ))}
                  </Select>
                )}
              </Field>
              <Field label="أُعدّ من تاريخ" error={badDate(from)}>
                {(props) => (
                  <DateInput
                    {...props}
                    value={from}
                    onChange={(value) => change({ from: value })}
                  />
                )}
              </Field>
              <Field label="إلى تاريخ" error={badDate(to)}>
                {(props) => (
                  <DateInput {...props} value={to} onChange={(value) => change({ to: value })} />
                )}
              </Field>
              {types.length > 0 ? (
                <div className="flex items-end">
                  <Checkbox
                    className="h-control"
                    label="ما أعددته وحده"
                    checked={mine}
                    onChange={(e) => change({ mine: e.target.checked })}
                  />
                </div>
              ) : null}
            </div>
            <DataTable
              caption="السندات"
              columns={columns}
              query={query}
              rowKey={(row) => row.id}
              empty={
                filtered
                  ? { title: "لا سند يطابق البحث", hint: "غيّر البحث أو أزل بعض المرشّحات." }
                  : {
                      title: "لا سندات بعد",
                      hint: types.length > 0 ? "ابدأ بسند جديد من أعلى الصفحة." : undefined,
                    }
              }
              selected={selected}
              onSelect={(row) => setSelected(row.id)}
              // رابط السند في صفه يفتح كل ما في اللوحة.
              opener={null}
            />
          </Card>
        }
        panel={selected ? <VoucherPanel key={selected} id={selected} /> : null}
      />
    </>
  )
}
