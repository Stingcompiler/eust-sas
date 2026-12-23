// بناء عامل الخدمة بعد `next build` (TOOLING 3.4). القائمة من out/ كله، والمخرج out/sw.js.
// @ts-check
/** @type {import("@serwist/cli").BuildOptions} */
const config = {
  swSrc: "src/sw.ts",
  swDest: "out/sw.js",
  globDirectory: "out",
  globPatterns: ["**/*.{html,js,css,woff,woff2,png,svg,ico,webmanifest,txt}"],
  globIgnores: ["sw.js", "**/*.map"],
  // ملفات Next المجزّأة تحمل بصمة في اسمها، فلا حاجة لمراجعة لها.
  dontCacheBustURLsMatching: /^_next\/static\//,
  maximumFileSizeToCacheInBytes: 5 * 1024 * 1024,
  // /login/ يُطابَق مع login/index.html بخيار directoryIndex في sw.ts.
}

export default config
