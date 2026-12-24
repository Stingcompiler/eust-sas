"use client"

import { Code } from "@/components/amount"
import { PageHeader } from "@/components/page"
import { useCurrentUser } from "@/components/shell/app-shell"
import { Card } from "@/components/ui/card"
import { AuthenticatorCard } from "@/features/account/authenticator-card"
import { PasswordForm } from "@/features/account/password-form"
import { WeightForm } from "@/features/account/weight-form"

function Fact({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div>
      <dt className="text-text-muted">{label}</dt>
      <dd className="font-semibold">{children}</dd>
    </div>
  )
}

/** حسابي: ما يخص صاحب الحساب وحده. كرتان في كل صف (DESIGN_SYSTEM 8.2). */
export function AccountScreen() {
  const { user, totp_enabled } = useCurrentUser()
  return (
    <>
      <PageHeader
        title="حسابي"
        description="الخط وتطبيق المصادقة وكلمة المرور. ما تغيّره هنا يخص حسابك وحده."
      />
      <div className="card-grid">
        <Card title="بيانات الحساب">
          <dl className="grid gap-4 text-sm md:grid-cols-2">
            <Fact label="الاسم الكامل">{user.full_name}</Fact>
            <Fact label="اسم المستخدم">
              <Code>{user.username}</Code>
            </Fact>
            <Fact label="الدور">
              {user.role_label ?? "بلا دور"}
              {user.is_deputy ? " (نائب)" : ""}
            </Fact>
            <Fact label="التحقق بخطوتين">{totp_enabled ? "مفعَّل" : "غير مفعَّل"}</Fact>
          </dl>
          <p className="pt-4 text-sm text-text-muted">
            الاسم واسم المستخدم والدور من مدير النظام. راجعه إن كان فيها خطأ.
          </p>
        </Card>
        <AuthenticatorCard />
        <Card title="تغيير كلمة المرور">
          <PasswordForm />
        </Card>
        <Card title="وزن الخط">
          <WeightForm />
        </Card>
      </div>
    </>
  )
}
