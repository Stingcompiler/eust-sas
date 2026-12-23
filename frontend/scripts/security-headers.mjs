// يولّد ترويسات الأمان لـ nginx من ناتج البناء (ARCHITECTURE 2.1، WORK_ORDER 3.2).
//
// التصدير الثابت في Next يضع نصوصاً مضمَّنة في كل صفحة (حمولة المكوّنات). سياسة المحتوى لا تسمح
// بمصدر خارجي ولا بنص مضمَّن عام، فتُحسب بصمة sha256 لكل نص مضمَّن في out/ وتُضاف إلى script-src.
//
// كل صفحة ترسل بصمات نصوصها وحدها (map على $uri): سياسة أضيق، ولا يطول الترويسة عدد الشاشات.
// nginx يرفض معاملاً أطول من 4096 حرفاً، فجمع بصمات كل الصفحات في سطر واحد يمنعه من البدء.
//
// يكتب: csp-hashes.conf (على مستوى http)، و security-headers.conf (في كل موضع)،
// و proxy-headers.conf (في موضعي الخلفية: ما تضعه Django منها لا يخرج مرتين).
// الاستعمال: node scripts/security-headers.mjs <snippets-dir> <out-dir> [<out-dir> ...]
import { createHash } from "node:crypto"
import { mkdirSync, readdirSync, readFileSync, statSync, writeFileSync } from "node:fs"
import { join, relative } from "node:path"

const NGINX_PARAMETER_LIMIT = 4096
const [snippets, ...outDirs] = process.argv.slice(2)
if (!snippets || outDirs.length === 0) {
  throw new Error("الاستعمال: security-headers.mjs <snippets-dir> <out-dir> [<out-dir> ...]")
}

function htmlFiles(dir) {
  return readdirSync(dir).flatMap((name) => {
    const path = join(dir, name)
    if (statSync(path).isDirectory()) return htmlFiles(path)
    return name.endsWith(".html") ? [path] : []
  })
}

/** مسار الصفحة كما يراه nginx ← بصمات نصوصها. بناءان معاً: تُجمع بصمات الصفحة نفسها منهما. */
const pages = new Map()
const inline = /<script(?![^>]*\bsrc=)[^>]*>([\s\S]*?)<\/script>/g
for (const [dir, file] of outDirs.flatMap((dir) => htmlFiles(dir).map((file) => [dir, file]))) {
  const uri = `/${relative(dir, file)}`
  const hashes = pages.get(uri) ?? new Set()
  pages.set(uri, hashes)
  const html = readFileSync(file, "utf8")
  for (const match of html.matchAll(inline)) {
    const body = match[1] ?? ""
    if (!body) continue
    hashes.add(`'sha256-${createHash("sha256").update(body, "utf8").digest("base64")}'`)
  }
}

const rows = [...pages].sort().map(([uri, hashes]) => {
  const value = [...hashes].sort().join(" ")
  if (value.length >= NGINX_PARAMETER_LIMIT) {
    throw new Error(`بصمات ${uri} (${value.length} حرفاً) تتجاوز حد معامل nginx`)
  }
  return `    "${uri}" "${value}";`
})

const csp = [
  "default-src 'self'",
  "script-src 'self' $csp_script_hashes",
  // مكتبة الحوارات تضع وسماً للأنماط عند فتحها، والمكوّنات تضبط style بالسكربت.
  "style-src 'self' 'unsafe-inline'",
  "img-src 'self' data: blob:",
  "font-src 'self'",
  "connect-src 'self'",
  "worker-src 'self'",
  "manifest-src 'self'",
  "frame-ancestors 'none'",
  "base-uri 'self'",
  "form-action 'self'",
  "object-src 'none'",
].join("; ")

const headers = [
  `add_header Content-Security-Policy "${csp}" always;`,
  `add_header Strict-Transport-Security "max-age=31536000; includeSubDomains" always;`,
  `add_header X-Frame-Options "DENY" always;`,
  `add_header X-Content-Type-Options "nosniff" always;`,
  `add_header Referrer-Policy "same-origin" always;`,
  `add_header Permissions-Policy "camera=(), microphone=(), geolocation=(), payment=()" always;`,
  `add_header Cross-Origin-Opener-Policy "same-origin" always;`,
]
const note = "# مولَّد بأمر frontend/scripts/security-headers.mjs. لا تعدّله بيدك."
mkdirSync(snippets, { recursive: true })
writeFileSync(join(snippets, "security-headers.conf"), `${note}\n${headers.join("\n")}\n`)
// سياسة المحتوى التي تضعها الخلفية على المرفق أضيق، فتبقى معها.
const hidden = headers
  .map((line) => line.split(" ")[1])
  .filter((name) => name !== "Content-Security-Policy")
writeFileSync(
  join(snippets, "proxy-headers.conf"),
  `${note}\n${hidden.map((name) => `proxy_hide_header ${name};`).join("\n")}\n`,
)
writeFileSync(
  join(snippets, "csp-hashes.conf"),
  `${note}\nmap_hash_bucket_size 128;\nmap $uri $csp_script_hashes {\n    default "";\n${rows.join("\n")}\n}\n`,
)
