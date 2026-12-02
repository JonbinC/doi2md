import { detectPaperInput } from "./lib/detect";
import { buildPageCaptureResult, downloadCurrentPagePdfArtifact, downloadEpubArtifact, downloadPdfArtifact, extractXmlCandidateUrls, fetchHtmlArtifact, fetchXmlArtifact } from "./lib/page-capture";
import { shouldAcceptMdteroAuthMessage } from "./lib/auth-bridge";

const EXTENSION_OVERLAY_MARKERS = [
  "glarity",
  "tp-extension",
  "tcb-extension",
  "crx-",
  "shadowll"
];

function isExtensionOverlayElement(element: Element): boolean {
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

function isPreservedScriptNode(element: Element): boolean {
  if (element.tagName.toLowerCase() !== "script") {
    return true;
  }
  const mediaType = (element.getAttribute("type") || "").split(";")[0].trim().toLowerCase();
  return mediaType === "math/tex" || mediaType === "application/ld+json";
}

function shadowRootLooksUnsafe(shadowRoot: ShadowRoot): boolean {
  for (const child of Array.from(shadowRoot.querySelectorAll("*"))) {
    if (isExtensionOverlayElement(child)) {
      return true;
    }
  }
  return false;
}

function mapCloneImagesToSource(
  sourceRoot: Element,
  cloneRoot: Element,
  imageMap: WeakMap<Element, HTMLImageElement>
): void {
  if (sourceRoot.tagName.toLowerCase() === "img" && cloneRoot.tagName.toLowerCase() === "img") {
    imageMap.set(cloneRoot, sourceRoot as HTMLImageElement);
  }
  const sourceImages = Array.from(sourceRoot.querySelectorAll("img"));
  const cloneImages = Array.from(cloneRoot.querySelectorAll("img"));
  const count = Math.min(sourceImages.length, cloneImages.length);
  for (let i = 0; i < count; i += 1) {
    imageMap.set(cloneImages[i], sourceImages[i]);
  }
}

function cloneShadowFragment(
  shadowRoot: ShadowRoot,
  targetDoc: Document,
  imageMap?: WeakMap<Element, HTMLImageElement>
): DocumentFragment {
  const fragment = targetDoc.createDocumentFragment();
  for (const child of Array.from(shadowRoot.childNodes)) {
    if (child.nodeType === Node.ELEMENT_NODE) {
      const el = child as Element;
      const tag = el.tagName.toLowerCase();
      if (tag === "style" || tag === "link" || !isPreservedScriptNode(el) || isExtensionOverlayElement(el)) {
        continue;
      }
    }
    const imported = targetDoc.importNode(child, true);
    if (child.nodeType === Node.ELEMENT_NODE && imported.nodeType === Node.ELEMENT_NODE && imageMap) {
      mapCloneImagesToSource(child as Element, imported as Element, imageMap);
    }
    fragment.appendChild(imported);
  }
  return fragment;
}

function flattenShadowTrees(
  liveRoot: Element,
  cloneRoot: Element,
  imageMap?: WeakMap<Element, HTMLImageElement>
): void {
  const liveChildren = Array.from(liveRoot.children);
  const cloneChildren = Array.from(cloneRoot.children);
  const count = Math.min(liveChildren.length, cloneChildren.length);
  for (let i = 0; i < count; i += 1) {
    flattenShadowTrees(liveChildren[i], cloneChildren[i], imageMap);
  }

  const shadowRoot = (liveRoot as Element & { shadowRoot?: ShadowRoot | null }).shadowRoot;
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
        const attr = (node as Element).getAttribute("slot");
        return slotName ? attr === slotName : !attr;
      });
      const replacement = (cloneRoot.ownerDocument || document).createDocumentFragment();
      for (const node of assigned) {
        replacement.appendChild(node);
      }
      if (replacement.hasChildNodes()) {
        slot.replaceWith(replacement);
      } else {
        // Keep default slot fallback content if any, unwrapped.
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

interface TfViewerTableEntry {
  id?: string;
  html: string;
}

function collectTfViewerTables(value: unknown, entries: TfViewerTableEntry[], keyHint?: string, depth = 0): void {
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
    const record = value as Record<string, unknown>;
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

function readTfViewerDataFromPage(doc: Document): unknown {
  const win = window as unknown as { tandf?: { tfviewerdata?: unknown } };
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
      // Ignore non-JSON script literals.
    }
  }
  return null;
}

