import { describe, expect, it } from "vitest";
import { vi } from "vitest";

import {
  buildPageCaptureResult,
  extractXmlCandidateUrls,
  fetchHtmlArtifact,
  fetchXmlArtifact,
  downloadEpubArtifact,
  downloadCurrentPagePdfArtifact,
  downloadPdfArtifact,
  inferCurrentPagePdfCandidateUrls,
  isLikelyChallengeOrLoginShell
} from "../src/lib/page-capture";
import {
  HTML_CAPTURE_FIXTURES,
  XML_CAPTURE_FIXTURES
} from "./page-capture-fixtures";

const LONG_ARTICLE_BODY =
  "<p>Full body paragraph demonstrating detailed experimental methodology, material characterization, and quantitative error analysis across repeated trials. </p>".repeat(12);

describe("isLikelyChallengeOrLoginShell", () => {
  it("flags common challenge shells", () => {
    expect(isLikelyChallengeOrLoginShell("<html><title>Just a moment...</title></html>")).toBe(true);
    expect(isLikelyChallengeOrLoginShell("<html><body>Access Denied</body></html>")).toBe(true);
    expect(isLikelyChallengeOrLoginShell("<html><body><form><input type='password'></form>Sign in</body></html>")).toBe(true);
    expect(isLikelyChallengeOrLoginShell("<html><body>请完成滑块验证</body></html>")).toBe(true);
    expect(isLikelyChallengeOrLoginShell("<html><body>请登录机构账号或购买全文</body></html>")).toBe(true);
  });

  it("does not allow bare main/article/abstract/references markers to bypass login markers", () => {
    expect(
      isLikelyChallengeOrLoginShell(
        "<html><head><meta name='citation_title' content='Paywalled'></head><body><main><article class='article-section'><div class='ltx_abstract'>Abstract</div><div>References</div><div>Institutional sign in</div></article></main></body></html>"
      )
    ).toBe(true);
  });

  it("does not flag normal article pages", () => {
    expect(
      isLikelyChallengeOrLoginShell("<html><head><meta name='citation_title' content='Demo'></head><body><main><article>Paper</article></main></body></html>")
    ).toBe(false);
  });
});

