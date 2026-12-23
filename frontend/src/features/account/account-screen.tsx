"use client"

import { PageHeader } from "@/components/page"
import { Card } from "@/components/ui/card"
import { PasswordForm } from "@/features/account/password-form"

export function AccountScreen() {
  return (
    <>
      <PageHeader title="حسابي" description="كلمة المرور لك وحدك، ولا يطّلع عليها أحد." />
      <div className="max-w-login">
        <Card title="تغيير كلمة المرور">
          <PasswordForm />
        </Card>
      </div>
    </>
  )
}
