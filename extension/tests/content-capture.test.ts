// @vitest-environment jsdom
// @vitest-environment-options {"url":"https://www.tandfonline.com/doi/full/10.1080/14686996.2023.2170164"}
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const LONG_CONTENT_PARAGRAPHS =
  "<p>Experimental synthesis and spectroscopic analysis confirm high catalytic selectivity and long-term thermal stability over repeated cycles. </p>".repeat(14);

function createChromeStub() {
  const messageListeners: Array<(message: unknown, sender: unknown, sendResponse: (payload: unknown) => void) => boolean | void> = [];
  return {
    runtime: {
      onMessage: {
        addListener(listener: (message: unknown, sender: unknown, sendResponse: (payload: unknown) => void) => boolean | void) {
          messageListeners.push(listener);
        }
      },
      sendMessage: vi.fn(async () => ({ ok: true }))
    },
    __messageListeners: messageListeners
  };
}

function setMockImageMetrics(
  img: HTMLImageElement,
  metrics: { complete: boolean; naturalWidth: number; naturalHeight: number }
): void {
  Object.defineProperties(img, {
    complete: { value: metrics.complete, configurable: true },
    naturalWidth: { value: metrics.naturalWidth, configurable: true },
    naturalHeight: { value: metrics.naturalHeight, configurable: true }
  });
}