describe("buildPageCaptureResult", () => {
  it.each(HTML_CAPTURE_FIXTURES)("classifies $name", (fixture) => {
    const result = buildPageCaptureResult({
      url: fixture.url,
      title: fixture.title,
      html: fixture.html
    });

    expect(result.ok).toBe(fixture.expected.ok);

    if (fixture.expected.ok) {
      if (!result.ok) {
        throw new Error("expected ok result");
      }
      expect(result.payloadName).toBe("paper.html");
      expect(result.sourceUrl).toBe(fixture.url);
    } else {
      expect(result).toMatchObject({
        ok: false,
        failureCode: fixture.expected.failureCode
      });
      if (!result.ok && result.failureCode === "article_body_missing") {
        expect(result.failureContext).toEqual(
          expect.objectContaining({
            sourceUrl: fixture.url,
            title: fixture.title,
            hasMetadataSignals: expect.any(Boolean),
            hasBodySignals: expect.any(Boolean),
            isPdfEmbedShell: expect.any(Boolean)
          })
        );
      }
    }
  });

  it("strips obvious injected overlays, scripts, styles, and hidden extension nodes from captured html", () => {
    const result = buildPageCaptureResult({
      url: "https://www.nature.com/articles/d41586-023-02980-0",
      title: "AI and science: what 1,600 researchers think",
      html: `
        <html>
          <head>
            <meta name="citation_doi" content="10.1038/d41586-023-02980-0" />
            <style>.glarity--summary { display: block; }</style>
            <script>window.__tracker = true;</script>
          </head>
          <body>
            <shadow-host></shadow-host>
            <main>
              <article class="c-article-body">
                <h1>AI and science: what 1,600 researchers think</h1>
                <section class="c-article-section">${LONG_ARTICLE_BODY}</section>
              </article>
            </main>
            <div id="shadowLL"><link rel="stylesheet" href="chrome-extension://demo/sciteFont.css" /></div>
            <div class="glarity--summary notranslate">Injected overlay</div>
            <div class="tp-extension">Injected widget</div>
            <div id="tcb-extension-uk-wrapper">Injected wrapper</div>
            <textarea aria-hidden="true" style="visibility:hidden !important;">shadow node</textarea>
            <iframe name="__tcfapiLocator" style="display:none;"></iframe>
          </body>
        </html>
      `
    });

    expect(result.ok).toBe(true);
    if (!result.ok) {
      throw new Error("expected ok result");
    }
    expect(result.html).toContain("<article");
    expect(result.html).not.toContain("window.__tracker");
    expect(result.html).not.toContain(".glarity--summary");
    expect(result.html).not.toContain("Injected overlay");
    expect(result.html).not.toContain("tp-extension");
    expect(result.html).not.toContain("tcb-extension-uk-wrapper");
    expect(result.html).not.toContain("__tcfapiLocator");
    expect(result.html).not.toContain("shadow-host");
    expect(result.html).not.toContain("shadowLL");
    expect(result.html).not.toContain("chrome-extension://");
    expect(result.html).not.toContain("visibility:hidden !important");
  });

  it("accepts authenticated Wiley/Springer full-text HTML with Sign in nav and PDF toolbar links", () => {
    const result = buildPageCaptureResult({
      url: "https://onlinelibrary.wiley.com/doi/full/10.1002/demo",
      title: "Authenticated Wiley Article",
      html: `
        <html>
          <head>
            <meta name="citation_title" content="Demo Authenticated Article" />
            <meta name="citation_doi" content="10.1002/demo" />
            <link rel="alternate" type="application/pdf" href="/doi/pdf/10.1002/demo" />
          </head>
          <body>
            <header>
              <a href="/action/login">Sign in</a>
              <span>Institutional access</span>
              <a href="/doi/pdf/10.1002/demo">PDF</a>
              <a href="/doi/pdfdirect/10.1002/demo">Direct PDF</a>
              <a href="/doi/epdf/10.1002/demo">ePDF</a>
            </header>
            <main>
              <article class="article__body">
                <h1>Demo Authenticated Article</h1>
                <section class="article-section__content"><p>Full body paragraph.</p>${LONG_ARTICLE_BODY}</section>
              </article>
            </main>
          </body>
        </html>
      `
    });

    expect(result.ok).toBe(true);
    if (!result.ok) {
      throw new Error(`Expected ok capture, got ${result.failureCode}`);
    }
    expect(result.html).toContain("Full body paragraph.");
  });

  it("detects unambiguous PDF embed shells including application/pdf contentType and embed tags", () => {
    const byContentType = buildPageCaptureResult({
      url: "https://onlinelibrary.wiley.com/doi/pdf/10.1002/demo",
      title: "PDF View",
      contentType: "application/pdf",
      html: `
        <html>
          <head><meta name="citation_title" content="PDF" /></head>
          <body><main><article>Viewer wrapper</article></main></body>
        </html>
      `
    });
    expect(byContentType).toMatchObject({
      ok: false,
      failureCode: "article_body_missing",
      failureContext: expect.objectContaining({ isPdfEmbedShell: true })
    });

    const byEmbed = buildPageCaptureResult({
      url: "https://publisher.example/pdf",
      title: "PDF View",
      html: `
        <html>
          <head><meta name="citation_title" content="PDF" /></head>
          <body><embed type="application/pdf" src="/paper.pdf" /></body>
        </html>
      `
    });
    expect(byEmbed).toMatchObject({
      ok: false,
      failureCode: "article_body_missing",
      failureContext: expect.objectContaining({ isPdfEmbedShell: true })
    });
  });

  it("preserves math/tex and ld+json scripts, strips executable scripts and inline handlers, and keeps nested siblings intact", () => {
    const result = buildPageCaptureResult({
      url: "https://link.springer.com/article/10.1007/demo",
      title: "Math and JSON-LD",
      html: `
        <html>
          <head>
            <meta name="citation_doi" content="10.1007/demo" />
            <script type="application/ld+json" src="https://evil.invalid/x.js" onload="steal()">{"@type":"ScholarlyArticle"}</script>
            <script>window.__bad = true;</script>
          </head>
          <body>
            <div class="glarity--summary"><div><span>Nested overlay</span></div></div>
            <main onclick="evilClick()">
              <article class="c-article-body">
                <p onerror="x()">Energy <script type="math/tex; mode=display">E = mc^2</script></p>
                ${LONG_ARTICLE_BODY}
              </article>
            </main>
          </body>
        </html>
      `
    });

    expect(result.ok).toBe(true);
    if (!result.ok) {
      throw new Error("expected ok result");
    }
    expect(result.html).toContain('type="application/ld+json"');
    expect(result.html).toContain('"@type":"ScholarlyArticle"');
    expect(result.html).toContain('type="math/tex; mode=display"');
    expect(result.html).toContain("E = mc^2");
    expect(result.html).not.toContain("window.__bad");
    expect(result.html).not.toContain("Nested overlay");
    expect(result.html).not.toContain("evilClick");
    expect(result.html).not.toContain("onload=");
    expect(result.html).not.toContain("onerror=");
    expect(result.html).not.toContain("https://evil.invalid/x.js");
    expect(result.html).toContain("<article class=\"c-article-body\">");
  });

  it("rejects known abstract and paywall landing URLs even with body markers", () => {
    for (const url of [
      "https://onlinelibrary.wiley.com/doi/abs/10.1002/demo",
      "https://www.sciencedirect.com/science/article/abs/pii/S0016236126004512",
      "https://kns.cnki.net/kcms2/article/abstract?v=demo"
    ]) {
      const result = buildPageCaptureResult({
        url,
        title: "Abstract Landing Page",
        html: `
          <html>
            <head><meta name="citation_title" content="Demo" /></head>
            <body><article class="article__body">${LONG_ARTICLE_BODY}</article></body>
          </html>
        `
      });
      expect(result).toMatchObject({ ok: false, failureCode: "article_body_missing" });
    }
  });

  it("rejects pages whose text sits only in nav, header, footer, aside, or abstract", () => {
    const result = buildPageCaptureResult({
      url: "https://www.sciencedirect.com/science/article/pii/S0016236126004512",
      title: "Abstract Only",
      html: `
        <html>
          <head><meta name="citation_title" content="Demo" /></head>
          <body>
            <header>${LONG_ARTICLE_BODY}</header>
            <nav>${LONG_ARTICLE_BODY}</nav>
            <aside>${LONG_ARTICLE_BODY}</aside>
            <article class="c-article-body">
              <section class="abstract">${LONG_ARTICLE_BODY}</section>
              <p>Short snippet only.</p>
            </article>
            <footer>${LONG_ARTICLE_BODY}</footer>
          </body>
        </html>
      `
    });
    expect(result).toMatchObject({ ok: false, failureCode: "article_body_missing" });
  });

  it("rejects Chinese login, trial, and slider CAPTCHA pages even with body markers and long text", () => {
    for (const marker of ["请登录", "机构登录", "试读", "仅支持试读", "购买全文"]) {
      const result = buildPageCaptureResult({
        url: "https://kns.cnki.net/kcms2/article/detail?v=demo",
        title: "CNKI Detail",
        html: `
          <html>
            <head><meta name="citation_title" content="Demo" /></head>
            <body>
              <article class="article__body">
                <div>${marker}</div>
                ${LONG_ARTICLE_BODY}
              </article>
            </body>
          </html>
        `
      });
      expect(result).toMatchObject({ ok: false, failureCode: "login_required" });
    }

    const captchaResult = buildPageCaptureResult({
      url: "https://kns.cnki.net/kcms2/article/detail?v=demo",
      title: "安全验证",
      html: `
        <html>
          <head><meta name="citation_title" content="Demo" /></head>
          <body>
            <article class="article__body">
              <div>请拖动滑块完成验证</div>
              ${LONG_ARTICLE_BODY}
            </article>
          </body>
        </html>
      `
    });
    expect(captchaResult).toMatchObject({ ok: false, failureCode: "challenge_page_detected" });
  });

  it("rejects paywall pages with bare main/article/references markers", () => {
    const result = buildPageCaptureResult({
      url: "https://pubs.acs.org/doi/full/10.1021/demo",
      title: "ACS Article",
      html: `
        <html>
          <head><meta name="citation_title" content="ACS Demo" /></head>
          <body>
            <main>
              <article class="article-section">
                <section class="ltx_abstract">Short abstract</section>
                <section class="references">Ref 1</section>
                <p>Access through your institution or purchase a subscription to gain access.</p>
              </article>
            </main>
          </body>
        </html>
      `
    });
    expect(result).toMatchObject({ ok: false, failureCode: "login_required" });
  });
});

