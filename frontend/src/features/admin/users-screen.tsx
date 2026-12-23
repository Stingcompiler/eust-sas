"use client"

import * as React from "react"

import { accessApi, useAccessMutation, useUsers, type User } from "@/api/access"
import { fieldErrors } from "@/api/client"
import { ActionDialog } from "@/components/action-dialog"
import { Code } from "@/components/amount"
import { DataTable, TwoLine, rowsOf, type Column } from "@/components/data-table"
import { PageHeader } from "@/components/page"
import { useCurrentUser } from "@/components/shell/app-shell"
import { Card } from "@/components/ui/card"
import { StatusBadge } from "@/components/ui/feedback"
import { Field, Input } from "@/components/ui/field"
import { Detail, ListWithPanel } from "@/features/access-shared"

const PASSWORD_HINT = "12 حرفاً على الأقل، تجمع حروفاً وأرقاماً. يغيّرها صاحبها عند أول دخول."

function roleText(user: User): string {
  const base =
    user.role_label ?? (user.pending_role ? `بانتظار التأكيد: ${user.pending_role}` : "بلا دور")
  return user.is_deputy ? `${base} (نائب)` : base
}

function UserBadges({ user }: { user: User }) {
  return (
    <div className="flex flex-wrap gap-1">
      {user.is_active ? (
        <StatusBadge tone="success">نشط</StatusBadge>
      ) : (
        <StatusBadge tone="neutral">معطَّل</StatusBadge>
      )}
      {user.locked ? <StatusBadge tone="danger">مقفل</StatusBadge> : null}
      {user.must_change_password ? <StatusBadge tone="warning">كلمة مرور مؤقتة</StatusBadge> : null}
    </div>
  )
}

const columns: Column<User>[] = [
  {
    key: "name",
    header: "المستخدم",
    cell: (user) => <TwoLine title={user.full_name} sub={<Code>{user.username}</Code>} />,
  },
  { key: "role", header: "الدور", cell: roleText },
  { key: "state", header: "الحالة", cell: (user) => <UserBadges user={user} /> },
]

function CreateUser() {
  const [username, setUsername] = React.useState("")
  const [fullName, setFullName] = React.useState("")
  const [password, setPassword] = React.useState("")
  const [isDeputy, setIsDeputy] = React.useState(false)
  const create = useAccessMutation(() =>
    accessApi.createUser({
      username: username.trim(),
      full_name: fullName.trim(),
      password,
      is_deputy: isDeputy,
    })
  )
  const errors = fieldErrors(create.error)
  return (
    <ActionDialog
      trigger="مستخدم جديد"
      triggerVariant="primary"
      title="مستخدم جديد"
      description="يُنشأ الحساب بلا دور. اطلب إسناد دوره بعدها، ولا يسري قبل تأكيد العميد."
      confirmLabel="إنشاء الحساب"
      mutation={create}
      onDone={() => {
        setUsername("")
        setFullName("")
        setPassword("")
        setIsDeputy(false)
      }}
    >
      <Field label="الاسم الكامل" error={errors.full_name?.[0]}>
        {(props) => (
          <Input
            {...props}
            required
            value={fullName}
            onChange={(e) => setFullName(e.target.value)}
          />
        )}
      </Field>
      <Field label="اسم المستخدم" error={errors.username?.[0]} hint="حروف لاتينية وأرقام.">
        {(props) => (
          <Input
            {...props}
            required
            dir="ltr"
            autoComplete="off"
            value={username}
            onChange={(e) => setUsername(e.target.value)}
          />
        )}
      </Field>
      <Field label="كلمة مرور مؤقتة" error={errors.password?.[0]} hint={PASSWORD_HINT}>
        {(props) => (
          <Input
            {...props}
            required
            dir="ltr"
            type="password"
            autoComplete="new-password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
          />
        )}
      </Field>
      <label className="flex items-center gap-2 text-sm">
        <input
          type="checkbox"
          className="size-icon accent-primary"
          checked={isDeputy}
          onChange={(e) => setIsDeputy(e.target.checked)}
        />
        حساب نائب لمنصب توقيع: خامل، ولا ينفّذ إلا ضمن إنابة مفعَّلة
      </label>
    </ActionDialog>
  )
}

