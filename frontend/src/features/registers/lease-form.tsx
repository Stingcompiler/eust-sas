"use client"

import * as React from "react"

import type { AttachmentRef } from "@/api/access"
import { fieldErrors } from "@/api/client"
import {
  registersApi,
  usePremises,
  useRegistersMutation,
  type Lease,
  type Premises,
} from "@/api/registers"
import { ActionDialog } from "@/components/action-dialog"
import { AttachmentInput } from "@/components/attachment"
import { useCurrentUser } from "@/components/shell/app-shell"
import { AmountInput, DateInput } from "@/components/typed-inputs"
import { Combobox, type Option } from "@/components/ui/combobox"
import { Field, Input } from "@/components/ui/field"
import { kindsFor } from "@/features/payees/add-payee"
import { PayeePicker } from "@/features/vouchers/line-table"
import {
  asMoney,
  formatMoney,
  latinDigits,
  parseAmount,
  parseDate,
  parseInteger,
} from "@/lib/format"

const NO_DEPOSIT = "0.00"

function AddPremises({
  name: typed,
  onOpenChange,
  onCreated,
}: {
  name: string
  onOpenChange: (open: boolean) => void
  onCreated: (premises: Premises) => void
}) {
  const [name, setName] = React.useState(typed)
  const [location, setLocation] = React.useState("")
  const create = useRegistersMutation(
    () => registersApi.createPremises({ name: name.trim(), location: location.trim() }),
    onCreated
  )
  const errors = fieldErrors(create.error)
  return (
    <ActionDialog
      open
      onOpenChange={onOpenChange}
      title="مكان جديد"
      description="مبنى أو محل تؤجّره الكلية."
      confirmLabel="إضافة المكان"
      mutation={create}
      canSubmit={name.trim() !== ""}
    >
      <Field label="اسم المكان" error={errors.name?.[0]}>
        {(props) => (
          <Input {...props} value={name} onChange={(event) => setName(event.target.value)} />
        )}
      </Field>
      <Field label="الموقع (اختياري)" error={errors.location?.[0]}>
        {(props) => (
          <Input
            {...props}
            value={location}
            onChange={(event) => setLocation(event.target.value)}
          />
        )}
      </Field>
    </ActionDialog>
  )
}

function PremisesPicker({
  value,
  onChange,
  ...aria
}: {
  id?: string
  "aria-invalid"?: boolean
  "aria-describedby"?: string
  value: Option | null
  onChange: (value: Option | null) => void
}) {
  const query = usePremises()
  const [adding, setAdding] = React.useState<string | null>(null)
  return (
    <>
      <Combobox
        {...aria}
        value={value}
        onChange={onChange}
        options={(query.data ?? []).map((row) => ({
          id: row.id,
          name: row.name,
          note: row.location,
        }))}
        loading={query.isFetching}
        placeholder="اسم المكان"
        create={{ label: (text) => `إضافة «${text}» إلى الأماكن`, onCreate: setAdding }}
      />
      {adding !== null ? (
        <AddPremises
          name={adding}
          onOpenChange={(open) => {
            if (!open) setAdding(null)
          }}
          onCreated={(row) => onChange({ id: row.id, name: row.name })}
        />
      ) : null}
    </>
  )
}