describe("downloadEpubArtifact", () => {
  it("downloads epub bytes through the page context with credentials", async () => {
    const originalFetch = globalThis.fetch;
    globalThis.fetch = vi.fn(async (_input, init) => {
      expect(init?.credentials).toBe("include");
      return {
        ok: true,
        arrayBuffer: async () => Uint8Array.from([0x50, 0x4b, 0x03, 0x04, 0x64, 0x65, 0x6d, 0x6f]).buffer
      } as Response;
    }) as typeof fetch;

    try {
      const result = await downloadEpubArtifact("https://www.tandfonline.com/doi/epub/10.1080/26395940.2021.1947159?needAccess=true");
      expect(result).toEqual({
        ok: true,
        payloadBase64: "UEsDBGRlbW8=",
        payloadName: "paper.epub",
        sourceUrl: "https://www.tandfonline.com/doi/epub/10.1080/26395940.2021.1947159?needAccess=true"
      });
    } finally {
      globalThis.fetch = originalFetch;
    }
  });

  it("surfaces a clean failure when the page-context fetch is blocked", async () => {
    const originalFetch = globalThis.fetch;
    globalThis.fetch = vi.fn(async () => ({ ok: false, status: 403 }) as Response) as typeof fetch;

    try {
      const result = await downloadEpubArtifact("https://www.tandfonline.com/doi/epub/10.1080/26395940.2021.1947159?needAccess=true");
      expect(result).toEqual({
        ok: false,
        failureCode: "artifact_download_missing",
        failureMessage: "Browser page context could not download the EPUB artifact (403)."
      });
    } finally {
      globalThis.fetch = originalFetch;
    }
  });

  it("rejects Akamai HTML challenge shells that pretend to be EPUB payloads", async () => {
    const originalFetch = globalThis.fetch;
    const shell = "<!DOCTYPE html><html><head><meta http-equiv=\"refresh\" content=\"5; URL='/epub?bm-verify=abc'\" /></head></html>";
    globalThis.fetch = vi.fn(async () => ({
      ok: true,
      arrayBuffer: async () => new TextEncoder().encode(shell).buffer
    }) as Response) as typeof fetch;

    try {
      const result = await downloadEpubArtifact("https://www.mdpi.com/2071-1050/17/5/2018/epub");
      expect(result.ok).toBe(false);
      if (!result.ok) {
        expect(result.failureCode).toBe("artifact_download_missing");
        expect(result.failureMessage).toContain("challenge/HTML shell");
      }
    } finally {
      globalThis.fetch = originalFetch;
    }
  });
});

