/**
 * قواعد الفحص الخاصة بالنظام (TOOLING 3.5).
 *
 * - tokens-only-classes: لا قيمة اعتباطية في صنف ولا لون من لوحة Tailwind ولا نص أصغر من 14 (R66، DESIGN_SYSTEM 14).
 * - no-direct-color: لا لون مكتوب في الكود (#hex، rgb، hsl، oklch). الألوان في tokens.css وحده.
 * - no-number-parsing: لا Number ولا parseFloat ولا parseInt ولا + الأحادي ولا toFixed خارج lib/format.ts (R64).
 * - format-in-one-place: toLocaleString و Intl و new Date في lib/format.ts وحده (R65، D49).
 * - storage-in-one-place: تخزين المتصفح من lib/storage.ts وعامل الخدمة وحدهما (R68).
 * - mutation-in-api: useMutation من src/api/ وحده، والكتابة بالدالة الموحَّدة (R69).
 */

const PALETTE =
  "slate|gray|zinc|neutral|stone|red|orange|amber|yellow|lime|green|emerald|teal|cyan|sky|blue|indigo|violet|purple|fuchsia|pink|rose|white|black"
const COLOR_UTILITIES =
  "bg|text|border|border-[trblxyse]|ring|ring-offset|outline|fill|stroke|from|via|to|divide|shadow|decoration|accent|caret|placeholder"
const PALETTE_CLASS = new RegExp(`^(?:${COLOR_UTILITIES})-(?:${PALETTE})(?:-\\d{2,3})?(?:/\\d+)?$`)
const SMALL_TEXT = /^text-(?:xs|2xs|3xs|tiny|micro)$/
const NUMERIC_TIMING = /^(?:duration|delay)-\d+$/
const DIRECT_COLOR = /#[0-9a-fA-F]{3,8}\b|\b(?:rgba?|hsla?|oklch|oklab|lab|lch|hwb)\(/

function classTokens(text) {
  return text.split(/\s+/).filter(Boolean)
}

/** الصنف بلا متغيراته (hover:، dark:، md:) ولا علامة !. */
function utilityOf(token) {
  const parts = token.split(":")
  return parts[parts.length - 1].replace(/^!/, "").replace(/^-/, "")
}

function checkClassText(context, node, text) {
  for (const token of classTokens(text)) {
    if (token.includes("[") || token.includes("]")) {
      context.report({ node, messageId: "arbitrary", data: { token } })
      continue
    }
    const utility = utilityOf(token)
    if (SMALL_TEXT.test(utility)) context.report({ node, messageId: "smallText", data: { token } })
    else if (PALETTE_CLASS.test(utility))
      context.report({ node, messageId: "palette", data: { token } })
    else if (NUMERIC_TIMING.test(utility))
      context.report({ node, messageId: "timing", data: { token } })
  }
}

function visitStrings(context, root) {
  const stack = [root]
  while (stack.length) {
    const node = stack.pop()
    if (!node || typeof node !== "object") continue
    if (node.type === "Literal" && typeof node.value === "string") {
      checkClassText(context, node, node.value)
      continue
    }
    if (node.type === "TemplateElement") {
      checkClassText(context, node, node.value.cooked ?? "")
      continue
    }
    for (const key of Object.keys(node)) {
      if (key === "parent" || key === "loc" || key === "range") continue
      const child = node[key]
      if (Array.isArray(child)) stack.push(...child)
      else if (child && typeof child.type === "string") stack.push(child)
    }
  }
}

const CLASS_HELPERS = new Set(["cn", "buttonClass", "clsx", "cva"])
const CLASS_NAME = /class|tone|variants?$/i

const tokensOnlyClasses = {
  meta: {
    type: "problem",
    messages: {
      arbitrary: "قيمة اعتباطية في الصنف '{{token}}'. استعمل اسم رمز من tokens.css.",
      palette: "لون من لوحة Tailwind '{{token}}'. الألوان من رموز tokens.css وحدها.",
      smallText: "نص أصغر من 14 بكسل '{{token}}' (R66).",
      timing: "مدة رقمية '{{token}}'. استعمل duration-hover أو duration-state أو غيرهما من الرموز.",
    },
    schema: [],
  },
  create(context) {
    return {
      JSXAttribute(node) {
        if (node.name.name === "className" && node.value) visitStrings(context, node.value)
      },
      CallExpression(node) {
        if (node.callee.type === "Identifier" && CLASS_HELPERS.has(node.callee.name)) {
          for (const arg of node.arguments) visitStrings(context, arg)
        }
      },
      VariableDeclarator(node) {
        if (node.id.type === "Identifier" && CLASS_NAME.test(node.id.name) && node.init) {
          visitStrings(context, node.init)
        }
      },
    }
  },
}