function ResetPassword({ user }: { user: User }) {
  const [password, setPassword] = React.useState("")
  const reset = useAccessMutation(() => accessApi.resetPassword(user.id, password))
  return (
    <ActionDialog
      trigger="إعادة ضبط كلمة المرور"
      title={`إعادة ضبط كلمة مرور ${user.full_name}`}
      description="يخرج الحساب من جلساته، ويُطلب منه تغيير الكلمة عند دخوله. يُشعَر صاحبه والعميد والمراجع الداخلي."
      confirmLabel="إعادة ضبط كلمة المرور"
      mutation={reset}
      onDone={() => setPassword("")}
    >
      <Field
        label="كلمة مرور مؤقتة"
        error={fieldErrors(reset.error).password?.[0]}
        hint={PASSWORD_HINT}
      >
        {(props) => (
          <Input
            {...props}
            required
            dir="ltr"
            type="password"
            autoComplete="new-password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
          />
        )}
      </Field>
    </ActionDialog>
  )
}

function UserPanel({ user }: { user: User }) {
  const me = useCurrentUser()
  const isAdmin = me.acting_role === "SYS_ADMIN"
  const self = me.user.id === user.id
  const toggle = useAccessMutation(() =>
    accessApi.userAction(user.id, user.is_active ? "deactivate" : "activate")
  )
  const unlock = useAccessMutation(() => accessApi.userAction(user.id, "unlock"))
  const resetTotp = useAccessMutation(() => accessApi.userAction(user.id, "reset-totp"))
  return (
    <Card title={user.full_name}>
      <dl className="flex flex-col gap-4">
        <Detail label="اسم المستخدم">
          <Code>{user.username}</Code>
        </Detail>
        <Detail label="الدور">{roleText(user)}</Detail>
        <Detail label="الحالة">
          <UserBadges user={user} />
        </Detail>
        <Detail label="التحقق بخطوتين">{user.totp_enabled ? "مفعَّل" : "غير مفعَّل"}</Detail>
      </dl>
      {isAdmin && !self ? (
        <div className="mt-5 flex flex-col items-start gap-2">
          {user.locked ? (
            <ActionDialog
              trigger="فتح القفل"
              title={`فتح قفل ${user.full_name}`}
              description="يُصفَّر عدّاد المحاولات الفاشلة، ويدخل بكلمة مروره."
              confirmLabel="فتح القفل"
              mutation={unlock}
            />
          ) : null}
          <ResetPassword user={user} />
          <ActionDialog
            trigger="إعادة ضبط التحقق بخطوتين"
            title={`إعادة ضبط التحقق بخطوتين لـ ${user.full_name}`}
            description="يُحذف جهاز التحقق ويخرج الحساب من جلساته، ويسجّل جهازاً جديداً عند دخوله. يُشعَر صاحبه والعميد والمراجع الداخلي."
            confirmLabel="إعادة ضبط التحقق"
            mutation={resetTotp}
          />
          {user.is_active ? (
            <ActionDialog
              trigger="تعطيل الحساب"
              title={`تعطيل حساب ${user.full_name}`}
              description="يُسحب دوره وصلاحياته وتنتهي إناباته فوراً، ويخرج من جلساته. يُشعَر العميد."
              confirmLabel="تعطيل الحساب"
              mutation={toggle}
            />
          ) : (
            <ActionDialog
              trigger="تفعيل الحساب"
              title={`تفعيل حساب ${user.full_name}`}
              description="يعود الحساب بلا دور. اطلب إسناد دوره من جديد ليؤكده العميد."
              confirmLabel="تفعيل الحساب"
              mutation={toggle}
            />
          )}
        </div>
      ) : null}
    </Card>
  )
}

/** المستخدمون (الشاشة 21، القالب و): جدول مرجعي، وتعديل الصف في لوحة جانبية. */
export function UsersScreen() {
  const me = useCurrentUser()
  const users = useUsers()
  const [selected, setSelected] = React.useState<number | null>(null)
  const current = rowsOf(users).find((user) => user.id === selected) ?? null
  return (
    <>
      <PageHeader
        title="المستخدمون"
        description="الحساب يُنشأ بلا دور، ودوره لا يسري قبل تأكيد العميد."
        actions={me.acting_role === "SYS_ADMIN" ? <CreateUser /> : null}
      />
      <ListWithPanel
        list={
          <Card>
            <DataTable
              caption="المستخدمون"
              columns={columns}
              query={users}
              rowKey={(user) => user.id}
              selected={selected}
              onSelect={(user) => setSelected(user.id)}
              empty={{ title: "لا مستخدمين", hint: "أنشئ أول حساب بزر «مستخدم جديد»." }}
            />
          </Card>
        }
        panel={current ? <UserPanel key={current.id} user={current} /> : null}
      />
    </>
  )
}
