var __defProp = Object.defineProperty;
var __getOwnPropNames = Object.getOwnPropertyNames;
var __esm = (fn, res) => function __init() {
  return fn && (res = (0, fn[__getOwnPropNames(fn)[0]])(fn = 0)), res;
};
var __export = (target, all) => {
  for (var name in all)
    __defProp(target, name, { get: all[name], enumerable: true });
};

// src/lib/native-bridge.empty.ts
var native_bridge_empty_exports = {};
__export(native_bridge_empty_exports, {
  HOST_BRIDGE_NAME: () => HOST_BRIDGE_NAME,
  completeHostBridgeJob: () => completeHostBridgeJob,
  dequeueHostBridgeJobs: () => dequeueHostBridgeJobs,
  isHostBridgeAvailable: () => isHostBridgeAvailable,
  pingHostBridge: () => pingHostBridge,
  sendHostBridgeMessage: () => sendHostBridgeMessage
});
function isHostBridgeAvailable() {
  return false;
}
async function sendHostBridgeMessage(_message) {
  throw new Error("Host bridge is disabled in this build.");
}
async function pingHostBridge() {
  throw new Error("Host bridge is disabled in this build.");
}
async function dequeueHostBridgeJobs(_limit = 1) {
  return [];
}
async function completeHostBridgeJob(_params) {
  throw new Error("Host bridge is disabled in this build.");
}
var HOST_BRIDGE_NAME;
var init_native_bridge_empty = __esm({
  "src/lib/native-bridge.empty.ts"() {
    HOST_BRIDGE_NAME = "";
  }
});

