"use client"

import * as React from "react"
import Link from "next/link"
import { useRouter } from "next/navigation"

import { uploadAttachment } from "@/api/access"
import { ApiError, errorMessage, fieldErrors } from "@/api/client"
import { useCustodyOptions } from "@/api/custody"
import { useAccounts } from "@/api/finance"
import {
  isUnknownOutcome,
  useVoucher,
  useVoucherMutation,
  useVoucherOptions,
  useVoucherPreview,
  useVoucherSearch,
  voucherApi,
  type Voucher,
  type VoucherOptions,
  type VoucherType,
} from "@/api/vouchers"
import { Amount } from "@/components/amount"
import { ApprovalPath, stationName } from "@/components/approval-path"
import { AttachButton, AttachmentList } from "@/components/attachment"
import { JournalTable } from "@/components/journal-table"
import { ActionBar, PageHeader } from "@/components/page"
import { useCurrentUser } from "@/components/shell/app-shell"
import { useOfflineReason } from "@/components/shell/connection"
import { DateInput } from "@/components/typed-inputs"
import { Button, buttonClass } from "@/components/ui/button"
import { Card } from "@/components/ui/card"
import { Combobox } from "@/components/ui/combobox"
import {
  Dialog,
  DialogClose,
  DialogContent,
  DialogFooter,
  DialogTrigger,
} from "@/components/ui/dialog"
import { DisabledReason, EmptyState, InlineMessage, StatusBadge } from "@/components/ui/feedback"
import { Checkbox, Field, Input, Select, Textarea } from "@/components/ui/field"
import { ScanPanel, useScan, type FieldName } from "@/features/ocr/scan"
import { kindsFor } from "@/features/payees/add-payee"
import {
  ADVANCES_ACCOUNT,
  datedByPreparer,
  draftOf,
  emptyDraft,
  holdsForeign,
  fieldKey,
  isTransfer,
  takesLateEntry,
  issuesByField,
  newLine,
  originalOption,
  snapshotOf,
  withOnlyAccount,
  type Snapshot,
  type VoucherDraft,
} from "@/features/vouchers/draft"
import { AdvanceFields } from "@/features/vouchers/advance-fields"
import { BudgetCard } from "@/features/vouchers/budget"
import { ChargeFields } from "@/features/vouchers/charge-fields"
import {
  custodianOf,
  CustodyIssueFields,
  CustodySettlementFields,
} from "@/features/vouchers/custody-fields"
import { DeductionNote } from "@/features/vouchers/deductions"
import { DraftConflict } from "@/features/vouchers/draft-conflict"
import { attachmentChanges, differencesOf } from "@/features/vouchers/draft-diff"
import { FcCard } from "@/features/vouchers/fc-card"
import { LineTable } from "@/features/vouchers/line-table"
import { newVoucherLabel, setFlash, VoucherBadge, voucherHref } from "@/features/vouchers/shared"
import { asMoney, formatDate, formatMoney, latinDigits } from "@/lib/format"
import { useUnsaved } from "@/lib/use-unsaved"
import { useDebounced } from "@/lib/use-debounced"

const PREVIEW_DELAY_MS = 400
const AUTOSAVE_MS = 20_000
const FORM_ID = "voucher-form"

const ENTRY_TITLE: Partial<Record<VoucherType, string>> = {
  PAYMENT: "القيد عند الصرف",
  TRANSFER: "القيد عند التحويل",
  FC_CONVERSION: "القيد عند التحويل",
  ADVANCE: "القيد عند الصرف",
  CUSTODY_ISSUE: "القيد عند الصرف",
  CUSTODY_SETTLEMENT: "القيد عند الترحيل",
}

/** السند الأصلي لقيد تصحيح الحساب النقدي: صرف أو قبض مرحَّل، برقمه أو بيانه. */
function OriginalPicker({
  draft,
  onChange,
  ...aria
}: {
  draft: VoucherDraft
  onChange: (patch: Partial<VoucherDraft>) => void
  id: string
  "aria-invalid": boolean | undefined
  "aria-describedby": string | undefined
}) {
  const [search, setSearch] = React.useState("")
  const settled = useDebounced(search, PREVIEW_DELAY_MS)
  const found = useVoucherSearch(settled, true)
  const options = (found.data?.results ?? [])
    .filter((voucher) => voucher.type === "PAYMENT" || voucher.type === "RECEIPT")
    .map(originalOption)
  return (
    <Combobox
      {...aria}
      value={draft.corrects}
      onChange={(corrects) => onChange({ corrects, correctsText: "" })}
      onUnresolved={(correctsText) => onChange({ correctsText })}
      options={options}
      onSearch={setSearch}
      loading={found.isFetching || settled !== search}
      placeholder="رقم السند أو بيانه"
      empty="لا سند مرحَّل بهذا الرقم أو البيان."
    />
  )
}

/**
 * نموذج السند (الشاشة 5، القالب أ). الخادم يحسب ويفحص، والشاشة تكتب وتعرض.
 * - معاينة بعد كل تغيير بتأخير 400ms (ARCHITECTURE 3.2).
 * - حفظ تلقائي كل 20 ثانية وعند الخروج من الحقل (ARCHITECTURE 11). عند الانقطاع يتوقف، ويستأنف
 *   بعد العودة بما في النموذج الآن، لا بإعادة طلب سابق (R69).
 * - تغيير لم يُحفظ يمنع تفعيل نسخة جديدة من الواجهة (R70).
 * - `saved` آخر ما قبلته هذه الشاشة من الخادم، ومراجعته تخرج مع كل حفظ وإرسال. حُفظت المسودة بعدها
 *   من نافذة أخرى: يبقى ما كُتب هنا، ويُعرض الفرق، ولا حفظ ولا إرسال حتى يُختار (القسم 8.3).
 */
