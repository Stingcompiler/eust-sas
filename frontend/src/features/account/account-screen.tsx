"use client"

import { PageHeader } from "@/components/page"
import { Card } from "@/components/ui/card"
import { AuthenticatorCard } from "@/features/account/authenticator-card"
import { PasswordForm } from "@/features/account/password-form"
import { WeightForm } from "@/features/account/weight-form"

export function AccountScreen() {
  return (
    <>
      <PageHeader
        title="حسابي"
        description="الخط وتطبيق المصادقة وكلمة المرور. ما تغيّره هنا يخص حسابك وحده."
      />
      <div className="flex max-w-login flex-col gap-4">
        <Card title="وزن الخط">
          <WeightForm />
        </Card>
        <AuthenticatorCard />
        <Card title="تغيير كلمة المرور">
          <PasswordForm />
        </Card>
      </div>
    </>
  )
}
