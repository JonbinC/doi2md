export interface PageCaptureInput {
  url: string;
  title: string;
  html: string;
  contentType?: string;
}

export interface PageCaptureFailureContext {
  sourceUrl: string;
  title: string;
  hasMetadataSignals: boolean;
  hasBodySignals: boolean;
  isPdfEmbedShell: boolean;
}

export type EpubDownloadResult =
  | {
      ok: true;
      payloadBase64: string;
      payloadName: "paper.epub";
      sourceUrl: string;
    }
  | {
      ok: false;
      failureCode: "artifact_download_missing";
      failureMessage: string;
    };

export type PdfDownloadResult =
  | {
      ok: true;
      payloadBase64: string;
      payloadName: "paper.pdf";
      sourceUrl: string;
    }
  | {
      ok: false;
      failureCode: "artifact_download_missing";
      failureMessage: string;
    };

export interface PdfCandidateInput {
  pageUrl: string;
  html: string;
}

export type XmlFetchResult =
  | {
      ok: true;
      payloadText: string;
      payloadName: "paper.xml";
      sourceUrl: string;
    }
  | {
      ok: false;
      failureCode: "artifact_download_missing";
      failureMessage: string;
    };

export type HtmlFetchResult =
  | {
      ok: true;
      payloadText: string;
      payloadName: "paper.html";
      sourceUrl: string;
    }
  | {
      ok: false;
      failureCode: "artifact_download_missing";
      failureMessage: string;
    };

export type PageCaptureResult =
  | {
      ok: true;
      html: string;
      payloadName: "paper.html";
      sourceUrl: string;
      pageTitle: string;
    }
  | {
      ok: false;
      failureCode: "challenge_page_detected" | "login_required" | "article_body_missing";
      failureMessage: string;
      failureContext?: PageCaptureFailureContext;
    };

