import base64
import importlib.util
import sys
import types
import unittest
from unittest import mock
from pathlib import Path

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPOSITORY_ROOT / "src"))


def _load_worker_module():
    # Candidate extraction is deliberately dependency-free. Stub Playwright so
    # this focused test also runs in the lightweight relay CI environment.
    sync_api = types.ModuleType("playwright.sync_api")
    sync_api.Error = type("PlaywrightError", (Exception,), {})
    sync_api.TimeoutError = type("PlaywrightTimeoutError", (Exception,), {})
    sync_api.sync_playwright = lambda: None
    playwright = types.ModuleType("playwright")
    playwright.sync_api = sync_api
    sys.modules.setdefault("playwright", playwright)
    sys.modules.setdefault("playwright.sync_api", sync_api)
    path = Path(__file__).with_name("mdtero_browser_worker.py")
    spec = importlib.util.spec_from_file_location("mdtero_browser_worker_test_subject", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class ArticlePdfCandidateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.worker = _load_worker_module()

    def test_collects_metadata_and_relative_download_link(self):
        candidates = self.worker._article_pdf_candidates(
            """
            <meta name='citation_pdf_url' content='/content/pdf/10.1000%2Fexample.pdf'>
            <link rel='alternate' type='application/pdf' href='https://link.springer.com/download/example.pdf'>
            <a data-download-url='/article/10.1000/example/download'>Download PDF</a>
            """,
            "https://link.springer.com/article/10.1000/example",
        )

        self.assertEqual(
            candidates,
            [
                "https://link.springer.com/content/pdf/10.1000%2Fexample.pdf",
                "https://link.springer.com/download/example.pdf",
                "https://link.springer.com/article/10.1000/example/download",
            ],
        )

    def test_rejects_script_and_data_url_candidates(self):
        candidates = self.worker._article_pdf_candidates(
            """
            <a href='javascript:window.open("paper.pdf")'>PDF</a>
            <a data-pdf-url='data:application/pdf;base64,AAAA'>PDF</a>
            <a href='/article/example.pdf'>PDF</a>
            """,
            "https://pubs.rsc.org/en/content/articlehtml/2026/xx/example",
        )

        self.assertEqual(candidates, ["https://pubs.rsc.org/article/example.pdf"])

    def test_fetch_boundary_stays_publisher_allowlisted(self):
        self.assertTrue(self.worker.allowed_url("https://pubs.acs.org/doi/pdf/10.1021/example"))
        self.assertFalse(self.worker.allowed_url("http://pubs.acs.org/doi/pdf/10.1021/example"))
        self.assertFalse(self.worker.allowed_url("https://example.invalid/paper.pdf"))
        self.assertFalse(self.worker.allowed_url("https://127.0.0.1/private.pdf"))

    def test_derives_rsc_native_pdf_from_landing_page(self):
        self.assertEqual(
            self.worker._publisher_pdf_candidates(
                "https://pubs.rsc.org/en/content/articlelanding/2025/ra/d5ra09148a"
            ),
            ["https://pubs.rsc.org/en/content/articlepdf/2025/ra/d5ra09148a"],
        )

    def test_derives_sciencedirect_native_pdf_from_pii_landing_page(self):
        self.assertEqual(
            self.worker._publisher_pdf_candidates(
                "https://www.sciencedirect.com/science/article/pii/S036054422600294X"
            ),
            [
                "https://www.sciencedirect.com/science/article/pii/"
                "S036054422600294X/pdfft?isDTMRedir=true&download=true"
            ],
        )

    def test_ieee_pdf_candidate_uses_shared_client_policy(self):
        article = "https://ieeexplore.ieee.org/document/10005208"
        candidate = "https://ieeexplore.ieee.org/stampPDF/getPDF.jsp?tp=&arnumber=10005208"

        self.assertEqual(self.worker._ieee_arnumber(article), "10005208")
        self.assertEqual(self.worker._publisher_pdf_candidates(article), [candidate])
        self.assertEqual(self.worker._publisher_pdf_candidates("https://evilieeexplore.ieee.org/document/10005208"), [])

    def test_classifies_challenge_frame_without_inspecting_its_document(self):
        self.assertEqual(
            self.worker.classify_frame_urls(
                [
                    "https://link.springer.com/article/10.1000/example",
                    "https://challenges.cloudflare.com/cdn-cgi/challenge-platform/h/g/turnstile/if/ov2/av0/rcv/0",
                ]
            ),
            "browser_challenge_required",
        )
        self.assertIsNone(
            self.worker.classify_frame_urls(
                ["https://link.springer.com/article/10.1000/example"]
            )
        )

    def test_sanitized_article_html_preserves_static_article_payload(self):
        class Page:
            script = ""

            def evaluate(self, script):
                self.script = script
                return "<!doctype html>\n<html><head><meta name='citation_title' content='Demo'></head><body><article>Text</article></body></html>"

        page = Page()
        html = self.worker.BrowserWorker._sanitized_article_html(page)

        self.assertIn("citation_title", html)
        self.assertIn("<article>", html)
        self.assertIn("math\\/tex", page.script)
        self.assertIn("application\\/ld\\+json", page.script)
        self.assertIn("noscript,style,link,base,iframe", page.script)
        self.assertIn("sensitiveName", page.script)
        self.assertIn("sensitiveQueryParam", page.script)
        self.assertIn("safeMetaNames", page.script)
        self.assertIn("citation_abstract", page.script)
        self.assertIn("prism.publicationname", page.script)
        self.assertIn("og:title", page.script)
        self.assertIn("allowHashOnly", page.script)
        self.assertIn("srcsetName", page.script)
        self.assertIn("data-original", page.script)
        self.assertNotIn("parsed.search = ''", page.script)

    def test_sanitized_article_html_includes_bounded_figure_inlining_and_tight_data_uri_guard(self):
        class Page:
            script = ""

            def evaluate(self, script):
                self.script = script
                return "<!doctype html>\n<html><body><article>Text</article></body></html>"

        page = Page()
        self.worker.BrowserWorker._sanitized_article_html(page)

        self.assertGreater(self.worker.MAX_HTML_BYTES, 0)
        self.assertLess(self.worker.MAX_HTML_BYTES, self.worker.MAX_ARTIFACT_BYTES)
        self.assertIn(f"const MAX_HTML_BYTES = {self.worker.MAX_HTML_BYTES};", page.script)
        self.assertIn("const MAX_FIGURE_EDGE_PX = 1800;", page.script)
        self.assertIn("const PNG_TO_JPEG_THRESHOLD = 400000;", page.script)
        self.assertIn("const MAX_FIGURE_BYTES = Math.floor(1.2 * 1024 * 1024);", page.script)
        self.assertIn("const MAX_TOTAL_FIGURE_BYTES = 8 * 1024 * 1024;", page.script)
        self.assertIn("canvas.toDataURL('image/png')", page.script)
        self.assertIn("canvas.toDataURL('image/jpeg', 0.88)", page.script)
        self.assertIn("naturalWidth < 64 || naturalHeight < 64", page.script)
        self.assertIn(
            r"/^data:image\/(?:png|jpeg|jpg|webp|gif|svg\+xml);base64,[A-Za-z0-9+/=\s]{4,}$/i",
            page.script,
        )
        self.assertIn("isTinyDataImage", page.script)
        self.assertIn("estimatedHtmlBytes + deltaBytes > MAX_HTML_BYTES", page.script)
        for container in (
            "figure img",
            ".figure img",
            ".figureView img",
            ".html-fig-wrap img",
            "article img",
            "main img",
            ".c-article-body img",
            ".article__body img",
            ".hlFld-Fulltext img",
        ):
            self.assertIn(container, page.script)

    def test_text_looks_like_article_rejects_short_abstract_paywall_pages(self):
        paywall_html = (
            "<html><head><meta name='citation_title' content='Paywalled Paper'>"
            + ("<meta name='description' content='Padding metadata'>\n" * 80)
            + "</head><body><article><div class='abstract'>Short abstract only.</div>"
            + "<p>Purchase a subscription to gain access</p></article></body></html>"
        )
        self.assertGreater(len(paywall_html), 4000)
        self.assertFalse(self.worker.text_looks_like_article(paywall_html))
        self.assertEqual(self.worker.classify_shell(paywall_html), "browser_login_required")

        fulltext_html = (
            "<html><head><meta name='citation_title' content='Full Paper'></head>"
            "<body><nav>Institutional sign in</nav><article class='article__body'>"
            + ("This is a complete full-text research paragraph with experimental details. " * 80)
            + "</article></body></html>"
        )
        self.assertTrue(self.worker.text_looks_like_article(fulltext_html))
        self.assertIsNone(self.worker.classify_shell(fulltext_html))

    def test_text_looks_like_article_excludes_nav_header_footer_aside_abstract_and_chinese_markers(self):
        padding = "Experimental observations and synthesis results. " * 50
        nav_padded_html = (
            "<html><body>"
            f"<header>{padding}</header>"
            f"<nav>{padding}</nav>"
            f"<aside>{padding}</aside>"
            f"<article><section class='abstract'>{padding}</section><p>Short body.</p></article>"
            f"<footer>{padding}</footer>"
            "</body></html>"
        )
        self.assertFalse(self.worker.text_looks_like_article(nav_padded_html))

        for marker in ("请登录", "机构登录", "统一身份认证", "试读", "仅支持试读", "购买全文"):
            cn_paywall = f"<html><body><article class='article__body'><div>{marker}</div>{padding}</article></body></html>"
            self.assertFalse(self.worker.text_looks_like_article(cn_paywall))
            self.assertEqual(self.worker.classify_shell(cn_paywall), "browser_login_required")

        cn_captcha = f"<html><body><article class='article__body'><div>请完成滑块验证</div>{padding}</article></body></html>"
        self.assertFalse(self.worker.text_looks_like_article(cn_captcha))
        self.assertEqual(self.worker.classify_shell(cn_captcha), "browser_challenge_required")

    def test_article_html_recipe_enforces_text_looks_like_article(self):
        worker = object.__new__(self.worker.BrowserWorker)

        class FakePage:
            url = "https://www.sciencedirect.com/science/article/pii/S0016236126004512"

        page = FakePage()

        class FakeContext:
            pass

        worker._context_for_session = lambda: FakeContext()
        worker._page_for_session = lambda: page
        page.set_default_timeout = lambda _ms: None
        page.goto = lambda _url, **_kw: types.SimpleNamespace(status=200)
        worker._wait_for_access = lambda _p, _d: None
        worker._wait_for_article_hydration = lambda _p, _d, **_kw: None
        worker._sanitized_article_html = (
            lambda _p: "<html><body><article><div class='abstract'>Abstract only.</div></article></body></html>"
        )

        with self.assertRaises(self.worker.WorkerFailure) as raised:
            worker._fetch_locked(
                recipe="article_html",
                url="https://www.sciencedirect.com/science/article/pii/S0016236126004512",
                timeout_seconds=30,
            )
        self.assertEqual(raised.exception.reason_code, "browser_article_not_fulltext")

    def test_windows_default_browser_executable_checks_chrome_and_edge(self):
        chrome_path = self.worker.Path(r"C:\Program Files") / "Google" / "Chrome" / "Application" / "chrome.exe"
        with mock.patch.object(self.worker.sys, "platform", "win32"), mock.patch.dict(
            self.worker.os.environ,
            {
                "ProgramFiles": r"C:\Program Files",
                "ProgramFiles(x86)": r"C:\Program Files (x86)",
                "LOCALAPPDATA": r"C:\Users\alice\AppData\Local",
            },
            clear=False,
        ), mock.patch.object(
            self.worker.Path,
            "exists",
            autospec=True,
            side_effect=lambda p: str(p) == str(chrome_path),
        ), mock.patch.object(self.worker.shutil, "which", return_value=None):
            self.assertEqual(self.worker._default_browser_executable(), str(chrome_path))

    def test_wait_for_article_hydration_waits_for_body_and_returns_when_hydrated(self):
        class Page:
            def __init__(self):
                self.polls = 0
                self.waits = 0

            def evaluate(self, _script, _recipe=None):
                self.polls += 1
                if self.polls == 1:
                    return {"readyState": "interactive", "bodyTextLen": 120, "hasPdf": False}
                return {"readyState": "complete", "bodyTextLen": 2400, "hasPdf": False}

            def wait_for_timeout(self, _ms):
                self.waits += 1

        page = Page()
        worker = object.__new__(self.worker.BrowserWorker)
        worker._wait_for_article_hydration(page, self.worker.time.monotonic() + 5, recipe="article_fulltext")
        self.assertEqual(page.polls, 2)
        self.assertEqual(page.waits, 1)

    def test_fetch_accepts_single_fulltext_recipe(self):
        worker = object.__new__(self.worker.BrowserWorker)
        worker._stopping = False
        with mock.patch.object(worker, "_submit", return_value={"status_code": 200}) as submit:
            worker.fetch(
                recipe="article_fulltext",
                url="https://onlinelibrary.wiley.com/doi/full/10.1002/demo",
                timeout_seconds=30,
            )

        self.assertEqual(submit.call_args.args[0], "fetch")
        self.assertEqual(submit.call_args.kwargs["recipe"], "article_fulltext")

    def test_fulltext_html_fallback_rejects_rate_limited_page(self):
        worker = object.__new__(self.worker.BrowserWorker)
        response = types.SimpleNamespace(status=429)

        with self.assertRaisesRegex(self.worker.WorkerFailure, "rate limited") as raised:
            worker._article_html_fallback_artifact(object(), response)

        self.assertEqual(raised.exception.reason_code, "rate_limited")

    def test_fulltext_html_fallback_requires_complete_article(self):
        worker = object.__new__(self.worker.BrowserWorker)
        response = types.SimpleNamespace(status=200)
        with mock.patch.object(worker, "_sanitized_article_html", return_value="<html><body>short</body></html>"):
            with self.assertRaisesRegex(self.worker.WorkerFailure, "complete readable article") as raised:
                worker._article_html_fallback_artifact(object(), response)

        self.assertEqual(raised.exception.reason_code, "browser_article_not_fulltext")

    def test_fulltext_html_fallback_returns_sanitized_complete_article(self):
        worker = object.__new__(self.worker.BrowserWorker)
        response = types.SimpleNamespace(status=200)
        html = "<html><head><meta name='citation_title' content='Demo'></head><body><article>" + ("Full text. " * 500) + "</article></body></html>"
        with mock.patch.object(worker, "_sanitized_article_html", return_value=html):
            artifact = worker._article_html_fallback_artifact(object(), response)

        self.assertEqual(artifact["status_code"], 200)
        self.assertEqual(artifact["headers"]["content-type"], "text/html; charset=utf-8")
        self.assertIn(b"Full text", base64.b64decode(artifact["body_b64"]))

    def test_wait_for_access_retries_destroyed_navigation_context(self):
        class Page:
            def __init__(self, error_type):
                self.error_type = error_type
                self.attempts = 0

            def evaluate(self, _script):
                self.attempts += 1
                if self.attempts == 1:
                    raise self.error_type("navigation")
                return "<html><article><p>Article</p></article></html>"

            @property
            def frames(self):
                return []

        page = Page(self.worker.PlaywrightError)
        worker = object.__new__(self.worker.BrowserWorker)
        with mock.patch.object(self.worker.time, "sleep"):
            worker._wait_for_access(page, self.worker.time.monotonic() + 1)
        self.assertEqual(page.attempts, 2)

    def test_wait_for_access_tolerates_implementation_layer_navigation_error(self):
        class ImplementationNavigationError(Exception):
            pass

        class Page:
            def __init__(self):
                self.attempts = 0

            def evaluate(self, _script):
                self.attempts += 1
                if self.attempts == 1:
                    raise ImplementationNavigationError("Execution context was destroyed during navigation")
                return "<html><article><p>Article</p></article></html>"

            @property
            def frames(self):
                return []

        page = Page()
        worker = object.__new__(self.worker.BrowserWorker)
        with mock.patch.object(self.worker.time, "sleep"):
            worker._wait_for_access(page, self.worker.time.monotonic() + 1)
        self.assertEqual(page.attempts, 2)


if __name__ == "__main__":
    unittest.main()