describe("downloadPdfArtifact", () => {
  it("downloads and validates PDF bytes through the page context with credentials", async () => {
    const originalFetch = globalThis.fetch;
    globalThis.fetch = vi.fn(async (_input, init) => {
      expect(init?.credentials).toBe("include");
      expect(new Headers(init?.headers).get("Accept")).toContain("application/pdf");
      return {
        ok: true,
        arrayBuffer: async () => Uint8Array.from([0x25, 0x50, 0x44, 0x46, 0x2d, 0x31, 0x2e, 0x37]).buffer
      } as Response;
    }) as typeof fetch;

    try {
      const result = await downloadPdfArtifact("https://ieeexplore.ieee.org/stamp/stamp.jsp?tp=&arnumber=9919149");
      expect(result).toEqual({
        ok: true,
        payloadBase64: "JVBERi0xLjc=",
        payloadName: "paper.pdf",
        sourceUrl: "https://ieeexplore.ieee.org/stamp/stamp.jsp?tp=&arnumber=9919149"
      });
    } finally {
      globalThis.fetch = originalFetch;
    }
  });

  it("rejects HTML shells returned from PDF gateways", async () => {
    const originalFetch = globalThis.fetch;
    globalThis.fetch = vi.fn(async () => ({
      ok: true,
      arrayBuffer: async () => new TextEncoder().encode("<html>Access denied</html>").buffer
    }) as Response) as typeof fetch;

    try {
      const result = await downloadPdfArtifact("https://publisher.example/pdf");
      expect(result).toEqual({
        ok: false,
        failureCode: "artifact_download_missing",
        failureMessage: "Browser page context downloaded a response that was not a valid PDF artifact."
      });
    } finally {
      globalThis.fetch = originalFetch;
    }
  });

  it("follows IEEE stamp gateway iframe shells to the real PDF endpoint", async () => {
    const originalFetch = globalThis.fetch;
    globalThis.fetch = vi.fn(async (input) => {
      if (String(input).includes("/stamp/stamp.jsp")) {
        return {
          ok: true,
          url: String(input),
          arrayBuffer: async () => new TextEncoder().encode(`<html><body><iframe src="/stampPDF/getPDF.jsp?tp=&arnumber=9919149&ref="></iframe></body></html>`).buffer
        } as Response;
      }
      expect(String(input)).toBe("https://ieeexplore.ieee.org/stampPDF/getPDF.jsp?tp=&arnumber=9919149&ref=");
      return {
        ok: true,
        url: String(input),
        arrayBuffer: async () => Uint8Array.from([0x25, 0x50, 0x44, 0x46, 0x2d, 0x31, 0x2e, 0x37]).buffer
      } as Response;
    }) as typeof fetch;

    try {
      const result = await downloadPdfArtifact("https://ieeexplore.ieee.org/stamp/stamp.jsp?tp=&arnumber=9919149");
      expect(result).toEqual({
        ok: true,
        payloadBase64: "JVBERi0xLjc=",
        payloadName: "paper.pdf",
        sourceUrl: "https://ieeexplore.ieee.org/stampPDF/getPDF.jsp?tp=&arnumber=9919149&ref="
      });
    } finally {
      globalThis.fetch = originalFetch;
    }
  });
});