// src/lib/cli-handoff.ts
function shellQuote(value) {
  if (/^[A-Za-z0-9_/:.=?&%+@,;#~-]+$/.test(value)) {
    return value;
  }
  return `'${value.replace(/'/g, `'"'"'`)}'`;
}
function normalizeCliHandoffCommand(command) {
  const trimmed = String(command || "").trim();
  if (!trimmed || !/^mdtero\s+parse\b/.test(trimmed)) {
    return trimmed;
  }
  const isFileParse = /^mdtero\s+parse\s+--file\b/.test(trimmed);
  const timeout = isFileParse ? 600 : 300;
  const withoutTraceOnly = trimmed.replace(/\s+--trace(?!\S)/g, "");
  const withoutJson = withoutTraceOnly.replace(/\s+--json(?!\S)/g, "");
  const withoutTimeout = withoutJson.replace(/\s+--timeout\s+\S+/g, "").replace(/\s+--interval\s+\S+/g, "");
  const withoutWait = withoutTimeout.replace(/\s+--wait(?!\S)/g, "");
  return `${withoutWait} --wait --timeout ${timeout} --json`;
}
function buildCliParseCommand(input) {
  const normalized = String(input || "").trim();
  if (!normalized) {
    return "";
  }
  if (!/^https?:\/\//i.test(normalized) && !/^10\.\S+/i.test(normalized)) {
    return "";
  }
  return `mdtero parse ${shellQuote(normalized)} --wait --timeout 300 --json`;
}
function buildCliFileParseCommand(filename, artifactKind) {
  const normalized = String(filename || "").trim();
  const extension = inferFileExtension(normalized, artifactKind);
  const path = normalized || `paper.${extension}`;
  return `mdtero parse --file ${shellQuote(path)} --wait --timeout 600 --json`;
}
function inferFileExtension(filename, artifactKind) {
  const normalized = String(filename || "").trim().toLowerCase();
  if (normalized.endsWith(".epub") || artifactKind === "epub") {
    return "epub";
  }
  if (normalized.endsWith(".html") || normalized.endsWith(".htm") || artifactKind === "html") {
    return "html";
  }
  if (normalized.endsWith(".xml") || artifactKind === "xml") {
    return "xml";
  }
  return "pdf";
}

// src/lib/redact.ts
var SENSITIVE_QUERY_KEYS = "(?:api[_-]?key|access[_-]?token|security-token|x-oss-security-token|signature|x-amz-signature|x-amz-credential|ossaccesskeyid|expires|token)";
function redactSensitiveText(value) {
  const text = String(value ?? "");
  if (!text) {
    return "";
  }
  return text.replace(/\b(Bearer|ApiKey)\s+[A-Za-z0-9._~+/=-]+/gi, "$1 [redacted]").replace(/\b(mdtero|mdt)_(secret|live|test|key)_[A-Za-z0-9_-]+/gi, "[redacted-key]").replace(
    new RegExp(`([?&]${SENSITIVE_QUERY_KEYS}=)[^&#\\s"'<>]+`, "gi"),
    "$1[redacted]"
  ).replace(
    new RegExp(`\\b(${SENSITIVE_QUERY_KEYS})(\\s*[:=]\\s*)['"]?[^\\s&'",;]+`, "gi"),
    "$1$2[redacted]"
  ).replace(/https?:\/\/[^\s"'<>]*aliyuncs\.com[^\s"'<>]*/gi, "[redacted-url]").replace(/https?:\/\/[^\s"'<>]*oss-cn-[^\s"'<>]*/gi, "[redacted-url]");
}

// src/lib/api.ts
var MdteroApiError = class extends Error {
  constructor(message, params) {
    super(message);
    this.name = "MdteroApiError";
    this.status = params.status;
    this.reasonCode = params.reasonCode;
    this.actionHint = params.actionHint;
    this.nextCommands = params.nextCommands ?? [];
  }
};
function buildFulltextUploadBody(params) {
  const body = new FormData();
  body.set("paper_file", params.file, params.filename);
  if (params.sourceDoi) {
    body.set("source_doi", params.sourceDoi);
  }
  if (params.sourceInput) {
    body.set("source_input", params.sourceInput);
  }
  if (params.sourceUrl) {
    body.set("source_url", params.sourceUrl);
  }
  if (params.artifactKind) {
    body.set("artifact_kind", params.artifactKind);
  }
  return body;
}
function fallbackArtifactFilename(artifact, preferredFilename) {
  if (preferredFilename && preferredFilename.trim()) {
    return preferredFilename.trim();
  }
  if (artifact === "paper_bundle") return "paper_bundle.zip";
  if (artifact === "paper_md") return "paper.md";
  if (artifact === "paper_pdf") return "paper.pdf";
  if (artifact === "paper_epub") return "paper.epub";
  if (artifact === "paper_html") return "paper.html";
  if (artifact === "paper_xml") return "paper.xml";
  if (artifact === "translated_md") return "translated.md";
  return `${artifact}.bin`;
}
async function readErrorDetail(response) {
  const payload = await response.clone().json().catch(() => null);
  return describeErrorPayload(payload);
}
function describeErrorPayload(payload) {
  if (!payload || typeof payload !== "object") {
    return { message: "", nextCommands: [] };
  }
  const detail = payload.detail;
  if (typeof detail === "string" && detail.trim()) {
    return { message: redactSensitiveText(detail.trim()), nextCommands: [] };
  }
  if (!detail || typeof detail !== "object") {
    return { message: "", nextCommands: [] };
  }
  const parts = [];
  const record = detail;
  const message = firstString(record.error_message, record.message, record.detail);
  const reasonCode = firstString(record.reason_code, record.error_code);
  const actionHint = firstString(record.action_hint);
  const nextCommands = nextCommandsFromErrorDetail(record.next_commands);
  if (message) parts.push(message);
  if (reasonCode) parts.push(`Reason: ${reasonCode}`);
  if (actionHint) parts.push(`Next: ${actionHint}`);
  if (nextCommands.length === 1) {
    parts.push(`Command: ${nextCommands[0]}`);
  } else if (nextCommands.length > 1) {
    parts.push(`Commands: ${nextCommands.map((command, index) => `${index + 1}. ${command}`).join(" ")}`);
  }
  return {
    message: redactSensitiveText(parts.join(" ")),
    reasonCode: reasonCode || void 0,
    actionHint: actionHint ? redactSensitiveText(actionHint) : void 0,
    nextCommands
  };
}
function nextCommandsFromErrorDetail(value) {
  if (!Array.isArray(value)) {
    return [];
  }
  const commands = value.map((command) => normalizeCliHandoffCommand(String(command || "").trim())).filter((command) => command.length > 0);
  return Array.from(new Set(commands));
}
function firstString(...values) {
  for (const value of values) {
    if (typeof value === "string" && value.trim()) {
      return value.trim();
    }
  }
  return "";
}
function authorizationHeader(token) {
  const value = String(token || "").trim();
  if (!value) {
    return null;
  }
  const looksLikeJwt = value.split(".").length === 3 && !value.includes(" ");
  return looksLikeJwt ? `Bearer ${value}` : `ApiKey ${value}`;
}
function createApiClient(getSettings) {
  async function requireSignedInSettings() {
    const settings = await getSettings();
    if (!settings.token) {
      throw new Error("Sign in required before parsing or translating.");
    }
    return settings;
  }
  function getRuntimeVersion() {
    const runtimeVersion = globalThis.chrome?.runtime?.getManifest?.().version;
    return runtimeVersion ? `extension-${runtimeVersion}` : "extension-dev";
  }
  async function request(path, init, options) {
    const settings = options?.requireAuth ? await requireSignedInSettings() : await getSettings();
    const headers = new Headers(init?.headers ?? {});
    if (!(init?.body instanceof FormData) && !headers.has("Content-Type")) {
      headers.set("Content-Type", "application/json");
    }
    const auth = authorizationHeader(settings.token);
    if (auth) {
      headers.set("Authorization", auth);
    }
    headers.set("X-Client-Channel", "extension");
    headers.set("X-Client-Version", getRuntimeVersion());
    const response = await fetch(`${settings.apiBaseUrl}${path}`, {
      ...init,
      headers
    });
    if (response.status === 304) {
      return response;
    }
    if (!response.ok) {
      const detail = await readErrorDetail(response);
      throw new MdteroApiError(detail.message || `API request failed: ${response.status}`, {
        status: response.status,
        reasonCode: detail.reasonCode,
        actionHint: detail.actionHint,
        nextCommands: detail.nextCommands
      });
    }
    return response;
  }
  function extractFilename(contentDisposition, fallback) {
    const match = contentDisposition?.match(/filename="([^"]+)"/i);
    return match?.[1] ?? fallback;
  }
  return {
    getUsage() {
      return request("/me/usage", void 0, { requireAuth: true }).then((response) => response.json());
    },
    getClientConfig() {
      return request("/client-config").then((response) => response.json());
    },
    getMyTasks() {
      return request("/me/tasks", void 0, { requireAuth: true }).then((response) => response.json());
    },
    createParseTask(payload) {
      return request("/api/v1/tasks/parse", {
        method: "POST",
        body: JSON.stringify(payload)
      }, { requireAuth: true }).then((response) => response.json());
    },
    createUploadedParseTask(payload) {
      const upload = payload.paperFile ?? payload.xmlFile;
      if (!upload) {
        throw new Error("No file was provided for upload.");
      }
      const body = buildFulltextUploadBody({
        file: upload,
        filename: payload.filename ?? "paper.fulltext",
        sourceDoi: payload.sourceDoi,
        sourceInput: payload.sourceInput,
        sourceUrl: payload.sourceUrl,
        artifactKind: payload.artifactKind
      });
      return request("/api/v1/tasks/upload", {
        method: "POST",
        body
      }, { requireAuth: true }).then((response) => response.json());
    },
    createRawUploadTask(payload) {
      const body = buildFulltextUploadBody({
        file: payload.rawFile,
        filename: payload.filename ?? "paper.fulltext",
        sourceDoi: payload.sourceDoi,
        sourceInput: payload.sourceInput,
        sourceUrl: payload.sourceUrl,
        artifactKind: payload.artifactKind
      });
      return request("/api/v1/tasks/upload", {
        method: "POST",
        body
      }, { requireAuth: true }).then((response) => response.json());
    },
    createTranslateTask(payload) {
      return request("/api/v1/tasks/translate", {
        method: "POST",
        body: JSON.stringify(payload)
      }, { requireAuth: true }).then((response) => response.json());
    },
    getTask(taskId, options) {
      const headers = new Headers();
      if (options?.etag) {
        headers.set("If-None-Match", options.etag);
      }
      return request(`/api/v1/tasks/${taskId}`, { headers }, { requireAuth: true }).then(async (response) => {
        const etag = response.headers.get("ETag");
        if (response.status === 304) {
          return { notModified: true, etag };
        }
        return {
          notModified: false,
          result: await response.json(),
          etag
        };
      });
    },
    downloadArtifact(taskId, artifact, preferredFilename) {
      return request(`/api/v1/tasks/${taskId}/download/${artifact}`, void 0, { requireAuth: true }).then(async (response) => ({
        blob: await response.blob(),
        filename: extractFilename(
          response.headers.get("Content-Disposition"),
          fallbackArtifactFilename(artifact, preferredFilename)
        ),
        mediaType: response.headers.get("Content-Type") ?? "application/octet-stream"
      }));
    }
  };
}
function createRouterSSOTClient(getSettings) {
  async function requireSignedInSettings() {
    const settings = await getSettings();
    if (!settings.token) {
      throw new Error("Sign in required before fetching route plan.");
    }
    return settings;
  }
  function getRuntimeVersion() {
    const runtimeVersion = globalThis.chrome?.runtime?.getManifest?.().version;
    return runtimeVersion ? `extension-${runtimeVersion}` : "extension-dev";
  }
  async function request(path, init) {
    const settings = await requireSignedInSettings();
    const headers = new Headers(init?.headers ?? {});
    if (!(init?.body instanceof FormData) && !headers.has("Content-Type")) {
      headers.set("Content-Type", "application/json");
    }
    const auth = authorizationHeader(settings.token);
    if (auth) {
      headers.set("Authorization", auth);
    }
    headers.set("X-Client-Channel", "extension");
    headers.set("X-Client-Version", getRuntimeVersion());
    const response = await fetch(`${settings.apiBaseUrl}${path}`, {
      ...init,
      headers
    });
    if (response.status === 404 && (path === "/api/v1/route" || path === "/api/v1/extension/route")) {
      const routeInput = init?.body && routeInputFromBody(init.body) || "<doi-or-url>";
      return new Response(JSON.stringify({
        input_kind: "unknown",
        input_value: routeInput,
        top_connector: "server_parse",
        route_kind: "server",
        acquisition_mode: "server_parse",
        requires_browser_capture: false,
        allows_current_tab: false,
        action_sequence: ["server_parse"],
        acceptance_rules: {},
        fail_closed: true,
        matched_connectors: ["server_parse"],
        requires_raw_upload: false,
        action_hint: "The backend route planner is not available; submit the DOI or URL directly to /api/v1/tasks/parse.",
        server_entrypoint: "/api/v1/tasks/parse",
        upload_entrypoint: "/api/v1/tasks/upload",
        client_command: normalizeCliHandoffCommand(`mdtero parse ${shellQuoteRouteInput(routeInput)}`),
        route_planner_fallback: true
      }), {
        status: 200,
        headers: { "Content-Type": "application/json" }
      });
    }
    if (!response.ok) {
      const detail = await readErrorDetail(response);
      throw new MdteroApiError(detail.message || `API request failed: ${response.status}`, {
        status: response.status,
        reasonCode: detail.reasonCode,
        actionHint: detail.actionHint,
        nextCommands: detail.nextCommands
      });
    }
    return response;
  }
  return {
    /**
     * Fetch canonical route plan from backend SSOT.
     * Extension should use this instead of local routing rules.
     */
    fetchRoutePlan(payload) {
      return request("/api/v1/extension/route", {
        method: "POST",
        body: JSON.stringify(payload)
      }).then((response) => response.json());
    }
  };
}
function routeInputFromBody(body) {
  if (typeof body !== "string") {
    return "";
  }
  try {
    const payload = JSON.parse(body);
    return typeof payload.input === "string" ? payload.input.trim() : "";
  } catch {
    return "";
  }
}
function shellQuoteRouteInput(value) {
  const normalized = String(value || "").trim();
  if (!normalized) {
    return "<doi-or-url>";
  }
  if (/^[A-Za-z0-9_/:.=?&%+@,;#~-]+$/.test(normalized)) {
    return normalized;
  }
  return `'${normalized.replace(/'/g, `'"'"'`)}'`;
}

// src/lib/features.ts
var NATIVE_MESSAGING_ENABLED = false;

// src/lib/file-upload.ts
async function runBrowserFileParseRequest(client2, message) {
  const filename = String(message.filename || "").trim() || "paper.bin";
  return client2.createUploadedParseTask({
    paperFile: message.file,
    filename,
    sourceInput: filename,
    artifactKind: message.artifactKind
  });
}

// src/lib/page-capture.ts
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
var ARTICLE_XML_MARKERS = [
  "<article",
  "<body",
  "<sec",
  "<jats:",
  "full-text-retrieval-response",
  "originaltext"
];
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

// src/lib/tab-messaging.ts
async function sendTabMessageWithInjection(tabId, message) {
  try {
    return await chrome.tabs.sendMessage(tabId, message);
  } catch (firstError) {
    if (!canInjectContentScript(firstError)) {
      throw firstError;
    }
    await chrome.scripting.executeScript({
      target: { tabId },
      files: [getContentScriptFile()]
    });
    return chrome.tabs.sendMessage(tabId, message);
  }
}
function getContentScriptFile() {
  const scripts = chrome.runtime.getManifest?.().content_scripts || [];
  for (const script of scripts) {
    const firstFile = script.js?.[0];
    if (firstFile && firstFile.includes("content.js")) {
      return firstFile;
    }
  }
  return "content.js";
}
function canInjectContentScript(error) {
  const message = error instanceof Error ? error.message : String(error || "");
  return /receiving end does not exist/i.test(message) || /could not establish connection/i.test(message) || /no tab with id/i.test(message);
}

// src/lib/action-executor.ts
async function executeAction(action, context, routePlan) {
  switch (action) {
    case "capture_current_tab_html":
      return executeCaptureCurrentTabHtml(context);
    case "native_arxiv_parse":
      return executeNativeArxivParse(context);
    case "fetch_elsevier_xml":
      return executeFetchElsevierXml(context);
    case "fetch_structured_xml":
      return executeFetchStructuredXml(context, routePlan);
    case "fetch_remote_html":
      return executeFetchBrowserSource(context, routePlan);
    case "fetch_epub_asset":
      return executeFetchEpubAsset(context, routePlan);
    case "fetch_oa_repository":
      return executeFetchOaRepository(context, routePlan);
    case "fetch_browser_source":
      return executeFetchBrowserSource(context, routePlan);
    case "fallback_pdf_parse":
      return executeFallbackPdfParse(context, routePlan);
    default:
      return { success: false, error: `Unknown action: ${action}` };
  }
}
async function executeFetchElsevierXml(context) {
  const apiKey = String(context.elsevierApiKey || "").trim();
  if (!apiKey) {
    return {
      success: false,
      error: "Elsevier API key is not configured in the extension.",
      nextCommand: buildCliParseCommand(context.input)
    };
  }
  const identifier = inferElsevierIdentifier(context.input);
  if (!identifier) {
    return {
      success: false,
      error: "Elsevier extension XML fetch requires a DOI, PII, or ScienceDirect article URL.",
      nextCommand: buildCliParseCommand(context.input)
    };
  }
  const requestUrl = buildElsevierArticleRetrievalUrl(identifier.kind, identifier.value);
  try {
    const response = await fetch(requestUrl, {
      headers: {
        "Accept": "text/xml",
        "X-ELS-APIKey": apiKey
      }
    });
    if (!response.ok) {
      return {
        success: false,
        error: `Elsevier Article Retrieval API returned ${response.status}.`,
        nextCommand: buildCliParseCommand(context.input)
      };
    }
    const xml = (await response.text()).trim();
    if (!xml || !xml.startsWith("<") || isLikelyHtmlDocument(xml) || isLikelyChallengeOrLoginShell(xml)) {
      return {
        success: false,
        error: "Elsevier Article Retrieval API did not return structured XML.",
        nextCommand: buildCliParseCommand(context.input)
      };
    }
    return {
      success: true,
      rawArtifact: new Blob([xml], { type: "application/xml" }),
      filename: "paper.xml",
      artifactKind: "xml",
      sourceDoi: identifier.kind === "doi" ? identifier.value : void 0
    };
  } catch (error) {
    return { success: false, error: String(error), nextCommand: buildCliParseCommand(context.input) };
  }
}
async function executeNativeArxivParse(context) {
  const arxivId = inferArxivId(context.input);
  if (!arxivId) {
    return { success: false, error: "No arXiv identifier found.", nextCommand: buildCliParseCommand(context.input) };
  }
  return downloadPdfFromUrl(buildArxivPdfUrl(arxivId), context, "arxiv.pdf");
}
async function executeFallbackPdfParse(context, routePlan) {
  const candidate = pickPdfHandoffCandidate(routePlan.client_handoff_candidates || []);
  const directPdfUrl = pickPdfCandidateUrls(routePlan).find(Boolean);
  if (directPdfUrl) {
    const directResult = await downloadPdfFromUrl(directPdfUrl, context, "paper.pdf");
    if (directResult.success) {
      return directResult;
    }
  }
  if (!candidate) {
    const currentPageResult2 = await downloadCurrentPagePdfFromTab(context);
    if (currentPageResult2?.success) {
      return currentPageResult2;
    }
    return {
      success: false,
      requiresBrowserCapture: Boolean(context.tabId),
      requiresUpload: !context.tabId,
      error: routePlan.user_message || "PDF upload required. Please download and upload the PDF manually.",
      nextCommand: buildCliParseCommand(context.input)
    };
  }
  const requiresBrowser = Boolean(candidate.requires_user_rights) || candidate.transport === "browser_extension";
  if (context.tabId && candidate.artifact_url) {
    try {
      const response = await sendTabMessageWithInjection(context.tabId, {
        type: "mdtero.download_pdf.request",
        artifactUrl: candidate.artifact_url
      });
      const download = response?.download;
      if (response?.ok && download?.ok && download.payloadBase64) {
        return {
          success: true,
          rawArtifact: new Blob([base64ToBytes(download.payloadBase64)], { type: "application/pdf" }),
          filename: download.payloadName || "paper.pdf",
          artifactKind: "pdf",
          sourceDoi: inferSourceDoi(context.input)
        };
      }
    } catch {
    }
  }
  const currentPageResult = await downloadCurrentPagePdfFromTab(context);
  if (currentPageResult?.success) {
    return currentPageResult;
  }
  const sourceLabel = candidate.source || candidate.connector || "publisher PDF candidate";
  const artifactUrl = candidate.artifact_url ? ` Candidate: ${candidate.artifact_url}` : "";
  const reason = candidate.reason || routePlan.user_message || "This PDF candidate should be acquired from the user's browser session.";
  const capability = routePlan.publisher_capabilities?.access_mode ? ` Access: ${routePlan.publisher_capabilities.access_mode}.` : "";
  return {
    success: false,
    requiresBrowserCapture: requiresBrowser || Boolean(context.tabId),
    requiresUpload: !requiresBrowser && !context.tabId,
    error: `${reason} Source: ${sourceLabel}.${capability}${artifactUrl}`,
    nextCommand: buildCliParseCommand(context.input)
  };
}
async function downloadCurrentPagePdfFromTab(context) {
  if (!context.tabId) {
    return null;
  }
  try {
    const response = await sendTabMessageWithInjection(context.tabId, {
      type: "mdtero.download_current_page_pdf.request"
    });
    const download = response?.download;
    if (response?.ok && download?.ok && download.payloadBase64) {
      return {
        success: true,
        rawArtifact: new Blob([base64ToBytes(download.payloadBase64)], { type: "application/pdf" }),
        filename: download.payloadName || "paper.pdf",
        artifactKind: "pdf",
        sourceDoi: inferSourceDoi(context.input)
      };
    }
  } catch {
  }
  return null;
}
async function downloadPdfFromUrl(url, context, filename) {
  try {
    const response = await fetch(url, {
      credentials: "include",
      headers: { Accept: "application/pdf" }
    });
    if (!response.ok) {
      return { success: false, error: `PDF fetch failed: ${response.status}`, nextCommand: buildCliParseCommand(context.input) };
    }
    const buffer = await response.arrayBuffer();
    const bytes = new Uint8Array(buffer);
    if (!looksLikePdfBytes(bytes)) {
      return {
        success: false,
        error: "PDF fetch returned a non-PDF response.",
        nextCommand: buildCliParseCommand(context.input)
      };
    }
    return {
      success: true,
      rawArtifact: new Blob([bytes], { type: "application/pdf" }),
      filename,
      artifactKind: "pdf",
      sourceDoi: inferSourceDoi(context.input)
    };
  } catch (error) {
    return { success: false, error: String(error), nextCommand: buildCliParseCommand(context.input) };
  }
}
async function executeCaptureCurrentTabHtml(context) {
  if (!context.tabId) {
    return { success: false, error: "No tab ID for current tab capture" };
  }
  try {
    const response = await sendTabMessageWithInjection(context.tabId, {
      type: "mdtero.capture_current_tab.request"
    });
    if (response?.xml?.ok && response.xml.payloadText) {
      return {
        success: true,
        rawArtifact: new Blob([response.xml.payloadText], { type: "application/xml" }),
        filename: response.xml.payloadName || "paper.xml",
        artifactKind: "xml",
        sourceDoi: inferSourceDoi(context.input)
      };
    }
    const capture = response?.capture;
    if (!response?.ok) {
      return { success: false, error: "Content script unavailable. Reload the page and try again." };
    }
    if (!capture?.ok || !capture.html) {
      return {
        success: false,
        error: capture?.failureMessage || "Page capture failed",
        nextCommand: buildCliParseCommand(context.input)
      };
    }
    const sourceUrl = capture.sourceUrl || inferHttpUrl(context.tabUrl) || inferHttpUrl(context.input);
    return {
      success: true,
      rawArtifact: new Blob([capture.html], { type: "text/html" }),
      filename: capture.payloadName || "paper.html",
      artifactKind: "html",
      sourceDoi: inferSourceDoi(context.input),
      ...sourceUrl ? { sourceUrl } : {}
    };
  } catch (error) {
    return { success: false, error: String(error) };
  }
}
async function executeFetchStructuredXml(context, routePlan) {
  const candidates = routePlan.acquisition_candidates || [];
  for (const candidate of candidates) {
    if (isStructuredXmlCandidate(candidate)) {
      const candidateUrl = candidate.url;
      if (candidateUrl) {
        try {
          const result = await fetchXmlArtifact([candidateUrl]);
          if (result.ok) {
            return {
              success: true,
              rawArtifact: new Blob([result.payloadText], { type: "application/xml" }),
              filename: result.payloadName,
              artifactKind: "xml",
              sourceDoi: inferSourceDoi(context.input)
            };
          }
        } catch {
        }
      }
    }
  }
  return { success: false, error: "No structured XML source available" };
}
async function executeFetchEpubAsset(context, routePlan) {
  if (!context.tabId) {
    return {
      success: false,
      error: routePlan.user_message || "Open the article page in the current tab and retry EPUB capture.",
      nextCommand: buildCliParseCommand(context.input)
    };
  }
  const candidate = pickEpubCandidate(routePlan);
  const epubUrl = candidate?.epub_url || pickArtifactHandoffUrl(routePlan.client_handoff_candidates || [], "epub");
  if (!epubUrl) {
    return { success: false, error: "No EPUB acquisition URL available for this route." };
  }
  try {
    const response = await sendTabMessageWithInjection(context.tabId, {
      type: "mdtero.download_epub.request",
      artifactUrl: epubUrl
    });
    const download = response?.download;
    if (!response?.ok || !download?.ok || !download.payloadBase64) {
      return {
        success: false,
        error: download?.failureMessage || "Browser page context could not download the EPUB artifact.",
        nextCommand: buildCliParseCommand(context.input)
      };
    }
    return {
      success: true,
      rawArtifact: new Blob([base64ToBytes(download.payloadBase64)], { type: "application/epub+zip" }),
      filename: download.payloadName || "paper.epub",
      artifactKind: "epub",
      sourceDoi: inferSourceDoi(context.input)
    };
  } catch (error) {
    return { success: false, error: String(error) };
  }
}
async function executeFetchOaRepository(context, routePlan) {
  const oaUrl = routePlan.best_oa_url;
  if (!oaUrl) {
    return { success: false, error: "No OA repository URL available" };
  }
  try {
    const isPdf = oaUrl.toLowerCase().includes(".pdf") || oaUrl.includes("/pdf") || oaUrl.includes("download");
    if (isPdf) {
      return downloadPdfFromUrl(oaUrl, context, "paper.pdf");
    }
    const response = await fetch(oaUrl, { credentials: "include" });
    if (!response.ok) {
      return { success: false, error: `OA fetch failed: ${response.status}` };
    }
    const html = await response.text();
    const sourceUrl = response.url || oaUrl;
    return {
      success: true,
      rawArtifact: new Blob([html], { type: "text/html" }),
      filename: "paper.html",
      artifactKind: "html",
      sourceDoi: inferSourceDoi(context.input),
      ...sourceUrl ? { sourceUrl } : {}
    };
  } catch (error) {
    return { success: false, error: String(error) };
  }
}
async function executeFetchBrowserSource(context, routePlan) {
  if (!context.tabId) {
    return {
      success: false,
      requiresUpload: true,
      error: "This source requires browser capture. Open the article page and retry.",
      nextCommand: buildCliParseCommand(context.input)
    };
  }
  const htmlCandidateUrls = pickHtmlCandidateUrls(routePlan);
  if (htmlCandidateUrls.length > 0) {
    try {
      const response = await sendTabMessageWithInjection(context.tabId, {
        type: "mdtero.fetch_html.request",
        candidateUrls: htmlCandidateUrls
      });
      const html = response?.html;
      if (response?.ok && html?.ok && html.payloadText) {
        const sourceUrl = html.sourceUrl || inferHttpUrl(context.tabUrl) || inferHttpUrl(context.input);
        return {
          success: true,
          rawArtifact: new Blob([html.payloadText], { type: "text/html" }),
          filename: html.payloadName || "paper.html",
          artifactKind: "html",
          sourceDoi: inferSourceDoi(context.input),
          ...sourceUrl ? { sourceUrl } : {}
        };
      }
    } catch {
    }
  }
  return executeCaptureCurrentTabHtml(context);
}
function inferSourceDoi(input) {
  const trimmed = String(input || "").trim();
  return /^10\.\S+/i.test(trimmed) ? trimmed : void 0;
}
function inferHttpUrl(value) {
  const trimmed = String(value || "").trim();
  return /^https?:\/\//i.test(trimmed) ? trimmed : void 0;
}
function inferElsevierIdentifier(input) {
  const doi = inferSourceDoi(input);
  if (doi) {
    return { kind: "doi", value: doi };
  }
  const trimmed = String(input || "").trim();
  try {
    const parsed = new URL(trimmed);
    const piiMatch = parsed.pathname.match(/\/pii\/([^/?#]+)/i);
    if (piiMatch?.[1]) {
      return { kind: "pii", value: decodeURIComponent(piiMatch[1]) };
    }
  } catch {
  }
  if (/^S\d{14,}[A-Z0-9]*$/i.test(trimmed)) {
    return { kind: "pii", value: trimmed };
  }
  return void 0;
}
function buildElsevierArticleRetrievalUrl(kind, value) {
  const encodedValue = encodeURIComponent(value).replace(/%2F/gi, "/");
  const params = new URLSearchParams({
    httpAccept: "text/xml",
    view: "FULL"
  });
  return `https://api.elsevier.com/content/article/${kind}/${encodedValue}?${params.toString()}`;
}
function inferArxivId(input) {
  const trimmed = String(input || "").trim();
  const doiMatch = trimmed.match(/^10\.48550\/arXiv\.([^\s?#]+)$/i);
  if (doiMatch?.[1]) return doiMatch[1];
  const prefixedMatch = trimmed.match(/^arXiv:([^\s?#]+)$/i);
  if (prefixedMatch?.[1]) return prefixedMatch[1];
  try {
    const parsed = new URL(trimmed);
    if (/arxiv\.org$/i.test(parsed.hostname)) {
      const match = parsed.pathname.match(/\/(?:abs|pdf|e-print)\/(.+?)(?:\.pdf)?$/i);
      if (match?.[1]) return decodeURIComponent(match[1]);
    }
  } catch {
  }
  if (/^(?:\d{4}\.\d{4,5}(?:v\d+)?|[a-z-]+(?:\.[A-Z]{2})?\/\d{7}(?:v\d+)?)$/i.test(trimmed)) {
    return trimmed;
  }
  return void 0;
}
function buildArxivPdfUrl(arxivId) {
  return `https://arxiv.org/pdf/${arxivId.replace(/\.pdf$/i, "")}.pdf`;
}
function looksLikePdfBytes(bytes) {
  return bytes.length >= 5 && bytes[0] === 37 && bytes[1] === 80 && bytes[2] === 68 && bytes[3] === 70 && bytes[4] === 45;
}
function isStructuredXmlCandidate(candidate) {
  const format = String(candidate.format || "").trim().toLowerCase();
  const handoff = String(candidate.handoff || "").trim().toLowerCase();
  const connector = String(candidate.connector || "").trim().toLowerCase();
  if (format === "xml" || format === "jats" || format === "jats_xml" || format === "structured_xml") {
    return true;
  }
  if (handoff.includes("xml_to_markdown") || handoff.includes("xml_upload_or_native_xml_parse")) {
    return true;
  }
  return [
    "europe_pmc_fulltext_xml",
    "plos_jats_xml",
    "biorxiv_jats_xml",
    "medrxiv_jats_xml",
    "springer_openaccess_api",
    "springer_full_text_tdm"
  ].includes(connector);
}
function pickEpubCandidate(routePlan) {
  const candidates = routePlan.acquisition_candidates || [];
  const topConnector = String(routePlan.top_connector || "").trim();
  return candidates.find((candidate) => candidate.connector === topConnector && candidate.epub_url) || candidates.find((candidate) => candidate.epub_url);
}
function pickHtmlCandidateUrls(routePlan) {
  const candidates = routePlan.acquisition_candidates || [];
  const topConnector = String(routePlan.top_connector || "").trim();
  const urls = [
    ...candidates.filter((candidate) => candidate.connector === topConnector).flatMap((candidate) => [candidate.html_url, candidate.url]),
    ...candidates.flatMap((candidate) => [candidate.html_url, candidate.url]),
    ...(routePlan.client_handoff_candidates || []).filter((candidate) => candidate.artifact_kind === "html").map((candidate) => candidate.source_url)
  ];
  return Array.from(
    new Set(
      urls.map((url) => String(url || "").trim()).filter((url) => isLikelyHtmlCandidateUrl(url))
    )
  );
}
function isLikelyHtmlCandidateUrl(url) {
  if (!/^https?:\/\//i.test(url)) {
    return false;
  }
  const lower = url.toLowerCase();
  if (/\.epub(?:$|[?#])/.test(lower) || /\/epub(?:$|[?#/])/.test(lower)) {
    return false;
  }
  if (/\.pdf(?:$|[?#])/.test(lower) || /\/pdf(?:$|[?#/])/.test(lower)) {
    return false;
  }
  return true;
}
function pickPdfHandoffCandidate(candidates) {
  return candidates.find((candidate) => candidate.artifact_kind === "pdf" && candidate.capture_mode === "download_artifact");
}
function pickArtifactHandoffUrl(candidates, artifactKind) {
  return candidates.find((candidate) => candidate.artifact_kind === artifactKind && candidate.artifact_url)?.artifact_url;
}
function pickPdfCandidateUrls(routePlan) {
  const candidates = routePlan.acquisition_candidates || [];
  const topConnector = String(routePlan.top_connector || "").trim();
  const urls = [
    ...candidates.filter((candidate) => candidate.connector === topConnector).flatMap((candidate) => [candidate.pdf_url, candidate.format === "pdf" ? candidate.url : void 0]),
    ...candidates.flatMap((candidate) => [candidate.pdf_url, candidate.format === "pdf" ? candidate.url : void 0]),
    ...(routePlan.client_handoff_candidates || []).filter((candidate) => candidate.artifact_kind === "pdf" && !candidate.requires_user_rights).map((candidate) => candidate.artifact_url)
  ];
  return Array.from(new Set(urls.map((url) => String(url || "").trim()).filter((url) => /^https?:\/\//i.test(url))));
}
function base64ToBytes(payloadBase64) {
  const decoded = globalThis.atob(payloadBase64);
  const bytes = new Uint8Array(decoded.length);
  for (let index = 0; index < decoded.length; index += 1) {
    bytes[index] = decoded.charCodeAt(index);
  }
  return bytes;
}

// src/lib/ssot-route.ts
async function fetchRoutePlanFromSsot(routeClient, input, pageContext) {
  return routeClient.fetchRoutePlan({
    input,
    page_url: pageContext?.tabUrl,
    page_title: pageContext?.tabTitle
  });
}
async function executeSsotActionSequence(parseClient, routePlan, context) {
  if (shouldSubmitServerParse(routePlan)) {
    return submitServerParse(parseClient, context.input);
  }
  let lastActionError;
  let lastNextCommand;
  const missingServerElsevierKey = routePlan.action_sequence.includes("fetch_elsevier_xml") && (routePlan.missing_credentials || []).some((name) => String(name).trim().toUpperCase() === "ELSEVIER_API_KEY") && !String(context.elsevierApiKey || "").trim();
  const plannedActions = routePlan.action_sequence.flatMap(
    (action) => action === "fetch_elsevier_xml" && missingServerElsevierKey ? [action, "fetch_browser_source"] : [action]
  );
  for (const action of plannedActions) {
    const result = await executeAction(action, context, {
      top_connector: routePlan.top_connector,
      fail_closed: routePlan.fail_closed,
      user_message: routePlan.user_message,
      best_oa_url: routePlan.best_oa_url,
      acquisition_candidates: routePlan.acquisition_candidates,
      client_handoff_candidates: routePlan.client_handoff_candidates,
      publisher_capabilities: routePlan.publisher_capabilities
    });
    if (result.success) {
      if (result.rawArtifact) {
        try {
          const task = await parseClient.createRawUploadTask({
            rawFile: result.rawArtifact,
            filename: result.filename || "paper.fulltext",
            sourceDoi: result.sourceDoi,
            sourceInput: context.input,
            ...result.sourceUrl ? { sourceUrl: result.sourceUrl } : {},
            artifactKind: result.artifactKind || inferArtifactKindFromFilename(result.filename)
          });
          return { success: true, taskId: task.task_id, task };
        } catch (error) {
          if (routePlan.fail_closed) {
            return { success: false, error: String(error), nextCommand: result.nextCommand || buildCliParseCommand(context.input) };
          }
          continue;
        }
      }
      if (result.taskId) {
        return { success: true, taskId: result.taskId };
      }
      continue;
    }
    if (result.requiresBrowserCapture || result.requiresUpload) {
      return {
        success: false,
        requiresBrowserCapture: result.requiresBrowserCapture,
        requiresUpload: result.requiresUpload,
        error: result.error,
        nextCommand: result.nextCommand || buildCliParseCommand(context.input)
      };
    }
    if (action === "fetch_elsevier_xml") {
      if (missingServerElsevierKey) {
        lastActionError = result.error || lastActionError;
        lastNextCommand = result.nextCommand || lastNextCommand;
        continue;
      }
      const serverResult = await submitServerParse(parseClient, context.input);
      if (serverResult.success) {
        return serverResult;
      }
      return {
        ...serverResult,
        error: `${result.error || "Elsevier XML fetch failed"}; backend fallback failed: ${serverResult.error}`
      };
    }
    lastActionError = result.error || lastActionError;
    lastNextCommand = result.nextCommand || lastNextCommand;
  }
  return {
    success: false,
    error: lastActionError || "No executable action succeeded",
    nextCommand: lastNextCommand || buildCliParseCommand(context.input)
  };
}
async function submitServerParse(parseClient, input) {
  try {
    const task = await parseClient.createParseTask({ input });
    return { success: true, taskId: task.task_id, task };
  } catch (error) {
    return {
      success: false,
      error: String(error),
      nextCommand: buildCliParseCommand(input)
    };
  }
}
function shouldSubmitServerParse(routePlan) {
  if (routePlan.route_planner_fallback || routePlan.action_sequence.includes("server_parse")) {
    return true;
  }
  return routePlan.action_sequence.some((action) => SERVER_SIDE_CREDENTIAL_ACTIONS.has(action));
}
var SERVER_SIDE_CREDENTIAL_ACTIONS = /* @__PURE__ */ new Set([
  "fetch_wiley_tdm_pdf"
]);
function inferArtifactKindFromFilename(filename) {
  const normalized = String(filename || "").trim().toLowerCase();
  if (normalized.endsWith(".pdf")) return "pdf";
  if (normalized.endsWith(".epub")) return "epub";
  if (normalized.endsWith(".html") || normalized.endsWith(".htm")) return "html";
  if (normalized.endsWith(".xml") || normalized.endsWith(".nxml") || normalized.endsWith(".tei")) return "xml";
  return void 0;
}

// ../shared/src/api-contract.ts
var DEFAULT_API_BASE_URL = "https://api.mdtero.com";

// src/lib/storage.ts
var SETTINGS_KEY = "mdtero_settings";
function resolveUiLanguage(preferred, browserLanguage) {
  if (preferred === "en" || preferred === "zh") {
    return preferred;
  }
  return browserLanguage?.toLowerCase().startsWith("zh") ? "zh" : "en";
}
async function readSettings() {
  const stored = await chrome.storage.local.get(SETTINGS_KEY);
  const current = stored[SETTINGS_KEY] ?? { apiBaseUrl: DEFAULT_API_BASE_URL };
  return {
    apiBaseUrl: current.apiBaseUrl ?? DEFAULT_API_BASE_URL,
    token: current.token,
    email: current.email,
    uiLanguage: resolveUiLanguage(current.uiLanguage, globalThis.navigator?.language),
    elsevierApiKey: current.elsevierApiKey
  };
}
async function writeSettings(next) {
  await chrome.storage.local.set({ [SETTINGS_KEY]: next });
}

// src/background.ts
var NATIVE_POLL_ALARM = "mdtero.native.poll";
var nativePollInFlight = false;
var client = createApiClient(readSettings);
var routerSSOT = createRouterSSOTClient(readSettings);
if (NATIVE_MESSAGING_ENABLED) {
  void Promise.resolve().then(() => (init_native_bridge_empty(), native_bridge_empty_exports)).then(({ isHostBridgeAvailable: isHostBridgeAvailable2 }) => {
    if (!isHostBridgeAvailable2()) {
      return;
    }
    chrome.runtime.onInstalled.addListener(() => {
      void chrome.alarms.create(NATIVE_POLL_ALARM, { periodInMinutes: 1 });
      void pollNativeCaptureJobs();
    });
    chrome.runtime.onStartup.addListener(() => {
      void chrome.alarms.create(NATIVE_POLL_ALARM, { periodInMinutes: 1 });
      void pollNativeCaptureJobs();
    });
    chrome.alarms.onAlarm.addListener((alarm) => {
      if (alarm.name === NATIVE_POLL_ALARM) {
        void pollNativeCaptureJobs();
      }
    });
    chrome.tabs.onUpdated.addListener((_tabId, changeInfo) => {
      if (changeInfo.status === "complete") {
        void pollNativeCaptureJobs();
      }
    });
    void chrome.alarms.create(NATIVE_POLL_ALARM, { periodInMinutes: 1 });
    void pollNativeCaptureJobs();
  });
}
chrome.runtime.onMessage.addListener((message, _sender, sendResponse) => {
  if (message?.type === "mdtero.auth.save_token") {
    readSettings().then((settings) => {
      return writeSettings({
        ...settings,
        token: message.token,
        email: message.email
      });
    }).then(() => sendResponse({ ok: true })).catch((error) => sendResponse({ ok: false, error: error.message }));
    return true;
  }
  if (message?.type === "mdtero.parse.ssot.request") {
    (async () => {
      const settings = await readSettings();
      if (!settings.token) {
        throw new Error("Sign in required before parsing or translating.");
      }
      if (shouldTryCurrentPagePdf(message.input, message.pageContext?.tabUrl)) {
        const currentPagePdfResult = await tryCurrentPagePdfParse(message.input, message.pageContext);
        if (currentPagePdfResult) {
          return currentPagePdfResult;
        }
      }
      const routePlan = await fetchRoutePlanFromSsot(
        routerSSOT,
        message.input,
        message.pageContext?.tabUrl ? {
          tabUrl: message.pageContext.tabUrl,
          tabTitle: message.pageContext.tabTitle
        } : void 0
      );
      const result = await executeSsotActionSequence(
        client,
        routePlan,
        {
          tabId: message.pageContext?.tabId,
          tabUrl: message.pageContext?.tabUrl,
          tabTitle: message.pageContext?.tabTitle,
          input: message.input,
          elsevierApiKey: settings.elsevierApiKey
        }
      );
      if (result.success && result.taskId) {
        return result.task ?? { task_id: result.taskId };
      }
      return {
        ok: false,
        error: formatSsotFailure(result),
        nextCommand: result.nextCommand
      };
    })().then((result) => {
      if (result && typeof result === "object" && "ok" in result && result.ok === false) {
        sendResponse(result);
        return;
      }
      sendResponse({ ok: true, result });
    }).catch((error) => sendResponse({ ok: false, error: error.message }));
    return true;
  }
  if (message?.type === "mdtero.parse.file.request") {
    (async () => {
      const settings = await readSettings();
      if (!settings.token) {
        throw new Error("Sign in required before parsing or translating.");
      }
      if (!message.file) {
        throw new Error("No local file was provided.");
      }
      return runBrowserFileParseRequest(client, {
        file: message.file,
        filename: message.filename,
        artifactKind: message.artifactKind
      });
    })().then((result) => sendResponse({ ok: true, result })).catch(
      (error) => sendResponse({
        ok: false,
        error: error.message,
        nextCommand: buildFileParseCommand(message.filename, message.artifactKind)
      })
    );
    return true;
  }
  if (message?.type === "mdtero.parse.current_html.request") {
    (async () => {
      const settings = await readSettings();
      if (!settings.token) {
        throw new Error("Sign in required before parsing or translating.");
      }
      const tabId = message.pageContext?.tabId;
      if (!tabId) {
        throw new Error("Open the full-text article page in the current tab before HTML capture.");
      }
      const response = await sendTabMessageWithInjection(tabId, {
        type: "mdtero.capture_html.request"
      });
      const capture = response?.capture;
      if (!response?.ok || !capture?.ok || !capture.html) {
        throw new Error(capture?.failureMessage || "Current-page HTML capture failed.");
      }
      const sourceUrl = capture.sourceUrl || message.pageContext?.tabUrl;
      return client.createRawUploadTask({
        rawFile: new Blob([capture.html], { type: "text/html" }),
        filename: capture.payloadName || "paper.html",
        sourceDoi: inferSourceDoi2(message.input),
        sourceInput: message.input || sourceUrl,
        ...sourceUrl ? { sourceUrl } : {},
        artifactKind: "html"
      });
    })().then((result) => sendResponse({ ok: true, result })).catch(
      (error) => sendResponse({
        ok: false,
        error: error.message,
        nextCommand: buildCliFileParseCommand("paper.html", "html")
      })
    );
    return true;
  }
  if (message?.type === "mdtero.task.get") {
    client.getTask(message.taskId, { etag: message.etag }).then((result) => sendResponse({ ok: true, ...result })).catch((error) => sendResponse({ ok: false, error: error.message }));
    return true;
  }
  if (message?.type === "mdtero.translate.request") {
    (async () => {
      const settings = await readSettings();
      if (!settings.token) {
        throw new Error("Sign in required before parsing or translating.");
      }
      if (message.sourceMarkdownPath) {
        return client.createTranslateTask({
          source_markdown_path: message.sourceMarkdownPath,
          target_language: message.targetLanguage,
          mode: message.mode
        });
      }
      if (!message.sourceTaskId || !message.sourceArtifactKey) {
        throw new Error("Parse a paper to Markdown first; no source Markdown artifact is available for translation.");
      }
      const artifact = await client.downloadArtifact(
        message.sourceTaskId,
        message.sourceArtifactKey,
        message.sourceFilename
      );
      const sourceMarkdownText = await artifact.blob.text();
      if (!sourceMarkdownText.trim()) {
        throw new Error("The Markdown artifact is empty and cannot be translated.");
      }
      return client.createTranslateTask({
        source_markdown_path: "",
        source_markdown_text: sourceMarkdownText,
        source_markdown_filename: artifact.filename || message.sourceFilename || "paper.md",
        target_language: message.targetLanguage,
        mode: message.mode
      });
    })().then((result) => sendResponse({ ok: true, result })).catch((error) => sendResponse({ ok: false, error: error.message }));
    return true;
  }
  return false;
});
async function pollNativeCaptureJobs() {
  if (!NATIVE_MESSAGING_ENABLED || nativePollInFlight) {
    return;
  }
  const bridge = await Promise.resolve().then(() => (init_native_bridge_empty(), native_bridge_empty_exports));
  if (!bridge.isHostBridgeAvailable()) {
    return;
  }
  nativePollInFlight = true;
  try {
    const jobs = await bridge.dequeueHostBridgeJobs(1);
    for (const job of jobs) {
      await runNativeCaptureJob(job);
    }
  } catch {
  } finally {
    nativePollInFlight = false;
  }
}
async function runNativeCaptureJob(job) {
  const bridge = await Promise.resolve().then(() => (init_native_bridge_empty(), native_bridge_empty_exports));
  const jobId = String(job.job_id || "").trim();
  const input = String(job.input || job.open_url || "").trim();
  if (!jobId || !input) {
    return;
  }
  try {
    const settings = await readSettings();
    if (!settings.token) {
      await delay(250);
      const retry = await readSettings();
      if (!retry.token) {
        const raw = await chrome.storage.local.get(SETTINGS_KEY);
        throw new Error(
          `Sign in required in the Mdtero extension before host-bridge capture. storage=${JSON.stringify(raw)}`
        );
      }
      Object.assign(settings, retry);
    }
    const openUrl = String(job.open_url || input).trim();
    let tab = await ensureArticleTab(openUrl);
    await delay(1500);
    tab = await chrome.tabs.get(tab.id) || tab;
    const routePlan = await fetchRoutePlanFromSsot(
      routerSSOT,
      input,
      tab.url ? {
        tabUrl: tab.url,
        tabTitle: tab.title
      } : void 0
    );
    const result = await executeSsotActionSequence(client, routePlan, {
      tabId: tab.id,
      tabUrl: tab.url,
      tabTitle: tab.title,
      input,
      elsevierApiKey: settings.elsevierApiKey
    });
    if (!result.success || !result.taskId) {
      throw new Error(formatSsotFailure(result));
    }
    await bridge.completeHostBridgeJob({
      jobId,
      taskId: result.taskId,
      result: { task_id: result.taskId }
    });
  } catch (error) {
    const message = error instanceof Error ? error.message : String(error || "native_capture_failed");
    try {
      await bridge.completeHostBridgeJob({ jobId, error: message });
    } catch {
    }
  }
}
async function ensureArticleTab(openUrl) {
  if (!openUrl.startsWith("http")) {
    throw new Error("Native capture job is missing an http(s) open_url.");
  }
  const existing = await chrome.tabs.query({ url: ["*://*/*"] });
  const match = existing.find((tab) => {
    const url = String(tab.url || "");
    return url === openUrl || openUrl.includes("/document/") && url.includes(openUrl.split("/document/")[1]?.split(/[?#]/)[0] || "__none__");
  });
  if (match?.id != null) {
    await chrome.tabs.update(match.id, { active: true, url: match.url === openUrl ? void 0 : openUrl });
    if (match.windowId != null) {
      await chrome.windows.update(match.windowId, { focused: true });
    }
    return match;
  }
  return chrome.tabs.create({ url: openUrl, active: true });
}
function delay(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}
function formatSsotFailure(result) {
  if (result.requiresBrowserCapture) {
    return result.error || "Open the article page in this browser, make sure the full text is loaded, then retry current-page parse or upload the PDF/EPUB directly.";
  }
  if (result.requiresUpload) {
    return result.error || "Upload the PDF/EPUB/XML/HTML file directly so Mdtero can parse it.";
  }
  return result.error || "Action sequence failed";
}
function buildFileParseCommand(filename, artifactKind) {
  return buildCliFileParseCommand(filename, artifactKind);
}
function inferSourceDoi2(input) {
  const trimmed = String(input || "").trim();
  return /^10\.\S+/i.test(trimmed) ? trimmed : void 0;
}
function shouldTryCurrentPagePdf(input, tabUrl) {
  return isCnkiArticleUrl(input) || isCnkiArticleUrl(tabUrl) || isIeeeArticleUrl(input) || isIeeeArticleUrl(tabUrl);
}
function isCnkiArticleUrl(value) {
  try {
    const parsed = new URL(String(value || ""));
    return parsed.hostname.endsWith("cnki.net") && /\/kcms2\/article\/(?:abstract|detail)/i.test(parsed.pathname);
  } catch {
    return false;
  }
}
function isIeeeArticleUrl(value) {
  try {
    const parsed = new URL(String(value || ""));
    return parsed.hostname.endsWith("ieeexplore.ieee.org") && /\/(?:abstract\/)?document\/\d+|\/stamp\/stamp\.jsp|\/stampPDF\/getPDF\.jsp/i.test(parsed.pathname);
  } catch {
    return false;
  }
}
async function tryCurrentPagePdfParse(input, pageContext) {
  const tabId = pageContext?.tabId;
  if (!tabId) {
    return null;
  }
  const response = await sendTabMessageWithInjection(tabId, {
    type: "mdtero.download_current_page_pdf.request"
  });
  const download = response?.download;
  if (!response?.ok || !download?.ok || !download.payloadBase64) {
    return null;
  }
  return client.createRawUploadTask({
    rawFile: new Blob([base64ToBytes2(download.payloadBase64)], { type: "application/pdf" }),
    filename: download.payloadName || "paper.pdf",
    sourceDoi: inferSourceDoi2(input),
    sourceInput: input || download.sourceUrl || pageContext?.tabUrl,
    artifactKind: "pdf"
  });
}
function base64ToBytes2(payloadBase64) {
  const decoded = globalThis.atob(payloadBase64);
  const bytes = new Uint8Array(decoded.length);
  for (let index = 0; index < decoded.length; index += 1) {
    bytes[index] = decoded.charCodeAt(index);
  }
  return bytes;
}
//# sourceMappingURL=background.js.map
