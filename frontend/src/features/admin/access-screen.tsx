"use client"

import * as React from "react"

import {
  accessApi,
  useAccessMutation,
  useCatalog,
  usePermissionGrants,
  useRoleAssignments,
  useUsers,
  type AccessCatalog,
  type AttachmentRef,
  type Permission,
  type PermissionGrant,
  type Role,
  type RoleAssignment,
} from "@/api/access"
import { fieldErrors } from "@/api/client"
import { ActionDialog } from "@/components/action-dialog"
import { DateTimeText } from "@/components/amount"
import { AttachmentInput, AttachmentLink } from "@/components/attachment"
import { DataTable, TwoLine, rowsOf, type Column } from "@/components/data-table"
import { PageHeader } from "@/components/page"
import { useCurrentUser } from "@/components/shell/app-shell"
import { Card } from "@/components/ui/card"
import { Field, Select, Textarea } from "@/components/ui/field"
import { RequestBadge } from "@/features/access-shared"

const LIVE = new Set(["PENDING_DEAN", "ACTIVE"])

type Users = ReturnType<typeof useUsers>

/** من يُطلب له دور: حساب نشط بلا دور ولا طلب معلّق. */
const withoutRole = (users: Users) =>
  rowsOf(users).filter((u) => u.is_active && !u.role && !u.pending_role)

function UserField({
  candidates,
  value,
  onChange,
}: {
  candidates: ReturnType<typeof withoutRole>
  value: string
  onChange: (value: string) => void
}) {
  return (
    <Field
      label="المستخدم"
      hint={candidates.length === 0 ? "لا حساب نشطاً بلا دور. أنشئ الحساب أولاً." : undefined}
    >
      {(props) => (
        <Select {...props} required value={value} onChange={(e) => onChange(e.target.value)}>
          <option value="">اختر مستخدماً</option>
          {candidates.map((u) => (
            <option key={u.id} value={u.id}>
              {u.full_name}
              {u.is_deputy ? " (نائب)" : ""}
            </option>
          ))}
        </Select>
      )}
    </Field>
  )
}

function NoteField({ value, onChange }: { value: string; onChange: (value: string) => void }) {
  return (
    <Field label="ملاحظة (اختيارية)">
      {(props) => <Textarea {...props} value={value} onChange={(e) => onChange(e.target.value)} />}
    </Field>
  )
}

function RequestRole() {
  const users = useUsers()
  const catalog = useCatalog()
  const [user, setUser] = React.useState("")
  const [role, setRole] = React.useState<Role | "">("")
  const [note, setNote] = React.useState("")
  const candidates = withoutRole(users)
  const chosen = candidates.find((u) => String(u.id) === user)
  // العميد نفسه لا يُعيَّن من هنا: له إجراء الاستبدال. ونائبه يُعيَّن كغيره.
  const all = (catalog.data?.roles ?? []).filter((r) =>
    chosen?.is_deputy ? r.single : r.value !== "DEAN"
  )
  // ما أُسند أو طُلب إسناده لا يُعرض ثانية (R33). الخادم يحسبه: القوائم هنا صفحات.
  const roles = all.filter((r) => !(chosen?.is_deputy ? r.deputy_taken : r.taken))
  const picked = roles.some((r) => r.value === role) ? role : ""
  const request = useAccessMutation(() =>
    accessApi.requestRole({
      user: chosen?.id ?? 0,
      role: picked as Role,
      note,
      attachment: null,
    })
  )
  return (
    <ActionDialog
      trigger="طلب إسناد دور"
      triggerVariant="primary"
      title="طلب إسناد دور"
      description="الطلب يصل العميد تنبيهاً وينتظر تأكيده، ولا يسري الدور قبله. لا يحتاج قرار مجلس الأمناء."
      confirmLabel="إرسال الطلب"
      mutation={request}
      canSubmit={Boolean(chosen && picked)}
      onDone={() => {
        setUser("")
        setRole("")
        setNote("")
      }}
    >
      <UserField candidates={candidates} value={user} onChange={setUser} />
      <Field
        label="الدور"
        hint={
          !catalog.data || roles.length === all.length
            ? undefined
            : roles.length === 0
              ? "لكل المناصب نائب أو طلب نائب قائم. اسحب أحدها أولاً."
              : "الأدوار الفردية المشغولة أو المطلوبة لا تظهر هنا. لتغيير شاغلها اسحب دوره أولاً."
        }
      >
        {(props) => (
          <Select
            {...props}
            required
            value={picked}
            onChange={(e) => setRole(e.target.value as Role | "")}
          >
            <option value="">اختر دوراً</option>
            {roles.map((r) => (
              <option key={r.value} value={r.value}>
                {r.label}
              </option>
            ))}
          </Select>
        )}
      </Field>
      <NoteField value={note} onChange={setNote} />
    </ActionDialog>
  )
}

