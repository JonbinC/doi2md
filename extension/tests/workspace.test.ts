import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { describe, expect, it } from "vitest";
import { ApiErrorCode, DEFAULT_API_BASE_URL } from "@mdtero/shared";

function stripWhitespace(value: string): string {
  return value.replace(/\s+/g, " ");
}

describe("workspace", () => {
  it("exposes the shared package entrypoint", () => {
    expect(DEFAULT_API_BASE_URL).toBe("https://api.mdtero.com");
    expect(ApiErrorCode.ParseFailed).toBe("parse_failed");
  });

  it("uses built script names in extension html entrypoints", () => {
    const popupHtml = readFileSync(resolve("src/popup/index.html"), "utf-8");
    const optionsHtml = readFileSync(resolve("src/options/index.html"), "utf-8");

    expect(popupHtml).toContain('href="./styles.css"');
    expect(popupHtml).toContain('src="./popup.js"');
    expect(popupHtml).toContain('id="connection-pill"');
    expect(popupHtml).toContain('id="mdtero-popup-bg"');
    expect(popupHtml).not.toContain('id="mdtero-popup-ink"');
    expect(popupHtml).toContain('id="workflow-translate"');
    expect(popupHtml).toContain('Parse / Upload');
    expect(popupHtml).toContain('Translate');
    expect(popupHtml).not.toContain('id="workflow-upload"');
    expect(popupHtml).toContain('id="open-settings-login"');
    expect(popupHtml).not.toContain('id="supported-sources-inline"');
    expect(popupHtml).not.toContain('id="support-shadow-title"');
    expect(popupHtml).not.toContain('id="support-experimental-title"');
    expect(popupHtml).toContain('id="file-intake-card"');
    expect(popupHtml).toContain('id="local-file-input"');
    expect(popupHtml).toContain('id="cli-handoff"');
    expect(popupHtml).toContain('id="cli-handoff-note"');
    expect(popupHtml).toContain('id="cli-handoff-plan"');
    expect(popupHtml).toContain('id="copy-cli-handoff"');
    expect(popupHtml).toContain('Copy handoff');
    expect(popupHtml).not.toContain('Copy CLI command');
    expect(popupHtml).not.toContain('id="campus-hint"');
    expect(popupHtml).not.toContain('id="helper-status"');
    expect(popupHtml).not.toContain('id="pdf-engine-select"');
    expect(popupHtml).not.toContain("Docling");
    expect(popupHtml).not.toContain("MinerU");
    expect(popupHtml).not.toContain("PMC");
    expect(popupHtml).not.toContain("Wiley");
    expect(optionsHtml).toContain("Authorized source access");
    expect(optionsHtml).not.toContain("PMC");
    expect(optionsHtml).not.toContain("Wiley");
    expect(optionsHtml).toContain('href="./styles.css"');
    expect(optionsHtml).toContain('src="./options.js"');
    expect(optionsHtml).toContain('id="settings-overview-card"');
    expect(optionsHtml).toContain('id="mdtero-options-bg"');
    expect(optionsHtml).not.toContain('id="mdtero-options-ink"');
    expect(optionsHtml).toContain('id="open-account"');
    expect(optionsHtml).toContain('id="website-auth-note"');
    expect(optionsHtml).toContain('id="connection-guide-card"');
    expect(optionsHtml).toContain('id="connection-guide-list"');
    expect(optionsHtml).toContain('id="elsevier-settings-card"');
    expect(optionsHtml).not.toContain('id="proxy-settings-card"');
    expect(optionsHtml).toContain('id="elsevier-key-status"');
    expect(optionsHtml).toContain('id="toggle-elsevier-key"');
    expect(optionsHtml).toContain('id="clear-elsevier-key"');
    expect(optionsHtml).not.toContain('id="input-route-card"');
    expect(optionsHtml).not.toContain('Extension + CLI');
    expect(optionsHtml).not.toContain('id="cli-handoff-guide-card"');
    expect(optionsHtml).not.toContain('id="mcp-server-config-card"');
    expect(optionsHtml).not.toContain('FastMCP');
    expect(optionsHtml).toContain('id="setup-step-auth"');
    expect(optionsHtml).toContain('Parse / Upload');
    expect(optionsHtml).toContain('Translate');
    expect(optionsHtml).not.toContain('id="password-input"');
    expect(optionsHtml).not.toContain('id="auth-mode-password"');
    expect(optionsHtml).not.toContain('id="code-input"');
    expect(optionsHtml).not.toContain('id="verify-code"');
    expect(optionsHtml).not.toContain('id="shadow-status"');
    expect(optionsHtml).not.toContain('id="springer-oa-api-key"');
    expect(optionsHtml).not.toContain('id="wiley-tdm-token"');
    expect(optionsHtml).toContain('id="elsevier-api-key"');
    expect(optionsHtml).toContain('id="permissions-card"');
    expect(optionsHtml).toContain('id="permissions-title"');
    expect(optionsHtml).not.toContain('id="publisher-capability-groups"');
    expect(optionsHtml).not.toContain('id="connector-keys-section"');
    expect(optionsHtml).not.toContain('id="browser-assisted-note"');
  });

  it("keeps the public repo scoped away from the site workspace", () => {
    const repoReadme = readFileSync(resolve("../README.md"), "utf-8");

    expect(repoReadme).toContain("Python/uv CLI, browser extension, Campus Relay, and agent skill bundle");
    expect(() => readFileSync(resolve("../site/package.json"), "utf-8")).toThrow();
    expect(() => readFileSync(resolve("../site/src/index.html"), "utf-8")).toThrow();
  });

  it("documents extension authorization and routing boundaries", () => {
    const readme = readFileSync(resolve("README.md"), "utf-8");

    expect(readme).toContain("Paper pages cannot issue account tokens to the extension.");
    expect(readme).toContain("access key issued to you by an authorized source");
    expect(readme).toContain("does not expose or require a processing provider or parser setting");
    expect(readme).not.toContain("native messaging");
    expect(readme).not.toContain("Article Retrieval XML");
    expect(readme).not.toContain("Campus Relay");
  });

  it("declares warm brand assets for the extension", () => {
    const manifest = readFileSync(resolve("manifest.json"), "utf-8");
    const localeEn = readFileSync(resolve("_locales/en/messages.json"), "utf-8");
    const localeZh = readFileSync(resolve("_locales/zh_CN/messages.json"), "utf-8");

    expect(manifest).toContain('"icons"');
    expect(manifest).toContain('"16": "dist/assets/icon-16.png"');
    expect(manifest).toContain('"128": "dist/assets/icon-128.png"');
    expect(manifest).toContain('"default_icon"');
    expect(manifest).toContain('"service_worker": "dist/background.js"');
    expect(manifest).toContain('"default_popup": "dist/popup.html"');
    expect(localeEn).toContain("parse the current paper page");
    expect(localeEn).toContain("reusable Markdown outputs");
    expect(localeEn).not.toContain("reusable Markdown research packages");
    expect(localeEn).not.toContain("publisher API / TDM");
    expect(localeZh).toContain("解析当前论文页");
    expect(localeZh).toContain("可复用的 Markdown 产物");
    expect(localeZh).not.toContain("可复用的 Markdown 文献包");
    expect(localeZh).not.toContain("publisher API / TDM");
  });

  it("keeps the extension shell aligned with the Mdtero website palette", () => {
    const styles = readFileSync(resolve("src/styles.css"), "utf-8");

    expect(styles).toContain("--background: #f4f2ef");
    expect(styles).toContain("--foreground: #2c302e");
    expect(styles).toContain("--card: #fdfcfb");
    expect(styles).toContain("--primary: #a3542f");
    expect(styles).toContain("--primary-hover: #6d3920");
    expect(styles).toContain("--secondary: #f6e9e0");
    expect(styles).toContain("--secondary-foreground: #6d3920");
    expect(styles).toContain("--muted: #f8f7f5");
    expect(styles).toContain("--muted-foreground: #626965");
    expect(styles).toContain("--accent: #f6e9e0");
    expect(styles).toContain("--accent-foreground: #6d3920");
    expect(styles).toContain("--border: rgba(60, 47, 36, 0.12)");
    expect(styles).toContain("--input-background: #f8f7f5");
    expect(styles).toContain("--surface: #fdfcfb");
    expect(styles).toContain("--surface-muted: #f8f7f5");
    expect(styles).toContain("--ring: #a36948");
    expect(styles).toContain("--success: #206e56");
    expect(styles).toContain("--danger: #923d32");
    expect(styles).toContain("--warning: #895714");
    expect(styles).not.toContain("--primary: #111827");
    expect(styles).not.toContain("#50291a");
    expect(styles).not.toContain("rgba(15, 118, 110,");
    expect(styles).not.toContain("rgba(180, 83, 9,");
    expect(styles).not.toContain("rgba(185, 28, 28,");
  });

  it("keeps popup and options layouts bounded for extension viewports", () => {
    const popupHtml = readFileSync(resolve("src/popup/index.html"), "utf-8");
    const optionsHtml = readFileSync(resolve("src/options/index.html"), "utf-8");
    const styles = stripWhitespace(readFileSync(resolve("src/styles.css"), "utf-8"));

    expect(popupHtml).toContain('class="panel panel-popup"');
    expect(optionsHtml).toContain('class="panel panel-options"');
    expect(styles).toContain("html { min-width: 380px; min-height: 600px; }");
    expect(styles).toContain(".panel-popup { width: 380px; height: 600px; min-height: 600px; max-width: 100vw; overflow: hidden; }");
    expect(styles).toContain(".panel-popup .shell { height: 600px; max-height: 600px; overflow-y: auto; scroll-behavior: smooth;");
    expect(styles).toContain(".workflow-strip { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr));");
    expect(styles).toContain('.workflow-strip span[data-state="active"]');
    expect(styles).toContain('.workflow-strip span[data-state="done"]');
    expect(styles).toContain('.workflow-strip span[data-state="pending"]');
    expect(styles).toContain(".guide-item { display: grid; grid-template-columns: auto minmax(0, 1fr);");
    expect(styles).toContain(".setting-card-header { display: grid; grid-template-columns: minmax(0, 1fr) auto;");
    expect(styles).toContain(".sensitive-input-row { display: grid; grid-template-columns: minmax(0, 1fr) auto;");
    expect(styles).toContain("#account-email, #account-status, #usage-status { overflow-wrap: anywhere; }");
    expect(styles).toContain("button { min-height: 40px;");
    expect(styles).toContain(".cli-handoff code { min-width: 0; overflow: auto;");
    expect(styles).toContain(".cli-handoff-plan { grid-column: 1 / -1;");
    expect(styles).toContain(".cli-handoff-plan li { overflow-wrap: anywhere;");
    expect(styles).toContain("white-space: pre-wrap;");
    expect(styles).toContain(".hero { background: linear-gradient(180deg, var(--surface), color-mix(in srgb, var(--surface) 92%, var(--secondary))), linear-gradient(135deg, color-mix(in srgb, var(--primary) 6%, transparent), transparent 52%);");
  });

  it("keeps options scoped to extension settings instead of CLI onboarding", () => {
    const optionsSource = readFileSync(resolve("src/options/index.ts"), "utf-8");

    expect(optionsSource).toContain("elsevierSettingsTitle");
    expect(optionsSource).toContain("elsevierKeySaved");
    expect(optionsSource).toContain("renderElsevierKeyState");
    expect(optionsSource).not.toContain("CLI_INSTALL_COMMAND");
    expect(optionsSource).not.toContain("uv tool install");
    expect(optionsSource).not.toContain("mdtero mcp");
    expect(optionsSource).not.toContain("mcpServers");
    expect(optionsSource).not.toContain("RAG");
    expect(optionsSource).not.toContain("mdtero setup --api-key <key>");
  });

  it("keeps popup workflow steps stateful for OAuth, parse, translate, and download", () => {
    const popupSource = readFileSync(resolve("src/popup/index.ts"), "utf-8");

    expect(popupSource).toContain('type WorkflowState = "pending" | "active" | "done"');
    expect(popupSource).toContain("function updateWorkflowState()");
    expect(popupSource).toContain("setWorkflowStep(workflowAuthEl, isSignedIn ? \"done\" : \"active\")");
    expect(popupSource).toContain("setWorkflowStep(workflowParseEl, hasParsedArtifact ? \"done\" : isSignedIn ? \"active\" : \"pending\")");
    expect(popupSource).toContain("setWorkflowStep(workflowTranslateEl, hasTranslatedArtifact ? \"done\" : isTranslating || hasParsedArtifact ? \"active\" : \"pending\")");
    expect(popupSource).toContain("setWorkflowStep(workflowDownloadEl, hasDownloadableArtifact ? \"done\" : hasParsedArtifact || hasTranslatedArtifact ? \"active\" : \"pending\")");
    expect(popupSource).toContain('workflowDone: "done"');
    expect(popupSource).toContain('workflowDone: "完成"');
  });
});