describe("inferCurrentPagePdfCandidateUrls", () => {
  it("infers IEEE stampPDF URLs from document pages", () => {
    expect(
      inferCurrentPagePdfCandidateUrls({
        pageUrl: "https://ieeexplore.ieee.org/document/9919149",
        html: "<html></html>"
      })
    ).toContain("https://ieeexplore.ieee.org/stampPDF/getPDF.jsp?tp=&arnumber=9919149&ref=");
  });

  it("extracts IEEE citation PDF and iframe candidates from browser pages", () => {
    const candidates = inferCurrentPagePdfCandidateUrls({
      pageUrl: "https://ieeexplore.ieee.org/document/9919149",
      html: `<html><head><meta name="citation_pdf_url" content="https://ieeexplore.ieee.org/stamp/stamp.jsp?tp=&amp;arnumber=9919149"></head><body><iframe src="/stampPDF/getPDF.jsp?tp=&arnumber=9919149&ref="></iframe></body></html>`
    });
    expect(candidates).toContain("https://ieeexplore.ieee.org/stamp/stamp.jsp?tp=&arnumber=9919149");
    expect(candidates).toContain("https://ieeexplore.ieee.org/stampPDF/getPDF.jsp?tp=&arnumber=9919149&ref=");
  });

  it("infers ScienceDirect pdfft URLs from PII pages", () => {
    expect(
      inferCurrentPagePdfCandidateUrls({
        pageUrl: "https://www.sciencedirect.com/science/article/pii/S0016236126004512",
        html: "<html></html>"
      })
    ).toContain("https://www.sciencedirect.com/science/article/pii/S0016236126004512/pdfft?isDTMRedir=true&download=true");
  });

  it("extracts CNKI PDF download links from authorized detail pages", () => {
    expect(
      inferCurrentPagePdfCandidateUrls({
        pageUrl: "https://kns.cnki.net/kcms2/article/abstract?v=demo",
        html: `<html><body><a id="pdfDown" href="/kcms2/article/download?filename=paper.pdf">PDF</a></body></html>`
      })
    ).toContain("https://kns.cnki.net/kcms2/article/download?filename=paper.pdf");
  });
});

describe("downloadCurrentPagePdfArtifact", () => {
  it("downloads an inferred browser-session PDF candidate", async () => {
    const originalFetch = globalThis.fetch;
    globalThis.fetch = vi.fn(async (input, init) => {
      expect(String(input)).toBe("https://ieeexplore.ieee.org/stampPDF/getPDF.jsp?tp=&arnumber=9919149&ref=");
      expect(init?.credentials).toBe("include");
      return {
        ok: true,
        arrayBuffer: async () => Uint8Array.from([0x25, 0x50, 0x44, 0x46, 0x2d, 0x31]).buffer
      } as Response;
    }) as typeof fetch;

    try {
      const result = await downloadCurrentPagePdfArtifact({
        pageUrl: "https://ieeexplore.ieee.org/document/9919149",
        html: "<html></html>"
      });
      expect(result).toEqual({
        ok: true,
        payloadBase64: "JVBERi0x",
        payloadName: "paper.pdf",
        sourceUrl: "https://ieeexplore.ieee.org/stampPDF/getPDF.jsp?tp=&arnumber=9919149&ref="
      });
    } finally {
      globalThis.fetch = originalFetch;
    }
  });
});