const noDirectColor = {
  meta: {
    type: "problem",
    messages: { color: "لون مكتوب في الكود. الألوان في tokens.css وحده، وتُستعمل بأسماء رموزها." },
    schema: [],
  },
  create(context) {
    const check = (node, text) => {
      if (DIRECT_COLOR.test(text)) context.report({ node, messageId: "color" })
    }
    return {
      Literal(node) {
        if (typeof node.value === "string") check(node, node.value)
      },
      TemplateElement(node) {
        check(node, node.value.cooked ?? "")
      },
    }
  },
}

function inFile(context, suffixes) {
  const name = context.filename.replaceAll("\\", "/")
  return suffixes.some((suffix) => name.endsWith(suffix))
}

const noNumberParsing = {
  meta: {
    type: "problem",
    messages: {
      parse: "تحويل نص إلى رقم ('{{name}}') خارج lib/format.ts. المبلغ نص من الخادم ولا يُحسب في الواجهة (R64).",
    },
    schema: [],
  },
  create(context) {
    if (inFile(context, ["src/lib/format.ts"])) return {}
    const report = (node, name) => context.report({ node, messageId: "parse", data: { name } })
    return {
      CallExpression(node) {
        const callee = node.callee
        if (callee.type === "Identifier" && ["Number", "parseFloat", "parseInt"].includes(callee.name))
          report(node, callee.name)
        if (
          callee.type === "MemberExpression" &&
          callee.property.type === "Identifier" &&
          (["parseFloat", "parseInt"].includes(callee.property.name) ||
            callee.property.name === "toFixed")
        )
          report(node, callee.property.name)
      },
      UnaryExpression(node) {
        if (node.operator === "+" && node.argument.type !== "Literal") report(node, "+")
      },
    }
  },
}

const formatInOnePlace = {
  meta: {
    type: "problem",
    messages: {
      format: "'{{name}}' خارج lib/format.ts. التنسيق في مكان واحد بنظام الترقيم latn (D49، R65).",
    },
    schema: [],
  },
  create(context) {
    if (inFile(context, ["src/lib/format.ts"])) return {}
    const report = (node, name) => context.report({ node, messageId: "format", data: { name } })
    return {
      MemberExpression(node) {
        if (node.property.type !== "Identifier") return
        if (/^toLocale(?:Date|Time)?String$/.test(node.property.name)) report(node, node.property.name)
        if (node.object.type === "Identifier" && node.object.name === "Intl") report(node, "Intl")
      },
      NewExpression(node) {
        if (node.callee.type === "Identifier" && node.callee.name === "Date") report(node, "new Date")
      },
    }
  },
}

const STORAGE_GLOBALS = new Set(["localStorage", "sessionStorage", "indexedDB", "caches"])

const storageInOnePlace = {
  meta: {
    type: "problem",
    messages: {
      storage: "'{{name}}' خارج lib/storage.ts. لا يُحفظ في الجهاز إلا مفتاح الوضع (R68).",
      cookie: "كتابة ملف تعريف من الواجهة ممنوعة. الجلسة و CSRF يديرهما الخادم.",
    },
    schema: [],
  },
  create(context) {
    if (inFile(context, ["src/lib/storage.ts", "src/sw.ts"])) return {}
    return {
      Identifier(node) {
        if (!STORAGE_GLOBALS.has(node.name)) return
        const parent = node.parent
        if (parent.type === "MemberExpression" && parent.property === node && !parent.computed) {
          const owner = parent.object
          if (!(owner.type === "Identifier" && ["window", "self", "globalThis"].includes(owner.name)))
            return
        }
        if (parent.type === "Property" && parent.key === node && !parent.computed) return
        context.report({ node, messageId: "storage", data: { name: node.name } })
      },
      AssignmentExpression(node) {
        const target = node.left
        if (
          target.type === "MemberExpression" &&
          target.property.type === "Identifier" &&
          target.property.name === "cookie"
        )
          context.report({ node, messageId: "cookie" })
      },
    }
  },
}

const mutationInApi = {
  meta: {
    type: "problem",
    messages: {
      mutation: "useMutation من src/api/ وحده. استعمل useWriteMutation (networkMode: 'always'، retry: false) (R69).",
    },
    schema: [],
  },
  create(context) {
    if (context.filename.replaceAll("\\", "/").includes("/src/api/")) return {}
    return {
      ImportSpecifier(node) {
        const source = node.parent.source.value
        if (source === "@tanstack/react-query" && node.imported.name === "useMutation")
          context.report({ node, messageId: "mutation" })
      },
    }
  },
}

const plugin = {
  meta: { name: "expense-system" },
  rules: {
    "tokens-only-classes": tokensOnlyClasses,
    "no-direct-color": noDirectColor,
    "no-number-parsing": noNumberParsing,
    "format-in-one-place": formatInOnePlace,
    "storage-in-one-place": storageInOnePlace,
    "mutation-in-api": mutationInApi,
  },
}

export default plugin