describe("content DOM snapshot capture", () => {
  beforeEach(() => {
    vi.resetModules();
    vi.clearAllMocks();
    delete (window as unknown as { tandf?: unknown }).tandf;
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("flattens open shadow roots, promotes lazy images, resolves URLs while keeping #hash, extracts T&F tables, and strips forms/overlays", async () => {
    const chromeStub = createChromeStub();
    vi.stubGlobal("chrome", chromeStub);

    document.documentElement.innerHTML = `
      <head>
        <meta name="citation_title" content="Demo T&amp;F Article" />
        <meta name="citation_doi" content="10.1080/14686996.2023.2170164" />
        <script type="math/tex">a^2 + b^2 = c^2</script>
        <script>window.__inlineTracker = true;</script>
      </head>
      <body>
        <nav><a href="/login">Sign in</a></nav>
        <form id="search-form"><input type="text" name="q" /></form>
        <div class="glarity--summary"><div>Overlay content</div></div>
        <main>
          <article class="hlFld-Fulltext">
            <div id="shadow-section"></div>
            <img id="lazy-1" data-src="/cms/asset/fig1.png" />
            <img id="lazy-2" src="data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7" data-original="figures/fig2.jpg" />
            <a id="hash-link" href="#sec-results">Results</a>
            <a id="rel-link" href="/doi/suppl/10.1080/demo">Supplement</a>
            <div id="tbl-1"></div>
            ${LONG_CONTENT_PARAGRAPHS}
          </article>
        </main>
        <shadow-host id="ext-host"></shadow-host>
      </body>
    `;

    const shadowHost = document.getElementById("shadow-section")!;
    const sr = shadowHost.attachShadow({ mode: "open" });
    sr.innerHTML = `<section class="article-section"><p>Shadow DOM paragraph</p></section>`;

    const extHost = document.getElementById("ext-host")!;
    const extSr = extHost.attachShadow({ mode: "open" });
    extSr.innerHTML = `<div class="glarity--panel">Extension Shadow</div>`;

    (window as unknown as { tandf?: { tfviewerdata?: unknown } }).tandf = {
      tfviewerdata: {
        "tbl-1": {
          html: "<table><thead><tr><th>Sample</th></tr></thead><tbody><tr><td>Value</td></tr></tbody></table>"
        }
      }
    };

    await import("../src/content");
    const listener = chromeStub.__messageListeners[0];
    const sendResponse = vi.fn();

    listener?.({ type: "mdtero.capture_html.request" }, {}, sendResponse);

    expect(sendResponse).toHaveBeenCalledTimes(1);
    const payload = sendResponse.mock.calls[0]?.[0] as {
      ok: boolean;
      capture: { ok: boolean; html?: string; sourceUrl?: string };
    };
    expect(payload.ok).toBe(true);
    expect(payload.capture.ok).toBe(true);
    const captured = payload.capture.html || "";

    expect(captured).toContain("Shadow DOM paragraph");
    expect(captured).not.toContain("Extension Shadow");
    expect(captured).not.toContain("Overlay content");
    expect(captured).not.toContain("search-form");
    expect(captured).not.toContain("<input");
    expect(captured).not.toContain("window.__inlineTracker");
    expect(captured).toContain("a^2 + b^2 = c^2");
    expect(captured).toContain('src="https://www.tandfonline.com/cms/asset/fig1.png"');
    expect(captured).toContain('src="https://www.tandfonline.com/doi/full/10.1080/figures/fig2.jpg"');
    expect(captured).toContain('href="#sec-results"');
    expect(captured).toContain('href="https://www.tandfonline.com/doi/suppl/10.1080/demo"');
    expect(captured).toContain("<table>");
    expect(captured).toContain("<td>Value</td>");

    // Live DOM must remain unmutated (forms still present on page).
    expect(document.getElementById("search-form")).not.toBeNull();
  });

  it("inlines loaded article figures up to 1800px, falls back on SecurityError, and skips small/unloaded/non-article images", async () => {
    const chromeStub = createChromeStub();
    vi.stubGlobal("chrome", chromeStub);

    document.documentElement.innerHTML = `
      <head>
        <meta name="citation_title" content="Figure Capture Demo" />
        <meta name="citation_doi" content="10.1080/14686996.2023.2170164" />
      </head>
      <body>
        <header>
          <img id="nav-logo" src="/assets/logo.png" />
        </header>
        <article class="hlFld-Fulltext">
          <figure>
            <img id="fig-clean" src="/figures/fig1.png" />
          </figure>
          <figure>
            <img id="fig-tainted" src="https://cdn.other.org/tainted.png" />
          </figure>
          <figure>
            <img id="fig-after-tainted" src="/figures/fig3.png" />
          </figure>
          <figure>
            <img id="fig-small" src="/figures/icon.png" />
          </figure>
          <figure>
            <img id="fig-unloaded" src="/figures/lazy.png" />
          </figure>
          <figure>
            <img id="fig-already-data" src="data:image/png;base64,QUFBQQ==" />
          </figure>
          ${LONG_CONTENT_PARAGRAPHS}
        </article>
      </body>
    `;

    setMockImageMetrics(document.getElementById("nav-logo") as HTMLImageElement, {
      complete: true,
      naturalWidth: 400,
      naturalHeight: 120
    });
    setMockImageMetrics(document.getElementById("fig-clean") as HTMLImageElement, {
      complete: true,
      naturalWidth: 2400,
      naturalHeight: 1200
    });
    setMockImageMetrics(document.getElementById("fig-tainted") as HTMLImageElement, {
      complete: true,
      naturalWidth: 800,
      naturalHeight: 600
    });
    setMockImageMetrics(document.getElementById("fig-after-tainted") as HTMLImageElement, {
      complete: true,
      naturalWidth: 640,
      naturalHeight: 480
    });
    setMockImageMetrics(document.getElementById("fig-small") as HTMLImageElement, {
      complete: true,
      naturalWidth: 48,
      naturalHeight: 48
    });
    setMockImageMetrics(document.getElementById("fig-unloaded") as HTMLImageElement, {
      complete: false,
      naturalWidth: 0,
      naturalHeight: 0
    });
    setMockImageMetrics(document.getElementById("fig-already-data") as HTMLImageElement, {
      complete: true,
      naturalWidth: 500,
      naturalHeight: 500
    });

    const drawnByCanvas = new WeakMap<HTMLCanvasElement, { imgId: string; width: number; height: number }>();
    const taintedCanvases = new WeakSet<HTMLCanvasElement>();
    const recordedSizes: Record<string, { width: number; height: number }> = {};

    vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockImplementation(function (this: HTMLCanvasElement, kind: string) {
      if (kind !== "2d") return null;
      const canvas = this;
      return {
        drawImage(img: HTMLImageElement, _dx: number, _dy: number, dw: number, dh: number) {
          const id = img.id || "";
          if (id === "fig-tainted") {
            taintedCanvases.add(canvas);
          }
          drawnByCanvas.set(canvas, { imgId: id, width: dw, height: dh });
          recordedSizes[id] = { width: canvas.width, height: canvas.height };
        }
      } as unknown as CanvasRenderingContext2D;
    });

    vi.spyOn(HTMLCanvasElement.prototype, "toDataURL").mockImplementation(function (this: HTMLCanvasElement, mimeType?: string) {
      if (taintedCanvases.has(this)) {
        throw new DOMException("Tainted canvases may not be exported.", "SecurityError");
      }
      const info = drawnByCanvas.get(this);
      if (info?.imgId === "fig-clean" && mimeType === "image/png") {
        // Trigger JPEG fallback (> 400_000 chars)
        return `data:image/png;base64,${"A".repeat(450_000)}`;
      }
      if (info?.imgId === "fig-clean" && mimeType === "image/jpeg") {
        return "data:image/jpeg;base64,Q0xFQU5KUEVH";
      }
      return "data:image/png;base64,Q0xFQU5QTkc=";
    });

    await import("../src/content");
    const listener = chromeStub.__messageListeners[0];
    const sendResponse = vi.fn();
    listener?.({ type: "mdtero.capture_html.request" }, {}, sendResponse);

    const payload = sendResponse.mock.calls[0]?.[0] as {
      ok: boolean;
      capture: { ok: boolean; html?: string };
    };
    expect(payload.ok).toBe(true);
    expect(payload.capture.ok).toBe(true);
    const captured = payload.capture.html || "";

    // fig-clean scaled down from 2400x1200 to 1800x900 and used JPEG fallback
    expect(recordedSizes["fig-clean"]).toEqual({ width: 1800, height: 900 });
    expect(captured).toContain('id="fig-clean" src="data:image/jpeg;base64,Q0xFQU5KUEVH"');

    // fig-tainted kept resolved remote URL and did not taint fig-after-tainted's canvas
    expect(captured).toContain('id="fig-tainted" src="https://cdn.other.org/tainted.png"');
    expect(captured).toContain('id="fig-after-tainted" src="data:image/png;base64,Q0xFQU5QTkc="');

    // Non-article, small, unloaded, and existing data: images kept original/resolved src
    expect(captured).toContain('id="nav-logo" src="https://www.tandfonline.com/assets/logo.png"');
    expect(captured).toContain('id="fig-small" src="https://www.tandfonline.com/figures/icon.png"');
    expect(captured).toContain('id="fig-unloaded" src="https://www.tandfonline.com/figures/lazy.png"');
    expect(captured).toContain('id="fig-already-data" src="data:image/png;base64,QUFBQQ=="');

    // Live DOM img src attributes remain unmutated
    expect(document.getElementById("fig-clean")?.getAttribute("src")).toBe("/figures/fig1.png");
  });

  it("enforces 1.2 MiB per-figure and 8 MiB total inlining caps", async () => {
    const chromeStub = createChromeStub();
    vi.stubGlobal("chrome", chromeStub);

    const figuresHtml = [
      '<figure><img id="fig-too-big" src="/figures/oversize.png" /></figure>',
      ...Array.from({ length: 8 }, (_, idx) => `<figure><img id="fig-cap-${idx}" src="/figures/cap-${idx}.png" /></figure>`)
    ].join("\n");

    document.documentElement.innerHTML = `
      <head>
        <meta name="citation_title" content="Figure Caps Demo" />
        <meta name="citation_doi" content="10.1080/14686996.2023.2170164" />
      </head>
      <body>
        <main><article class="article-body">${figuresHtml}${LONG_CONTENT_PARAGRAPHS}</article></main>
      </body>
    `;

    for (const img of Array.from(document.querySelectorAll("img"))) {
      setMockImageMetrics(img, {
        complete: true,
        naturalWidth: 1000,
        naturalHeight: 800
      });
    }

    const drawnByCanvas = new WeakMap<HTMLCanvasElement, string>();
    vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockImplementation(function (this: HTMLCanvasElement, kind: string) {
      if (kind !== "2d") return null;
      const canvas = this;
      return {
        drawImage(img: HTMLImageElement) {
          drawnByCanvas.set(canvas, img.id || "");
        }
      } as unknown as CanvasRenderingContext2D;
    });

    const oversizePayload = `data:image/png;base64,${"B".repeat(Math.floor(1.2 * 1024 * 1024) + 64)}`;
    // 1.1 MiB per figure -> 7 fit inside 8 MiB (7.7 MiB <= 8 MiB), 8th (8.8 MiB > 8 MiB) must stay remote URL
    const onePointOneMibPayload = `data:image/jpeg;base64,${"C".repeat(Math.floor(1.1 * 1024 * 1024))}`;
    vi.spyOn(HTMLCanvasElement.prototype, "toDataURL").mockImplementation(function (this: HTMLCanvasElement) {
      const id = drawnByCanvas.get(this) || "";
      if (id === "fig-too-big") {
        return oversizePayload;
      }
      return onePointOneMibPayload;
    });

    await import("../src/content");
    const listener = chromeStub.__messageListeners[0];
    const sendResponse = vi.fn();
    listener?.({ type: "mdtero.capture_html.request" }, {}, sendResponse);

    const payload = sendResponse.mock.calls[0]?.[0] as {
      ok: boolean;
      capture: { ok: boolean; html?: string };
    };
    expect(payload.ok).toBe(true);
    expect(payload.capture.ok).toBe(true);
    const captured = payload.capture.html || "";

    expect(captured).toContain('id="fig-too-big" src="https://www.tandfonline.com/figures/oversize.png"');
    for (let idx = 0; idx < 7; idx += 1) {
      expect(captured).toContain(`id="fig-cap-${idx}" src="data:image/jpeg;base64,`);
    }
    expect(captured).toContain('id="fig-cap-7" src="https://www.tandfonline.com/figures/cap-7.png"');
  });
});
