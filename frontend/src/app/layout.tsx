import type { Metadata, Viewport } from "next"

import "@fontsource/ibm-plex-sans-arabic/arabic-400.css"
import "@fontsource/ibm-plex-sans-arabic/arabic-500.css"
import "@fontsource/ibm-plex-sans-arabic/arabic-600.css"
import "@fontsource/ibm-plex-sans-arabic/arabic-700.css"
import "@fontsource/ibm-plex-sans-arabic/latin-400.css"
import "@fontsource/ibm-plex-sans-arabic/latin-500.css"
import "@fontsource/ibm-plex-sans-arabic/latin-600.css"
import "@fontsource/ibm-plex-sans-arabic/latin-700.css"
import "@fontsource/noto-kufi-arabic/arabic-700.css"
import "@fontsource/noto-kufi-arabic/latin-700.css"
import "./globals.css"

import { Providers } from "@/app/providers"
import { lightToken } from "@/lib/build-tokens"

const appName = process.env.PWA_NAME || "النظام المالي"

// بلا `title`: الإطار يعيد كتابته بعد كل انتقال فيمحو عنوان الصفحة. هو في الرأس أدناه، ثم تكتبه lib/page-title.
export const metadata: Metadata = {
  other: { "build-id": process.env.BUILD_ID ?? "dev" },
  applicationName: appName,
  manifest: "/manifest.webmanifest",
  icons: {
    icon: [{ url: "/icons/icon.svg", type: "image/svg+xml" }],
    apple: [{ url: "/icons/apple-touch-icon.png", sizes: "180x180" }],
  },
  appleWebApp: { capable: true, title: process.env.PWA_SHORT_NAME || "المالية" },
  formatDetection: { telephone: false },
}

export const viewport: Viewport = {
  themeColor: lightToken("--bg"),
  width: "device-width",
  initialScale: 1,
  viewportFit: "cover",
}

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return (
    <html lang="ar" dir="rtl" suppressHydrationWarning>
      <head>
        <title>{appName}</title>
        {/* eslint-disable-next-line @next/next/no-sync-scripts -- يجب أن يسبق أول رسم */}
        <script src="/theme-init.js" />
      </head>
      <body>
        <Providers>{children}</Providers>
      </body>
    </html>
  )
}