function injectTfViewerTables(clone: Element, doc: Document): void {
  const tfData = readTfViewerDataFromPage(doc);
  if (!tfData) {
    return;
  }
  const entries: TfViewerTableEntry[] = [];
  collectTfViewerTables(tfData, entries);
  if (entries.length === 0) {
    return;
  }

  const parser = new DOMParser();
  const seenTables = new Set<string>();
  const unplaced: Element[] = [];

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
      const imported = (clone.ownerDocument || doc).importNode(table, true) as Element;
      let placed = false;
      if (entry.id) {
        const safeId = entry.id.replace(/["\\]/g, "\\$&");
        const target =
          clone.querySelector(`[id="${safeId}"]`) ||
          clone.querySelector(`[data-table-id="${safeId}"]`) ||
          clone.querySelector(`[data-id="${safeId}"]`);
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
    const container =
      clone.querySelector("article, main, .hlFld-Fulltext, .article-body, .article__body, body") ||
      clone;
    const section = (clone.ownerDocument || doc).createElement("section");
    section.setAttribute("data-mdtero-tfviewerdata", "true");
    for (const table of unplaced) {
      section.appendChild(table);
    }
    container.appendChild(section);
  }
}

function stripFormsAndExtensionOverlays(clone: Element): void {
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
      if (
        tag === "form" &&
        !node.querySelector("article, main, .c-article-body, .article__body, .article-body, .hlFld-Fulltext, .ltx_document")
      ) {
        node.remove();
        continue;
      }
    }
    if (isExtensionOverlayElement(node)) {
      node.remove();
    }
  }
}

function promoteLazyImages(clone: Element): void {
  for (const el of Array.from(clone.querySelectorAll("img, source"))) {
    const currentSrc = (el.getAttribute("src") || "").trim();
    const isTinyGifSpacer =
      currentSrc.toLowerCase().startsWith("data:image/gif") && currentSrc.length < 512;
    if (!currentSrc || isTinyGifSpacer || currentSrc === "about:blank") {
      const lazy = (el.getAttribute("data-src") || el.getAttribute("data-original") || "").trim();
      if (lazy) {
        el.setAttribute("src", lazy);
      }
    }
  }
}

function resolveRelativeUrls(clone: Element, baseUri: string): void {
  for (const el of Array.from(clone.querySelectorAll("[src], [href]"))) {
    for (const attr of ["src", "href"] as const) {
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
        // Leave unparseable URL untouched for downstream sanitizer.
      }
    }
  }
}