export function VoucherForm({
  initial,
  preset,
  type,
  types,
  onSaved,
}: {
  initial: Voucher | null
  /** ما تملؤه الشاشة التي فتحت سنداً جديداً. */
  preset?: Partial<VoucherDraft>
  type: VoucherType
  types: VoucherOptions["types"]
  onSaved: (voucher: Voucher) => void
}) {
  const me = useCurrentUser()
  const router = useRouter()
  const offline = useOfflineReason()

  const [draft, setDraft] = React.useState(() =>
    initial ? draftOf(initial) : { ...emptyDraft(type), ...preset }
  )
  const [saved, setSaved] = React.useState(initial)
  const [savedSignature, setSavedSignature] = React.useState(() => snapshotOf(draft).signature)
  const [touched, setTouched] = React.useState<ReadonlySet<string>>(new Set())
  const [attempted, setAttempted] = React.useState(false)
  const [focusKey, setFocusKey] = React.useState<string | null>(null)

  const options = useVoucherOptions(draft.type, draft.purpose)
  // حسابات النوع السابق تبقى معروضة حتى تصل حسابات الجديد، فلا يُؤخذ منها حساب السلفة.
  const onlyAccount = options.isPlaceholderData ? undefined : options.data?.line_accounts[0]
  const snapshot = React.useMemo(
    () => snapshotOf(withOnlyAccount(draft, onlyAccount)),
    [draft, onlyAccount]
  )

  // السند كما هو في الخادم الآن: يُعاد قراءته بعد عودة الاتصال قبل أن تُفعَّل الأزرار.
  const latest = useVoucher(saved?.id ?? null)
  // قراءة خرجت قبل آخر حفظ قد تصل بعده، فلا تحل محله.
  const current =
    latest.data && latest.data.revision >= (saved?.revision ?? 0) ? latest.data : saved
  const locked = current !== null && !current.actions.includes("EDIT")
  const attachments = current?.attachments.filter((file) => !file.removed) ?? []

  const issue = draft.type === "CUSTODY_ISSUE"
  const settlement = draft.type === "CUSTODY_SETTLEMENT"
  const charge = draft.type === "BANK_CHARGE"
  const custody = useCustodyOptions(saved?.id ?? null, issue || settlement)
  const allowed = settlement ? custodianOf(custody.data, draft)?.accounts : undefined
  // حساب السلف في الإعدام يُختار مع سلفته (القسم 14.4)، فلا يأتي مع حسابات الغرض.
  const writeOff = draft.type === "JOURNAL" && draft.purpose === "WRITE_OFF"
  const chart = useAccounts(writeOff)
  const loans = writeOff
    ? (chart.data?.accounts ?? []).filter((account) => account.code === ADVANCES_ACCOUNT)
    : []
  // في التسوية تُعرض حسابات بنود الأمين وحدها (R43). الخادم يفحصها عند الحفظ.
  const lineAccounts = [
    ...(options.data?.line_accounts ?? []).filter(
      (account) => allowed === undefined || allowed.includes(account.id)
    ),
    ...loans,
  ]
  const cashAccounts = options.data?.cash_accounts ?? []

  // ---------- المعاينة ----------
  const previewBody = JSON.stringify({ ...snapshot.body, voucher: saved?.id ?? null })
  const settledBody = useDebounced(previewBody, PREVIEW_DELAY_MS)
  const preview = useVoucherPreview(settledBody, attachments.length, !offline && !locked)
  const fresh =
    settledBody === previewBody &&
    preview.data !== undefined &&
    !preview.isPlaceholderData &&
    !preview.isFetching &&
    !preview.error
  const issues = preview.data?.issues ?? []
  const byField = issuesByField(issues, snapshot.rows)

  // ---------- المسودة تغيّرت من نافذة أخرى ----------
  /** آخر ما خرج للحفظ. قد يصل الخادم ويضيع رده، فلا يُظن بعدها أن غيرنا كتبه. */
  const [sent, setSent] = React.useState<{ draft: VoucherDraft; shot: Snapshot } | null>(null)
  const newer =
    !locked && saved && latest.data && latest.data.revision > saved.revision ? latest.data : null
  const theirs = React.useMemo(() => {
    if (!newer) return null
    const read = draftOf(newer)
    return { draft: read, shot: snapshotOf(withOnlyAccount(read, onlyAccount)) }
  }, [newer, onlyAccount])
  const files = newer && saved ? attachmentChanges(saved, newer) : null
  const sameFiles = files !== null && files.added.length + files.removed.length === 0
  const differences = theirs ? differencesOf({ draft, shot: snapshot }, theirs, options.data) : []
  // رد حفظنا ضاع ووصل الحفظ نفسه، أو كتبت النافذتان الشيء نفسه: لا شيء يُراجع.
  const known =
    !theirs || !sameFiles
      ? null
      : differences.length === 0
        ? snapshot.signature
        : sent && differencesOf(sent, theirs, options.data).length === 0
          ? sent.shot.signature
          : null
  const dirty = snapshot.signature !== (known ?? savedSignature)

  // ---------- الكتابة ----------
  // آخر ما قبلته الشاشة من الخادم، يُقرأ لحظة خروج الطلب: الضغطة قد تسبق رسم رد الحفظ الذي قبلها.
  const held = React.useRef(initial ? { voucher: initial, signature: savedSignature } : null)
  const accept = (voucher: Voucher, signature: string) => {
    held.current = { voucher, signature }
    setSaved(voucher)
    setSavedSignature(signature)
  }
  // طلب واحد في كل وقت: الضغط على "حفظ" أو "إرسال" يُخرج التركيز من الحقل فيبدأ الحفظ التلقائي
  // قبله بلحظة، والحالة `busy` لا تصل إلى الضغطة نفسها. الثاني ينتظر الأول ويحمل المراجعة التي عاد
  // بها. لا تُنشأ مسودتان، وفشل الأول فشل للثاني بلا طلب جديد (R69).
  const last = React.useRef<Promise<unknown> | null>(null)
  const inOrder = <T,>(step: () => Promise<T>): Promise<T> => {
    // حفظ لنا ضاع رده ووصل: يُبنى عليه الطلب التالي.
    if (newer && known !== null && newer.revision > (held.current?.voucher.revision ?? 0)) {
      accept(newer, known)
    }
    const result = last.current ? last.current.then(step) : step()
    last.current = result
    const done = () => {
      if (last.current === result) last.current = null
    }
    result.then(done, done)
    return result
  }
  const write = (shot: Snapshot): Promise<Voucher> =>
    inOrder(async () => {
      const at = held.current
      if (at?.signature === shot.signature) return at.voucher
      setSent({ draft, shot })
      const voucher = at
        ? await voucherApi.update(at.voucher.id, at.voucher.revision, shot.body)
        : await voucherApi.create(shot.body)
      accept(voucher, shot.signature)
      onSaved(voucher)
      return voucher
    })
  /** مرفق أُضيف أو أُزيل من هنا. إن زادت المراجعة أكثر من واحدة فقد كتب غيرنا بينهما، ويُعرض فرقه. */
  const changeFiles = (change: (id: number) => Promise<Voucher>): Promise<Voucher> =>
    inOrder(async () => {
      const at = held.current
      if (!at) throw new Error("مرفق بلا مسودة محفوظة")
      const voucher = await change(at.voucher.id)
      if (voucher.revision === at.voucher.revision + 1) accept(voucher, at.signature)
      return voucher
    })
  // مستندات رُفعت لتُقرأ تُرفق بالسند: فوراً إن كان محفوظاً، وإلا مع أول حفظ.
  const [scanned, setScanned] = React.useState<number[]>([])
  const attachScanned = async (files: number[]) => {
    let voucher: Voucher | null = null
    for (const file of files) {
      voucher = await changeFiles((id) => voucherApi.attach(id, file))
      setScanned((old) => old.filter((id) => id !== file))
    }
    return voucher
  }
  const attachScan = useVoucherMutation(attachScanned)
  const scan = useScan((document) => {
    const files = [...scanned, document.file.id]
    setScanned(files)
    if (saved && !locked) attachScan.mutate(files)
  })
  const save = useVoucherMutation(write, () => {
    if (scanned.length > 0) attachScan.mutate(scanned)
  })
  const submit = useVoucherMutation(
    async (shot: Snapshot) => {
      await write(shot)
      await attachScanned(scanned)
      // ما يُرسل هو آخر ما حُفظ من هذه الشاشة، بمراجعته.
      return inOrder(async () => {
        const at = held.current
        if (!at) throw new Error("إرسال بلا مسودة محفوظة")
        return voucherApi.submit(at.voucher.id, at.voucher.revision)
      })
    },
    (voucher) => {
      setFlash(voucher.id, `أُرسل السند، وهو الآن عند: ${voucher.current_station_label}.`)
      router.push(voucherHref(voucher.id))
    }
  )
  const attach = useVoucherMutation(async (file: File) => {
    const uploaded = await uploadAttachment(file)
    if (!held.current) await write(snapshot)
    return changeFiles((id) => voucherApi.attach(id, uploaded.id))
  })
  const detach = useVoucherMutation((file: number) =>
    changeFiles((id) => voucherApi.detach(id, file))
  )
  const sending = submit.isPending || attach.isPending || attachScan.isPending || detach.isPending
  const busy = save.isPending || sending
  // الحفظ التلقائي لا يعطّل الإرسال: يبدأ من نفسه لحظة الضغط فتضيع الضغطة بلا رسالة. الإرسال ينتظره
  // في الدور. مستند ينتظر إرفاقه بعد الحفظ يعطّله، كي لا يُرفق مرتين.
  const holdsSubmit = sending || (save.isPending && scanned.length > 0)
  const failure = submit.error ?? save.error

  // طلب لنا في الطريق قد يصل أثره في قراءة قبل رده: لا يُقال إنه من نافذة أخرى حتى ينتهي.
  const conflict = newer !== null && known === null && !busy
  const resolve = (choice: "mine" | "theirs") => {
    if (!newer || !theirs) return
    if (choice === "theirs") {
      setDraft(theirs.draft)
      setTouched(new Set())
      setAttempted(false)
    }
    accept(newer, theirs.shot.signature)
    save.reset()
    submit.reset()
  }

  const localError = Object.values(snapshot.errors)[0] ?? null
  // مسودة أُرسل إنشاؤها ولم يصل رده قد تكون حُفظت: لا يُنشئ الحفظ التلقائي ثانية.
  const creationUnknown = !saved && isUnknownOutcome(failure)
  const refused = save.error instanceof ApiError && save.variables?.signature === snapshot.signature

  const saveDue = React.useRef(false)
  const [, poke] = React.useReducer((count: number) => count + 1, 0)
  const autosaves =
    dirty &&
    !offline &&
    !busy &&
    !locked &&
    !conflict &&
    !localError &&
    !creationUnknown &&
    !refused &&
    fresh &&
    !issues.some((issue) => issue.blocks_save)
  React.useEffect(() => {
    if (!saveDue.current || !autosaves) return
    saveDue.current = false
    save.mutate(snapshot)
  })
  React.useEffect(() => {
    const timer = setInterval(() => {
      saveDue.current = true
      poke()
    }, AUTOSAVE_MS)
    return () => clearInterval(timer)
  }, [])

  useUnsaved(FORM_ID, dirty)

  function saveNow() {
    setAttempted(true)
    if (offline || busy || locked || conflict || localError) return
    submit.reset()
    save.mutate(snapshot)
  }
  const saveShortcut = React.useEffectEvent((event: KeyboardEvent) => {
    // رمز المفتاح لا حرفه: الاختصار نفسه بلوحة مفاتيح عربية.
    if (!(event.ctrlKey || event.metaKey) || event.code !== "KeyS") return
    event.preventDefault()
    saveNow()
  })
  React.useEffect(() => {
    const listener = (event: KeyboardEvent) => saveShortcut(event)
    window.addEventListener("keydown", listener)
    return () => window.removeEventListener("keydown", listener)
  }, [])

  // ---------- الأخطاء بحقولها ----------
  const serverErrors: Record<string, string> = {}
  for (const [field, messages] of Object.entries({
    ...fieldErrors(preview.error),
    ...fieldErrors(failure),
  })) {
    if (messages[0]) serverErrors[fieldKey(field, null, snapshot.rows)] = messages[0]
  }
  const errorFor = (key: string): string | undefined => {
    const seen = attempted || touched.has(key)
    const issue = byField[key]
    return (
      (seen ? snapshot.errors[key] : undefined) ??
      serverErrors[key] ??
      (issue && (seen || (issue.blocks_save && issue.line !== null)) ? issue.message : undefined)
    )
  }
  const linesIssue = issues.find(
    (issue) => issue.field === "lines" && issue.code !== "LINES_REQUIRED"
  )

  // السطور تُبنى من آخر حالة لا من حالة العرض: المنتقي يرسل تغييرين متتاليين في الحدث نفسه.
  const change = (
    patch: Partial<VoucherDraft> | ((old: VoucherDraft) => Partial<VoucherDraft>)
  ) => {
    if (failure instanceof ApiError) {
      save.reset()
      submit.reset()
    }
    setDraft((old) => ({ ...old, ...(typeof patch === "function" ? patch(old) : patch) }))
  }
  function addLine() {
    const line = newLine()
    change((old) => ({ lines: [...old.lines, line] }))
    setFocusKey(line.key)
  }

  const submitReason =
    offline ??
    (locked ? "السند لم يعد مسودة عندك." : null) ??
    (conflict ? "راجع أولاً ما تغيّر من نافذة أخرى." : null) ??
    localError ??
    errorMessage(preview.error) ??
    issues[0]?.message ??
    null
  const journal = draft.type === "JOURNAL"
  const single = isTransfer(draft.type)
  const conversion = draft.type === "FC_CONVERSION"
  const confirmed = draft.type === "RECEIPT" || journal || charge
  const advance = draft.type === "ADVANCE"
  const takesParty = !(journal || single || advance || issue || settlement || charge)
  const data = preview.data

  /** أين يدخل حقل من المستند. التاريخ والمبلغ حيث لهما حقل يُكتب، والبقية في بيانات السند. */
  function scanTarget(name: FieldName, value: string): (() => void) | null {
    if (locked) return null
    if (name === "date") {
      return datedByPreparer(draft.type) ? () => change({ date: formatDate(value) }) : null
    }
    if (name === "amount") {
      if (journal || issue || draft.currency) return null
      const line = draft.lines.find((row) => !row.amount.trim()) ?? draft.lines[0]
      if (!line || (line.amount.trim() && draft.lines.length > 1)) return null
      const amount = formatMoney(asMoney(value))
      return () =>
        change((old) => ({
          lines: old.lines.map((row) => (row.key === line.key ? { ...row, amount } : row)),
        }))
    }
    if (name === "party") return takesParty ? () => change({ party: value }) : null
    if (name === "description") return () => change({ description: value })
    return () => change({ reference: value })
  }

  const entryLines = data?.entry ?? []
  // جانبا القيد متساويان حين يكتمل طرفاه: الحساب النقدي في السندات، والتوازن في القيد اليدوي.
  const balanced =
    entryLines.length > 1 &&
    (journal
      ? !issues.some((issue) => issue.code === "JOURNAL_UNBALANCED")
      : settlement
        ? snapshot.body.custodian !== null &&
          !issues.some((issue_) => issue_.field === "cash_account")
        : snapshot.body.cash_account !== null)
  const typeLabel = types.find((row) => row.value === draft.type)?.label ?? saved?.type_label ?? ""
  const returned =
    current?.status === "RETURNED"
      ? current.steps.findLast((step) => step.action === "RETURN")
      : undefined
  const route = current?.route.map((station) =>
    station.station === "PREPARER" && !locked
      ? { ...station, state: "CURRENT" as const, signer: null, acting_for: null, at: null }
      : station
  )
  const next = route?.[1]
  const leaveHref = saved ? voucherHref(saved.id) : "/vouchers/"
  const cashLabel =
    draft.type === "RECEIPT"
      ? "حساب القبض"
      : conversion
        ? "حساب العملة الأجنبية"
        : single
          ? "الحساب المحوَّل منه"
          : charge
            ? "حساب البنك"
            : "حساب الصرف"

  const state = save.isPending
    ? "تُحفظ المسودة…"
    : submit.isPending
      ? "يُرسل السند…"
      : dirty
        ? "في النموذج تغيير لم يُحفظ."
        : saved
          ? "المسودة محفوظة في الخادم."
          : null

  return (
    <form
      noValidate
      className="flex flex-1 flex-col"
      onSubmit={(event) => event.preventDefault()}
      onBlur={(event) => {
        const field = event.target.closest<HTMLElement>("[data-field]")?.dataset.field
        if (field && !touched.has(field)) setTouched(new Set([...touched, field]))
        saveDue.current = true
        poke()
      }}
    >
      <PageHeader
        title={initial ? typeLabel : newVoucherLabel(draft.type, typeLabel)}
        badge={
          current ? (
            <VoucherBadge status={current.status} label={current.status_label} />
          ) : (
            <VoucherBadge status="DRAFT" label="مسودة" />
          )
        }
        description={
          settlement
            ? "رقم السند يُعطى عند ترحيله، لا قبله."
            : draft.type === "PAYMENT" || single || advance || issue
              ? "رقم السند يُعطى عند الصرف الفعلي، لا قبله."
              : "رقم السند يُعطى عند التأكيد، لا قبله."
        }
      />

      <div className="flex flex-col gap-5">
        {returned ? (
          <InlineMessage tone="warning">
            أعاده {returned.actor}: {returned.reason}
          </InlineMessage>
        ) : null}
        {locked && current ? (
          <InlineMessage tone="info">
            السند في حالة «{current.status_label}»، فلا يُعدَّل هنا.{" "}
            <Link href={voucherHref(current.id)} className="font-bold underline underline-offset-2">
              فتح السند
            </Link>
          </InlineMessage>
        ) : null}

        {conflict && files ? (
          <DraftConflict
            differences={differences}
            attachments={files}
            onTheirs={() => resolve("theirs")}
            onMine={() => resolve("mine")}
          />
        ) : null}

        {route ? (
          <ApprovalPath route={route} confirms={confirmed} mine />
        ) : (
          <Card>
            <p className="text-sm text-text-muted">تظهر محطات الاعتماد هنا بعد أول حفظ للمسودة.</p>
          </Card>
        )}

        <div className="flex flex-col items-start gap-5 xl:flex-row">
          <div className="flex w-full min-w-0 flex-1 flex-col gap-5">
            <Card title="بيانات السند">
              <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-12">
                <div className="xl:col-span-3">
                  <Field label="نوع السند">
                    {(props) => (
                      <Select
                        {...props}
                        disabled={saved !== null || types.length < 2}
                        value={draft.type}
                        onChange={(e) => {
                          const picked = e.target.value as VoucherType
                          // الحسابات تتبع النوع، فما اختير منها لنوع آخر لا يبقى.
                          change({
                            type: picked,
                            cash: "",
                            currency: "",
                            rate: "",
                            reconciliation: "",
                            method: "",
                            purpose: "",
                            custodian: "",
                            ceiling: "",
                            replenishes: "",
                            returned: "",
                            lines: [newLine()],
                          })
                        }}
                      >
                        {types.length > 0 ? (
                          types.map((row) => (
                            <option key={row.value} value={row.value}>
                              {row.label}
                            </option>
                          ))
                        ) : (
                          <option value={draft.type}>{typeLabel}</option>
                        )}
                      </Select>
                    )}
                  </Field>
                </div>
                {datedByPreparer(draft.type) ? (
                  <div data-field="effective_date" className="xl:col-span-3">
                    <Field
                      label={journal ? "تاريخ القيد" : charge ? "تاريخ العمولة" : "تاريخ القبض"}
                      error={errorFor("effective_date")}
                      hint={journal ? undefined : charge ? "كما في كشف البنك." : "كما في المستند."}
                    >
                      {(props) => (
                        <DateInput
                          {...props}
                          value={draft.date}
                          onChange={(date) => change({ date })}
                        />
                      )}
                    </Field>
                  </div>
                ) : (
                  <div className="xl:col-span-3">
                    <Field
                      label="التاريخ"
                      hint={settlement ? "القيد بتاريخ الترحيل." : "القيد بتاريخ الصرف."}
                    >
                      {(props) => (
                        <Input
                          {...props}
                          disabled
                          dir="ltr"
                          className="text-end"
                          value={formatDate(saved?.date ?? me.today)}
                        />
                      )}
                    </Field>
                  </div>
                )}

                {journal ? (
                  <div data-field="journal_purpose" className="xl:col-span-6">
                    <Field label="غرض القيد" error={errorFor("journal_purpose")}>
                      {(props) => (
                        <Select
                          {...props}
                          value={draft.purpose}
                          onChange={(e) =>
                            change({
                              purpose: e.target.value as VoucherDraft["purpose"],
                              lines: [newLine(), newLine()],
                            })
                          }
                        >
                          <option value="">اختر الغرض</option>
                          {options.data?.purposes.map((purpose) => (
                            <option key={purpose.value} value={purpose.value}>
                              {purpose.label}
                            </option>
                          ))}
                        </Select>
                      )}
                    </Field>
                  </div>
                ) : settlement ? null : (
                  <div
                    data-field="cash_account"
                    className={single || charge ? "xl:col-span-6" : "xl:col-span-4"}
                  >
                    <Field label={cashLabel} error={errorFor("cash_account")}>
                      {(props) => (
                        <Select
                          {...props}
                          value={draft.cash}
                          onChange={(e) =>
                            change({
                              cash: e.target.value,
                              currency:
                                cashAccounts.find((row) => String(row.id) === e.target.value)
                                  ?.currency ?? "",
                              // المطابقة لحساب بعينه، فلا تبقى مع حساب آخر.
                              reconciliation: "",
                            })
                          }
                        >
                          <option value="">اختر الحساب</option>
                          {cashAccounts.map((account) => (
                            <option key={account.id} value={account.id}>
                              {`\u2066${account.code}\u2069 ${account.name}`}
                            </option>
                          ))}
                        </Select>
                      )}
                    </Field>
                  </div>
                )}

                {journal && draft.purpose === "CASH_CORRECTION" ? (
                  <div data-field="corrects_voucher" className="md:col-span-2 xl:col-span-12">
                    <Field label="السند الأصلي" error={errorFor("corrects_voucher")}>
                      {(props) => <OriginalPicker {...props} draft={draft} onChange={change} />}
                    </Field>
                  </div>
                ) : null}

                {journal || single || settlement || charge ? null : (
                  <div data-field="payment_method" className="xl:col-span-2">
                    <Field
                      label={draft.type === "RECEIPT" ? "طريقة القبض" : "طريقة الدفع"}
                      error={errorFor("payment_method")}
                    >
                      {(props) => (
                        <Select
                          {...props}
                          value={draft.method}
                          onChange={(e) =>
                            change({ method: e.target.value as VoucherDraft["method"] })
                          }
                        >
                          <option value="">اختر الطريقة</option>
                          {options.data?.payment_methods.map((method) => (
                            <option key={method.value} value={method.value}>
                              {method.label}
                            </option>
                          ))}
                        </Select>
                      )}
                    </Field>
                  </div>
                )}

                {draft.currency ? (
                  <div data-field="fx_rate" className="xl:col-span-4">
                    <Field
                      label={
                        draft.lateEntry && takesLateEntry(draft.type)
                          ? "سعر الصرف يوم خروج المال"
                          : "سعر صرف اليوم"
                      }
                      error={errorFor("fx_rate")}
                      hint={`كم جنيهاً لكل 1 ${draft.currency}.`}
                    >
                      {(props) => (
                        <Input
                          {...props}
                          dir="ltr"
                          inputMode="decimal"
                          autoComplete="off"
                          placeholder="0.00"
                          value={draft.rate}
                          onChange={(e) => change({ rate: latinDigits(e.target.value) })}
                        />
                      )}
                    </Field>
                  </div>
                ) : null}

                <div data-field="description" className="md:col-span-2 xl:col-span-8">
                  <Field label="البيان" error={errorFor("description")}>
                    {(props) => (
                      <Textarea
                        {...props}
                        rows={2}
                        maxLength={500}
                        value={draft.description}
                        onChange={(e) => change({ description: e.target.value })}
                      />
                    )}
                  </Field>
                </div>

                <div data-field="reference_no" className="xl:col-span-4">
                  <Field label="مرجع المستند (اختياري)" error={errorFor("reference_no")}>
                    {(props) => (
                      <Input
                        {...props}
                        dir="auto"
                        maxLength={64}
                        value={draft.reference}
                        onChange={(e) => change({ reference: e.target.value })}
                      />
                    )}
                  </Field>
                </div>
                {takesParty ? (
                  <div data-field="party" className="xl:col-span-4">
                    <Field
                      label={draft.type === "RECEIPT" ? "استُلم من (اختياري)" : "الجهة (اختياري)"}
                      error={errorFor("party")}
                      hint="اسم حر حين لا يلزم مستفيد مسجّل."
                    >
                      {(props) => (
                        <Input
                          {...props}
                          maxLength={200}
                          value={draft.party}
                          onChange={(e) => change({ party: e.target.value })}
                        />
                      )}
                    </Field>
                  </div>
                ) : null}
                {draft.type === "PAYMENT" ? (
                  <div data-field="approval_ref" className="xl:col-span-4">
                    <Field label="رقم التصديق الورقي (اختياري)" error={errorFor("approval_ref")}>
                      {(props) => (
                        <Input
                          {...props}
                          dir="auto"
                          maxLength={200}
                          value={draft.approvalRef}
                          onChange={(e) => change({ approvalRef: e.target.value })}
                        />
                      )}
                    </Field>
                  </div>
                ) : null}
                {takesLateEntry(draft.type) ? (
                  <>
                    <div
                      data-field="late_entry"
                      className="flex flex-col gap-1 xl:col-span-4 xl:pt-6"
                    >
                      <Checkbox
                        className="min-h-control"
                        label={
                          conversion
                            ? "إدخال متأخر لتحويل تم على الورق"
                            : "إدخال متأخر لصرف تم على الورق"
                        }
                        checked={draft.lateEntry}
                        onChange={(e) => change({ lateEntry: e.target.checked })}
                      />
                      {byField.late_entry ? (
                        <p className="text-sm text-danger dark:text-danger-strong">
                          {byField.late_entry.message}
                        </p>
                      ) : null}
                    </div>
                    {draft.lateEntry ? (
                      <>
                        <div data-field="late_entry_reason" className="xl:col-span-8">
                          <Field label="سبب الإدخال المتأخر" error={errorFor("late_entry_reason")}>
                            {(props) => (
                              <Input
                                {...props}
                                maxLength={500}
                                value={draft.lateReason}
                                onChange={(e) => change({ lateReason: e.target.value })}
                              />
                            )}
                          </Field>
                        </div>
                        <div data-field="paper_ref" className="xl:col-span-4">
                          <Field label="مرجع المستند الورقي" error={errorFor("paper_ref")}>
                            {(props) => (
                              <Input
                                {...props}
                                dir="auto"
                                maxLength={64}
                                value={draft.paperRef}
                                onChange={(e) => change({ paperRef: e.target.value })}
                              />
                            )}
                          </Field>
                        </div>
                      </>
                    ) : null}
                  </>
                ) : null}
              </div>
            </Card>

            {settlement ? (
              <CustodySettlementFields
                draft={draft}
                options={custody.data}
                error={custody.error}
                saved={saved}
                cashAccounts={cashAccounts}
                errorFor={errorFor}
                onChange={change}
              />
            ) : null}
            {issue && draft.lines[0] ? (
              <CustodyIssueFields
                draft={draft}
                options={custody.data}
                error={custody.error}
                saved={saved}
                line={draft.lines[0]}
                errorFor={errorFor}
                onChange={change}
                onLine={(patch) =>
                  change((old) => ({ lines: old.lines.map((line) => ({ ...line, ...patch })) }))
                }
              />
            ) : charge && draft.lines[0] ? (
              <ChargeFields
                draft={draft}
                line={draft.lines[0]}
                saved={saved}
                errorFor={errorFor}
                onChange={change}
                onLine={(patch) =>
                  change((old) => ({ lines: old.lines.map((line) => ({ ...line, ...patch })) }))
                }
              />
            ) : advance && draft.lines[0] ? (
              <AdvanceFields
                draft={draft}
                line={draft.lines[0]}
                errorFor={errorFor}
                onChange={change}
                onLine={(patch) =>
                  change((old) => ({ lines: old.lines.map((line) => ({ ...line, ...patch })) }))
                }
              />
            ) : (
              <Card
                title="السطور"
                actions={
                  single ? null : (
                    <Button variant="quiet" onClick={addLine}>
                      سطر جديد
                    </Button>
                  )
                }
              >
                {settlement && !draft.custodian ? (
                  <EmptyState title="اختر أمين العهدة أولاً">
                    الحسابات المتاحة في السطور تتبع بنود عهدته.
                  </EmptyState>
                ) : journal && !draft.purpose ? (
                  <EmptyState title="اختر غرض القيد أولاً">
                    الحسابات المتاحة في السطور تتبع الغرض.
                  </EmptyState>
                ) : (
                  <div className="flex flex-col gap-3">
                    <LineTable
                      type={draft.type}
                      voucher={saved?.id ?? null}
                      lines={draft.lines}
                      accounts={lineAccounts}
                      payeeKinds={kindsFor(me.acting_role)}
                      total={data && (!journal || balanced) ? data.gross_total : null}
                      currency={draft.currency}
                      shares={Object.fromEntries(
                        (data?.lines ?? []).flatMap((row) => {
                          const key = snapshot.rows[row.line_no - 1]
                          return key ? [[key, row] as const] : []
                        })
                      )}
                      nets={
                        data && (draft.type === "PAYMENT" || draft.currency)
                          ? {
                              foreign: data.fc?.fc_amount ?? null,
                              deductions: data.deductions_total,
                              net: data.net_total,
                            }
                          : null
                      }
                      returned={settlement ? snapshot.body.cash_returned : null}
                      stale={!fresh}
                      errorFor={errorFor}
                      focusKey={focusKey}
                      onAdd={addLine}
                      onRemove={(key) =>
                        change((old) => {
                          const lines = old.lines.filter((line) => line.key !== key)
                          return { lines: lines.length > 0 ? lines : [newLine()] }
                        })
                      }
                      onChange={(key, patch) =>
                        change((old) => ({
                          lines: old.lines.map((line) =>
                            line.key === key ? { ...line, ...patch } : line
                          ),
                        }))
                      }
                    />
                    {linesIssue ? (
                      <InlineMessage tone="danger">{linesIssue.message}</InlineMessage>
                    ) : null}
                    {data ? <DeductionNote preview={data} /> : null}
                    <p className="text-sm text-text-muted">
                      {holdsForeign(draft.type, draft.currency)
                        ? "الدائن حساب العملة المحتجزة، يكتبه الخادم"
                        : "اكتب رمز الحساب أو اسمه"}
                      {single ? "." : " · Enter لسطر جديد"}
                    </p>
                  </div>
                )}
              </Card>
            )}

            <Card
              title={ENTRY_TITLE[draft.type] ?? "القيد عند التأكيد"}
              actions={balanced ? <StatusBadge tone="success">متوازن</StatusBadge> : null}
              aria-busy={!fresh && !offline}
            >
              {preview.error ? (
                <InlineMessage tone="danger">{errorMessage(preview.error)}</InlineMessage>
              ) : entryLines.length > 0 ? (
                <JournalTable
                  caption="القيد المتوقع"
                  lines={entryLines}
                  total={balanced && data ? entryTotal(data, draft.type) : null}
                />
              ) : (
                <p className="text-sm text-text-muted">يظهر القيد حين تكتب أول سطر بمبلغه.</p>
              )}
              <p className="pt-3 text-sm text-text-muted">
                معاينة يحسبها الخادم.
                {draft.type === "PAYMENT" || advance || settlement
                  ? ` تُعاد الحسبة يوم ${settlement ? "الترحيل" : "الصرف"} بالقواعد السارية وقتها.`
                  : null}
              </p>
            </Card>
          </div>

          <div className="flex w-full shrink-0 flex-col gap-5 xl:w-side">
            <Card title="الملخص" aria-busy={!fresh && !offline}>
              {data ? (
                <Summary type={draft.type} preview={data} balanced={balanced} />
              ) : (
                <p className="text-sm text-text-muted">تظهر المجاميع حين تكتب السطور.</p>
              )}
            </Card>
            {data?.fc ? <FcCard move={data.fc} busy={!fresh && !offline} /> : null}
            <BudgetCard
              rows={data?.budget ?? []}
              busy={!fresh && !offline}
              note={
                charge
                  ? "العمولة خُصمت فعلاً: تُرحَّل ولو تجاوزت المتاح، ويظهر العجز في التجاوزات بعد الصرف."
                  : draft.type === "JOURNAL" || draft.type === "RECEIPT"
                    ? "المتاح يُفحص عند التأكيد، لا عند الإرسال."
                    : settlement
                      ? "التسوية تحجز أثرها كاملاً عند الإرسال، ولو تجاوز المتاح. ما تجاوزه يُغطّى بمناقلة."
                      : "الحجز الفعلي يتم عند المراجع الداخلي، لا عند الإرسال."
              }
            />
            {locked ? null : (
              <Card title="قراءة مستند">
                <ScanPanel scan={scan} onUse={scanTarget}>
                  {attachScan.error && saved && scanned.length > 0 ? (
                    <div className="flex flex-col items-start gap-2">
                      <InlineMessage tone="danger">
                        {errorMessage(attachScan.error)} المستند لم يُرفق بالسند.
                      </InlineMessage>
                      <Button variant="secondary" onClick={() => attachScan.mutate(scanned)}>
                        إرفاقه بالسند
                      </Button>
                    </div>
                  ) : (
                    <p className="text-sm text-text-muted">
                      {scanned.length === 0
                        ? "أُرفق المستند بالسند."
                        : "يُرفق المستند بالسند مع أول حفظ للمسودة."}
                    </p>
                  )}
                </ScanPanel>
              </Card>
            )}
            <Card title="المرفقات">
              <div className="flex flex-col gap-3">
                {attachments.length > 0 ? (
                  <AttachmentList
                    attachments={attachments}
                    removing={busy || conflict}
                    onRemove={locked ? undefined : (id) => detach.mutate(id)}
                  />
                ) : (
                  <p className="text-sm text-text-muted">ملفات PDF أو صور تثبت السند.</p>
                )}
                <AttachButton
                  onFile={(file) => attach.mutate(file)}
                  pending={attach.isPending}
                  reason={
                    locked
                      ? "السند لم يعد مسودة عندك."
                      : conflict
                        ? "راجع أولاً ما تغيّر من نافذة أخرى."
                        : saved
                          ? null
                          : (localError ??
                            issues.find((issue) => issue.blocks_save)?.message ??
                            (fresh ? null : "تُحسب المعاينة…"))
                  }
                  error={errorMessage(attach.error ?? detach.error)}
                />
              </div>
            </Card>
          </div>
        </div>
      </div>

      <ActionBar
        status={
          failure ? (
            <InlineMessage tone="danger">
              {creationUnknown ? (
                <>
                  انقطع الاتصال قبل وصول رد الحفظ، وقد تكون المسودة حُفظت. راجع{" "}
                  <Link href="/vouchers/" className="font-bold underline underline-offset-2">
                    قائمة السندات
                  </Link>{" "}
                  قبل أن تحفظ من جديد.
                </>
              ) : (
                errorMessage(failure)
              )}
            </InlineMessage>
          ) : (
            <p>
              {state}{" "}
              {next && !locked ? (
                <>بعد الإرسال يُقفل السند عليك وينتقل إلى: {stationName(next)}.</>
              ) : null}
            </p>
          )
        }
      >
        {dirty ? (
          <Dialog>
            <DialogTrigger asChild>
              <Button variant="secondary">إلغاء</Button>
            </DialogTrigger>
            <DialogContent
              title="في النموذج تغيير لم يُحفظ"
              description="إن تركت النموذج ضاع ما كتبته بعد آخر حفظ."
            >
              <DialogFooter>
                <Link href={leaveHref} className={buttonClass("secondary")}>
                  ترك التغيير
                </Link>
                <DialogClose asChild>
                  <Button>متابعة الكتابة</Button>
                </DialogClose>
              </DialogFooter>
            </DialogContent>
          </Dialog>
        ) : (
          <Link href={leaveHref} className={buttonClass("secondary")}>
            إلغاء
          </Link>
        )}
        <DisabledReason reason={offline}>
          <Button
            variant="secondary"
            loading={save.isPending}
            disabled={busy || locked || conflict}
            aria-keyshortcuts="Control+S"
            onClick={saveNow}
          >
            حفظ مسودة <kbd className="font-sans text-text-muted">Ctrl+S</kbd>
          </Button>
        </DisabledReason>
        <DisabledReason reason={submitReason}>
          <Button
            loading={submit.isPending}
            disabled={holdsSubmit || !fresh}
            onClick={() => {
              save.reset()
              submit.mutate(snapshot)
            }}
          >
            {submit.isPending ? "جارٍ الإرسال" : "إرسال للاعتماد"}
          </Button>
        </DisabledReason>
      </ActionBar>
    </form>
  )
}

