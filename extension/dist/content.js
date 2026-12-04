// src/lib/detect.ts
var DOI_PATTERN = /10\.\d{4,9}\/[-._;()/:A-Z0-9]+/i;
var ARXIV_PATTERN = /arxiv\.org\/(abs|pdf|html)\/([a-z\-]+\/\d{7}|[0-9]{4}\.[0-9]{4,5})(?:\.pdf)?/i;
function matchMetaContent(html, metaNames) {
  for (const metaName of metaNames) {
    const escaped = metaName.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    const patterns = [
      new RegExp(`<meta[^>]+name=["']${escaped}["'][^>]+content=["']([^"']+)["']`, "i"),
      new RegExp(`<meta[^>]+content=["']([^"']+)["'][^>]+name=["']${escaped}["']`, "i"),
      new RegExp(`<meta[^>]+property=["']${escaped}["'][^>]+content=["']([^"']+)["']`, "i"),
      new RegExp(`<meta[^>]+content=["']([^"']+)["'][^>]+property=["']${escaped}["']`, "i")
    ];
    for (const pattern of patterns) {
      const match = html.match(pattern);
      if (match?.[1]) {
        return match[1];
      }
    }
  }
  return null;
}
function detectPaperInput(input) {
  const arxivMatch = input.url.match(ARXIV_PATTERN);
  if (arxivMatch) {
    return { kind: "arxiv", value: input.url };
  }
  const urlMatch = input.url.match(DOI_PATTERN);
  if (urlMatch) {
    return { kind: "doi", value: urlMatch[0] };
  }
  const metaDoi = matchMetaContent(input.html, ["citation_doi", "prism.doi", "dc.identifier"]);
  if (metaDoi && DOI_PATTERN.test(metaDoi)) {
    const match = metaDoi.match(DOI_PATTERN);
    if (match) {
      return { kind: "doi", value: match[0] };
    }
  }
  if (input.url.includes("sciencedirect.com/science/article/pii/")) {
    return { kind: "sciencedirect", value: input.url };
  }
  if (isIeeeArticlePage(input.url)) {
    return { kind: "ieee", value: input.url };
  }
  if (isCnkiArticlePage(input.url)) {
    return { kind: "cnki", value: input.url };
  }
  const htmlMatch = input.html.match(DOI_PATTERN);
  if (htmlMatch) {
    return { kind: "doi", value: htmlMatch[0] };
  }
  return null;
}
function isCnkiArticlePage(url) {
  try {
    const parsed = new URL(String(url || ""));
    return parsed.hostname.endsWith("cnki.net") && /\/kcms2\/article\/(?:abstract|detail)/i.test(parsed.pathname);
  } catch {
    return false;
  }
}
function isIeeeArticlePage(url) {
  try {
    const parsed = new URL(String(url || ""));
    return parsed.hostname.endsWith("ieeexplore.ieee.org") && /\/(?:abstract\/)?document\/\d+|\/stamp\/(?:stamp\.jsp)|\/stampPDF\/getPDF\.jsp/i.test(parsed.pathname);
  } catch {
    return false;
  }
}