const ARTICLE_FIGURE_CONTAINER_SELECTORS = [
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
const ARTICLE_FIGURE_IMAGE_SELECTOR = ARTICLE_FIGURE_CONTAINER_SELECTORS.map(
  (selector) => `${selector} img`
).join(", ");
const MAX_INLINE_FIGURE_EDGE_PX = 1800;
const PNG_TO_JPEG_FALLBACK_THRESHOLD = 400_000;
const MAX_INLINE_FIGURE_BYTES = Math.floor(1.2 * 1024 * 1024);
const MAX_TOTAL_INLINE_FIGURES_BYTES = 8 * 1024 * 1024;
const INLINE_IMAGE_DATA_URL_RE =
  /^data:image\/(?:png|jpeg|jpg|webp|gif|svg\+xml);base64,[A-Za-z0-9+/=\s]+$/i;

function inlineLoadedArticleFigures(
  sourceDoc: Document,
  clonedRoot: Element,
  liveImageMap?: WeakMap<Element, HTMLImageElement>
): void {
  if (typeof sourceDoc.createElement !== "function") {
    return;
  }
  const clonedImages = Array.from(clonedRoot.querySelectorAll(ARTICLE_FIGURE_IMAGE_SELECTOR));
  if (clonedImages.length === 0) {
    return;
  }
  const fallbackSourceImages = liveImageMap
    ? []
    : Array.from(sourceDoc.querySelectorAll(ARTICLE_FIGURE_IMAGE_SELECTOR));
  let fallbackIndex = 0;
  let totalInlinedBytes = 0;

  for (const clonedImg of clonedImages) {
    const liveImg =
      liveImageMap?.get(clonedImg) ??
      (fallbackIndex < fallbackSourceImages.length
        ? (fallbackSourceImages[fallbackIndex++] as HTMLImageElement)
        : null);
    if (!liveImg) {
      continue;
    }

    const clonedSrc = (clonedImg.getAttribute("src") || "").trim().toLowerCase();
    const liveSrc = (liveImg.currentSrc || liveImg.getAttribute("src") || "").trim().toLowerCase();
    if (
      !clonedSrc ||
      clonedSrc.startsWith("data:") ||
      clonedSrc.startsWith("chrome-extension:") ||
      liveSrc.startsWith("data:") ||
      liveSrc.startsWith("chrome-extension:")
    ) {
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

    // Create a fresh canvas per image so a cross-origin tainted figure never
    // taints subsequent same-origin figures.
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
      if (
        dataUrl.length > MAX_INLINE_FIGURE_BYTES ||
        totalInlinedBytes + dataUrl.length > MAX_TOTAL_INLINE_FIGURES_BYTES
      ) {
        continue;
      }
      clonedImg.setAttribute("src", dataUrl);
      totalInlinedBytes += dataUrl.length;
    } catch {
      // Cross-origin tainted or unreadable canvas; preserve resolved remote src URL.
    }
  }
}

function captureNormalizedDomHtml(doc: Document = document): string {
  const root = doc.documentElement;
  if (!root) {
    return "";
  }
  const clone = root.cloneNode(true) as Element;
  const imageMap = new WeakMap<Element, HTMLImageElement>();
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
    downloadEpubArtifact(String(message.artifactUrl || ""))
      .then((download) => sendResponse({ ok: true, download }))
      .catch((error: Error) =>
        sendResponse({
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
    downloadPdfArtifact(String(message.artifactUrl || ""))
      .then((download) => sendResponse({ ok: true, download }))
      .catch((error: Error) =>
        sendResponse({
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
    })
      .then((download) => sendResponse({ ok: true, download }))
      .catch((error: Error) =>
        sendResponse({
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
    fetchXmlArtifact(candidates)
      .then((xml) => sendResponse({ ok: true, xml }))
      .catch((error: Error) =>
        sendResponse({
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
    const candidates = Array.isArray(message.candidateUrls)
      ? message.candidateUrls.map((item) => String(item || "")).filter(Boolean)
      : [];
    fetchHtmlArtifact(candidates)
      .then((html) => sendResponse({ ok: true, html }))
      .catch((error: Error) =>
        sendResponse({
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
      pageUrl: window.location.href,
    });
    if (xmlCandidates.length === 0) {
      sendResponse({
        ok: true,
        capture
      });
      return false;
    }
    fetchXmlArtifact(xmlCandidates)
      .then((xml) =>
        sendResponse({
          ok: true,
          capture,
          xml
        })
      )
      .catch(() =>
        sendResponse({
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

// Listen for token updates from the web app
window.addEventListener("message", (event) => {
  if (event.source !== window) return;
  if (
    !shouldAcceptMdteroAuthMessage({
      currentOrigin: window.location.origin,
      eventOrigin: event.origin,
      data: event.data
    })
  ) {
    return;
  }

  chrome.runtime.sendMessage({
    type: "mdtero.auth.save_token",
    token: event.data.token,
    email: event.data.email
  }).catch(() => {
    // Ignore errors if background script isn't ready
  });
});
