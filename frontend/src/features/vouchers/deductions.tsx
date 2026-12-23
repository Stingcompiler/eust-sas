import type { Preview, Voucher, VoucherVersion } from "@/api/vouchers"
import { Amount, Code, DateText } from "@/components/amount"
import { InlineMessage } from "@/components/ui/feedback"
import { formatCount } from "@/lib/format"

/** عدد من تقع عليهم القاعدة، بصيغته العربية. */
function fromPayees(count: number): string {
  if (count === 1) return "من المستفيد"
  if (count === 2) return "من مستفيدَين"
  return `من ${formatCount(count)} ${count <= 10 ? "مستفيدين" : "مستفيداً"}`
}

/** ما ولّدته القواعد في السند: مبلغه ومن يتحمله وحسابه (R26). كل رقم من الخادم. */
export function DeductionNote({ preview }: { preview: Preview }) {
  if (preview.rules.length === 0) return null
  return (
    <dl
      aria-label="الاستقطاعات والدمغة"
      className="flex flex-col gap-1 rounded-md bg-surface-alt px-4 py-3 text-sm"
    >
      {preview.rules.map((rule) => (
        <div key={rule.rule_code} className="flex flex-wrap gap-x-1">
          <dt className="font-bold">{rule.name}:</dt>
          <dd>
            <Amount value={rule.amount} />{" "}
            {rule.borne_by === "COLLEGE" ? "على الكلية" : fromPayees(rule.count)} · حساب{" "}
            <Code>{rule.account.code}</Code>
          </dd>
        </div>
      ))}
    </dl>
  )
}

/** استقطاعات نسخة كما ثُبّتت: القاعدة ونسختها ومن وقعت عليه (R48). */
export function FrozenDeductions({ rows }: { rows: VoucherVersion["snapshot"]["deductions"] }) {
  if (rows.length === 0) return null
  return (
    <ul aria-label="استقطاعات النسخة" className="flex flex-col divide-y divide-border text-sm">
      {rows.map((row, index) => (
        <li key={index} className="flex flex-wrap items-baseline justify-between gap-2 py-2">
          <span>
            {row.description}
            {row.payee ? <> · {row.payee.name}</> : " · على الكلية"}
            {row.rule_effective_from ? (
              <span className="text-text-muted">
                {" "}
                · قاعدة سارية من <DateText value={row.rule_effective_from} />
              </span>
            ) : null}
          </span>
          <Amount value={row.amount} />
        </li>
      ))}
    </ul>
  )
}

type Change = { key: string; label: string; before: string; after: string }

/** إعادة فحص المراجع على موازنة السنة الجديدة (القسم 15.5). التي عند الصرف إعادة حسبة (R48). */
export const isYearRecheck = (step: Voucher["steps"][number]): boolean =>
  step.action === "RECHECK" && step.station === "INTERNAL_AUDITOR"

/** السنة التي وافق عليها المراجع في هذه النسخة ثم انتهت قبل الصرف، فعاد السند إليه (R39). */
function endedYear(voucher: Voucher): number | null {
  if (voucher.current_station !== "INTERNAL_AUDITOR") return null
  const signed = voucher.steps.findLast(
    (step) =>
      step.version === voucher.version &&
      step.station === "INTERNAL_AUDITOR" &&
      (step.action === "APPROVE" || step.action === "RECHECK")
  )
  return signed?.budget_year ?? null
}

/**
 * ما تغيّر في الحسبة منذ اعتُمد السند (D36): فروق النسخة التي فتحتها إعادة الحسبة، وتنبيه قبل
 * الصرف حين تكون القواعد قد تغيّرت بعد الاعتماد.
 */
export function RecheckNotice({ voucher }: { voucher: Voucher }) {
  const { recheck } = voucher
  const changes: Change[] = recheck
    ? [
        ...recheck.payees.map((row, index) => ({
          key: `payee-${row.payee?.id ?? index}`,
          label: row.payee ? `صافي ${row.payee.name}` : "الصافي",
          before: row.before,
          after: row.after,
        })),
        ...(recheck.college_cost_before === recheck.college_cost_after
          ? []
          : [
              {
                key: "college",
                label: "تكلفة الكلية",
                before: recheck.college_cost_before,
                after: recheck.college_cost_after,
              },
            ]),
      ]
    : []
  const ended = endedYear(voucher)
  // إعادة الحسبة عند الصرف تترك خطوتها في النسخة السابقة. بدونها فُتحت النسخة بانتقال السنة (D41).
  const atPayment = voucher.steps.some(
    (step) =>
      step.version === recheck?.from_version &&
      step.action === "RECHECK" &&
      step.station === "TREASURER"
  )
  return (
    <>
      {ended !== null ? (
        <InlineMessage tone="info">
          انتهت سنة <Code>{ended}</Code> قبل صرف السند، ولم يتغير فيه غير السنة. يعيد المراجع
          الداخلي فحصه على موازنة السنة الجديدة، ثم يُصرف.
        </InlineMessage>
      ) : null}
      {voucher.will_recheck ? (
        <InlineMessage tone="warning">
          تغيّرت قاعدة استقطاع بعد إرسال هذا السند. إن صُرف اليوم فلن يُدفع، ويعود بأرقامه الجديدة إلى
          المدير المالي.
        </InlineMessage>
      ) : null}
      {recheck && voucher.in_approval ? (
        <InlineMessage tone="warning">
          <p>
            {atPayment ? (
              <>أُعيدت حسبة السند عند الصرف فاختلفت عن النسخة </>
            ) : (
              <>انتقل السند إلى السنة الجديدة فاختلف توزيعه أو أرقامه عن النسخة </>
            )}
            <Code>{recheck.from_version}</Code>. لا يُدفع الجديد قبل اعتماده.
          </p>
          {changes.length > 0 ? (
            <dl aria-label="ما تغيّر" className="flex flex-col gap-1 pt-1">
              {changes.map((row) => (
                <div key={row.key} className="flex flex-wrap gap-x-2">
                  <dt className="font-bold">{row.label}:</dt>
                  <dd>
                    كان <Amount value={row.before} /> وصار <Amount value={row.after} />
                  </dd>
                </div>
              ))}
            </dl>
          ) : null}
        </InlineMessage>
      ) : null}
    </>
  )
}