/** تغيير العميد نفسه (D38): لا يؤكده العميد القائم، فله إجراؤه وحده ولا يختلط بتعيين الموظفين. */
function ReplaceDean() {
  const users = useUsers()
  const [user, setUser] = React.useState("")
  const [note, setNote] = React.useState("")
  const [attachment, setAttachment] = React.useState<AttachmentRef | null>(null)
  const candidates = withoutRole(users).filter((u) => !u.is_deputy)
  const chosen = candidates.find((u) => String(u.id) === user)
  const request = useAccessMutation(() =>
    accessApi.requestRole({
      user: chosen?.id ?? 0,
      role: "DEAN",
      note,
      attachment: attachment?.id ?? null,
    })
  )
  const errors = fieldErrors(request.error)
  return (
    <ActionDialog
      trigger="استبدال العميد"
      title="استبدال العميد"
      description="للعميد وحده لا لبقية الموظفين: بقرار مرفق من مجلس الأمناء، ويسري بتأكيد الوكيل والمدير المالي معاً. عندها يُعطَّل حساب العميد القائم."
      confirmLabel="طلب الاستبدال"
      mutation={request}
      canSubmit={Boolean(chosen && attachment)}
      onDone={() => {
        setUser("")
        setNote("")
        setAttachment(null)
      }}
    >
      <UserField candidates={candidates} value={user} onChange={setUser} />
      <AttachmentInput
        label="قرار مجلس الأمناء"
        value={attachment}
        onChange={setAttachment}
        error={errors.attachment?.[0]}
      />
      <NoteField value={note} onChange={setNote} />
    </ActionDialog>
  )
}

function RequestPermission() {
  const users = useUsers()
  const catalog = useCatalog()
  const [permission, setPermission] = React.useState<Permission | "">("")
  const [user, setUser] = React.useState("")
  // من لديه الصلاحية أو طلبها قائم له لا يُعرض لمنحها ثانية.
  const candidatesFor = (p: AccessCatalog["permissions"][number]) =>
    rowsOf(users).filter(
      (u) =>
        u.is_active &&
        !u.is_deputy &&
        u.role &&
        p.allowed_roles.includes(u.role) &&
        !p.held_by.includes(u.id)
    )
  const all = catalog.data?.permissions ?? []
  // صلاحية نالها كل من تصلح له لا تبقى في القائمة. ما لا مستخدم لدوره بعد يبقى بسببه.
  const options = all.filter((p) => p.held_by.length === 0 || candidatesFor(p).length > 0)
  const option = options.find((p) => p.value === permission)
  const candidates = option ? candidatesFor(option) : []
  const chosen = candidates.find((u) => String(u.id) === user)
  const request = useAccessMutation(() =>
    accessApi.requestPermission({
      user: chosen?.id ?? 0,
      permission: permission as Permission,
      note: "",
    })
  )
  return (
    <ActionDialog
      trigger="طلب منح صلاحية"
      triggerVariant="primary"
      title="طلب منح صلاحية"
      description="الطلب ينتظر تأكيد العميد. كل صلاحية تُمنح لأدوار محددة وحدها."
      confirmLabel="إرسال الطلب"
      mutation={request}
      canSubmit={Boolean(chosen && permission)}
      onDone={() => {
        setPermission("")
        setUser("")
      }}
    >
      <Field
        label="الصلاحية"
        hint={options.length < all.length ? "ما مُنح أو طُلب لكل من يصلح له لا يظهر هنا." : undefined}
      >
        {(props) => (
          <Select
            {...props}
            required
            value={permission}
            onChange={(e) => {
              setPermission(e.target.value as Permission | "")
              setUser("")
            }}
          >
            <option value="">اختر صلاحية</option>
            {options.map((p) => (
              <option key={p.value} value={p.value}>
                {p.label}
              </option>
            ))}
          </Select>
        )}
      </Field>
      <Field
        label="المستخدم"
        hint={
          permission && candidates.length === 0
            ? "لا مستخدم نشطاً بدور تُمنح له هذه الصلاحية."
            : undefined
        }
      >
        {(props) => (
          <Select
            {...props}
            required
            disabled={!permission}
            value={user}
            onChange={(e) => setUser(e.target.value)}
          >
            <option value="">اختر مستخدماً</option>
            {candidates.map((u) => (
              <option key={u.id} value={u.id}>
                {u.full_name}: {u.role_label}
              </option>
            ))}
          </Select>
        )}
      </Field>
    </ActionDialog>
  )
}

function RevokeRole({ assignment }: { assignment: RoleAssignment }) {
  const revoke = useAccessMutation(() => accessApi.roleAction(assignment.id, "revoke"))
  const pending = assignment.status === "PENDING_DEAN"
  return (
    <ActionDialog
      trigger={pending ? "سحب الطلب" : "سحب الدور"}
      triggerFor={`${assignment.role_label}: ${assignment.user.full_name}`}
      title={`${pending ? "سحب طلب" : "سحب دور"} ${assignment.role_label} من ${assignment.user.full_name}`}
      description="يسري السحب فوراً: تُسحب معه صلاحياته وتنتهي إناباته، ويُشعَر العميد."
      confirmLabel={pending ? "سحب الطلب" : "سحب الدور"}
      mutation={revoke}
    />
  )
}