/** عقد جديد، أو عقد يُلغي سابقه بشروط جديدة: القائم لا يُعدَّل (القسم 16.1). */
export function LeaseForm({
  previous,
  onCreated,
}: {
  previous?: Lease
  onCreated: (lease: Lease) => void
}) {
  const me = useCurrentUser()
  const empty = {
    tenant: previous ? { id: previous.tenant.id, name: previous.tenant.name } : null,
    premises: previous ? { id: previous.premises.id, name: previous.premises.name } : null,
    rent: previous ? formatMoney(asMoney(previous.monthly_rent)) : "",
    start: "",
    end: "",
    day: previous ? String(previous.due_day) : "",
    deposit: previous ? formatMoney(asMoney(previous.deposit_amount)) : "",
    attachment: null,
  }
  const [draft, setDraft] = React.useState<
    Omit<typeof empty, "tenant" | "premises" | "attachment"> & {
      tenant: Option | null
      premises: Option | null
      attachment: AttachmentRef | null
    }
  >(empty)
  const rent = parseAmount(draft.rent)
  const start = parseDate(draft.start)
  const end = parseDate(draft.end)
  const day = parseInteger(draft.day)
  const deposit = draft.deposit.trim() ? parseAmount(draft.deposit) : NO_DEPOSIT
  const create = useRegistersMutation(
    () =>
      registersApi.createLease({
        tenant: draft.tenant?.id ?? 0,
        premises: draft.premises?.id ?? 0,
        monthly_rent: rent ?? "",
        start_date: start ?? "",
        end_date: end ?? "",
        due_day: day ?? 0,
        deposit_amount: deposit ?? "",
        attachment: draft.attachment?.id ?? null,
        supersedes: previous?.id ?? null,
      }),
    onCreated
  )
  const errors = fieldErrors(create.error)
  const change = (patch: Partial<typeof draft>) => {
    create.reset()
    setDraft((old) => ({ ...old, ...patch }))
  }
  return (
    <ActionDialog
      trigger={previous ? "عقد جديد يُلغي هذا" : "عقد جديد"}
      triggerVariant={previous ? "secondary" : "primary"}
      title={previous ? "تغيير شروط العقد" : "عقد إيجار جديد"}
      description={
        previous
          ? `عقد جديد لـ«${previous.tenant.name}» في ${previous.premises.name}. حين يؤكده المدير المالي ينتهي العقد القائم قبل بدايته بيوم.`
          : "يسري بعد أن يؤكده المدير المالي."
      }
      confirmLabel="إرسال العقد للتأكيد"
      mutation={create}
      canSubmit={Boolean(
        draft.tenant && draft.premises && rent && start && end && day && deposit && draft.attachment
      )}
      onDone={() => setDraft(empty)}
    >
      {previous ? null : (
        <>
          <Field label="المستأجر" error={errors.tenant?.[0]}>
            {(props) => (
              <PayeePicker
                {...props}
                value={draft.tenant}
                onChange={(tenant) => change({ tenant })}
                kinds={kindsFor(me.acting_role).filter((kind) => kind === "TENANT")}
                only={["TENANT"]}
              />
            )}
          </Field>
          <Field label="المكان" error={errors.premises?.[0]}>
            {(props) => (
              <PremisesPicker
                {...props}
                value={draft.premises}
                onChange={(premises) => change({ premises })}
              />
            )}
          </Field>
        </>
      )}
      <div className="grid grid-cols-2 gap-4">
        <Field label="الإيجار الشهري" error={errors.monthly_rent?.[0]}>
          {(props) => (
            <AmountInput
              {...props}
              value={draft.rent}
              onChange={(value) => change({ rent: value })}
            />
          )}
        </Field>
        <Field label="يوم الاستحقاق من الشهر" error={errors.due_day?.[0]}>
          {(props) => (
            <Input
              {...props}
              dir="ltr"
              inputMode="numeric"
              autoComplete="off"
              maxLength={2}
              value={draft.day}
              onChange={(event) => change({ day: latinDigits(event.target.value) })}
            />
          )}
        </Field>
        <Field label="بداية العقد" error={errors.start_date?.[0]}>
          {(props) => (
            <DateInput
              {...props}
              value={draft.start}
              onChange={(value) => change({ start: value })}
            />
          )}
        </Field>
        <Field label="نهاية العقد" error={errors.end_date?.[0]}>
          {(props) => (
            <DateInput {...props} value={draft.end} onChange={(value) => change({ end: value })} />
          )}
        </Field>
      </div>
      <Field
        label="التأمين (اختياري)"
        hint="المتفق عليه في العقد. يُقبض بسند على حساب الأمانات."
        error={errors.deposit_amount?.[0]}
      >
        {(props) => (
          <AmountInput
            {...props}
            value={draft.deposit}
            onChange={(value) => change({ deposit: value })}
          />
        )}
      </Field>
      <AttachmentInput
        label="صورة العقد"
        value={draft.attachment}
        onChange={(attachment) => change({ attachment })}
        error={errors.attachment?.[0]}
      />
    </ActionDialog>
  )
}
