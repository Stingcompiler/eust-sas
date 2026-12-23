import type { NextConfig } from "next"

// تصدير ثابت (ARCHITECTURE 2): الناتج مجلد out/ يقدّمه nginx. لا خادم Next في التشغيل.
const nextConfig: NextConfig = {
  output: "export",
  trailingSlash: true,
  images: { unoptimized: true },
  poweredByHeader: false,
  reactStrictMode: true,
  env: {
    NEXT_PUBLIC_BUILD_ID: process.env.BUILD_ID ?? "dev",
  },
  // واجهة الـ API في التطوير تمر عبر nginx أو خادم Django على المنفذ نفسه (Makefile: make dev).
}

export default nextConfig