/**
 * مجموع جانبي القيد. قيد يُخرج عملة أجنبية يزيد جانباه بسطور العملة المحتجزة على تكلفة السند،
 * فلا يُعرض له مجموع: الشاشة لا تجمع (R64).
 */
export const entryTotal = (preview: Voucher["preview"], type: VoucherType): string | null =>
  preview.fc && type !== "RECEIPT" ? null : preview.college_cost

/** مجاميع السند من الخادم. الاستقطاعات تكلفة على المستفيد لا على الكلية. */
export function Summary({
  type,
  preview,
  balanced = true,
}: {
  type: VoucherType
  preview: Voucher["preview"]
  balanced?: boolean
}) {
  const row = "flex items-baseline justify-between gap-3 text-sm"
  if (type !== "PAYMENT" && type !== "ADVANCE" && type !== "PAYROLL") {
    return (
      <dl className="flex flex-col gap-2">
        <div className={row}>
          <dt className="text-text-secondary">
            {type === "JOURNAL"
              ? "مجموع القيد"
              : type === "CUSTODY_SETTLEMENT"
                ? "ما يُسوّى من العهدة"
                : preview.fc
                  ? "المبلغ بالجنيه"
                  : "المبلغ"}
          </dt>
          <dd className="text-figure font-semibold">
            {balanced || type !== "JOURNAL" ? (
              <Amount value={preview.net_total} />
            ) : (
              <span className="text-sm text-text-muted">القيد لم يتوازن بعد</span>
            )}
          </dd>
        </div>
      </dl>
    )
  }
  return (
    <dl className="flex flex-col gap-2">
      <div className={row}>
        <dt className="text-text-secondary">
          {type === "ADVANCE" ? "مبلغ السلفة" : "تكلفة الكلية"}
        </dt>
        <dd className="text-figure font-semibold">
          <Amount value={type === "ADVANCE" ? preview.gross_total : preview.college_cost} />
        </dd>
      </div>
      <div className={row}>
        <dt className="text-text-secondary">الاستقطاعات</dt>
        <dd>
          <Amount value={preview.deductions_total} />
        </dd>
      </div>
      {(type === "PAYROLL" ? [] : preview.payees).map((row_, index) => (
        <div key={row_.payee?.id ?? `none-${index}`} className={row}>
          <dt className="min-w-0 text-text-secondary">
            {row_.payee ? <>صافي {row_.payee.name}</> : "صافي بلا مستفيد مسجّل"}
          </dt>
          <dd>
            <Amount value={row_.net} />
          </dd>
        </div>
      ))}
      <div className={`${row} border-t border-border pt-2 font-bold`}>
        <dt>الصافي المصروف</dt>
        <dd>
          <Amount value={preview.net_total} />
        </dd>
      </div>
    </dl>
  )
}
