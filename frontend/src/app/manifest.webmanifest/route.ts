/**
 * ملف التعريف (ARCHITECTURE 12.2): ثابت يُولَّد وقت البناء.
 * الاسمان من متغيري البناء، واللونان قيمة --bg الفاتحة من tokens.css.
 */
import { lightToken } from "@/lib/build-tokens"

export const dynamic = "force-static"

export function GET() {
  const bg = lightToken("--bg")
  const manifest = {
    id: "/",
    start_url: "/",
    scope: "/",
    name: process.env.PWA_NAME || "النظام المالي",
    short_name: process.env.PWA_SHORT_NAME || "المالية",
    lang: "ar",
    dir: "rtl",
    display: "standalone",
    theme_color: bg,
    background_color: bg,
    icons: [
      { src: "/icons/icon-192.png", sizes: "192x192", type: "image/png", purpose: "any" },
      { src: "/icons/icon-512.png", sizes: "512x512", type: "image/png", purpose: "any" },
      {
        src: "/icons/icon-maskable-512.png",
        sizes: "512x512",
        type: "image/png",
        purpose: "maskable",
      },
    ],
  }
  return new Response(JSON.stringify(manifest, null, 2), {
    headers: { "Content-Type": "application/manifest+json; charset=utf-8" },
  })
}