function RevokePermission({ grant }: { grant: PermissionGrant }) {
  const revoke = useAccessMutation(() => accessApi.permissionAction(grant.id, "revoke"))
  const pending = grant.status === "PENDING_DEAN"
  return (
    <ActionDialog
      trigger={pending ? "سحب الطلب" : "سحب الصلاحية"}
      triggerFor={`${grant.permission_label}: ${grant.user.full_name}`}
      title={`سحب «${grant.permission_label}» من ${grant.user.full_name}`}
      description="يسري السحب فوراً، ويُشعَر العميد."
      confirmLabel={pending ? "سحب الطلب" : "سحب الصلاحية"}
      mutation={revoke}
    />
  )
}

/** الأدوار والصلاحيات (الشاشة 21، القالب و). مدير النظام يطلب ويسحب، والعميد يؤكد من شاشته. */
export function AccessScreen() {
  const me = useCurrentUser()
  const isAdmin = me.acting_role === "SYS_ADMIN"
  const assignments = useRoleAssignments()
  const grants = usePermissionGrants()

  const roleColumns: Column<RoleAssignment>[] = [
    {
      key: "user",
      header: "المستخدم",
      cell: (a) => (
        <TwoLine
          title={a.user.full_name}
          sub={`${a.role_label}${a.user.is_deputy ? " (نائب)" : ""}`}
        />
      ),
    },
    {
      key: "status",
      header: "الحالة",
      cell: (a) => (
        <div className="flex flex-col items-start gap-1">
          <RequestBadge status={a.status} label={a.status_label} />
          {a.dean_replacement && a.status === "PENDING_DEAN" ? (
            <span className="text-text-muted">
              استبدال العميد: أكّد {a.confirmations.length} من 2
            </span>
          ) : null}
        </div>
      ),
    },
    {
      key: "requested",
      header: "الطلب",
      cell: (a) => <TwoLine title={a.requested_by} sub={<DateTimeText value={a.created_at} />} />,
    },
    {
      key: "attachment",
      header: "المرفق",
      cell: (a) => (a.attachment ? <AttachmentLink attachment={a.attachment} /> : "—"),
    },
    {
      key: "actions",
      header: "إجراء",
      align: "end",
      cell: (a) =>
        // العميد يُستبدل ولا يُسحب دوره، ومدير النظام لا يسحب دور نفسه. الخادم يرفضهما على كل حال.
        isAdmin &&
        LIVE.has(a.status) &&
        a.user.id !== me.user.id &&
        !(a.role === "DEAN" && a.status === "ACTIVE" && !a.user.is_deputy) ? (
          <RevokeRole assignment={a} />
        ) : null,
    },
  ]

  const grantColumns: Column<PermissionGrant>[] = [
    {
      key: "user",
      header: "المستخدم",
      cell: (g) => <TwoLine title={g.user.full_name} sub={g.user.role_label} />,
    },
    { key: "permission", header: "الصلاحية", cell: (g) => g.permission_label },
    {
      key: "status",
      header: "الحالة",
      cell: (g) => <RequestBadge status={g.status} label={g.status_label} />,
    },
    {
      key: "requested",
      header: "الطلب",
      cell: (g) => <TwoLine title={g.requested_by} sub={<DateTimeText value={g.created_at} />} />,
    },
    {
      key: "actions",
      header: "إجراء",
      align: "end",
      cell: (g) => (isAdmin && LIVE.has(g.status) ? <RevokePermission grant={g} /> : null),
    },
  ]

  return (
    <>
      <PageHeader
        title="الأدوار والصلاحيات"
        description="إسناد الدور ومنح الصلاحية لا يسريان إلا بتأكيد العميد. السحب يسري فوراً."
      />
      <div className="flex flex-col gap-5">
        <Card
          title="إسناد الأدوار"
          actions={
            isAdmin ? (
              <div className="flex flex-wrap gap-2">
                <ReplaceDean />
                <RequestRole />
              </div>
            ) : null
          }
        >
          <DataTable
            caption="طلبات إسناد الأدوار"
            columns={roleColumns}
            query={assignments}
            rowKey={(a) => a.id}
            empty={{ title: "لا طلبات إسناد", hint: "اطلب إسناد دور لمستخدم بلا دور." }}
          />
        </Card>
        <Card title="الصلاحيات" actions={isAdmin ? <RequestPermission /> : null}>
          <DataTable
            caption="طلبات منح الصلاحيات"
            columns={grantColumns}
            query={grants}
            rowKey={(g) => g.id}
            empty={{ title: "لا صلاحيات ممنوحة", hint: "اطلب منح صلاحية لصاحب دور مسموح." }}
          />
        </Card>
      </div>
    </>
  )
}