// src/lib/page-capture.ts
function decodeHtmlAttribute(value) {
  return String(value || "").replace(/&amp;/gi, "&").replace(/&quot;/gi, '"').replace(/&#39;/gi, "'").replace(/&lt;/gi, "<").replace(/&gt;/gi, ">");
}
function matchMetaContent2(html, metaNames) {
  for (const metaName of metaNames) {
    const variants = Array.from(
      new Set([
        metaName,
        metaName.replace(/\./g, ":"),
        metaName.replace(/:/g, ".")
      ].filter(Boolean))
    );
    for (const variant of variants) {
      const escaped = variant.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
      const patterns = [
        new RegExp(`<meta[^>]+name=["']${escaped}["'][^>]+content=["']([^"']+)["']`, "i"),
        new RegExp(`<meta[^>]+content=["']([^"']+)["'][^>]+name=["']${escaped}["']`, "i")
      ];
      for (const pattern of patterns) {
        const match = html.match(pattern);
        if (match?.[1]) {
          return decodeHtmlAttribute(match[1]);
        }
      }
    }
  }
  return null;
}
function pushUniqueCandidate(target, candidate) {
  const normalized = String(candidate || "").trim();
  if (!normalized || target.includes(normalized)) {
    return;
  }
  target.push(normalized);
}
function normalizeXmlCandidateUrl(candidateValue) {
  let candidate = String(candidateValue || "").trim();
  if (!candidate) {
    return null;
  }
  if (candidate.startsWith("http://")) {
    candidate = `https://${candidate.slice("http://".length)}`;
  }
  try {
    const parsed = new URL(candidate);
    const isLegacySpringerJats = parsed.hostname === "api.springer.com" && parsed.pathname.replace(/\/+$/, "") === "/xmldata/jats";
    if (isLegacySpringerJats) {
      const apiKey = parsed.searchParams.get("api_key") || "";
      if (!apiKey.trim()) {
        return null;
      }
    }
    return parsed.toString();
  } catch {
    return candidate;
  }
}
function extractXmlCandidateUrls(params) {
  const html = String(params.html || "");
  const candidates = [];
  const explicitXml = matchMetaContent2(html, ["citation_xml_url", "citation_springer_api_url"]);
  if (explicitXml) {
    const normalized = normalizeXmlCandidateUrl(explicitXml);
    if (normalized) {
      pushUniqueCandidate(candidates, normalized);
    }
  }
  return candidates;
}
var CHALLENGE_MARKERS = [
  "just a moment",
  "access denied",
  "captcha",
  "cf-browser-verification",
  "window._cf_chl_opt",
  "__cf_chl_tk=",
  "/cdn-cgi/challenge-platform/",
  "ctype: 'managed'",
  "verify you are human",
  "checking if the site connection is secure",
  "enable javascript and cookies to continue",
  "pardon the interruption",
  "\u6ED1\u5757"
];
var PAYWALL_OR_TRIAL_MARKERS = [
  "your institution does not have access",
  "purchase a subscription to gain access",
  "\u8BD5\u8BFB",
  "\u4EC5\u652F\u6301\u8BD5\u8BFB",
  "\u8D2D\u4E70\u5168\u6587"
];
var LOGIN_MARKERS = [
  "sign in",
  "institutional access",
  "shibboleth",
  "openathens",
  "access through your institution",
  "login via your institution",
  "institutional login",
  "institutional sign in",
  ...PAYWALL_OR_TRIAL_MARKERS,
  "\u8BF7\u767B\u5F55",
  "\u673A\u6784\u767B\u5F55"
];
var PDF_SHELL_MARKERS = [
  "/doi/pdfdirect/",
  "/epdf",
  "/doi/pdf/"
];
var PDF_DOWNLOAD_LINK_MARKERS = [
  "download pdf"
];
var METADATA_MARKERS = [
  "citation_title",
  "citation_doi",
  "dc.identifier",
  "dc:identifier",
  "dc.title",
  "dc:title",
  "prism.doi",
  "prism:doi"
];
var BODY_MARKERS = [
  "article-section__content",
  "article__body",
  "article-body",
  "article-content",
  "article__content",
  "fulltext-view",
  "hlfld-fulltext",
  "main-content",
  "main-content__body",
  "c-article-body",
  "c-article-section",
  "references-list",
  "reference-section",
  "ltx_document"
];
var MIN_ARTICLE_BODY_TEXT_CHARS = 1500;
var ABSTRACT_ONLY_URL_MARKERS = [
  "arxiv.org/abs/",
  "/doi/abs/",
  "/science/article/abs/pii/",
  "cnki.net/kcms2/article/abstract"
];
var ARTICLE_XML_MARKERS = [
  "<article",
  "<body",
  "<sec",
  "<jats:",
  "full-text-retrieval-response",
  "originaltext"
];
var EXTENSION_MARKER_SUBSTRINGS = [
  "glarity",
  "tp-extension",
  "tcb-extension",
  "crx-",
  "shadowll"
];
var STRIPPED_BLOCK_TAGS = /* @__PURE__ */ new Set([
  "style",
  "noscript",
  "iframe",
  "object",
  "embed",
  "shadow-host"
]);
var VOID_HTML_TAGS = /* @__PURE__ */ new Set([
  "area",
  "base",
  "br",
  "col",
  "embed",
  "hr",
  "img",
  "input",
  "link",
  "meta",
  "param",
  "source",
  "track",
  "wbr"
]);
var CHROME_BLOCK_TAGS = /* @__PURE__ */ new Set(["nav", "header", "footer", "aside"]);
var ABSTRACT_ATTR_PATTERN = /(?:^|[\s_-])(?:abstract|abstracts|ltx_abstract|hlfld-abstract|abstractsection|abstract-group|abstract-section|article-abstract)(?:$|[\s_-])/i;
function isAbstractMarker(tagName, attrs) {
  if (tagName === "abstract") {
    return true;
  }
  const idAndClass = `${getAttr(attrs, "id")} ${getAttr(attrs, "class")}`.trim();
  if (!idAndClass) {
    return false;
  }
  if ((tagName === "html" || tagName === "body" || tagName === "main") && !/\bltx_abstract\b/i.test(idAndClass)) {
    return false;
  }
  return ABSTRACT_ATTR_PATTERN.test(idAndClass);
}
function stripHtmlBlocks(html, options) {
  const source = String(html || "");
  if (!source.trim()) {
    return "";
  }
  if (typeof DOMParser !== "undefined") {
    const doc = new DOMParser().parseFromString(source, "text/html");
    const root = doc.documentElement;
    if (!root) {
      return "";
    }
    const selector = options.excludeAbstract ? "head, script, style, noscript, svg, template, nav, header, footer, aside, abstract" : "head, script, style, noscript, svg, template, nav, header, footer, aside";
    for (const node of Array.from(root.querySelectorAll(selector))) {
      node.remove();
    }
    if (options.excludeAbstract) {
      for (const node of Array.from(root.querySelectorAll("*"))) {
        if (!node.isConnected) {
          continue;
        }
        const tag = node.tagName.toLowerCase();
        if (tag === "html" || tag === "body" || tag === "main") {
          continue;
        }
        const idAndClass = `${node.getAttribute("id") || ""} ${node.getAttribute("class") || ""}`.trim();
        if (idAndClass && ABSTRACT_ATTR_PATTERN.test(idAndClass)) {
          node.remove();
        }
      }
    }
    return root.innerHTML;
  }
  const preStripped = source.replace(/<!--[\s\S]*?-->/g, " ").replace(/<(head|script|style|noscript|svg|template)\b[^>]*>[\s\S]*?<\/\1>/gi, " ");
  const out = [];
  let pos = 0;
  let skipTag = null;
  let skipDepth = 0;
  while (pos < preStripped.length) {
    const lt = preStripped.indexOf("<", pos);
    if (lt === -1) {
      if (!skipTag) {
        out.push(preStripped.slice(pos));
      }
      break;
    }
    if (lt > pos && !skipTag) {
      out.push(preStripped.slice(pos, lt));
    }
    const gt = findTagEnd(preStripped, lt + 1);
    if (gt === -1) {
      if (!skipTag) {
        out.push(preStripped.slice(lt));
      }
      break;
    }
    const rawTag = preStripped.slice(lt + 1, gt).trim();
    if (!rawTag || rawTag.startsWith("!") || rawTag.startsWith("?")) {
      pos = gt + 1;
      continue;
    }
    if (rawTag.startsWith("/")) {
      const closeName = rawTag.slice(1).trim().split(/\s+/)[0]?.toLowerCase() || "";
      if (skipTag && closeName === skipTag) {
        skipDepth -= 1;
        if (skipDepth <= 0) {
          skipTag = null;
          skipDepth = 0;
        }
      } else if (!skipTag) {
        out.push(preStripped.slice(lt, gt + 1));
      }
      pos = gt + 1;
      continue;
    }
    const rawSelfClosing = rawTag.endsWith("/");
    const withoutSlash = rawSelfClosing ? rawTag.slice(0, -1).trim() : rawTag;
    const spaceIdx = withoutSlash.search(/\s/);
    const tagName = (spaceIdx === -1 ? withoutSlash : withoutSlash.slice(0, spaceIdx)).toLowerCase();
    const attrsText = spaceIdx === -1 ? "" : withoutSlash.slice(spaceIdx + 1);
    const { attrs, selfClosing: attrsSelfClosing } = parseTagAttributes(attrsText);
    const isVoid = rawSelfClosing || attrsSelfClosing || VOID_HTML_TAGS.has(tagName);
    if (skipTag) {
      if (!isVoid && tagName === skipTag) {
        skipDepth += 1;
      }
      pos = gt + 1;
      continue;
    }
    const shouldStrip = CHROME_BLOCK_TAGS.has(tagName) || options.excludeAbstract && isAbstractMarker(tagName, attrs);
    if (shouldStrip) {
      if (!isVoid) {
        skipTag = tagName;
        skipDepth = 1;
      }
      pos = gt + 1;
      continue;
    }
    out.push(preStripped.slice(lt, gt + 1));
    pos = gt + 1;
  }
  return out.join("");
}
function extractBodyScopedText(html) {
  const bodyHtml = stripHtmlBlocks(html, { excludeAbstract: true });
  const text = bodyHtml.replace(/<[^>]+>/g, " ").replace(/&nbsp;/gi, " ").replace(/&amp;/gi, "&").replace(/&lt;/gi, "<").replace(/&gt;/gi, ">").replace(/&quot;/gi, '"').replace(/&#39;/gi, "'");
  return text.replace(/\s+/g, " ").trim();
}
function hasAnyMarker(text, markers) {
  return markers.some((marker) => text.includes(marker));
}
function hasArticleSignalsInHtml(html) {
  const lowered = String(html || "").toLowerCase();
  return hasAnyMarker(lowered, METADATA_MARKERS) && hasAnyMarker(lowered, BODY_MARKERS) && extractBodyScopedText(html).length >= MIN_ARTICLE_BODY_TEXT_CHARS;
}
function hasUnambiguousPdfEmbedShell(html, contentType) {
  if (String(contentType || "").toLowerCase().includes("application/pdf")) {
    return true;
  }
  const raw = String(html || "");
  return /<iframe\b[^>]*\bid=["']pdf-iframe["']/i.test(raw) || /<(?:embed|iframe|object)\b[^>]*\btype=["']application\/pdf["']/i.test(raw);
}
function classifyAccessShell(html, options) {
  const raw = String(html || "");
  const lowered = raw.toLowerCase();
  if (CHALLENGE_MARKERS.some((marker) => lowered.includes(marker))) {
    return "challenge";
  }
  if (PAYWALL_OR_TRIAL_MARKERS.some((marker) => lowered.includes(marker))) {
    return "login";
  }
  const nonChromeLowered = stripHtmlBlocks(raw, { excludeAbstract: false }).toLowerCase();
  if (LOGIN_MARKERS.some((marker) => nonChromeLowered.includes(marker)) || nonChromeLowered.includes("password") && nonChromeLowered.includes("sign in")) {
    return "login";
  }
  const hasArticleSignals = options?.hasArticleSignals ?? hasArticleSignalsInHtml(raw);
  if (!hasArticleSignals && (LOGIN_MARKERS.some((marker) => lowered.includes(marker)) || lowered.includes("password") && lowered.includes("sign in"))) {
    return "login";
  }
  return null;
}
function isLikelyChallengeOrLoginShell(html) {
  return classifyAccessShell(html) !== null;
}
function isLikelyHtmlDocument(text) {
  const lowered = String(text || "").trim().toLowerCase();
  return lowered.startsWith("<!doctype html") || lowered.startsWith("<html") || lowered.includes("<html");
}
function isPreservedScriptType(typeAttr) {
  const mediaType = String(typeAttr || "").split(";")[0].trim().toLowerCase();
  return mediaType === "application/ld+json" || mediaType === "math/tex";
}
function stripInlineEventHandlersFromElement(element) {
  for (const attr of Array.from(element.attributes)) {
    if (/^on[a-z0-9_-]*$/i.test(attr.name)) {
      element.removeAttribute(attr.name);
    }
  }
}
function sanitizeHtmlWithDomParser(html) {
  const hasDoctype = /^\s*<!doctype\s+html/i.test(html);
  const doc = new DOMParser().parseFromString(html, "text/html");
  const root = doc.documentElement;
  if (!root) {
    return "";
  }
  for (const script of Array.from(root.querySelectorAll("script"))) {
    if (isPreservedScriptType(script.getAttribute("type"))) {
      script.removeAttribute("src");
      stripInlineEventHandlersFromElement(script);
    } else {
      script.remove();
    }
  }
  for (const node of Array.from(root.querySelectorAll("style, noscript, iframe, object, embed, shadow-host, form, input"))) {
    if (node.tagName === "FORM" && node.querySelector("article, main, .c-article-body, .article__body, .article-body, .hlFld-Fulltext, .ltx_document")) {
      continue;
    }
    node.remove();
  }
  for (const node of Array.from(root.querySelectorAll("*"))) {
    if (!node.isConnected) {
      continue;
    }
    const idAndClass = `${node.getAttribute("id") || ""} ${node.getAttribute("class") || ""}`.toLowerCase();
    if (EXTENSION_MARKER_SUBSTRINGS.some((marker) => idAndClass.includes(marker))) {
      node.remove();
      continue;
    }
    const src = (node.getAttribute("src") || "").trim().toLowerCase();
    const href = (node.getAttribute("href") || "").trim().toLowerCase();
    if (src.startsWith("chrome-extension://") || href.startsWith("chrome-extension://")) {
      node.remove();
      continue;
    }
    const isHiddenFlag = node.hasAttribute("hidden") || (node.getAttribute("aria-hidden") || "").trim().toLowerCase() === "true";
    const inlineStyle = (node.getAttribute("style") || "").toLowerCase();
    if (isHiddenFlag && /(?:display\s*:\s*none|visibility\s*:\s*hidden)/i.test(inlineStyle)) {
      node.remove();
      continue;
    }
    stripInlineEventHandlersFromElement(node);
  }
  return `${hasDoctype ? "<!doctype html>\n" : ""}${root.outerHTML}`.trim();
}
function findTagEnd(html, start) {
  let quote = null;
  for (let i = start; i < html.length; i += 1) {
    const ch = html[i];
    if (quote) {
      if (ch === quote) {
        quote = null;
      }
      continue;
    }
    if (ch === '"' || ch === "'") {
      quote = ch;
    } else if (ch === ">") {
      return i;
    }
  }
  return -1;
}
function parseTagAttributes(attrsPart) {
  const attrs = [];
  let i = 0;
  let selfClosing = false;
  const len = attrsPart.length;
  while (i < len) {
    while (i < len && /\s/.test(attrsPart[i])) i += 1;
    if (i >= len) break;
    if (attrsPart[i] === "/" && attrsPart.slice(i).trim() === "/") {
      selfClosing = true;
      break;
    }
    const start = i;
    while (i < len && !/[\s=/>]/.test(attrsPart[i])) i += 1;
    const name = attrsPart.slice(start, i);
    if (!name) {
      i += 1;
      continue;
    }
    while (i < len && /\s/.test(attrsPart[i])) i += 1;
    let value = "";
    if (i < len && attrsPart[i] === "=") {
      i += 1;
      while (i < len && /\s/.test(attrsPart[i])) i += 1;
      if (i < len && (attrsPart[i] === '"' || attrsPart[i] === "'")) {
        const q = attrsPart[i];
        i += 1;
        const valStart = i;
        while (i < len && attrsPart[i] !== q) i += 1;
        value = attrsPart.slice(valStart, i);
        if (i < len && attrsPart[i] === q) i += 1;
      } else {
        const valStart = i;
        while (i < len && !/[\s>]/.test(attrsPart[i])) i += 1;
        value = attrsPart.slice(valStart, i);
      }
    }
    attrs.push({ name, value, raw: attrsPart.slice(start, i) });
  }
  return { attrs, selfClosing };
}
function getAttr(attrs, name) {
  const lower = name.toLowerCase();
  return attrs.find((attr) => attr.name.toLowerCase() === lower)?.value ?? "";
}
function hasAttr(attrs, name) {
  const lower = name.toLowerCase();
  return attrs.some((attr) => attr.name.toLowerCase() === lower);
}
function rebuildAttributes(attrs, options) {
  const kept = attrs.filter((attr) => {
    const lower = attr.name.toLowerCase();
    if (/^on[a-z0-9_-]*$/.test(lower)) {
      return false;
    }
    if (options?.stripSrc && lower === "src") {
      return false;
    }
    return true;
  });
  return kept.length > 0 ? " " + kept.map((attr) => attr.raw).join(" ") : "";
}
function shouldDropByAttributes(attrs) {
  const idAndClass = `${getAttr(attrs, "id")} ${getAttr(attrs, "class")}`.toLowerCase();
  if (EXTENSION_MARKER_SUBSTRINGS.some((marker) => idAndClass.includes(marker))) {
    return true;
  }
  const src = getAttr(attrs, "src").trim().toLowerCase();
  const href = getAttr(attrs, "href").trim().toLowerCase();
  if (src.startsWith("chrome-extension://") || href.startsWith("chrome-extension://")) {
    return true;
  }
  const isHiddenFlag = hasAttr(attrs, "hidden") || getAttr(attrs, "aria-hidden").trim().toLowerCase() === "true";
  const inlineStyle = getAttr(attrs, "style").toLowerCase();
  return isHiddenFlag && /(?:display\s*:\s*none|visibility\s*:\s*hidden)/i.test(inlineStyle);
}
function findRawTextClose(html, tagName, start) {
  const closePattern = new RegExp(`</${tagName}\\b[^>]*>`, "gi");
  closePattern.lastIndex = start;
  const match = closePattern.exec(html);
  if (!match) {
    return { contentEnd: html.length, tagEnd: html.length };
  }
  return { contentEnd: match.index, tagEnd: match.index + match[0].length };
}
function findBalancedElementClose(html, targetTag, start) {
  let depth = 1;
  let pos = start;
  const lowerTarget = targetTag.toLowerCase();
  while (pos < html.length) {
    const lt = html.indexOf("<", pos);
    if (lt === -1) {
      return html.length;
    }
    if (html.startsWith("<!--", lt)) {
      const commentEnd = html.indexOf("-->", lt + 4);
      pos = commentEnd === -1 ? html.length : commentEnd + 3;
      continue;
    }
    if (html.startsWith("</", lt)) {
      const closeMatch = html.slice(lt + 2).match(/^([a-z0-9:-]+)\s*>/i);
      if (!closeMatch) {
        pos = lt + 2;
        continue;
      }
      const closeEnd = lt + 2 + closeMatch[0].length;
      if (closeMatch[1].toLowerCase() === lowerTarget) {
        depth -= 1;
        if (depth === 0) {
          return closeEnd;
        }
      }
      pos = closeEnd;
      continue;
    }
    const openMatch = html.slice(lt + 1).match(/^([a-z0-9:-]+)(?=[\s/>]|$)/i);
    if (!openMatch) {
      pos = lt + 1;
      continue;
    }
    const openTag = openMatch[1].toLowerCase();
    const gt = findTagEnd(html, lt + 1 + openMatch[1].length);
    if (gt === -1) {
      return html.length;
    }
    if (openTag === "script" || openTag === "style") {
      pos = findRawTextClose(html, openTag, gt + 1).tagEnd;
      continue;
    }
    const { selfClosing } = parseTagAttributes(html.slice(lt + 1 + openMatch[1].length, gt));
    if (openTag === lowerTarget && !selfClosing && !VOID_HTML_TAGS.has(openTag)) {
      depth += 1;
    }
    pos = gt + 1;
  }
  return html.length;
}
function sanitizeHtmlWithScanner(html) {
  const out = [];
  let pos = 0;
  while (pos < html.length) {
    const lt = html.indexOf("<", pos);
    if (lt === -1) {
      out.push(html.slice(pos));
      break;
    }
    out.push(html.slice(pos, lt));
    if (html.startsWith("<!--", lt)) {
      const commentEnd = html.indexOf("-->", lt + 4);
      const end = commentEnd === -1 ? html.length : commentEnd + 3;
      out.push(html.slice(lt, end));
      pos = end;
      continue;
    }
    if (html[lt + 1] === "!" || html[lt + 1] === "?") {
      const gt2 = findTagEnd(html, lt + 2);
      const end = gt2 === -1 ? html.length : gt2 + 1;
      out.push(html.slice(lt, end));
      pos = end;
      continue;
    }
    if (html[lt + 1] === "/") {
      const gt2 = findTagEnd(html, lt + 2);
      const end = gt2 === -1 ? html.length : gt2 + 1;
      out.push(html.slice(lt, end));
      pos = end;
      continue;
    }
    const openMatch = html.slice(lt + 1).match(/^([a-z0-9:-]+)(?=[\s/>]|$)/i);
    if (!openMatch) {
      out.push("<");
      pos = lt + 1;
      continue;
    }
    const tagName = openMatch[1];
    const lowerTag = tagName.toLowerCase();
    const attrStart = lt + 1 + tagName.length;
    const gt = findTagEnd(html, attrStart);
    if (gt === -1) {
      out.push(html.slice(lt));
      break;
    }
    const attrsPart = html.slice(attrStart, gt);
    const { attrs, selfClosing } = parseTagAttributes(attrsPart);
    const isVoid = selfClosing || VOID_HTML_TAGS.has(lowerTag);
    if (lowerTag === "script") {
      const { contentEnd, tagEnd } = isVoid ? { contentEnd: gt + 1, tagEnd: gt + 1 } : findRawTextClose(html, "script", gt + 1);
      if (isPreservedScriptType(getAttr(attrs, "type"))) {
        const cleanedAttrs2 = rebuildAttributes(attrs, { stripSrc: true });
        if (isVoid) {
          out.push(`<${tagName}${cleanedAttrs2}${selfClosing ? " /" : ""}>`);
        } else {
          out.push(`<${tagName}${cleanedAttrs2}>${html.slice(gt + 1, contentEnd)}<\/script>`);
        }
      }
      pos = tagEnd;
      continue;
    }
    if (STRIPPED_BLOCK_TAGS.has(lowerTag)) {
      if (isVoid) {
        pos = gt + 1;
      } else if (lowerTag === "style") {
        pos = findRawTextClose(html, "style", gt + 1).tagEnd;
      } else {
        pos = findBalancedElementClose(html, lowerTag, gt + 1);
      }
      continue;
    }
    if (lowerTag === "input") {
      pos = gt + 1;
      continue;
    }
    if (lowerTag === "form" && !isVoid) {
      const endPos = findBalancedElementClose(html, "form", gt + 1);
      const inner = html.slice(gt + 1, endPos).toLowerCase();
      if (!hasAnyMarker(inner, BODY_MARKERS)) {
        pos = endPos;
        continue;
      }
    }
    if (shouldDropByAttributes(attrs)) {
      pos = isVoid ? gt + 1 : findBalancedElementClose(html, lowerTag, gt + 1);
      continue;
    }
    const cleanedAttrs = rebuildAttributes(attrs);
    out.push(`<${tagName}${cleanedAttrs}${selfClosing ? " /" : ""}>`);
    pos = gt + 1;
  }
  return out.join("").trim();
}
function sanitizeCapturedHtml(html) {
  const source = String(html || "");
  if (!source.trim()) {
    return "";
  }
  if (typeof DOMParser !== "undefined") {
    return sanitizeHtmlWithDomParser(source);
  }
  return sanitizeHtmlWithScanner(source);
}
function isLikelyStructuredArticleXml(text) {
  const lowered = String(text || "").trim().toLowerCase();
  if (!lowered.startsWith("<") && !lowered.startsWith("<?xml")) {
    return false;
  }
  if (isLikelyHtmlDocument(lowered) || isLikelyChallengeOrLoginShell(lowered)) {
    return false;
  }
  return hasAnyMarker(lowered, ARTICLE_XML_MARKERS);
}
function buildPageCaptureResult(input) {
  const html = String(input.html || "");
  const sanitizedHtml = sanitizeCapturedHtml(html);
  const lowered = sanitizedHtml.toLowerCase();
  const rawLowered = html.toLowerCase();
  const hasMetadataSignals = hasAnyMarker(lowered, METADATA_MARKERS);
  const hasBodyMarkerSignals = hasAnyMarker(lowered, BODY_MARKERS);
  const hasSufficientBodyText = extractBodyScopedText(sanitizedHtml).length >= MIN_ARTICLE_BODY_TEXT_CHARS;
  const hasBodySignals = hasBodyMarkerSignals && hasSufficientBodyText;
  const hasArticleSignals = hasMetadataSignals && hasBodySignals;
  const accessShell = classifyAccessShell(`${input.title}
${html}`, { hasArticleSignals });
  if (accessShell === "challenge") {
    return {
      ok: false,
      failureCode: "challenge_page_detected",
      failureMessage: "The tab is open, but Mdtero received a challenge or blocked page instead of article content."
    };
  }
  if (accessShell === "login") {
    return {
      ok: false,
      failureCode: "login_required",
      failureMessage: "The tab is open, but Mdtero received a login, access, or subscription page instead of the article. Open the full-text or PDF view in this browser session, or upload the PDF/XML/EPUB."
    };
  }
  const normalizedUrl = String(input.url || "").toLowerCase();
  if (ABSTRACT_ONLY_URL_MARKERS.some((marker) => normalizedUrl.includes(marker))) {
    const failureMessage = normalizedUrl.includes("arxiv.org/abs/") ? "arXiv abstract pages do not contain the full text. Open the /html/ page instead, then retry capture." : "Abstract or landing-only article pages do not contain the full text. Open the full-text or PDF view in this browser session, or upload the PDF/XML/EPUB.";
    return {
      ok: false,
      failureCode: "article_body_missing",
      failureMessage,
      failureContext: {
        sourceUrl: input.url,
        title: input.title,
        hasMetadataSignals,
        hasBodySignals: false,
        isPdfEmbedShell: false
      }
    };
  }
  const hasPdfEmbedShellSignals = hasAnyMarker(rawLowered, PDF_SHELL_MARKERS);
  const hasPdfDownloadOnlySignals = hasAnyMarker(rawLowered, PDF_DOWNLOAD_LINK_MARKERS);
  const isPdfEmbedShell = hasUnambiguousPdfEmbedShell(html, input.contentType) || (hasPdfEmbedShellSignals || hasPdfDownloadOnlySignals) && !hasArticleSignals;
  if (isPdfEmbedShell || !hasArticleSignals) {
    return {
      ok: false,
      failureCode: "article_body_missing",
      failureMessage: "The tab is open, but Mdtero could not find a parsable article body in the captured page. Open the full-text/PDF view or upload the PDF/XML/EPUB.",
      failureContext: {
        sourceUrl: input.url,
        title: input.title,
        hasMetadataSignals,
        hasBodySignals,
        isPdfEmbedShell
      }
    };
  }
  return {
    ok: true,
    html: sanitizedHtml,
    payloadName: "paper.html",
    sourceUrl: input.url,
    pageTitle: input.title
  };
}
async function downloadEpubArtifact(artifactUrl) {
  const result = await downloadBinaryArtifact(artifactUrl, {
    accept: "application/epub+zip,application/octet-stream,*/*;q=0.8",
    artifactLabel: "EPUB",
    payloadName: "paper.epub",
    validate: looksLikeEpubBytes
  });
  return result;
}
async function downloadPdfArtifact(artifactUrl) {
  return downloadPdfArtifactFromUrl(artifactUrl, /* @__PURE__ */ new Set(), 0);
}
async function downloadCurrentPagePdfArtifact(input) {
  const candidates = inferCurrentPagePdfCandidateUrls(input);
  let lastFailure = "Browser page context could not infer a downloadable PDF artifact from the current page.";
  for (const candidate of candidates) {
    const result = await downloadPdfArtifact(candidate);
    if (result.ok) {
      return result;
    }
    lastFailure = result.failureMessage;
  }
  return {
    ok: false,
    failureCode: "artifact_download_missing",
    failureMessage: lastFailure
  };
}
function inferCurrentPagePdfCandidateUrls(input) {
  const pageUrl = String(input.pageUrl || "").trim();
  const html = String(input.html || "");
  const candidates = [];
  for (const candidate of inferIeeePdfUrls(pageUrl, html)) {
    pushUniqueCandidate(candidates, candidate);
  }
  pushUniqueCandidate(candidates, inferScienceDirectPdfUrl(pageUrl));
  for (const candidate of inferCnkiPdfUrls(pageUrl, html)) {
    pushUniqueCandidate(candidates, candidate);
  }
  for (const candidate of extractPdfUrlsFromHtml(pageUrl, html)) {
    pushUniqueCandidate(candidates, candidate);
  }
  return candidates;
}
function inferIeeePdfUrls(pageUrl, html) {
  const candidates = [];
  try {
    const parsed = new URL(pageUrl);
    if (!parsed.hostname.endsWith("ieeexplore.ieee.org")) {
      return [];
    }
    if (/\/stampPDF\/getPDF\.jsp/i.test(parsed.pathname)) {
      pushUniqueCandidate(candidates, parsed.toString());
    }
    if (/\/stamp\/stamp\.jsp/i.test(parsed.pathname)) {
      pushUniqueCandidate(candidates, parsed.toString());
    }
    const documentMatch = parsed.pathname.match(/\/(?:abstract\/)?document\/(\d+)/i);
    const arnumber = documentMatch?.[1] || parsed.searchParams.get("arnumber") || "";
    if (arnumber) {
      pushUniqueCandidate(candidates, buildIeeeStampPdfUrl(arnumber));
    }
  } catch {
    return candidates;
  }
  const metaPdf = matchMetaContent2(html, ["citation_pdf_url"]);
  if (metaPdf) {
    pushUniqueCandidate(candidates, normalizeCandidateUrl(metaPdf, pageUrl));
  }
  for (const candidate of extractUrlsBySelectors(pageUrl, html, [
    "a[href*='stamp/stamp.jsp']",
    "a[href*='stampPDF']",
    "iframe[src*='stampPDF']",
    "iframe[src*='stamp/stamp.jsp']",
    "embed[src*='stampPDF']",
    "object[data*='stampPDF']"
  ])) {
    pushUniqueCandidate(candidates, candidate);
  }
  return candidates;
}
function buildIeeeStampPdfUrl(arnumber) {
  return `https://ieeexplore.ieee.org/stampPDF/getPDF.jsp?tp=&arnumber=${encodeURIComponent(arnumber)}&ref=`;
}
function inferScienceDirectPdfUrl(pageUrl) {
  try {
    const parsed = new URL(pageUrl);
    if (!parsed.hostname.endsWith("sciencedirect.com")) {
      return "";
    }
    if (parsed.pathname.includes("/pdfft")) {
      return parsed.toString();
    }
    const piiMatch = parsed.pathname.match(/\/science\/article\/pii\/([^/?#]+)/i);
    if (!piiMatch?.[1]) {
      return "";
    }
    parsed.pathname = `/science/article/pii/${piiMatch[1]}/pdfft`;
    parsed.search = "?isDTMRedir=true&download=true";
    parsed.hash = "";
    return parsed.toString();
  } catch {
    return "";
  }
}
function inferCnkiPdfUrls(pageUrl, html) {
  try {
    const parsed = new URL(pageUrl);
    if (!parsed.hostname.endsWith("cnki.net")) {
      return [];
    }
  } catch {
    return [];
  }
  return extractUrlsBySelectors(pageUrl, html, [
    "#pdfDown",
    ".btn-dlpdf a",
    'a[href*="pdf"]',
    'a[href*="Pdf"]'
  ]);
}
function extractPdfUrlsFromHtml(pageUrl, html) {
  const urls = [];
  const metaPdf = matchMetaContent2(html, ["citation_pdf_url"]);
  if (metaPdf) {
    pushUniqueCandidate(urls, normalizeCandidateUrl(metaPdf, pageUrl));
  }
  for (const candidate of extractUrlsBySelectors(pageUrl, html, [
    "iframe[src*='/pdf']",
    "iframe[src*='.pdf']",
    "iframe[src*='stampPDF']",
    "embed[src*='/pdf']",
    "embed[src*='.pdf']",
    "object[data*='/pdf']",
    "object[data*='.pdf']"
  ])) {
    pushUniqueCandidate(urls, candidate);
  }
  for (const candidate of extractUrlsBySelectors(pageUrl, html, [
    "a.download-link",
    'a[data-test="pdf-link"]',
    'a[href*="/pdfft"]',
    'a[href*="stampPDF"]',
    'a[href*="stamp.jsp"]',
    'a[href*="/pdf"]',
    'a[href*=".pdf"]'
  ])) {
    pushUniqueCandidate(urls, candidate);
  }
  return urls.filter((url) => looksLikePdfCandidateUrl(url));
}
function extractUrlsBySelectors(pageUrl, html, selectors) {
  if (typeof DOMParser === "undefined") {
    return extractHrefCandidatesWithRegex(pageUrl, html);
  }
  const document2 = new DOMParser().parseFromString(html, "text/html");
  const urls = [];
  for (const selector of selectors) {
    document2.querySelectorAll(selector).forEach((node) => {
      const value = node.getAttribute("href") || node.getAttribute("src") || node.getAttribute("data") || node.getAttribute("data-href") || node.getAttribute("data-url") || node.getAttribute("data-pdf-url") || "";
      const normalized = normalizeCandidateUrl(value, pageUrl);
      if (normalized) {
        pushUniqueCandidate(urls, normalized);
      }
    });
  }
  return urls;
}
function extractHrefCandidatesWithRegex(pageUrl, html) {
  const urls = [];
  const pattern = /(?:href|data-href|data-url|data-pdf-url)=["']([^"']+)["']/gi;
  let match;
  while ((match = pattern.exec(html)) !== null) {
    const normalized = normalizeCandidateUrl(match[1], pageUrl);
    if (normalized) {
      pushUniqueCandidate(urls, normalized);
    }
  }
  return urls;
}
function normalizeCandidateUrl(value, pageUrl) {
  const normalized = decodeHtmlAttribute(String(value || "").trim());
  if (!normalized || normalized === "#" || /^javascript:/i.test(normalized)) {
    return "";
  }
  try {
    return new URL(normalized, pageUrl).toString();
  } catch {
    return "";
  }
}
function looksLikePdfCandidateUrl(url) {
  const lowered = String(url || "").toLowerCase();
  return lowered.includes("/pdfft") || lowered.includes("stamppdf") || lowered.includes("stamp.jsp") || lowered.includes("/pdf") || lowered.includes(".pdf");
}
async function downloadPdfArtifactFromUrl(artifactUrl, visited, depth) {
  const normalizedUrl = String(artifactUrl || "").trim();
  if (!normalizedUrl || visited.has(normalizedUrl) || depth > 2) {
    return {
      ok: false,
      failureCode: "artifact_download_missing",
      failureMessage: "Browser page context could not download the PDF artifact."
    };
  }
  visited.add(normalizedUrl);
  const response = await fetch(normalizedUrl, {
    credentials: "include",
    headers: {
      Accept: "application/pdf,application/octet-stream,text/html,*/*;q=0.8"
    }
  });
  if (!response.ok) {
    return {
      ok: false,
      failureCode: "artifact_download_missing",
      failureMessage: `Browser page context could not download the PDF artifact (${response.status}).`
    };
  }
  const buffer = await response.arrayBuffer();
  const bytes = new Uint8Array(buffer);
  if (looksLikePdfBytes(bytes)) {
    return {
      ok: true,
      payloadBase64: arrayBufferToBase64(buffer),
      payloadName: "paper.pdf",
      sourceUrl: normalizedUrl
    };
  }
  const text = bytesToText(bytes);
  if (isLikelyHtmlDocument(text)) {
    for (const candidate of inferPdfCandidateUrlsFromGatewayHtml(response.url || normalizedUrl, text)) {
      const result = await downloadPdfArtifactFromUrl(candidate, visited, depth + 1);
      if (result.ok) {
        return result;
      }
    }
  }
  return {
    ok: false,
    failureCode: "artifact_download_missing",
    failureMessage: "Browser page context downloaded a response that was not a valid PDF artifact."
  };
}
function inferPdfCandidateUrlsFromGatewayHtml(pageUrl, html) {
  const candidates = [];
  for (const candidate of inferIeeePdfUrls(pageUrl, html)) {
    pushUniqueCandidate(candidates, candidate);
  }
  for (const candidate of extractPdfUrlsFromHtml(pageUrl, html)) {
    pushUniqueCandidate(candidates, candidate);
  }
  return candidates;
}
function bytesToText(bytes) {
  return new TextDecoder().decode(bytes.subarray(0, Math.min(bytes.length, 262144)));
}
async function downloadBinaryArtifact(artifactUrl, options) {
  const response = await fetch(artifactUrl, {
    credentials: "include",
    headers: {
      Accept: options.accept
    }
  });
  if (!response.ok) {
    return {
      ok: false,
      failureCode: "artifact_download_missing",
      failureMessage: `Browser page context could not download the ${options.artifactLabel} artifact (${response.status}).`
    };
  }
  const buffer = await response.arrayBuffer();
  const bytes = new Uint8Array(buffer);
  if (!options.validate(bytes)) {
    const textHead = bytesToText(bytes).toLowerCase();
    const looksLikeHtmlShell = textHead.includes("<!doctype html") || textHead.includes("<html") || textHead.includes("bm-verify") || textHead.includes("just a moment") || textHead.includes("akamai");
    return {
      ok: false,
      failureCode: "artifact_download_missing",
      failureMessage: looksLikeHtmlShell ? `Browser page context downloaded a challenge/HTML shell instead of a valid ${options.artifactLabel} artifact.` : `Browser page context downloaded a response that was not a valid ${options.artifactLabel} artifact.`
    };
  }
  return {
    ok: true,
    payloadBase64: arrayBufferToBase64(buffer),
    payloadName: options.payloadName,
    sourceUrl: artifactUrl
  };
}
function looksLikePdfBytes(bytes) {
  if (bytes.length < 5) {
    return false;
  }
  return bytes[0] === 37 && bytes[1] === 80 && bytes[2] === 68 && bytes[3] === 70 && bytes[4] === 45;
}
function looksLikeEpubBytes(bytes) {
  if (bytes.length < 4) {
    return false;
  }
  if (!(bytes[0] === 80 && bytes[1] === 75 && bytes[2] === 3 && bytes[3] === 4)) {
    return false;
  }
  const textHead = bytesToText(bytes).toLowerCase();
  if (textHead.includes("<!doctype html") || textHead.includes("<html") || textHead.includes("bm-verify") || textHead.includes("just a moment")) {
    return false;
  }
  return true;
}
async function fetchXmlArtifact(candidateUrls) {
  for (const candidate of candidateUrls.map((item) => String(item || "").trim()).filter(Boolean)) {
    const response = await fetch(candidate, {
      credentials: "include"
    });
    if (!response.ok) {
      continue;
    }
    const text = await response.text();
    const normalized = text.trim();
    if (!normalized) {
      continue;
    }
    if (!normalized.startsWith("<")) {
      continue;
    }
    if (isLikelyHtmlDocument(normalized) || isLikelyChallengeOrLoginShell(normalized)) {
      continue;
    }
    if (isLikelyStructuredArticleXml(normalized)) {
      return {
        ok: true,
        payloadText: normalized,
        payloadName: "paper.xml",
        sourceUrl: candidate
      };
    }
  }
  return {
    ok: false,
    failureCode: "artifact_download_missing",
    failureMessage: "Browser page context could not download an XML payload."
  };
}
async function fetchHtmlArtifact(candidateUrls) {
  let lastFailure = "Browser page context could not download a usable HTML payload.";
  for (const candidate of candidateUrls.map((item) => String(item || "").trim()).filter(Boolean)) {
    try {
      const response = await fetch(candidate, {
        credentials: "include",
        headers: {
          Accept: "text/html,application/xhtml+xml,*/*;q=0.8"
        }
      });
      if (!response.ok) {
        lastFailure = `Browser page context could not download the HTML artifact (${response.status}).`;
        continue;
      }
      const text = await response.text();
      const capture = buildPageCaptureResult({
        url: response.url || candidate,
        title: "",
        html: text
      });
      if (capture.ok) {
        return {
          ok: true,
          payloadText: capture.html,
          payloadName: capture.payloadName,
          sourceUrl: capture.sourceUrl
        };
      }
      lastFailure = capture.failureMessage;
    } catch (error) {
      lastFailure = error instanceof Error ? error.message : String(error);
    }
  }
  return {
    ok: false,
    failureCode: "artifact_download_missing",
    failureMessage: lastFailure
  };
}
function arrayBufferToBase64(buffer) {
  const bytes = new Uint8Array(buffer);
  let binary = "";
  const chunkSize = 32768;
  for (let index = 0; index < bytes.length; index += chunkSize) {
    const chunk = bytes.subarray(index, index + chunkSize);
    binary += String.fromCharCode(...chunk);
  }
  return btoa(binary);
}

// src/lib/auth-bridge.ts
var TRUSTED_SITE_ORIGINS = /* @__PURE__ */ new Set([
  "https://mdtero.com",
  "https://www.mdtero.com"
]);
var TRUSTED_LOCAL_DEV_HOST_PATTERNS = [
  /^localhost$/i,
  /^127\.0\.0\.1$/i
];
function isMdteroAuthTokenPayload(data) {
  return Boolean(
    data && typeof data === "object" && "type" in data && "token" in data && "email" in data && data.type === "mdtero.auth.token" && data.source === "extension" && typeof data.token === "string" && typeof data.email === "string" && typeof data.issuedAt === "number" && data.token && data.email && isFreshAuthBridgeTimestamp(Number(data.issuedAt))
  );
}
function isFreshAuthBridgeTimestamp(issuedAt, now = Date.now()) {
  if (!Number.isFinite(issuedAt)) {
    return false;
  }
  const ageMs = Math.abs(now - issuedAt);
  return ageMs <= 6e4;
}
function isTrustedMdteroOrigin(origin) {
  try {
    const url = new URL(origin);
    if (TRUSTED_SITE_ORIGINS.has(url.origin)) {
      return true;
    }
    return url.protocol === "http:" && TRUSTED_LOCAL_DEV_HOST_PATTERNS.some((pattern) => pattern.test(url.hostname));
  } catch {
    return false;
  }
}
function shouldAcceptMdteroAuthMessage(event) {
  if (!isTrustedMdteroOrigin(event.currentOrigin)) {
    return false;
  }
  if (!isTrustedMdteroOrigin(event.eventOrigin)) {
    return false;
  }
  if (event.currentOrigin !== event.eventOrigin) {
    return false;
  }
  return isMdteroAuthTokenPayload(event.data);
}

// src/content.ts
var EXTENSION_OVERLAY_MARKERS = [
  "glarity",
  "tp-extension",
  "tcb-extension",
  "crx-",
  "shadowll"
];
function isExtensionOverlayElement(element) {
  const tag = element.tagName.toLowerCase();
  if (tag === "shadow-host") {
    return true;
  }
  const idAndClass = `${element.getAttribute("id") || ""} ${element.getAttribute("class") || ""}`.toLowerCase();
  if (EXTENSION_OVERLAY_MARKERS.some((marker) => idAndClass.includes(marker))) {
    return true;
  }
  const src = (element.getAttribute("src") || "").trim().toLowerCase();
  const href = (element.getAttribute("href") || "").trim().toLowerCase();
  return src.startsWith("chrome-extension://") || href.startsWith("chrome-extension://");
}
function isPreservedScriptNode(element) {
  if (element.tagName.toLowerCase() !== "script") {
    return true;
  }
  const mediaType = (element.getAttribute("type") || "").split(";")[0].trim().toLowerCase();
  return mediaType === "math/tex" || mediaType === "application/ld+json";
}
function shadowRootLooksUnsafe(shadowRoot) {
  for (const child of Array.from(shadowRoot.querySelectorAll("*"))) {
    if (isExtensionOverlayElement(child)) {
      return true;
    }
  }
  return false;
}
function mapCloneImagesToSource(sourceRoot, cloneRoot, imageMap) {
  if (sourceRoot.tagName.toLowerCase() === "img" && cloneRoot.tagName.toLowerCase() === "img") {
    imageMap.set(cloneRoot, sourceRoot);
  }
  const sourceImages = Array.from(sourceRoot.querySelectorAll("img"));
  const cloneImages = Array.from(cloneRoot.querySelectorAll("img"));
  const count = Math.min(sourceImages.length, cloneImages.length);
  for (let i = 0; i < count; i += 1) {
    imageMap.set(cloneImages[i], sourceImages[i]);
  }
}
function cloneShadowFragment(shadowRoot, targetDoc, imageMap) {
  const fragment = targetDoc.createDocumentFragment();
  for (const child of Array.from(shadowRoot.childNodes)) {
    if (child.nodeType === Node.ELEMENT_NODE) {
      const el = child;
      const tag = el.tagName.toLowerCase();
      if (tag === "style" || tag === "link" || !isPreservedScriptNode(el) || isExtensionOverlayElement(el)) {
        continue;
      }
    }
    const imported = targetDoc.importNode(child, true);
    if (child.nodeType === Node.ELEMENT_NODE && imported.nodeType === Node.ELEMENT_NODE && imageMap) {
      mapCloneImagesToSource(child, imported, imageMap);
    }
    fragment.appendChild(imported);
  }
  return fragment;
}
function flattenShadowTrees(liveRoot, cloneRoot, imageMap) {
  const liveChildren = Array.from(liveRoot.children);
  const cloneChildren = Array.from(cloneRoot.children);
  const count = Math.min(liveChildren.length, cloneChildren.length);
  for (let i = 0; i < count; i += 1) {
    flattenShadowTrees(liveChildren[i], cloneChildren[i], imageMap);
  }
  const shadowRoot = liveRoot.shadowRoot;
  if (!shadowRoot || isExtensionOverlayElement(liveRoot) || shadowRootLooksUnsafe(shadowRoot)) {
    return;
  }
  const fragment = cloneShadowFragment(shadowRoot, cloneRoot.ownerDocument || document, imageMap);
  if (!fragment.hasChildNodes()) {
    return;
  }
  const slots = Array.from(fragment.querySelectorAll("slot"));
  if (slots.length > 0) {
    const lightNodes = Array.from(cloneRoot.childNodes);
    for (const slot of slots) {
      const slotName = slot.getAttribute("name");
      const assigned = lightNodes.filter((node) => {
        if (node.nodeType !== Node.ELEMENT_NODE) {
          return !slotName;
        }
        const attr = node.getAttribute("slot");
        return slotName ? attr === slotName : !attr;
      });
      const replacement = (cloneRoot.ownerDocument || document).createDocumentFragment();
      for (const node of assigned) {
        replacement.appendChild(node);
      }
      if (replacement.hasChildNodes()) {
        slot.replaceWith(replacement);
      } else {
        const fallback = (cloneRoot.ownerDocument || document).createDocumentFragment();
        while (slot.firstChild) {
          fallback.appendChild(slot.firstChild);
        }
        slot.replaceWith(fallback);
      }
    }
    cloneRoot.replaceChildren(fragment);
    return;
  }
  cloneRoot.appendChild(fragment);
}
function collectTfViewerTables(value, entries, keyHint, depth = 0) {
  if (!value || depth > 5) {
    return;
  }
  if (typeof value === "string") {
    if (/<table\b/i.test(value)) {
      entries.push({ id: keyHint, html: value });
    }
    return;
  }
  if (Array.isArray(value)) {
    for (const item of value) {
      collectTfViewerTables(item, entries, keyHint, depth + 1);
    }
    return;
  }
  if (typeof value === "object") {
    const record = value;
    const entryId = typeof record.id === "string" && record.id.trim() ? record.id.trim() : keyHint;
    let foundDirect = false;
    for (const field of ["html", "tableHtml", "tableHTML", "table", "content", "markup", "body"]) {
      const candidate = record[field];
      if (typeof candidate === "string" && /<table\b/i.test(candidate)) {
        entries.push({ id: entryId, html: candidate });
        foundDirect = true;
        break;
      }
    }
    if (foundDirect) {
      return;
    }
    for (const [k, v] of Object.entries(record)) {
      collectTfViewerTables(v, entries, k, depth + 1);
    }
  }
}
function readTfViewerDataFromPage(doc) {
  const win = window;
  if (win.tandf?.tfviewerdata) {
    return win.tandf.tfviewerdata;
  }
  for (const script of Array.from(doc.querySelectorAll("script"))) {
    const text = script.textContent || "";
    if (!text.includes("tfviewerdata")) {
      continue;
    }
    const match = text.match(/tfviewerdata\s*(?:=|:)\s*(\{[\s\S]*?\})\s*(?:;|,|\n|$)/);
    if (!match?.[1]) {
      continue;
    }
    try {
      return JSON.parse(match[1]);
    } catch {
    }
  }
  return null;
}
function injectTfViewerTables(clone, doc) {
  const tfData = readTfViewerDataFromPage(doc);
  if (!tfData) {
    return;
  }
  const entries = [];
  collectTfViewerTables(tfData, entries);
  if (entries.length === 0) {
    return;
  }
  const parser = new DOMParser();
  const seenTables = /* @__PURE__ */ new Set();
  const unplaced = [];
  for (const entry of entries) {
    const parsedDoc = parser.parseFromString(entry.html, "text/html");
    for (const bad of Array.from(parsedDoc.querySelectorAll("script, iframe, object, embed"))) {
      bad.remove();
    }
    const tables = Array.from(parsedDoc.querySelectorAll("table"));
    if (tables.length === 0) {
      continue;
    }
    for (const table of tables) {
      const sig = (table.textContent || "").replace(/\s+/g, " ").trim().slice(0, 200);
      if (sig && seenTables.has(sig)) {
        continue;
      }
      if (sig) {
        seenTables.add(sig);
      }
      const imported = (clone.ownerDocument || doc).importNode(table, true);
      let placed = false;
      if (entry.id) {
        const safeId = entry.id.replace(/["\\]/g, "\\$&");
        const target = clone.querySelector(`[id="${safeId}"]`) || clone.querySelector(`[data-table-id="${safeId}"]`) || clone.querySelector(`[data-id="${safeId}"]`);
        if (target && !target.querySelector("table")) {
          target.appendChild(imported);
          placed = true;
        }
      }
      if (!placed) {
        unplaced.push(imported);
      }
    }
  }
  if (unplaced.length > 0) {
    const container = clone.querySelector("article, main, .hlFld-Fulltext, .article-body, .article__body, body") || clone;
    const section = (clone.ownerDocument || doc).createElement("section");
    section.setAttribute("data-mdtero-tfviewerdata", "true");
    for (const table of unplaced) {
      section.appendChild(table);
    }
    container.appendChild(section);
  }
}
function stripFormsAndExtensionOverlays(clone) {
  const hasPasswordInput = Boolean(clone.querySelector('input[type="password"]'));
  const hasArticleContainer = Boolean(
    clone.querySelector("article, main, .c-article-body, .article__body, .article-body, .hlFld-Fulltext, .ltx_document")
  );
  const preserveLoginForm = hasPasswordInput && !hasArticleContainer;
  for (const node of Array.from(clone.querySelectorAll("*"))) {
    if (!node.isConnected) {
      continue;
    }
    const tag = node.tagName.toLowerCase();
    if (!preserveLoginForm) {
      if (tag === "input") {
        node.remove();
        continue;
      }
      if (tag === "form" && !node.querySelector("article, main, .c-article-body, .article__body, .article-body, .hlFld-Fulltext, .ltx_document")) {
        node.remove();
        continue;
      }
    }
    if (isExtensionOverlayElement(node)) {
      node.remove();
    }
  }
}
function promoteLazyImages(clone) {
  for (const el of Array.from(clone.querySelectorAll("img, source"))) {
    const currentSrc = (el.getAttribute("src") || "").trim();
    const isTinyGifSpacer = currentSrc.toLowerCase().startsWith("data:image/gif") && currentSrc.length < 512;
    if (!currentSrc || isTinyGifSpacer || currentSrc === "about:blank") {
      const lazy = (el.getAttribute("data-src") || el.getAttribute("data-original") || "").trim();
      if (lazy) {
        el.setAttribute("src", lazy);
      }
    }
  }
}
function resolveRelativeUrls(clone, baseUri) {
  for (const el of Array.from(clone.querySelectorAll("[src], [href]"))) {
    for (const attr of ["src", "href"]) {
      const raw = el.getAttribute(attr);
      if (raw === null) {
        continue;
      }
      const trimmed = raw.trim();
      if (!trimmed || trimmed.startsWith("#")) {
        continue;
      }
      if (/^(?:javascript|vbscript|data|mailto|tel|blob):/i.test(trimmed)) {
        continue;
      }
      try {
        el.setAttribute(attr, new URL(trimmed, baseUri).href);
      } catch {
      }
    }
  }
}
var ARTICLE_FIGURE_CONTAINER_SELECTORS = [
  "figure",
  ".figure",
  ".figureView",
  ".html-fig-wrap",
  "article",
  "main",
  ".c-article-body",
  ".article__body",
  ".hlFld-Fulltext"
];
var ARTICLE_FIGURE_IMAGE_SELECTOR = ARTICLE_FIGURE_CONTAINER_SELECTORS.map(
  (selector) => `${selector} img`
).join(", ");
var MAX_INLINE_FIGURE_EDGE_PX = 1800;
var PNG_TO_JPEG_FALLBACK_THRESHOLD = 4e5;
var MAX_INLINE_FIGURE_BYTES = Math.floor(1.2 * 1024 * 1024);
var MAX_TOTAL_INLINE_FIGURES_BYTES = 8 * 1024 * 1024;
var INLINE_IMAGE_DATA_URL_RE = /^data:image\/(?:png|jpeg|jpg|webp|gif|svg\+xml);base64,[A-Za-z0-9+/=\s]+$/i;
function inlineLoadedArticleFigures(sourceDoc, clonedRoot, liveImageMap) {
  if (typeof sourceDoc.createElement !== "function") {
    return;
  }
  const clonedImages = Array.from(clonedRoot.querySelectorAll(ARTICLE_FIGURE_IMAGE_SELECTOR));
  if (clonedImages.length === 0) {
    return;
  }
  const fallbackSourceImages = liveImageMap ? [] : Array.from(sourceDoc.querySelectorAll(ARTICLE_FIGURE_IMAGE_SELECTOR));
  let fallbackIndex = 0;
  let totalInlinedBytes = 0;
  for (const clonedImg of clonedImages) {
    const liveImg = liveImageMap?.get(clonedImg) ?? (fallbackIndex < fallbackSourceImages.length ? fallbackSourceImages[fallbackIndex++] : null);
    if (!liveImg) {
      continue;
    }
    const clonedSrc = (clonedImg.getAttribute("src") || "").trim().toLowerCase();
    const liveSrc = (liveImg.currentSrc || liveImg.getAttribute("src") || "").trim().toLowerCase();
    if (!clonedSrc || clonedSrc.startsWith("data:") || clonedSrc.startsWith("chrome-extension:") || liveSrc.startsWith("data:") || liveSrc.startsWith("chrome-extension:")) {
      continue;
    }
    const naturalWidth = Number(liveImg.naturalWidth || 0);
    const naturalHeight = Number(liveImg.naturalHeight || 0);
    if (!liveImg.complete || naturalWidth < 64 || naturalHeight < 64) {
      continue;
    }
    const maxEdge = Math.max(naturalWidth, naturalHeight);
    const scale = maxEdge > MAX_INLINE_FIGURE_EDGE_PX ? MAX_INLINE_FIGURE_EDGE_PX / maxEdge : 1;
    const targetWidth = Math.max(1, Math.round(naturalWidth * scale));
    const targetHeight = Math.max(1, Math.round(naturalHeight * scale));
    const canvas = sourceDoc.createElement("canvas");
    const ctx = typeof canvas.getContext === "function" ? canvas.getContext("2d") : null;
    if (!ctx) {
      return;
    }
    canvas.width = targetWidth;
    canvas.height = targetHeight;
    try {
      ctx.drawImage(liveImg, 0, 0, targetWidth, targetHeight);
      let dataUrl = canvas.toDataURL("image/png");
      if (dataUrl.length > PNG_TO_JPEG_FALLBACK_THRESHOLD) {
        const jpegUrl = canvas.toDataURL("image/jpeg", 0.88);
        if (jpegUrl && jpegUrl.startsWith("data:image/jpeg") && jpegUrl.length < dataUrl.length) {
          dataUrl = jpegUrl;
        }
      }
      if (!INLINE_IMAGE_DATA_URL_RE.test(dataUrl)) {
        continue;
      }
      if (dataUrl.length > MAX_INLINE_FIGURE_BYTES || totalInlinedBytes + dataUrl.length > MAX_TOTAL_INLINE_FIGURES_BYTES) {
        continue;
      }
      clonedImg.setAttribute("src", dataUrl);
      totalInlinedBytes += dataUrl.length;
    } catch {
    }
  }
}
function captureNormalizedDomHtml(doc = document) {
  const root = doc.documentElement;
  if (!root) {
    return "";
  }
  const clone = root.cloneNode(true);
  const imageMap = /* @__PURE__ */ new WeakMap();
  mapCloneImagesToSource(root, clone, imageMap);
  flattenShadowTrees(root, clone, imageMap);
  injectTfViewerTables(clone, doc);
  stripFormsAndExtensionOverlays(clone);
  promoteLazyImages(clone);
  resolveRelativeUrls(clone, doc.baseURI || window.location.href);
  inlineLoadedArticleFigures(doc, clone, imageMap);
  const doctypePrefix = doc.doctype ? "<!doctype html>\n" : "";
  return `${doctypePrefix}${clone.outerHTML}`;
}
chrome.runtime.onMessage.addListener((message, _sender, sendResponse) => {
  if (message?.type === "mdtero.download_epub.request") {
    downloadEpubArtifact(String(message.artifactUrl || "")).then((download) => sendResponse({ ok: true, download })).catch(
      (error) => sendResponse({
        ok: true,
        download: {
          ok: false,
          failureCode: "artifact_download_missing",
          failureMessage: error.message
        }
      })
    );
    return true;
  }
  if (message?.type === "mdtero.download_pdf.request") {
    downloadPdfArtifact(String(message.artifactUrl || "")).then((download) => sendResponse({ ok: true, download })).catch(
      (error) => sendResponse({
        ok: true,
        download: {
          ok: false,
          failureCode: "artifact_download_missing",
          failureMessage: error.message
        }
      })
    );
    return true;
  }
  if (message?.type === "mdtero.download_current_page_pdf.request") {
    downloadCurrentPagePdfArtifact({
      pageUrl: window.location.href,
      html: document.documentElement.outerHTML
    }).then((download) => sendResponse({ ok: true, download })).catch(
      (error) => sendResponse({
        ok: true,
        download: {
          ok: false,
          failureCode: "artifact_download_missing",
          failureMessage: error.message
        }
      })
    );
    return true;
  }
  if (message?.type === "mdtero.fetch_xml.request") {
    const candidates = [
      String(message.artifactUrl || ""),
      String(message.sourceUrl || ""),
      window.location.href
    ].filter(Boolean);
    fetchXmlArtifact(candidates).then((xml) => sendResponse({ ok: true, xml })).catch(
      (error) => sendResponse({
        ok: true,
        xml: {
          ok: false,
          failureCode: "artifact_download_missing",
          failureMessage: error.message
        }
      })
    );
    return true;
  }
  if (message?.type === "mdtero.fetch_html.request") {
    const candidates = Array.isArray(message.candidateUrls) ? message.candidateUrls.map((item) => String(item || "")).filter(Boolean) : [];
    fetchHtmlArtifact(candidates).then((html) => sendResponse({ ok: true, html })).catch(
      (error) => sendResponse({
        ok: true,
        html: {
          ok: false,
          failureCode: "artifact_download_missing",
          failureMessage: error.message
        }
      })
    );
    return true;
  }
  if (message?.type === "mdtero.capture_html.request") {
    sendResponse({
      ok: true,
      capture: buildPageCaptureResult({
        url: window.location.href,
        title: document.title,
        html: captureNormalizedDomHtml(document),
        contentType: document.contentType
      })
    });
    return false;
  }
  if (message?.type === "mdtero.capture_current_tab.request") {
    const html = captureNormalizedDomHtml(document);
    const capture = buildPageCaptureResult({
      url: window.location.href,
      title: document.title,
      html,
      contentType: document.contentType
    });
    const xmlCandidates = extractXmlCandidateUrls({
      html,
      pageUrl: window.location.href
    });
    if (xmlCandidates.length === 0) {
      sendResponse({
        ok: true,
        capture
      });
      return false;
    }
    fetchXmlArtifact(xmlCandidates).then(
      (xml) => sendResponse({
        ok: true,
        capture,
        xml
      })
    ).catch(
      () => sendResponse({
        ok: true,
        capture
      })
    );
    return true;
  }
  if (message?.type !== "mdtero.detect.request") {
    return false;
  }
  const detected = detectPaperInput({
    url: window.location.href,
    html: document.documentElement.outerHTML
  });
  sendResponse({ ok: true, detected });
  return false;
});
window.addEventListener("message", (event) => {
  if (event.source !== window) return;
  if (!shouldAcceptMdteroAuthMessage({
    currentOrigin: window.location.origin,
    eventOrigin: event.origin,
    data: event.data
  })) {
    return;
  }
  chrome.runtime.sendMessage({
    type: "mdtero.auth.save_token",
    token: event.data.token,
    email: event.data.email
  }).catch(() => {
  });
});
//# sourceMappingURL=content.js.map