function decodeHtmlAttribute(value: string): string {
  return String(value || "")
    .replace(/&amp;/gi, "&")
    .replace(/&quot;/gi, "\"")
    .replace(/&#39;/gi, "'")
    .replace(/&lt;/gi, "<")
    .replace(/&gt;/gi, ">");
}

function matchMetaContent(html: string, metaNames: string[]): string | null {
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

function pushUniqueCandidate(target: string[], candidate: string): void {
  const normalized = String(candidate || "").trim();
  if (!normalized || target.includes(normalized)) {
    return;
  }
  target.push(normalized);
}

function normalizeXmlCandidateUrl(candidateValue: string): string | null {
  let candidate = String(candidateValue || "").trim();
  if (!candidate) {
    return null;
  }
  if (candidate.startsWith("http://")) {
    candidate = `https://${candidate.slice("http://".length)}`;
  }

  try {
    const parsed = new URL(candidate);
    const isLegacySpringerJats =
      parsed.hostname === "api.springer.com" &&
      parsed.pathname.replace(/\/+$/, "") === "/xmldata/jats";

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

export function extractXmlCandidateUrls(params: {
  html: string;
  pageUrl: string;
}): string[] {
  const html = String(params.html || "");
  const candidates: string[] = [];

  const explicitXml = matchMetaContent(html, ["citation_xml_url", "citation_springer_api_url"]);
  if (explicitXml) {
    const normalized = normalizeXmlCandidateUrl(explicitXml);
    if (normalized) {
      pushUniqueCandidate(candidates, normalized);
    }
  }

  return candidates;
}

const CHALLENGE_MARKERS = [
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
  "滑块"
];

const PAYWALL_OR_TRIAL_MARKERS = [
  "your institution does not have access",
  "purchase a subscription to gain access",
  "试读",
  "仅支持试读",
  "购买全文"
];

const LOGIN_MARKERS = [
  "sign in",
  "institutional access",
  "shibboleth",
  "openathens",
  "access through your institution",
  "login via your institution",
  "institutional login",
  "institutional sign in",
  ...PAYWALL_OR_TRIAL_MARKERS,
  "请登录",
  "机构登录"
];

const PDF_SHELL_MARKERS = [
  "/doi/pdfdirect/",
  "/epdf",
  "/doi/pdf/"
];

const PDF_DOWNLOAD_LINK_MARKERS = [
  "download pdf"
];

const METADATA_MARKERS = [
  "citation_title",
  "citation_doi",
  "dc.identifier",
  "dc:identifier",
  "dc.title",
  "dc:title",
  "prism.doi",
  "prism:doi"
];

const BODY_MARKERS = [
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

const MIN_ARTICLE_BODY_TEXT_CHARS = 1500;

const ABSTRACT_ONLY_URL_MARKERS = [
  "arxiv.org/abs/",
  "/doi/abs/",
  "/science/article/abs/pii/",
  "cnki.net/kcms2/article/abstract"
];

const ARTICLE_XML_MARKERS = [
  "<article",
  "<body",
  "<sec",
  "<jats:",
  "full-text-retrieval-response",
  "originaltext"
];

const EXTENSION_MARKER_SUBSTRINGS = [
  "glarity",
  "tp-extension",
  "tcb-extension",
  "crx-",
  "shadowll"
];

const STRIPPED_BLOCK_TAGS = new Set([
  "style",
  "noscript",
  "iframe",
  "object",
  "embed",
  "shadow-host"
]);

const VOID_HTML_TAGS = new Set([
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

const CHROME_BLOCK_TAGS = new Set(["nav", "header", "footer", "aside"]);
const ABSTRACT_ATTR_PATTERN = /(?:^|[\s_-])(?:abstract|abstracts|ltx_abstract|hlfld-abstract|abstractsection|abstract-group|abstract-section|article-abstract)(?:$|[\s_-])/i;

function isAbstractMarker(tagName: string, attrs: ParsedAttr[]): boolean {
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

function stripHtmlBlocks(html: string, options: { excludeAbstract: boolean }): string {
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
    const selector = options.excludeAbstract
      ? "head, script, style, noscript, svg, template, nav, header, footer, aside, abstract"
      : "head, script, style, noscript, svg, template, nav, header, footer, aside";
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

  const preStripped = source
    .replace(/<!--[\s\S]*?-->/g, " ")
    .replace(/<(head|script|style|noscript|svg|template)\b[^>]*>[\s\S]*?<\/\1>/gi, " ");
  const out: string[] = [];
  let pos = 0;
  let skipTag: string | null = null;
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

    const shouldStrip =
      CHROME_BLOCK_TAGS.has(tagName) ||
      (options.excludeAbstract && isAbstractMarker(tagName, attrs));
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

export function extractBodyScopedText(html: string): string {
  const bodyHtml = stripHtmlBlocks(html, { excludeAbstract: true });
  const text = bodyHtml
    .replace(/<[^>]+>/g, " ")
    .replace(/&nbsp;/gi, " ")
    .replace(/&amp;/gi, "&")
    .replace(/&lt;/gi, "<")
    .replace(/&gt;/gi, ">")
    .replace(/&quot;/gi, "\"")
    .replace(/&#39;/gi, "'");
  return text.replace(/\s+/g, " ").trim();
}

function hasAnyMarker(text: string, markers: string[]): boolean {
  return markers.some((marker) => text.includes(marker));
}

function hasArticleSignalsInHtml(html: string): boolean {
  const lowered = String(html || "").toLowerCase();
  return (
    hasAnyMarker(lowered, METADATA_MARKERS) &&
    hasAnyMarker(lowered, BODY_MARKERS) &&
    extractBodyScopedText(html).length >= MIN_ARTICLE_BODY_TEXT_CHARS
  );
}

function hasUnambiguousPdfEmbedShell(html: string, contentType?: string): boolean {
  if (String(contentType || "").toLowerCase().includes("application/pdf")) {
    return true;
  }
  const raw = String(html || "");
  return (
    /<iframe\b[^>]*\bid=["']pdf-iframe["']/i.test(raw) ||
    /<(?:embed|iframe|object)\b[^>]*\btype=["']application\/pdf["']/i.test(raw)
  );
}

export function classifyAccessShell(
  html: string,
  options?: { hasArticleSignals?: boolean }
): "challenge" | "login" | null {
  const raw = String(html || "");
  const lowered = raw.toLowerCase();
  if (CHALLENGE_MARKERS.some((marker) => lowered.includes(marker))) {
    return "challenge";
  }
  if (PAYWALL_OR_TRIAL_MARKERS.some((marker) => lowered.includes(marker))) {
    return "login";
  }
  const nonChromeLowered = stripHtmlBlocks(raw, { excludeAbstract: false }).toLowerCase();
  if (
    LOGIN_MARKERS.some((marker) => nonChromeLowered.includes(marker)) ||
    (nonChromeLowered.includes("password") && nonChromeLowered.includes("sign in"))
  ) {
    return "login";
  }
  const hasArticleSignals = options?.hasArticleSignals ?? hasArticleSignalsInHtml(raw);
  if (
    !hasArticleSignals &&
    (LOGIN_MARKERS.some((marker) => lowered.includes(marker)) ||
      (lowered.includes("password") && lowered.includes("sign in")))
  ) {
    return "login";
  }
  return null;
}

export function isLikelyChallengeOrLoginShell(html: string): boolean {
  return classifyAccessShell(html) !== null;
}

export function isLikelyHtmlDocument(text: string): boolean {
  const lowered = String(text || "").trim().toLowerCase();
  return lowered.startsWith("<!doctype html") || lowered.startsWith("<html") || lowered.includes("<html");
}

function isPreservedScriptType(typeAttr: string | null | undefined): boolean {
  const mediaType = String(typeAttr || "").split(";")[0].trim().toLowerCase();
  return mediaType === "application/ld+json" || mediaType === "math/tex";
}

function stripInlineEventHandlersFromElement(element: Element): void {
  for (const attr of Array.from(element.attributes)) {
    if (/^on[a-z0-9_-]*$/i.test(attr.name)) {
      element.removeAttribute(attr.name);
    }
  }
}

function sanitizeHtmlWithDomParser(html: string): string {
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
    const isHiddenFlag =
      node.hasAttribute("hidden") ||
      (node.getAttribute("aria-hidden") || "").trim().toLowerCase() === "true";
    const inlineStyle = (node.getAttribute("style") || "").toLowerCase();
    if (isHiddenFlag && /(?:display\s*:\s*none|visibility\s*:\s*hidden)/i.test(inlineStyle)) {
      node.remove();
      continue;
    }
    stripInlineEventHandlersFromElement(node);
  }

  return `${hasDoctype ? "<!doctype html>\n" : ""}${root.outerHTML}`.trim();
}

function findTagEnd(html: string, start: number): number {
  let quote: string | null = null;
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

interface ParsedAttr {
  name: string;
  value: string;
  raw: string;
}

function parseTagAttributes(attrsPart: string): { attrs: ParsedAttr[]; selfClosing: boolean } {
  const attrs: ParsedAttr[] = [];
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

function getAttr(attrs: ParsedAttr[], name: string): string {
  const lower = name.toLowerCase();
  return attrs.find((attr) => attr.name.toLowerCase() === lower)?.value ?? "";
}

function hasAttr(attrs: ParsedAttr[], name: string): boolean {
  const lower = name.toLowerCase();
  return attrs.some((attr) => attr.name.toLowerCase() === lower);
}

function rebuildAttributes(attrs: ParsedAttr[], options?: { stripSrc?: boolean }): string {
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

function shouldDropByAttributes(attrs: ParsedAttr[]): boolean {
  const idAndClass = `${getAttr(attrs, "id")} ${getAttr(attrs, "class")}`.toLowerCase();
  if (EXTENSION_MARKER_SUBSTRINGS.some((marker) => idAndClass.includes(marker))) {
    return true;
  }
  const src = getAttr(attrs, "src").trim().toLowerCase();
  const href = getAttr(attrs, "href").trim().toLowerCase();
  if (src.startsWith("chrome-extension://") || href.startsWith("chrome-extension://")) {
    return true;
  }
  const isHiddenFlag =
    hasAttr(attrs, "hidden") ||
    getAttr(attrs, "aria-hidden").trim().toLowerCase() === "true";
  const inlineStyle = getAttr(attrs, "style").toLowerCase();
  return isHiddenFlag && /(?:display\s*:\s*none|visibility\s*:\s*hidden)/i.test(inlineStyle);
}

function findRawTextClose(html: string, tagName: string, start: number): { contentEnd: number; tagEnd: number } {
  const closePattern = new RegExp(`</${tagName}\\b[^>]*>`, "gi");
  closePattern.lastIndex = start;
  const match = closePattern.exec(html);
  if (!match) {
    return { contentEnd: html.length, tagEnd: html.length };
  }
  return { contentEnd: match.index, tagEnd: match.index + match[0].length };
}

function findBalancedElementClose(html: string, targetTag: string, start: number): number {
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

function sanitizeHtmlWithScanner(html: string): string {
  const out: string[] = [];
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
      const gt = findTagEnd(html, lt + 2);
      const end = gt === -1 ? html.length : gt + 1;
      out.push(html.slice(lt, end));
      pos = end;
      continue;
    }
    if (html[lt + 1] === "/") {
      const gt = findTagEnd(html, lt + 2);
      const end = gt === -1 ? html.length : gt + 1;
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
      const { contentEnd, tagEnd } = isVoid
        ? { contentEnd: gt + 1, tagEnd: gt + 1 }
        : findRawTextClose(html, "script", gt + 1);
      if (isPreservedScriptType(getAttr(attrs, "type"))) {
        const cleanedAttrs = rebuildAttributes(attrs, { stripSrc: true });
        if (isVoid) {
          out.push(`<${tagName}${cleanedAttrs}${selfClosing ? " /" : ""}>`);
        } else {
          out.push(`<${tagName}${cleanedAttrs}>${html.slice(gt + 1, contentEnd)}</script>`);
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

export function sanitizeCapturedHtml(html: string): string {
  const source = String(html || "");
  if (!source.trim()) {
    return "";
  }
  if (typeof DOMParser !== "undefined") {
    return sanitizeHtmlWithDomParser(source);
  }
  return sanitizeHtmlWithScanner(source);
}

function isLikelyStructuredArticleXml(text: string): boolean {
  const lowered = String(text || "").trim().toLowerCase();
  if (!lowered.startsWith("<") && !lowered.startsWith("<?xml")) {
    return false;
  }
  if (isLikelyHtmlDocument(lowered) || isLikelyChallengeOrLoginShell(lowered)) {
    return false;
  }
  return hasAnyMarker(lowered, ARTICLE_XML_MARKERS);
}

export function buildPageCaptureResult(input: PageCaptureInput): PageCaptureResult {
  const html = String(input.html || "");
  const sanitizedHtml = sanitizeCapturedHtml(html);
  const lowered = sanitizedHtml.toLowerCase();
  const rawLowered = html.toLowerCase();
  const hasMetadataSignals = hasAnyMarker(lowered, METADATA_MARKERS);
  const hasBodyMarkerSignals = hasAnyMarker(lowered, BODY_MARKERS);
  const hasSufficientBodyText = extractBodyScopedText(sanitizedHtml).length >= MIN_ARTICLE_BODY_TEXT_CHARS;
  const hasBodySignals = hasBodyMarkerSignals && hasSufficientBodyText;
  const hasArticleSignals = hasMetadataSignals && hasBodySignals;

  const accessShell = classifyAccessShell(`${input.title}\n${html}`, { hasArticleSignals });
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
    const failureMessage = normalizedUrl.includes("arxiv.org/abs/")
      ? "arXiv abstract pages do not contain the full text. Open the /html/ page instead, then retry capture."
      : "Abstract or landing-only article pages do not contain the full text. Open the full-text or PDF view in this browser session, or upload the PDF/XML/EPUB.";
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
  const isPdfEmbedShell =
    hasUnambiguousPdfEmbedShell(html, input.contentType) ||
    ((hasPdfEmbedShellSignals || hasPdfDownloadOnlySignals) && !hasArticleSignals);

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

export async function downloadEpubArtifact(artifactUrl: string): Promise<EpubDownloadResult> {
  const result = await downloadBinaryArtifact(artifactUrl, {
    accept: "application/epub+zip,application/octet-stream,*/*;q=0.8",
    artifactLabel: "EPUB",
    payloadName: "paper.epub",
    validate: looksLikeEpubBytes,
  });
  return result as EpubDownloadResult;
}

export async function downloadPdfArtifact(artifactUrl: string): Promise<PdfDownloadResult> {
  return downloadPdfArtifactFromUrl(artifactUrl, new Set(), 0);
}

export async function downloadCurrentPagePdfArtifact(input: PdfCandidateInput): Promise<PdfDownloadResult> {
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

export function inferCurrentPagePdfCandidateUrls(input: PdfCandidateInput): string[] {
  const pageUrl = String(input.pageUrl || "").trim();
  const html = String(input.html || "");
  const candidates: string[] = [];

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

function inferIeeePdfUrls(pageUrl: string, html: string): string[] {
  const candidates: string[] = [];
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
  const metaPdf = matchMetaContent(html, ["citation_pdf_url"]);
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

function buildIeeeStampPdfUrl(arnumber: string): string {
  return `https://ieeexplore.ieee.org/stampPDF/getPDF.jsp?tp=&arnumber=${encodeURIComponent(arnumber)}&ref=`;
}

function inferScienceDirectPdfUrl(pageUrl: string): string {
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

function inferCnkiPdfUrls(pageUrl: string, html: string): string[] {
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
    "a[href*=\"pdf\"]",
    "a[href*=\"Pdf\"]"
  ]);
}

function extractPdfUrlsFromHtml(pageUrl: string, html: string): string[] {
  const urls: string[] = [];
  const metaPdf = matchMetaContent(html, ["citation_pdf_url"]);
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
    "a[data-test=\"pdf-link\"]",
    "a[href*=\"/pdfft\"]",
    "a[href*=\"stampPDF\"]",
    "a[href*=\"stamp.jsp\"]",
    "a[href*=\"/pdf\"]",
    "a[href*=\".pdf\"]"
  ])) {
    pushUniqueCandidate(urls, candidate);
  }
  return urls.filter((url) => looksLikePdfCandidateUrl(url));
}

function extractUrlsBySelectors(pageUrl: string, html: string, selectors: string[]): string[] {
  if (typeof DOMParser === "undefined") {
    return extractHrefCandidatesWithRegex(pageUrl, html);
  }
  const document = new DOMParser().parseFromString(html, "text/html");
  const urls: string[] = [];
  for (const selector of selectors) {
    document.querySelectorAll(selector).forEach((node) => {
      const value =
        node.getAttribute("href") ||
        node.getAttribute("src") ||
        node.getAttribute("data") ||
        node.getAttribute("data-href") ||
        node.getAttribute("data-url") ||
        node.getAttribute("data-pdf-url") ||
        "";
      const normalized = normalizeCandidateUrl(value, pageUrl);
      if (normalized) {
        pushUniqueCandidate(urls, normalized);
      }
    });
  }
  return urls;
}

function extractHrefCandidatesWithRegex(pageUrl: string, html: string): string[] {
  const urls: string[] = [];
  const pattern = /(?:href|data-href|data-url|data-pdf-url)=["']([^"']+)["']/gi;
  let match: RegExpExecArray | null;
  while ((match = pattern.exec(html)) !== null) {
    const normalized = normalizeCandidateUrl(match[1], pageUrl);
    if (normalized) {
      pushUniqueCandidate(urls, normalized);
    }
  }
  return urls;
}

function normalizeCandidateUrl(value: string, pageUrl: string): string {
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

function looksLikePdfCandidateUrl(url: string): boolean {
  const lowered = String(url || "").toLowerCase();
  return lowered.includes("/pdfft") || lowered.includes("stamppdf") || lowered.includes("stamp.jsp") || lowered.includes("/pdf") || lowered.includes(".pdf");
}

async function downloadPdfArtifactFromUrl(
  artifactUrl: string,
  visited: Set<string>,
  depth: number
): Promise<PdfDownloadResult> {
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

function inferPdfCandidateUrlsFromGatewayHtml(pageUrl: string, html: string): string[] {
  const candidates: string[] = [];
  for (const candidate of inferIeeePdfUrls(pageUrl, html)) {
    pushUniqueCandidate(candidates, candidate);
  }
  for (const candidate of extractPdfUrlsFromHtml(pageUrl, html)) {
    pushUniqueCandidate(candidates, candidate);
  }
  return candidates;
}

function bytesToText(bytes: Uint8Array): string {
  return new TextDecoder().decode(bytes.subarray(0, Math.min(bytes.length, 262144)));
}

async function downloadBinaryArtifact(
  artifactUrl: string,
  options: {
    accept: string;
    artifactLabel: string;
    payloadName: "paper.epub" | "paper.pdf";
    validate: (bytes: Uint8Array) => boolean;
  }
): Promise<EpubDownloadResult | PdfDownloadResult> {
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
    const looksLikeHtmlShell =
      textHead.includes("<!doctype html") ||
      textHead.includes("<html") ||
      textHead.includes("bm-verify") ||
      textHead.includes("just a moment") ||
      textHead.includes("akamai");
    return {
      ok: false,
      failureCode: "artifact_download_missing",
      failureMessage: looksLikeHtmlShell
        ? `Browser page context downloaded a challenge/HTML shell instead of a valid ${options.artifactLabel} artifact.`
        : `Browser page context downloaded a response that was not a valid ${options.artifactLabel} artifact.`
    };
  }

  return {
    ok: true,
    payloadBase64: arrayBufferToBase64(buffer),
    payloadName: options.payloadName,
    sourceUrl: artifactUrl
  };
}

function looksLikePdfBytes(bytes: Uint8Array): boolean {
  if (bytes.length < 5) {
    return false;
  }
  return bytes[0] === 0x25 && bytes[1] === 0x50 && bytes[2] === 0x44 && bytes[3] === 0x46 && bytes[4] === 0x2d;
}

export function looksLikeEpubBytes(bytes: Uint8Array): boolean {
  if (bytes.length < 4) {
    return false;
  }
  // EPUB is a ZIP package (local file header magic PK\x03\x04).
  if (!(bytes[0] === 0x50 && bytes[1] === 0x4b && bytes[2] === 0x03 && bytes[3] === 0x04)) {
    return false;
  }
  const textHead = bytesToText(bytes).toLowerCase();
  if (
    textHead.includes("<!doctype html") ||
    textHead.includes("<html") ||
    textHead.includes("bm-verify") ||
    textHead.includes("just a moment")
  ) {
    return false;
  }
  return true;
}

export async function fetchXmlArtifact(candidateUrls: string[]): Promise<XmlFetchResult> {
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

export async function fetchHtmlArtifact(candidateUrls: string[]): Promise<HtmlFetchResult> {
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

function arrayBufferToBase64(buffer: ArrayBuffer): string {
  const bytes = new Uint8Array(buffer);
  let binary = "";
  const chunkSize = 0x8000;
  for (let index = 0; index < bytes.length; index += chunkSize) {
    const chunk = bytes.subarray(index, index + chunkSize);
    binary += String.fromCharCode(...chunk);
  }
  return btoa(binary);
}