describe("fetchHtmlArtifact", () => {
  it("downloads and validates full-text HTML through the page context", async () => {
    const originalFetch = globalThis.fetch;
    globalThis.fetch = vi.fn(async (_input, init) => {
      expect(init?.credentials).toBe("include");
      return {
        ok: true,
        url: "https://publisher.example/full",
        text: async () => `
          <html>
            <head><meta name="citation_doi" content="10.1000/demo" /></head>
            <body><main><article class="article-body">Full text${LONG_ARTICLE_BODY}</article></main></body>
          </html>
        `
      } as Response;
    }) as typeof fetch;

    try {
      const result = await fetchHtmlArtifact(["https://publisher.example/full"]);
      expect(result).toMatchObject({
        ok: true,
        payloadName: "paper.html",
        sourceUrl: "https://publisher.example/full"
      });
      if (result.ok) {
        expect(result.payloadText).toContain("Full text");
      }
    } finally {
      globalThis.fetch = originalFetch;
    }
  });

  it("rejects abstract-only or challenge HTML payloads", async () => {
    const originalFetch = globalThis.fetch;
    globalThis.fetch = vi.fn(async () => ({
      ok: true,
      url: "https://publisher.example/challenge",
      text: async () => "<html><title>Just a moment...</title><body>Checking if the site connection is secure</body></html>"
    }) as Response) as typeof fetch;

    try {
      const result = await fetchHtmlArtifact(["https://publisher.example/challenge"]);
      expect(result).toEqual({
        ok: false,
        failureCode: "artifact_download_missing",
        failureMessage: "The tab is open, but Mdtero received a challenge or blocked page instead of article content."
      });
    } finally {
      globalThis.fetch = originalFetch;
    }
  });
});

describe("fetchXmlArtifact", () => {
  it.each(XML_CAPTURE_FIXTURES)("classifies $name", async (fixture) => {
    const originalFetch = globalThis.fetch;
    globalThis.fetch = vi.fn(async (input) => {
      const url = String(input);
      const match = fixture.responses.find((item) => item.url === url);
      if (match?.ok) {
        return {
          ok: true,
          text: async () => match.text ?? ""
        } as Response;
      }
      return { ok: false, status: match?.status ?? 404 } as Response;
    }) as typeof fetch;

    try {
      const result = await fetchXmlArtifact(fixture.responses.map((item) => item.url));
      expect(result.ok).toBe(fixture.expected.ok);
      if (fixture.expected.ok) {
        expect(result).toMatchObject({
          ok: true,
          payloadName: "paper.xml",
          sourceUrl: fixture.expected.sourceUrl
        });
      }
    } finally {
      globalThis.fetch = originalFetch;
    }
  });
});

describe("extractXmlCandidateUrls", () => {
  it("extracts usable XML candidates from article metadata without injecting publisher keys", () => {
    expect(
      extractXmlCandidateUrls({
        pageUrl: "https://link.springer.com/article/10.1007/s12011-024-04385-0",
        html: `
          <meta name="citation_doi" content="10.1007/s12011-024-04385-0" />
          <meta name="citation_xml_url" content="http://example.org/paper.xml" />
        `
      })
    ).toEqual(["https://example.org/paper.xml"]);
  });

  it("drops unusable legacy Springer XML candidates when no key is available", () => {
    expect(
      extractXmlCandidateUrls({
        pageUrl: "https://link.springer.com/article/10.1007/s12011-024-04385-0",
        html: `
          <meta name="citation_doi" content="10.1007/s12011-024-04385-0" />
          <meta name="citation_springer_api_url" content="http://api.springer.com/xmldata/jats?q=doi:10.1007/s12011-024-04385-0&amp;api_key=" />
        `
      })
    ).toEqual([]);
  });

  it("does not synthesize Springer API URLs from DOI metadata", () => {
    const candidates = extractXmlCandidateUrls({
      pageUrl: "https://link.springer.com/article/10.1007/s12011-024-04385-0",
      html: `
        <meta name="prism:doi" content="10.1007/s12011-024-04385-0" />
      `
    });

    expect(candidates).toEqual([]);
  });
});
