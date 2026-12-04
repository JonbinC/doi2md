from __future__ import annotations

import argparse
import csv
import importlib.util
import json
import os
import re
import shlex
import shutil
import sys
import tempfile
import time
from urllib.parse import quote
from pathlib import Path
from typing import Any

import httpx
from rich.console import Console
from rich.prompt import Confirm, Prompt
from rich.table import Table

from . import __version__
from .agent_output import (
    compact_agent_payload,
    summarize_markdown_file,
    wants_json_compact,
    wants_json_output,
)
from .access_outlets import (
    access_status,
    clear_carsi_cookies,
    doctor_access_row,
    import_carsi_cookies_file,
    load_carsi_cookies,
    suggest_carsi_locale,
)
from .acquisition import AcquisitionError
from .auth import run_web_login
from .client import DiscoveryError, MdteroApiError, MdteroClient, api_failure_payload
from .cloud_sync import pull_project_documents
from .config import AccessOutletConfig, MdteroConfig, config_path, load_config, save_config
from .discovery_providers import provider_capability_matrix
from .extension_handoff import (
    attach_extension_handoff,
    classify_acquisition_path,
    preferred_open_url,
    reason_needs_extension_handoff,
)
from .native_bridge import install_native_host, native_host_doctor, request_native_capture
from .network import ProxyValidationError, SUPPORTED_PROXY_SCHEMES, assert_required_campus_proxy, normalize_proxy_url, proxy_settings_from_config
from .local_access import ensure_local_access, local_access_status
from .onboarding import (
    ACADEMIC_OPTIONS,
    GENERIC_RAG_QUERY_COMMAND,
    ONE_COMMAND_RAG_BOOTSTRAP,
    build_academic_onboarding_summary,
    build_input_route_contract,
    build_next_step_command_groups,
    build_onboarding_checklist,
)
from .projects import (
    PaperRecord,
    add_paper,
    bind_server_project,
    import_bib,
    init_project,
    load_project,
    paper_to_document,
    paper_from_submission,
    paper_ingest_quality,
    paper_is_ready_for_ingest,
    project_path,
    project_pending_papers,
    project_rag_local_coverage,
    project_task_ids,
    remove_paper,
    save_project,
    update_paper_submission,
    update_task,
)
from .rag_contract import ensure_rag_contract
from .redact import redact_sensitive_payload, redact_sensitive_text
from .workflow import parse_trace_from_route, status_trace, upload_trace

DEFAULT_WAIT_TIMEOUT_SECONDS = 600.0
DEFAULT_WAIT_INTERVAL_SECONDS = 3.0
SUPPORTED_PARSE_FILE_SUFFIXES = {".pdf", ".epub", ".html", ".htm", ".xml"}
SUPPORTED_PARSE_FILE_EXTENSIONS = ["pdf", "epub", "html", "xml"]
API_KEY_PROMPT_SENTINEL = "__mdtero_prompt_for_api_key__"
AUTH_MISSING_ACTION_HINT = (
    "Open https://mdtero.com/auth?from=skill for a free account (includes monthly free-plan parse quota), "
    "create a Dashboard API key, then use `mdtero login` / `mdtero setup` on a workstation. "
    "For headless/API-key auth use `mdtero setup --api-key --json` or set MDTERO_API_KEY."
)
AUTH_MISSING_NEXT_COMMANDS = [
    "mdtero login",
    "mdtero setup",
    "mdtero setup --api-key --json",
    "mdtero doctor --json",
]
AUTH_REPAIR_NEXT_COMMANDS = [
    "mdtero setup --api-key --json",
    "mdtero login",
    "mdtero doctor --json",
]
DEFAULT_DOWNLOAD_OUTPUT_DIR = Path("mdtero-output")
RAG_STATUS_COMMAND = "mdtero rag status --json"
RAG_BUILD_COMMAND = "mdtero rag build --wait --json"
RAG_INGEST_COMMAND = "mdtero project ingest --json"
RAG_MCP_BRIEFING_COMMAND = "mdtero mcp briefing --json"
RAG_MCP_SERVE_COMMAND = "mdtero mcp serve"


def main(argv: list[str] | None = None) -> int:
    raw_args = list(argv) if argv is not None else sys.argv[1:]
    if raw_args and raw_args[0] == "__ensure-local-access":
        return cmd_access_ensure(argparse.Namespace(json="--json" in raw_args))
    parser = build_parser()
    args = parser.parse_args(argv)
    if not hasattr(args, "func"):
        parser.print_help()
        return 0
    result = args.func(args)
    return int(result or 0)


def _print_nested_help(parser: argparse.ArgumentParser) -> Any:
    def _handler(_args: argparse.Namespace) -> int:
        parser.print_help()
        return 2

    return _handler


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="mdtero")
    parser.add_argument("--version", action="version", version=f"mdtero {__version__}")
    sub = parser.add_subparsers(dest="command")

    setup = _cmd(sub, "setup", "Run the onboarding wizard.", cmd_setup)
    setup.add_argument("--api-key", nargs="?", const=API_KEY_PROMPT_SENTINEL, default=None, help="Save an API key during setup for headless servers; omit the value to paste it securely.")
    setup.add_argument("--json", action="store_true", help="Print a non-interactive, secret-safe setup summary for agents/headless environments.")
    doctor = _cmd(sub, "doctor", "Check local Mdtero configuration.", cmd_doctor)
    doctor.add_argument("--json", action="store_true", help="Print a machine-readable safe diagnostic summary without echoing secrets.")
    doctor.add_argument("--json-compact", action="store_true", help="Print a token-light agent diagnostic summary.")
    login = _cmd(sub, "login", "Configure OAuth or API-key login.", cmd_login)
    login.add_argument("--api-key", nargs="?", const=API_KEY_PROMPT_SENTINEL, default=None, help="Save an API key for headless login; omit the value to paste it securely.")
    login.add_argument("--no-browser", action="store_true", help="Print the loopback web-login URL instead of opening a browser.")
    login.add_argument("--timeout", type=float, default=180.0, help="Seconds to wait for the browser login callback.")
    login.add_argument("--json", action="store_true", help="Print a secret-safe machine-readable login summary.")

    from .connect.cli import register_connect_parser

    register_connect_parser(sub)

    smoke = _cmd(sub, "smoke", "Run a deploy-ready CLI smoke test against Mdtero APIs.", cmd_smoke)
    smoke.add_argument("--api-base", help="Override the Mdtero API base URL for this smoke run.")
    smoke.add_argument("--workdir", type=Path, help="Project directory for smoke state and downloads. Defaults to a temporary directory.")
    smoke.add_argument("--doi", default="10.48550/arXiv.1706.03762", help="DOI or URL to parse during smoke.")
    smoke.add_argument("--query", default="retrieval augmented generation scientific papers", help="Discovery query to run during smoke.")
    smoke.add_argument("--limit", type=int, default=3, help="Discovery result limit.")
    smoke.add_argument("--question", default="What are the paper's main contribution and method?", help="RAG question for the parsed paper.")
    smoke.add_argument("--project-id", help="Use an existing server project id for RAG instead of creating one.")
    smoke.add_argument("--translate-to", default="zh-CN", help="Target language for the translation smoke step.")
    smoke.add_argument("--skip-discovery", action="store_true")
    smoke.add_argument("--skip-download", action="store_true")
    smoke.add_argument("--skip-translate", action="store_true")
    smoke.add_argument("--skip-rag", action="store_true")
    smoke.add_argument("--rag", action="store_true", help="Explicitly run server-side RAG build/query; default smoke skips RAG.")
    smoke.add_argument("--wait", action="store_true", help="Accepted for copy-paste consistency; smoke already waits for parse, translation, and RAG steps.")
    _add_wait_options(smoke)
    smoke.add_argument("--json", action="store_true")

    config = sub.add_parser("config")
    config.set_defaults(func=_print_nested_help(config))
    config_sub = config.add_subparsers(dest="config_command")
    academic_config = _cmd(config_sub, "academic", "Configure local academic source keys; ask about Elsevier first for publisher-heavy literature reviews.", cmd_config_academic)
    academic_config.add_argument("--elsevier-key", help="Save an Elsevier API key without opening the interactive prompt.")
    academic_config.add_argument("--wiley-tdm-token", help="Save a Wiley TDM token without opening the interactive prompt.")
    academic_config.add_argument("--openalex-key", help="Save an optional OpenAlex API key for higher local discovery quota.")
    academic_config.add_argument(
        "--semantic-scholar-key",
        help="Save an optional Semantic Scholar API key for higher local discovery rate limits.",
    )
    academic_config.add_argument("--unpaywall-email", help="Email for Unpaywall polite pool / DOI OA lookup.")
    academic_config.add_argument("--core-key", help="Optional CORE API key.")
    academic_config.add_argument("--doaj-key", help="Optional DOAJ API key.")
    academic_config.add_argument("--zenodo-token", help="Optional Zenodo access token.")
    academic_config.add_argument("--ieee-key", help="Optional IEEE Xplore API key (enables IEEE search).")
    academic_config.add_argument("--acm-key", help="Optional ACM DL API key (enables ACM search).")
    academic_config.add_argument("--json", action="store_true", help="Print a machine-readable safe summary without echoing secrets.")
    zotero_config = _cmd(config_sub, "zotero", "Configure Zotero library credentials.", cmd_config_zotero)
    zotero_config.add_argument("--library-id")
    zotero_config.add_argument("--library-type", choices=["user", "group"], default=None)
    zotero_config.add_argument("--api-key")
    proxy_config = _cmd(
        config_sub,
        "proxy",
        "Configure HTTP/HTTPS/SOCKS proxy for campus-network paper acquisition.",
        cmd_config_proxy,
    )
    proxy_config.add_argument("--proxy-url", help="Proxy URL such as socks5h://127.0.0.1:1080 or http://127.0.0.1:7890.")
    proxy_config.add_argument(
        "--require-campus-proxy",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="Require campus egress outlet verification before local discovery or acquisition.",
    )
    proxy_config.add_argument("--clear", action="store_true", help="Clear saved proxy settings from config.json.")
    proxy_config.add_argument("--json", action="store_true", help="Print a machine-readable safe summary.")

    route = _cmd(sub, "route", "Classify whether a DOI/URL can be acquired by CLI alone or needs the browser extension.", cmd_route)
    route.add_argument("input")
    route.add_argument("--json", action="store_true")
    route.add_argument(
        "--open-extension-handoff",
        action="store_true",
        help="When the route needs a browser session, open the extension install page and article URL.",
    )
    route.add_argument(
        "--native-capture",
        action="store_true",
        help="When the route needs the browser, queue a capture job for the *dev* extension native host and wait.",
    )

    extension = sub.add_parser("extension")
    extension.set_defaults(func=_print_nested_help(extension))
    extension_sub = extension.add_subparsers(dest="extension_command")
    extension_install_host = _cmd(
        extension_sub,
        "install-host",
        "Install the Chromium native-messaging host for the unpackaged/dev Mdtero extension.",
        cmd_extension_install_host,
    )
    extension_install_host.add_argument(
        "--extension-id",
        action="append",
        default=[],
        help="Extra Chrome/Edge extension ID to allow (repeatable). Dev default ID is always included.",
    )
    extension_install_host.add_argument("--json", action="store_true")
    extension_doctor = _cmd(
        extension_sub,
        "doctor",
        "Check whether the Chromium native-messaging host is installed.",
        cmd_extension_doctor,
    )
    extension_doctor.add_argument("--json", action="store_true")

    capture = _cmd(
        sub,
        "capture",
        "Queue a browser capture job for the *dev* extension (native messaging) and optionally wait for task_id.",
        cmd_capture,
    )
    capture.add_argument("input")
    capture.add_argument("--open-url", help="Override the article URL opened in the default browser.")
    capture.add_argument("--no-open", action="store_true", help="Do not open the article URL in a browser.")
    capture.add_argument("--wait", action="store_true", help="Wait until the extension completes the capture job.")
    capture.add_argument("--timeout", type=float, default=300.0)
    capture.add_argument("--interval", type=float, default=1.0)
    capture.add_argument("--json", action="store_true")

    parse = _cmd(sub, "parse", "Parse one DOI/URL or upload files.", cmd_parse)
    parse.add_argument("input", nargs="?")
    parse.add_argument("--file", type=Path)
    parse.add_argument("--batch", type=Path)
    parse.add_argument("--json", action="store_true")
    parse.add_argument("--json-compact", action="store_true", help="Print a token-light agent task summary instead of full JSON.")
    parse.add_argument("--wait", action="store_true")
    _add_wait_options(parse)
    parse.add_argument("--trace", action="store_true")
    parse.add_argument(
        "--open-extension-handoff",
        action="store_true",
        help="When browser capture is required, open the extension install page and article URL in your default browser.",
    )

    parse_batch = _cmd(sub, "parse-batch", "Parse DOI/URL targets from a text file, optionally wait and download Markdown.", cmd_parse_batch)
    parse_batch.add_argument("path", type=Path, help="Text file with one DOI or URL per line; blank lines and # comments are ignored.")
    parse_batch.add_argument("--download", nargs="?", const="paper_md", default=None, help="Download an artifact after each succeeded parse. Defaults to paper_md when the flag is present.")
    parse_batch.add_argument("--output-dir", type=Path, default=Path("mdtero-output"))
    parse_batch.add_argument("--filename-template", default="{author}_{year}_{shorttitle}", help="Download filename template using {author}, {year}, {shorttitle}, {title}, {doi}, {task_id}, and {artifact}.")
    parse_batch.add_argument("--manifest", action=argparse.BooleanOptionalAction, default=True, help="Write manifest.csv and failed.csv in the output directory.")
    parse_batch.add_argument("--json", action="store_true")
    parse_batch.add_argument("--json-compact", action="store_true", help="Print a token-light agent batch/task summary.")
    parse_batch.add_argument("--wait", action="store_true")
    _add_wait_options(parse_batch)

    discover = _cmd(sub, "discover", "Search papers.", cmd_discover)
    discover.add_argument("query", nargs="+")
    discover.add_argument("--limit", type=int, default=10)
    discover.add_argument("--page", type=int, default=1, help="1-based result page (non-interactive).")
    discover.add_argument(
        "--source",
        choices=["local", "server", "auto"],
        default="auto",
        help="Discovery backend. Default auto tries local academic APIs first, then falls back to server OpenAlex; use local or server to force one path.",
    )
    discover.add_argument(
        "--sources",
        default="openalex",
        help="Local providers: openalex (default), free_core (broader fan-out), all, or comma list (arxiv,pubmed,crossref,...).",
    )
    discover.add_argument(
        "--enrich",
        default="semantic_scholar",
        help="Post-merge enrichers for publications (default: semantic_scholar via strong IDs). Use none to disable.",
    )
    discover.add_argument(
        "--entity-type",
        choices=["publication", "trial"],
        default="publication",
        help="publication (default papers/preprints) or trial (ClinicalTrials.gov registrations).",
    )
    discover.add_argument(
        "--relevance",
        choices=["baseline", "denoise"],
        default="baseline",
        help="Local relevance: baseline (legacy token overlap) or denoise (concept-group filter). Default baseline.",
    )
    discover.add_argument(
        "--relax",
        action="store_true",
        help="With --relevance denoise: lower the hard-filter threshold.",
    )
    discover.add_argument("--add", action="store_true", help="Add selected discovery results to the current project.")
    discover.add_argument("--select", default="", help="Result numbers to add, for example `1 3`, `1,3`, or `all`. Defaults to all with --add.")
    discover.add_argument("--interactive", action="store_true", help="Open a discovery session with paging, refinement, and project-add prompts.")
    discover.add_argument("--json", action="store_true")
    discover.add_argument("--json-compact", action="store_true", help="Print a token-light discovery summary for agents.")

    project = sub.add_parser("project")
    project.set_defaults(func=_print_nested_help(project))
    project_sub = project.add_subparsers(dest="project_command")
    project_init = _cmd(project_sub, "init", "Initialize a local Mdtero project.", cmd_project_init)
    project_init.add_argument("--name")
    project_init.add_argument("--json", action="store_true")
    project_add = _cmd(project_sub, "add", "Add one DOI/URL/file to the current project.", cmd_project_add)
    project_add.add_argument("input")
    project_add.add_argument("--json", action="store_true")
    project_link = _cmd(project_sub, "link", "Bind this local project to an existing server project id.", cmd_project_link)
    project_link.add_argument("--server-project-id", required=True)
    project_link.add_argument("--json", action="store_true")
    project_create_server = _cmd(project_sub, "create-server", "Create and bind a server project for RAG.", cmd_project_create_server)
    project_create_server.add_argument("--name")
    project_create_server.add_argument("--description")
    project_create_server.add_argument("--json", action="store_true")
    project_remove = _cmd(project_sub, "remove", "Remove one project paper by input or task id.", cmd_project_remove)
    project_remove.add_argument("input")
    project_remove.add_argument("--json", action="store_true")
    project_bib = _cmd(project_sub, "import-bib", "Import DOI/URL entries from one or more BibTeX files.", cmd_project_import_bib)
    project_bib.add_argument("paths", nargs="+", type=Path)
    project_bib.add_argument("--json", action="store_true")
    project_parse = _cmd(project_sub, "parse", "Submit pending project papers to Mdtero.", cmd_project_parse)
    project_parse.add_argument("--limit", type=int, default=0)
    project_parse.add_argument("--include-failed", action="store_true")
    project_parse.add_argument("--wait", action="store_true")
    _add_wait_options(project_parse)
    project_parse.add_argument("--json", action="store_true")
    project_refresh = _cmd(project_sub, "refresh", "Refresh task status for project papers.", cmd_project_refresh)
    project_refresh.add_argument("--wait", action="store_true")
    _add_wait_options(project_refresh)
    project_refresh.add_argument("--json", action="store_true")
    project_download = _cmd(project_sub, "download", "Download completed project artifacts.", cmd_project_download)
    project_download.add_argument("--artifact", default="paper_md")
    project_download.add_argument("--output-dir", type=Path, default=Path("mdtero-output"))
    project_download.add_argument("--json", action="store_true")
    project_pull = _cmd(project_sub, "pull", "Copy the linked cloud project Markdown into this local folder.", cmd_project_pull)
    project_pull.add_argument("--json", action="store_true")
    project_ingest = _cmd(project_sub, "ingest", "Import verified full-text tasks into the linked server project for RAG.", cmd_project_ingest)
    project_ingest.add_argument("--json", action="store_true")
    project_ingest.add_argument("--include-low-confidence", action="store_true", help="Explicitly import partial, citation-only, or unverified results; blocked by default.")
    project_list = _cmd(project_sub, "list", "List papers in the current project.", cmd_project_status)
    project_list.add_argument("--json", action="store_true")
    project_status = _cmd(project_sub, "status", "Show current project status.", cmd_project_status)
    project_status.add_argument("--json", action="store_true")

    parse_bib = _cmd(sub, "parse-bib", "Import BibTeX DOI/URL entries into the current project.", cmd_project_import_bib)
    parse_bib.add_argument("paths", nargs="+", type=Path)
    parse_bib.add_argument("--json", action="store_true", help="Print a machine-readable import summary.")

    zotero = sub.add_parser("zotero")
    zotero.set_defaults(func=_print_nested_help(zotero))
    zotero_sub = zotero.add_subparsers(dest="zotero_command")
    zotero_collections = _cmd(
        zotero_sub,
        "collections",
        "List Zotero collections (pick a number/name for `mdtero zotero parse`).",
        cmd_zotero_collections,
    )
    zotero_collections.add_argument("--library-id")
    zotero_collections.add_argument("--library-type", choices=["user", "group"])
    zotero_collections.add_argument("--api-key")
    zotero_collections.add_argument("--json", action="store_true")
    zotero_import = _cmd(zotero_sub, "import", "Import a Zotero collection into the current project.", cmd_zotero_import)
    zotero_import.add_argument("--collection", help="Collection key, exact name, unique name substring, or list index from `mdtero zotero collections`.")
    zotero_import.add_argument("--limit", type=int, default=50)
    zotero_import.add_argument("--library-id")
    zotero_import.add_argument("--library-type", choices=["user", "group"])
    zotero_import.add_argument("--api-key")
    zotero_import.add_argument("--json", action="store_true")
    zotero_parse = _cmd(
        zotero_sub,
        "parse",
        "Export PDF attachments from a Zotero collection and parse them to Markdown.",
        cmd_zotero_parse,
    )
    zotero_parse.add_argument(
        "--collection",
        help="Collection key, exact name, unique name substring, or list index. Omit to choose interactively.",
    )
    zotero_parse.add_argument("--limit", type=int, default=50, help="Max parent items to export PDF attachments from.")
    zotero_parse.add_argument("--output-dir", type=Path, default=Path("mdtero-zotero-output"))
    zotero_parse.add_argument("--download", default="paper_md", help="Artifact to download after each succeeded parse (default: paper_md).")
    zotero_parse.add_argument("--no-download", action="store_true", help="Skip artifact download after parse.")
    zotero_parse.add_argument("--wait", action=argparse.BooleanOptionalAction, default=True)
    zotero_parse.add_argument("--library-id")
    zotero_parse.add_argument("--library-type", choices=["user", "group"])
    zotero_parse.add_argument("--api-key")
    zotero_parse.add_argument("--json", action="store_true")
    _add_wait_options(zotero_parse)
    zotero_sync = _cmd(zotero_sub, "sync", "Sync Mdtero parse state back to Zotero notes/tags.", cmd_zotero_sync)
    zotero_sync.add_argument("--json", action="store_true")

    translate = _cmd(sub, "translate", "Request server-side translation.", cmd_translate)
    translate.add_argument("task_or_file")
    translate.add_argument("--to", default="zh-CN")
    translate.add_argument("--wait", action="store_true", help="Wait for the translation task to finish and include final_task in the output.")
    _add_wait_options(translate)
    translate.add_argument("--json", action="store_true")

    rag = sub.add_parser("rag")
    rag.set_defaults(func=_print_nested_help(rag))
    rag_sub = rag.add_subparsers(dest="rag_command")
    rag_build = _cmd(rag_sub, "build", "Request server-side project RAG build.", cmd_rag_build)
    rag_build.add_argument("--project-id")
    rag_build.add_argument("--wait", action="store_true", help="Poll RAG status until the backend build is query-ready or times out.")
    _add_wait_options(rag_build)
    rag_build.add_argument("--json", action="store_true")
    rag_query = _cmd(rag_sub, "query", "Query server-side project RAG.", cmd_rag_query)
    rag_query.add_argument("question")
    rag_query.add_argument("--project-id")
    rag_query.add_argument(
        "--build-if-needed",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Create/bind/import/build server RAG before querying when the local project is not ready (default: enabled).",
    )
    rag_query.add_argument("--limit", type=int, default=5, help="Max evidence hits to return.")
    rag_query.add_argument(
        "--synthesize",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Ask the backend for a grounded synthesized answer when available (default: enabled). Use --no-synthesize for faster citation audits.",
    )
    rag_query.add_argument(
        "--doi",
        action="append",
        default=[],
        help="Restrict retrieval to this DOI (repeatable). Prefer with --no-synthesize for citation audits.",
    )
    rag_query.add_argument(
        "--document-id",
        action="append",
        default=[],
        type=int,
        help="Restrict retrieval to this server document id (repeatable).",
    )
    _add_wait_options(rag_query)
    rag_query.add_argument("--json", action="store_true")
    rag_ask = _cmd(rag_sub, "ask", "Friendly alias for `rag query` with bootstrap and readable output.", cmd_rag_ask)
    rag_ask.add_argument("question")
    rag_ask.add_argument("--project-id")
    rag_ask.add_argument("--limit", type=int, default=5)
    rag_ask.add_argument("--synthesize", action=argparse.BooleanOptionalAction, default=True)
    rag_ask.add_argument("--doi", action="append", default=[], help="Restrict retrieval to this DOI (repeatable).")
    rag_ask.add_argument("--document-id", action="append", default=[], type=int, help="Restrict retrieval to this document id (repeatable).")
    _add_wait_options(rag_ask)
    rag_ask.add_argument("--json", action="store_true")
    rag_status = _cmd(rag_sub, "status", "Show RAG status.", cmd_rag_status)
    rag_status.add_argument("--project-id")
    rag_status.add_argument("--json", action="store_true")

    content = _cmd(
        sub,
        "content",
        "Read a citable project document slice by document_id/offset (literature-review evidence expansion).",
        cmd_content,
    )
    content.add_argument(
        "target",
        help="document_id, mdtero-doc-<id>, or mdtero-doc-<id>@<offset>",
    )
    content.add_argument("--project-id", help="Server project id (defaults to local project binding).")
    content.add_argument("--offset", type=int, default=None, help="Absolute char offset (overrides @offset in target).")
    content.add_argument("--limit", type=int, default=2000, help="Max characters to return (default 2000, max 8192).")
    content.add_argument("--line-start", type=int, default=None, help="Optional line-based locator start.")
    content.add_argument("--line-end", type=int, default=None, help="Optional line-based locator end.")
    content.add_argument("--json", action="store_true")

    paper = sub.add_parser("paper", help="Inspect local Markdown paper packages for agents.")
    paper.set_defaults(func=_print_nested_help(paper))
    paper_sub = paper.add_subparsers(dest="paper_command")
    paper_summary = _cmd(
        paper_sub,
        "summary",
        "Build a compact paper summary (front matter + section index + optional line range) from a Markdown file.",
        cmd_paper_summary,
    )
    paper_summary.add_argument("path", type=Path, help="Path to a paper Markdown file (usually from mdtero download).")
    paper_summary.add_argument("--range", dest="line_range", help="Optional line range like 35:67 for an excerpt.")
    paper_summary.add_argument("--json", action="store_true", help="Print machine-readable summary (default for agents).")
    paper_summary.add_argument("--json-compact", action="store_true", help="Same as --json for paper summary.")

    mcp = sub.add_parser("mcp")
    mcp.set_defaults(func=_print_nested_help(mcp))
    mcp_sub = mcp.add_subparsers(dest="mcp_command")
    mcp_briefing = _cmd(mcp_sub, "briefing", "Print the local MCP agent briefing without starting a server.", cmd_mcp_briefing)
    mcp_briefing.add_argument("--json", action="store_true")
    _cmd(mcp_sub, "serve", "Serve local project context over FastMCP.", cmd_mcp_serve)

    relay = sub.add_parser("relay")
    relay.set_defaults(func=_print_nested_help(relay))
    relay_sub = relay.add_subparsers(dest="relay_command")
    relay_serve = _cmd(
        relay_sub,
        "serve",
        "Run a campus-network relay (prefer standalone `mdtero-relay` on Win/Mac for background install).",
        cmd_relay_serve,
    )
    relay_serve.add_argument("--label", help="Optional label shown in relay status, for example 'lab-pc'.")
    relay_serve.add_argument("--json", action="store_true", help="Print machine-readable relay lifecycle events.")
    relay_status = _cmd(relay_sub, "status", "Show whether your campus relay is connected.", cmd_relay_status)
    relay_status.add_argument("--json", action="store_true")
    relay_status.add_argument("--outlet", help="Optional specific outlet label to query.")
    relay_check = _cmd(
        relay_sub,
        "check",
        "Verify the relay can fetch closed Elsevier full text (key valid + campus egress entitled).",
        cmd_relay_check,
    )
    relay_check.add_argument("--json", action="store_true", help="Print the raw entitlement-check response.")
    relay_check.add_argument("--outlet", help="Optional specific outlet label to evaluate.")
    relay_check.add_argument(
        "--no-confirm-fulltext",
        dest="confirm_fulltext",
        action="store_false",
        help="Skip the final closed-article full-text fetch (entitlement endpoint only).",
    )

    access = sub.add_parser("access", help="Local access outlets: campus relay, CARSI cookies, proxy.")
    access.set_defaults(func=_print_nested_help(access))
    access_sub = access.add_subparsers(dest="access_command")
    access_status_cmd = _cmd(access_sub, "status", "Show campus relay / CARSI / proxy outlet status.", cmd_access_status)
    access_status_cmd.add_argument("--json", action="store_true")
    access_carsi = access_sub.add_parser("carsi", help="Opt-in CARSI institutional SSO cookies (local only).")
    access_carsi.set_defaults(func=_print_nested_help(access_carsi))
    access_carsi_sub = access_carsi.add_subparsers(dest="access_carsi_command")
    carsi_enable = _cmd(access_carsi_sub, "enable", "Enable CARSI cookie injection for publisher fetches.", cmd_access_carsi_enable)
    carsi_enable.add_argument("--institution", help="Display label for your university, e.g. 'Tsinghua'.")
    carsi_enable.add_argument("--entity-id", help="Optional IdP/entity id for your institution.")
    carsi_enable.add_argument("--json", action="store_true")
    carsi_disable = _cmd(access_carsi_sub, "disable", "Disable CARSI cookie injection.", cmd_access_carsi_disable)
    carsi_disable.add_argument("--json", action="store_true")
    carsi_import = _cmd(
        access_carsi_sub,
        "import-cookies",
        "Import browser-exported SSO cookies JSON (stays on this machine).",
        cmd_access_carsi_import_cookies,
    )
    carsi_import.add_argument("--file", type=Path, required=True, help="JSON list or {cookies:[...]} with name/value/domain.")
    carsi_import.add_argument("--json", action="store_true")
    carsi_clear = _cmd(access_carsi_sub, "clear-cookies", "Delete local CARSI cookies.", cmd_access_carsi_clear_cookies)
    carsi_clear.add_argument("--json", action="store_true")

    status = _cmd(sub, "status", "Poll one task and update the current project.", cmd_status)
    status.add_argument("task_id")
    status.add_argument("--wait", action="store_true")
    _add_wait_options(status)
    status.add_argument("--json", action="store_true")
    status.add_argument("--json-compact", action="store_true", help="Print a token-light agent task summary.")
    status.add_argument("--trace", action="store_true")

    download = _cmd(sub, "download", "Download one task artifact.", cmd_download)
    download.add_argument("task_id")
    download.add_argument("artifact", nargs="?", default="paper_md")
    download.add_argument("--output-dir", type=Path, default=DEFAULT_DOWNLOAD_OUTPUT_DIR)
    download.add_argument("--filename-template", default="{author}_{year}_{shorttitle}", help="Prefer a metadata-based filename for Markdown artifacts. Use an empty string to keep the server filename.")
    download.add_argument("--manifest", action=argparse.BooleanOptionalAction, default=True, help="Write/update manifest.csv in the output directory.")
    download.add_argument("--json", action="store_true")

    agent = sub.add_parser("agent")
    agent.set_defaults(func=_print_nested_help(agent))
    agent_sub = agent.add_subparsers(dest="agent_command")
    agent_detect = _cmd(agent_sub, "detect", "Detect local agent workspaces before installing skills.", cmd_agent_detect)
    agent_detect.add_argument("--root", type=Path)
    agent_detect.add_argument("--json", action="store_true")
    agent_install = _cmd(agent_sub, "install", "Detect local agents and install Mdtero skills.", cmd_agent_install)
    agent_install.add_argument(
        "--target",
        action="append",
        choices=["codex", "claude_code", "cursor", "gemini_cli", "hermes", "opencode", "trae", "workbuddy"],
    )
    agent_install.add_argument("--root", type=Path)
    agent_install.add_argument("--all", action="store_true")
    agent_install.add_argument("--dry-run", action="store_true")
    agent_install.add_argument("--json", action="store_true")
    agent_install.add_argument("--interactive", action="store_true", help="Interactively select detected agent workspaces to configure.")
    agent_uninstall = _cmd(agent_sub, "uninstall", "Remove Mdtero skills from selected agents.", cmd_agent_uninstall)
    agent_uninstall.add_argument(
        "--target",
        action="append",
        required=True,
        choices=["codex", "claude_code", "cursor", "gemini_cli", "hermes", "opencode", "trae", "workbuddy"],
    )
    agent_uninstall.add_argument("--root", type=Path)
    agent_uninstall.add_argument("--dry-run", action="store_true")
    agent_uninstall.add_argument("--json", action="store_true")

    _cmd(sub, "tui", "Open the Textual dashboard.", cmd_tui)
    return parser


def _cmd(subparsers: Any, name: str, help_text: str, func: Any) -> argparse.ArgumentParser:
    parser = subparsers.add_parser(name, help=help_text)
    parser.set_defaults(func=func)
    return parser


def _add_wait_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--timeout", type=float, default=DEFAULT_WAIT_TIMEOUT_SECONDS, help="Seconds to wait for a task to finish when --wait is set.")
    parser.add_argument("--interval", type=float, default=DEFAULT_WAIT_INTERVAL_SECONDS, help="Seconds between task polls when --wait is set.")


def cmd_smoke(args: argparse.Namespace) -> int:
    cfg = load_config()
    if getattr(args, "api_base", None):
        cfg.api_base_url = str(args.api_base).rstrip("/")
    workdir = (args.workdir or Path(tempfile.mkdtemp(prefix="mdtero-smoke-"))).expanduser().resolve()
    workdir.mkdir(parents=True, exist_ok=True)
    payload: dict[str, Any] = {
        "status": "running",
        "command": "smoke",
        "api_base_url": cfg.api_base_url,
        "workdir": str(workdir),
        "doi": args.doi,
        "query": args.query,
        "steps": [],
        "task_ids": [],
        "translation_task_ids": [],
        "downloaded_paths": [],
        "translated_paths": [],
        "server_project_id": str(args.project_id or "").strip() or None,
        "coverage_contract": _smoke_coverage_contract(args),
        "next_commands": [
            "mdtero doctor --json",
            f"mdtero parse {args.doi} --trace --wait --timeout {int(args.timeout)} --json",
            f"mdtero translate <task-id-or-paper.md> --to {args.translate_to} --wait --timeout {int(args.timeout)} --json",
            "mdtero rag status --json",
            "mdtero mcp briefing --json",
        ],
    }

    if not cfg.is_authenticated:
        payload.update(
            {
                "status": "not_ready",
                "reason_code": "auth_missing",
                "action_hint": AUTH_MISSING_ACTION_HINT,
                "next_commands": list(AUTH_MISSING_NEXT_COMMANDS),
            }
        )
        _print_smoke_result(payload, json_output=args.json)
        return 1

    init_project(workdir, name="mdtero-smoke")
    client = MdteroClient(config=cfg, timeout=max(float(args.timeout or DEFAULT_WAIT_TIMEOUT_SECONDS), 1.0))
    terminal_failures = 0
    parse_task: dict[str, Any] | None = None
    # Hand-built namespaces from older integrations do not have --rag; retain
    # their legacy behavior while the public parser defaults to a safe smoke.
    rag_enabled = bool(getattr(args, "rag", not hasattr(args, "rag"))) and not bool(getattr(args, "skip_rag", False))
    payload["rag_requested"] = rag_enabled

    if args.skip_discovery:
        _smoke_add_step(payload, "discover", "skipped", reason_code="skipped")
    else:
        try:
            discovery = client.discover(args.query, limit=max(int(args.limit or 1), 1))
            items = discovery.get("items") if isinstance(discovery.get("items"), list) else []
            _smoke_add_step(payload, "discover", "succeeded", source=discovery.get("source"), items_count=len(items), result=discovery)
        except Exception as exc:
            terminal_failures += 1
            _smoke_add_step(payload, "discover", "failed", **_smoke_exception_payload(exc, default_reason="discovery_failed"))

    try:
        route, submission, acquisition = client.parse_with_route(args.doi)
        _enrich_parse_submission(submission)
        task_id = str(submission.get("task_id") or "").strip()
        if not task_id:
            raise RuntimeError("parse_task_id_missing")
        payload["task_ids"].append(task_id)
        add_paper(workdir, paper_from_submission(args.doi, submission, source="smoke"))
        parse_task = _wait_for_task(client, task_id, args=args)
        _enrich_task_status(parse_task)
        if parse_task.get("status") != "timeout":
            update_task(workdir, parse_task)
        _merge_waited_task_into_submission(submission, parse_task)
        parse_status = "succeeded" if parse_task.get("status") == "succeeded" else "failed"
        if parse_status != "succeeded":
            terminal_failures += 1
        _smoke_add_step(
            payload,
            "parse",
            parse_status,
            task_id=task_id,
            route_kind=route.get("route_kind"),
            acquisition_mode=route.get("acquisition_mode"),
            client_acquisition=acquisition,
            selected_provider=submission.get("selected_provider"),
            parser_strategy=submission.get("parser_strategy"),
            reason_code=submission.get("reason_code") or submission.get("error_code"),
            result=submission,
        )
    except Exception as exc:
        terminal_failures += 1
        _smoke_add_step(payload, "parse", "failed", **_smoke_exception_payload(exc, default_reason="parse_failed"))

    if args.skip_download:
        _smoke_add_step(payload, "download", "skipped", reason_code="skipped")
    elif parse_task and parse_task.get("status") == "succeeded":
        task_id = str(parse_task.get("task_id") or payload["task_ids"][-1])
        artifact = str(parse_task.get("preferred_artifact") or _preferred_parse_artifact(parse_task) or "paper_md")
        try:
            path = client.download(task_id, artifact, workdir / "downloads")
            payload["downloaded_paths"].append(str(path))
            _smoke_add_step(payload, "download", "succeeded", task_id=task_id, artifact=artifact, path=str(path))
        except Exception as exc:
            terminal_failures += 1
            _smoke_add_step(payload, "download", "failed", task_id=task_id, artifact=artifact, **_smoke_exception_payload(exc, default_reason="download_failed"))
    else:
        _smoke_add_step(payload, "download", "skipped", reason_code="parse_not_succeeded")

    if args.skip_translate:
        _smoke_add_step(payload, "translate", "skipped", reason_code="skipped")
    elif parse_task and parse_task.get("status") == "succeeded":
        task_id = str(parse_task.get("task_id") or payload["task_ids"][-1])
        try:
            translation = client.translate_task(task_id, target_language=args.translate_to)
            _enrich_translate_submission(translation)
            translation_task_id = str(translation.get("task_id") or "").strip()
            if not translation_task_id:
                raise RuntimeError("translation_task_id_missing")
            payload["translation_task_ids"].append(translation_task_id)
            final_translation = _wait_for_task(client, translation_task_id, args=args)
            _enrich_task_status(final_translation)
            translation["final_task"] = final_translation
            translation_status = "succeeded" if final_translation.get("status") == "succeeded" else "failed"
            translated_path = None
            if translation_status == "succeeded":
                translated_path = client.download(translation_task_id, "translated_md", workdir / "translations")
                payload["translated_paths"].append(str(translated_path))
            else:
                terminal_failures += 1
            _smoke_add_step(
                payload,
                "translate",
                translation_status,
                source_task_id=task_id,
                task_id=translation_task_id,
                target_language=args.translate_to,
                reason_code=final_translation.get("reason_code") or final_translation.get("error_code") or translation.get("reason_code"),
                path=str(translated_path) if translated_path else None,
                result=translation,
            )
        except Exception as exc:
            terminal_failures += 1
            _smoke_add_step(payload, "translate", "failed", task_id=task_id, target_language=args.translate_to, **_smoke_exception_payload(exc, default_reason="translate_failed"))
    else:
        _smoke_add_step(payload, "translate", "skipped", reason_code="parse_not_succeeded")

    if not rag_enabled:
        rag_skip_reason = "skipped" if bool(getattr(args, "skip_rag", False)) and not hasattr(args, "rag") else "not_requested"
        _smoke_add_step(payload, "rag", "skipped", reason_code=rag_skip_reason)
        _smoke_add_step(payload, "content", "skipped", reason_code="rag_skipped" if rag_skip_reason == "skipped" else "rag_not_requested")
    elif parse_task and parse_task.get("status") == "succeeded":
        try:
            state = load_project(workdir)
            project_id, bootstrap = _ensure_server_project_for_rag(client, workdir, state, getattr(args, "project_id", None))
            payload["server_project_id"] = project_id
            ingest = _import_succeeded_tasks_to_server_project(client, load_project(workdir), project_id)
            if ingest["failures"]:
                raise RuntimeError("server_project_import_failed")
            build = client.rag_build(project_id)
            rag_status = _wait_for_rag_ready(client, project_id, args=args)
            query = _normalize_rag_query_payload(client.rag_query(project_id, args.question), project_id=project_id, question=args.question)
            _smoke_add_step(
                payload,
                "rag",
                "succeeded",
                server_project_id=project_id,
                bootstrap=bootstrap,
                ingest=ingest,
                build=build,
                rag_status=rag_status,
                query=query,
                reason_code=query.get("reason_code") or rag_status.get("reason_code"),
            )
            content_status, content_step = _smoke_document_content_step(client, project_id, query)
            if content_status != "succeeded":
                terminal_failures += 1
            _smoke_add_step(payload, "content", content_status, **content_step)
        except Exception as exc:
            terminal_failures += 1
            _smoke_add_step(payload, "rag", "failed", server_project_id=payload.get("server_project_id"), **_smoke_exception_payload(exc, default_reason="rag_failed"))
            _smoke_add_step(payload, "content", "skipped", reason_code="rag_failed")
    else:
        _smoke_add_step(payload, "rag", "skipped", reason_code="parse_not_succeeded")
        _smoke_add_step(payload, "content", "skipped", reason_code="parse_not_succeeded")

    if not rag_enabled:
        _smoke_add_step(payload, "mcp_briefing", "skipped", reason_code="rag_skipped" if rag_skip_reason == "skipped" else "rag_not_requested")
    elif parse_task and parse_task.get("status") == "succeeded":
        try:
            from .mcp import build_agent_briefing

            briefing = build_agent_briefing(workdir)
            mcp_tools = briefing.get("mcp_tools") if isinstance(briefing.get("mcp_tools"), list) else []
            missing_tools = [tool for tool in ("agent_briefing", "server_rag_status", "server_rag_build", "rag_query") if tool not in mcp_tools]
            if missing_tools:
                raise RuntimeError(f"mcp_briefing_missing_tools:{','.join(missing_tools)}")
            _smoke_add_step(
                payload,
                "mcp_briefing",
                "succeeded",
                server_project_id=payload.get("server_project_id"),
                reason_code=briefing.get("health", {}).get("rag_reason_code") if isinstance(briefing.get("health"), dict) else None,
                project_bridge=briefing.get("project_bridge"),
                rag=briefing.get("rag"),
                mcp_tools=mcp_tools,
                mcp_tool_plan=briefing.get("mcp_tool_plan"),
                recommended_next_commands=briefing.get("recommended_next_commands"),
            )
        except Exception as exc:
            terminal_failures += 1
            _smoke_add_step(payload, "mcp_briefing", "failed", server_project_id=payload.get("server_project_id"), **_smoke_exception_payload(exc, default_reason="mcp_briefing_failed"))
    else:
        _smoke_add_step(payload, "mcp_briefing", "skipped", reason_code="parse_not_succeeded")

    payload["status"] = "succeeded" if terminal_failures == 0 else "failed"
    payload["failed_count"] = terminal_failures
    if terminal_failures == 0:
        payload["reason_code"] = "smoke_succeeded"
        payload["action_hint"] = "Smoke completed."
    else:
        _enrich_smoke_failure_summary(payload)
    _print_smoke_result(payload, json_output=args.json)
    return 0 if terminal_failures == 0 else 1


def cmd_setup(_args: argparse.Namespace) -> int:
    json_output = bool(getattr(_args, "json", False))
    console = Console()
    if json_output:
        return _cmd_setup_json(_args)
    console.rule("[bold]Mdtero setup")
    cfg = load_config()
    headless_auth = False
    api_key_arg = getattr(_args, "api_key", None)
    if api_key_arg is not None:
        headless_auth = True
        cfg.api_key = _api_key_from_arg_or_prompt(api_key_arg, console=console)
        if not cfg.api_key:
            return 2
        if _save_verified_api_key(cfg, console=console, json_output=False, prefix=None, announce=False) != 0:
            return 1
        console.print("Step 1: saved verified API-key login for this machine.")
    elif cfg.is_authenticated:
        console.print(f"Step 1: using existing API-key login from {cfg.api_key_source}.")
        headless_auth = cfg.api_key_source == "MDTERO_API_KEY"
    else:
        console.print("Step 1: authenticate.")
        if Confirm.ask("Open browser OAuth login for this machine?", default=True):
            result = _login_with_browser(cfg, console, timeout_seconds=180.0, no_browser=False, save=False)
            cfg.api_key = result.api_key
            if _save_verified_api_key(cfg, console=console, json_output=False, prefix=result.prefix, announce=False) != 0:
                return 1
            if result.prefix:
                console.print(f"Saved verified web login API key ({result.prefix}).")
            else:
                console.print("Saved verified web login API key.")
        else:
            console.print("Use API-key login for headless servers or remote shells where browser OAuth cannot call back to this machine.")
            cfg.api_key = _normalize_api_key_arg(Prompt.ask("Paste Mdtero API key", password=True), console=console)
            if not cfg.api_key:
                return 2
            if _save_verified_api_key(cfg, console=console, json_output=False, prefix=None, announce=False) != 0:
                return 1
            headless_auth = True
            console.print("Step 1: saved verified API-key login for this machine.")
    _configure_academic(cfg, console)
    _configure_detected_agent_skills(console, skip_prompt=headless_auth)
    local_access = ensure_local_access(cfg)
    if local_access.get("status") in {"ready", "installed"}:
        console.print("Local access helper: ready for eligible campus/browser routes.")
    elif local_access.get("status") == "unavailable":
        console.print("Local access helper: unavailable; CLI/API routes remain available.")
    console.print("\n[bold green]Configuration complete.[/bold green]")
    _print_next_steps(console)
    return 0


def _cmd_setup_json(_args: argparse.Namespace) -> int:
    cfg = load_config()
    api_key_arg = getattr(_args, "api_key", None)
    auth_mode = "existing"
    saved_config = False
    existing_non_tty_hint: str | None = None
    if api_key_arg is not None:
        prompt_console = Console(stderr=True)
        raw_key = api_key_arg
        if api_key_arg == API_KEY_PROMPT_SENTINEL:
            if not sys.stdin.isatty():
                if cfg.is_authenticated:
                    existing_non_tty_hint = (
                        f"Existing Mdtero credentials from {cfg.api_key_source} are already active; "
                        "skipped the interactive API-key prompt in non-TTY mode."
                    )
                else:
                    payload = _setup_summary_payload(cfg, auth_mode="api_key", headless=True, saved_config=False)
                    payload.update(
                        {
                            "status": "failed",
                            "reason_code": "api_key_prompt_requires_tty",
                            "action_hint": (
                                "Cannot prompt for an API key without an interactive TTY. "
                                "Run `MDTERO_API_KEY=<key> mdtero setup --json`, run `mdtero setup --api-key --json` "
                                "in an interactive terminal, or run `mdtero login` on a workstation."
                            ),
                            "next_commands": [
                                "MDTERO_API_KEY=<key> mdtero setup --json",
                                "mdtero login",
                                "mdtero doctor --json",
                            ],
                        }
                    )
                    print(json.dumps(redact_sensitive_payload(payload), indent=2, ensure_ascii=False))
                    return 2
            else:
                raw_key = Prompt.ask("Paste Mdtero API key", password=True, console=prompt_console)
        if existing_non_tty_hint is None:
            key = _normalize_api_key_arg(str(raw_key or ""), console=prompt_console)
            if not key:
                payload = _setup_summary_payload(cfg, auth_mode="api_key", headless=True, saved_config=False)
                payload.update({"status": "failed", "reason_code": "api_key_empty", "action_hint": "Rerun `mdtero setup --api-key --json` and paste a non-empty Mdtero API key."})
                print(json.dumps(redact_sensitive_payload(payload), indent=2, ensure_ascii=False))
                return 2
            cfg.api_key = key
            remote = _doctor_remote_auth(cfg)
            if remote.get("status") != "ok":
                cfg.api_key = None
                payload = _setup_summary_payload(cfg, auth_mode="api_key", headless=True, saved_config=False)
                payload.update(
                    {
                        "status": "failed",
                        "reason_code": str(remote.get("reason_code") or remote.get("error_code") or "authentication_failed"),
                        "action_hint": str(remote.get("action_hint") or AUTH_MISSING_ACTION_HINT),
                        "remote_auth": remote,
                        "next_commands": list(AUTH_REPAIR_NEXT_COMMANDS),
                    }
                )
                print(json.dumps(redact_sensitive_payload(payload), indent=2, ensure_ascii=False))
                return 1
            save_config(cfg)
            auth_mode = "api_key"
            saved_config = True
    elif not cfg.is_authenticated:
        payload = _setup_summary_payload(cfg, auth_mode="missing", headless=False, saved_config=False)
        payload.update({
            "status": "missing_auth",
            "reason_code": "auth_missing",
            "action_hint": AUTH_MISSING_ACTION_HINT,
        })
        print(json.dumps(redact_sensitive_payload(payload), indent=2, ensure_ascii=False))
        return 1
    headless = api_key_arg is not None or cfg.api_key_source == "MDTERO_API_KEY"
    local_access = ensure_local_access(cfg)
    payload = _setup_summary_payload(
        cfg,
        auth_mode=auth_mode,
        headless=headless,
        saved_config=saved_config,
        local_access=local_access,
    )
    if existing_non_tty_hint is not None:
        payload["status"] = "ok"
        payload["action_hint"] = existing_non_tty_hint
    print(json.dumps(redact_sensitive_payload(payload), indent=2, ensure_ascii=False))
    return 0


def _setup_summary_payload(
    cfg: MdteroConfig,
    *,
    auth_mode: str,
    headless: bool,
    saved_config: bool,
    local_access: dict[str, Any] | None = None,
) -> dict[str, Any]:
    academic = _academic_config_summary(cfg, path=config_path(), saved=False)
    dependencies = _local_dependency_summary()
    agent_status: list[dict[str, Any]] = []
    agent_detection_skipped = bool(headless)
    if not agent_detection_skipped:
        from .agent import detect_target_status

        agent_status = [
            {
                "target": item.target,
                "label": item.label,
                "detected": item.detected,
                "installed": item.installed,
                "install_command": item.install_command,
                "selection_index": item.selection_index,
            }
            for item in detect_target_status()
        ]
    configured_academic = academic["configured"]
    next_command_groups = _next_step_command_groups()
    return {
        "status": "configured" if cfg.is_authenticated else "missing_auth",
        "reason_code": "setup_configured" if cfg.is_authenticated else "auth_missing",
        "config_path": str(config_path()),
        "saved_config": saved_config,
        "authenticated": cfg.is_authenticated,
        "auth_source": cfg.api_key_source,
        "auth_mode": auth_mode,
        "headless": headless,
        "academic": {
            "configured": configured_academic,
            "discover_source": academic["discover_source"],
            "application_links": academic["application_links"],
        },
        "dependencies": dependencies,
        "local_access": local_access or local_access_status(),
        "agents": {
            "detection_skipped": agent_detection_skipped,
            "status": agent_status,
            "detected_count": sum(1 for item in agent_status if item["detected"]),
            "installed_count": sum(1 for item in agent_status if item["installed"]),
            "next_commands": ["mdtero agent detect --json", "mdtero agent install --interactive"],
        },
        "input_routes": build_input_route_contract(),
        "next_commands": [
            "mdtero doctor --json",
            "mdtero config academic --json",
            "mdtero discover \"<topic>\" --limit 5 --json",
            "mdtero parse 10.48550/arXiv.1706.03762 --trace --wait --timeout 300 --json",
            "mdtero rag query \"<question>\" --build-if-needed --json",
            "mdtero mcp briefing --json",
        ],
        "next_command_groups": next_command_groups,
        "onboarding_checklist": build_onboarding_checklist(
            authenticated=cfg.is_authenticated,
            headless=headless,
            academic=academic,
            dependencies=dependencies,
            agent_status=agent_status,
            agent_detection_skipped=agent_detection_skipped,
        ),
    }


def _local_dependency_summary() -> dict[str, Any]:
    modules = {
        "curl_cffi": {
            "import_name": "curl_cffi.requests",
            "capability": "local publisher route acquisition",
        },
        "fastmcp": {
            "import_name": "fastmcp",
            "capability": "local MCP server for agents",
        },
        "pyzotero": {
            "import_name": "pyzotero",
            "capability": "Zotero import and sync",
        },
    }
    checks: dict[str, Any] = {}
    missing: list[str] = []
    for name, meta in modules.items():
        import_name = str(meta["import_name"])
        try:
            available = importlib.util.find_spec(import_name) is not None
        except (ImportError, AttributeError, ValueError):
            available = False
        checks[name] = {
            "status": "ok" if available else "missing",
            "import_name": import_name,
            "capability": meta["capability"],
        }
        if not available:
            missing.append(name)
    return {
        "ready": not missing,
        "missing": missing,
        "checks": checks,
        "install_command": "uv tool install --upgrade mdtero",
        "installer_command": "curl -Ls https://mdtero.com/install.sh | sh",
        "update_command": "uv tool upgrade mdtero",
        "mirror_update_command": "uv tool upgrade --index-url https://pypi.tuna.tsinghua.edu.cn/simple mdtero",
        "repair_command": "uv tool install --force --reinstall mdtero",
        "pipx_install_command": "pipx install mdtero",
        "pipx_update_command": "pipx upgrade mdtero",
        "pip_user_install_command": "python3 -m pip install --user --upgrade mdtero",
        "pypi_install_command": "uv tool install --upgrade mdtero",
        "mirror_install_command": "uv tool install --upgrade --index-url https://pypi.tuna.tsinghua.edu.cn/simple mdtero",
        "github_fallback_command": "uv tool install --force --reinstall git+https://github.com/JonbinC/doi2md.git",
        "doctor_command": "mdtero doctor --json",
    }


def _install_boundary_summary() -> dict[str, Any]:
    service_spec = None
    try:
        service_spec = importlib.util.find_spec("service")
    except (ImportError, AttributeError, ValueError):
        service_spec = None
    service_origin = getattr(service_spec, "origin", None) if service_spec is not None else None
    mdtero_executable = shutil.which("mdtero")
    status = "ok"
    action_hint = "Public Mdtero CLI package is active."
    if service_origin:
        status = "mixed_environment"
        action_hint = "A top-level backend `service` package is importable in this Python environment. Repair the public CLI with `uv tool install --force --reinstall mdtero` or `curl -Ls https://mdtero.com/install.sh | sh`."
    return {
        "status": status,
        "package": "mdtero",
        "version": __version__,
        "entrypoint": mdtero_executable,
        "backend_service_importable": bool(service_origin),
        "backend_service_origin": str(service_origin) if service_origin else None,
        "action_hint": action_hint,
        "next_commands": [
            "uv tool upgrade mdtero",
            "uv tool upgrade --index-url https://pypi.tuna.tsinghua.edu.cn/simple mdtero",
            "uv tool install --upgrade mdtero",
            "curl -Ls https://mdtero.com/install.sh | sh",
            "mdtero doctor --json",
        ],
    }


def cmd_login(args: argparse.Namespace) -> int:
    cfg = load_config()
    console = Console()
    json_output = bool(getattr(args, "json", False))
    if args.api_key is None and cfg.is_authenticated:
        remote = _doctor_remote_auth(cfg)
        if remote.get("status") in {"ok", "unverified"}:
            payload = _login_result_payload(
                cfg,
                status="already_authenticated" if remote.get("status") == "ok" else "already_authenticated_unverified",
                remote_auth=remote,
                saved_config=False,
            )
            return _emit_login_result(payload, console=console, json_output=json_output)
    if args.api_key is not None:
        cfg.api_key = _api_key_from_arg_or_prompt(args.api_key, console=console)
        if not cfg.api_key:
            payload = {
                "status": "failed",
                "reason_code": "api_key_empty",
                "authenticated": False,
                "action_hint": AUTH_MISSING_ACTION_HINT,
                "next_commands": list(AUTH_MISSING_NEXT_COMMANDS),
            }
            return _emit_login_result(payload, console=console, json_output=json_output, exit_code=2)
        return _save_verified_api_key(cfg, console=console, json_output=json_output, prefix=None)
    result = _login_with_browser(cfg, console, timeout_seconds=args.timeout, no_browser=args.no_browser, save=False)
    if result is None:
        return 1
    cfg.api_key = result.api_key
    return _save_verified_api_key(cfg, console=console, json_output=json_output, prefix=result.prefix)


def _api_key_from_arg_or_prompt(value: str | None, *, console: Console) -> str | None:
    if value == API_KEY_PROMPT_SENTINEL:
        if not sys.stdin.isatty():
            console.print(
                "[red]No TTY for API key prompt. Pass `--api-key <key>`, set MDTERO_API_KEY, "
                "or run `mdtero login` on a workstation.[/red]"
            )
            return None
        value = Prompt.ask("Paste Mdtero API key", password=True, console=console)
    return _normalize_api_key_arg(str(value or ""), console=console)


def _normalize_api_key_arg(value: str, *, console: Console) -> str | None:
    key = str(value or "").strip()
    if not key:
        console.print("[red]API key cannot be empty.[/red]")
        return None
    return key


def _save_verified_api_key(
    cfg: MdteroConfig,
    *,
    console: Console,
    json_output: bool,
    prefix: str | None,
    announce: bool = True,
) -> int:
    remote = _doctor_remote_auth(cfg)
    if remote.get("status") == "failed":
        cfg.api_key = None
        payload = _login_result_payload(
            cfg,
            status="failed",
            remote_auth=remote,
            saved_config=False,
            reason_code=str(remote.get("reason_code") or remote.get("error_code") or "authentication_failed"),
            action_hint=str(remote.get("action_hint") or "API key was rejected. Create a fresh key in the dashboard and rerun login."),
            next_commands=list(AUTH_REPAIR_NEXT_COMMANDS),
        )
        return _emit_login_result(payload, console=console, json_output=json_output, exit_code=1)
    if remote.get("status") == "unverified":
        cfg.api_key = None
        payload = _login_result_payload(
            cfg,
            status="failed",
            remote_auth=remote,
            saved_config=False,
            reason_code=str(remote.get("reason_code") or "api_connectivity_failed"),
            action_hint=str(remote.get("action_hint") or "Could not verify the API key against the server. Check connectivity and retry."),
            next_commands=list(AUTH_REPAIR_NEXT_COMMANDS),
        )
        return _emit_login_result(payload, console=console, json_output=json_output, exit_code=1)
    path = save_config(cfg)
    if not announce and not json_output:
        return 0
    payload = _login_result_payload(
        cfg,
        status="authenticated",
        remote_auth=remote,
        saved_config=True,
        saved_path=str(path),
        prefix=prefix,
    )
    return _emit_login_result(payload, console=console, json_output=json_output)


def _login_result_payload(
    cfg: MdteroConfig,
    *,
    status: str,
    remote_auth: dict[str, Any] | None = None,
    saved_config: bool,
    saved_path: str | None = None,
    prefix: str | None = None,
    reason_code: str | None = None,
    action_hint: str | None = None,
    next_commands: list[str] | None = None,
) -> dict[str, Any]:
    remote_auth = remote_auth or {}
    authenticated = status.startswith("already_authenticated") or status == "authenticated"
    payload: dict[str, Any] = {
        "status": status,
        "authenticated": authenticated and remote_auth.get("status") != "failed",
        "auth_source": cfg.api_key_source if authenticated else None,
        "saved_config": saved_config,
        "config_path": saved_path or str(config_path()),
        "remote_auth": {
            "status": remote_auth.get("status"),
            "email": remote_auth.get("email"),
            "wallet_balance_display": remote_auth.get("wallet_balance_display"),
            "reason_code": remote_auth.get("reason_code") or remote_auth.get("error_code"),
        },
        "next_commands": next_commands
        or (
            ["mdtero doctor --json", "mdtero parse <doi-or-url> --wait --timeout 300 --json"]
            if authenticated
            else list(AUTH_MISSING_NEXT_COMMANDS)
        ),
    }
    if reason_code:
        payload["reason_code"] = reason_code
    if action_hint:
        payload["action_hint"] = action_hint
    if prefix:
        payload["api_key_prefix"] = prefix
    if authenticated and remote_auth.get("status") == "ok":
        payload["action_hint"] = action_hint or "Auth is ready. Run `mdtero doctor --json` before parse/translate work."
    return payload


def _emit_login_result(
    payload: dict[str, Any],
    *,
    console: Console,
    json_output: bool,
    exit_code: int = 0,
) -> int:
    safe = redact_sensitive_payload(payload)
    if json_output:
        print(json.dumps(safe, indent=2, ensure_ascii=False))
        return exit_code
    status = str(payload.get("status") or "")
    if status == "already_authenticated":
        email = ((payload.get("remote_auth") or {}).get("email") or "").strip()
        detail = f" ({email})" if email else ""
        console.print(f"Already authenticated{detail}. Skipping browser login.")
    elif status == "already_authenticated_unverified":
        console.print("An API key is already configured, but the server could not be reached to verify it.")
        console.print(str(payload.get("action_hint") or "Check connectivity and rerun `mdtero doctor --json`."))
    elif status == "authenticated":
        prefix = str(payload.get("api_key_prefix") or "").strip()
        path = str(payload.get("config_path") or "")
        if prefix:
            console.print(f"Saved verified API key ({prefix}) to {path}")
        else:
            console.print(f"Saved verified API key to {path}")
    else:
        console.print(f"[red]Login failed:[/red] {payload.get('reason_code') or payload.get('status')}")
        if payload.get("action_hint"):
            console.print(str(payload["action_hint"]))
    next_commands = [str(command) for command in payload.get("next_commands") or [] if str(command).strip()]
    if next_commands:
        console.print("Next:")
        for command in next_commands[:4]:
            console.print(f"  {command}")
    return exit_code


def _login_with_browser(
    cfg: MdteroConfig,
    console: Console,
    *,
    timeout_seconds: float,
    no_browser: bool,
    save: bool = True,
):
    if no_browser:
        console.print("Printing a loopback web-login URL instead of opening a browser.")
        console.print(
            "Use `mdtero setup --api-key --json` for remote/headless servers where 127.0.0.1 cannot receive the browser callback."
        )
        console.print("Open the URL below from a browser that can reach this machine's loopback callback. Waiting for the callback...")
        opener = lambda url: console.print(f"  {url}")
    else:
        console.print(f"Opening {cfg.site_base_url}/auth for Mdtero web login...")
        opener = None
    result = (
        run_web_login(cfg.site_base_url, timeout_seconds=timeout_seconds, open_browser=opener)
        if opener
        else run_web_login(cfg.site_base_url, timeout_seconds=timeout_seconds)
    )
    if not save:
        return result
    cfg.api_key = result.api_key
    path = save_config(cfg)
    if result.prefix:
        console.print(f"Saved web login API key ({result.prefix}) to {path}")
    else:
        console.print(f"Saved web login API key to {path}")
    return result


def cmd_doctor(_args: argparse.Namespace) -> int:
    cfg = load_config()
    remote_auth = _doctor_remote_auth(cfg)
    relay_status = _doctor_relay_status(cfg, remote_auth=remote_auth)
    root = Path.cwd()
    server_rag_status = _doctor_server_rag_status(cfg, root, remote_auth=remote_auth)
    server_pdf_fallback = _doctor_server_pdf_fallback(cfg, remote_auth=remote_auth)
    install_boundary = _install_boundary_summary()
    rows = _doctor_rows(
        cfg,
        root,
        remote_auth=remote_auth,
        server_rag_status=server_rag_status,
        relay_status=relay_status,
        server_pdf_fallback=server_pdf_fallback,
        install_boundary=install_boundary,
    )
    payload = _doctor_payload(
        cfg,
        root,
        rows,
        remote_auth=remote_auth,
        server_rag_status=server_rag_status,
        relay_status=relay_status,
        server_pdf_fallback=server_pdf_fallback,
        install_boundary=install_boundary,
    )
    if getattr(_args, "json", False) or getattr(_args, "json_compact", False):
        payload_out = compact_agent_payload(payload) if getattr(_args, "json_compact", False) else payload
        print(json.dumps(payload_out, indent=2, ensure_ascii=False))
        return 0 if payload["status"] == "ok" else 1
    console = Console()
    table = Table("Check", "Status", "Detail")
    for row in rows:
        table.add_row(*row)
    console.print(table)
    _print_doctor_human_footer(console, payload)
    return 0 if cfg.is_authenticated and remote_auth.get("status") != "failed" else 1


def _print_doctor_human_footer(console: Console, payload: dict[str, Any]) -> None:
    next_commands = [str(command).strip() for command in payload.get("next_commands") or [] if str(command).strip()]
    install_boundary = payload.get("install_boundary") if isinstance(payload.get("install_boundary"), dict) else {}
    upgrade_command = ""
    for command in install_boundary.get("next_commands") or []:
        text = str(command).strip()
        if text.startswith("uv tool upgrade"):
            upgrade_command = text
            break
    if next_commands:
        console.print("\nNext:")
        for command in next_commands[:5]:
            console.print(f"  {command}")
    if upgrade_command:
        console.print(f"\nUpgrade when needed: {upgrade_command}")


def _doctor_rows(
    cfg: MdteroConfig,
    root: Path,
    *,
    remote_auth: dict[str, Any] | None = None,
    server_rag_status: dict[str, Any] | None = None,
    relay_status: dict[str, Any] | None = None,
    server_pdf_fallback: dict[str, Any] | None = None,
    install_boundary: dict[str, Any] | None = None,
) -> list[tuple[str, str, str]]:
    remote_auth = remote_auth or _doctor_remote_auth(cfg)
    relay_status = relay_status if relay_status is not None else _doctor_relay_status(cfg, remote_auth=remote_auth)
    install_boundary = install_boundary if install_boundary is not None else _install_boundary_summary()
    api_key_status = "ok" if cfg.is_authenticated else "missing"
    api_key_detail = cfg.api_key_source
    if remote_auth.get("status") == "failed":
        api_key_status = "invalid"
        api_key_detail = str(remote_auth.get("reason_code") or remote_auth.get("error_code") or "authentication_failed")
    rows = [
        ("API key", api_key_status, api_key_detail),
        ("Config", "ok" if config_path().exists() else "not created", str(config_path())),
        ("API base", "ok", cfg.api_base_url),
        ("Proxy", "required" if cfg.campus_proxy_required else ("configured" if cfg.effective_proxy_url else "optional"), _proxy_config_detail(cfg)),
        _local_access_row(),
        ("Campus relay", "online" if relay_status.get("connected") else ("offline" if relay_status.get("status") != "skipped" else "optional"), _relay_config_detail(relay_status)),
        doctor_access_row(cfg, relay_connected=bool(relay_status.get("connected"))),
        ("Install boundary", str(install_boundary["status"]), str(install_boundary["action_hint"])),
        ("PDF fallback", _doctor_pdf_fallback_row_status(server_pdf_fallback=server_pdf_fallback), _doctor_pdf_fallback_row_detail(server_pdf_fallback=server_pdf_fallback)),
        _dependency_check_row("curl_cffi", import_name="curl_cffi.requests", ok_detail="local route acquisition", missing_detail="httpx fallback only"),
        _dependency_check_row("FastMCP", import_name="fastmcp", ok_detail="MCP server available", missing_detail="install mdtero with FastMCP support"),
        _dependency_check_row("pyzotero", import_name="pyzotero", ok_detail="Zotero client available", missing_detail="Zotero import/sync unavailable"),
        ("Discovery", "local", "OpenAlex by default; free_core/all opt-in; keys optional"),
        _doctor_discovery_keys_row(cfg),
        ("Zotero config", "ok" if _zotero_configured(cfg) else "optional", _zotero_config_detail(cfg)),
    ]
    current_project = project_path(root)
    rows.append(("Project", "ok" if current_project.exists() else "not initialized", str(current_project)))
    if current_project.exists():
        rows.extend(_doctor_project_rows(root, server_rag_status=server_rag_status))
    return rows


def _local_access_row() -> tuple[str, str, str]:
    payload = local_access_status()
    status = str(payload.get("status") or "unknown")
    mapped = "ready" if status == "ready" else ("available" if status == "available" else ("optional" if status == "not_applicable" else status))
    return ("Local access", mapped, str(payload.get("action_hint") or ""))


def _doctor_payload(
    cfg: MdteroConfig,
    root: Path,
    rows: list[tuple[str, str, str]],
    *,
    remote_auth: dict[str, Any] | None = None,
    server_rag_status: dict[str, Any] | None = None,
    relay_status: dict[str, Any] | None = None,
    server_pdf_fallback: dict[str, Any] | None = None,
    install_boundary: dict[str, Any] | None = None,
) -> dict[str, Any]:
    row_payload = [{"check": check, "status": status, "detail": detail} for check, status, detail in rows]
    remote_auth = remote_auth or _doctor_remote_auth(cfg)
    relay_status = relay_status if relay_status is not None else _doctor_relay_status(cfg, remote_auth=remote_auth)
    install_boundary = install_boundary if install_boundary is not None else _install_boundary_summary()
    status = "ok" if cfg.is_authenticated else "missing_auth"
    if remote_auth.get("status") == "failed":
        status = "invalid_auth"
    payload: dict[str, Any] = {
        "status": status,
        "authenticated": cfg.is_authenticated and remote_auth.get("status") != "failed",
        "api_key_source": cfg.api_key_source,
        "remote_auth": remote_auth,
        "config_path": str(config_path()),
        "api_base_url": cfg.api_base_url,
        "proxy": _proxy_config_payload(cfg),
        "local_access": local_access_status(),
        "relay": relay_status,
        "access": access_status(cfg, relay_connected=bool(relay_status.get("connected"))),
        "install_boundary": install_boundary,
        "checks": row_payload,
        "dependencies": {
            "curl_cffi": _doctor_row_status(rows, "curl_cffi"),
            "fastmcp": _doctor_row_status(rows, "FastMCP"),
            "pyzotero": _doctor_row_status(rows, "pyzotero"),
        },
        "academic": {
            "elsevier_api_key": bool((cfg.academic.elsevier_api_key or "").strip()),
            "wiley_tdm_token": bool((cfg.academic.wiley_tdm_token or "").strip()),
            "openalex_api_key": bool((cfg.academic.openalex_api_key or "").strip()),
            "semantic_scholar_api_key": bool((cfg.academic.semantic_scholar_api_key or "").strip()),
            "unpaywall_email": bool((cfg.academic.unpaywall_email or "").strip()),
            "core_api_key": bool((cfg.academic.core_api_key or "").strip()),
            "keys_optional": True,
            "discover_source": "auto_openalex",
            "discovery_providers": "openalex",
            "discovery_providers_broad": "free_core",
            "discovery_enrich_default": "semantic_scholar",
            "discovery_entity_types": ["publication", "trial"],
            "discovery_key_hints": _discovery_key_hints(cfg),
            "discovery_capability_matrix": provider_capability_matrix(),
        },
        "zotero": {
            "configured": _zotero_configured(cfg),
            "library_id": cfg.zotero.library_id,
            "library_type": cfg.zotero.library_type,
        },
        "project": _doctor_project_payload(root, server_rag_status=server_rag_status),
        "pdf_fallback": _doctor_pdf_fallback_payload(server_pdf_fallback=server_pdf_fallback),
        "next_commands": _doctor_auth_next_commands(cfg, remote_auth),
    }
    project_next = payload["project"].get("next_commands") if isinstance(payload.get("project"), dict) else None
    if status != "invalid_auth" and isinstance(project_next, list):
        payload["next_commands"] = _dedupe_string_list([*payload["next_commands"], *project_next])
    return payload


def _doctor_pdf_fallback_row_status(*, server_pdf_fallback: dict[str, Any] | None = None) -> str:
    local_mineru = bool(str(os.environ.get("MINERU_API_TOKEN") or "").strip())
    server_mineru = _doctor_server_engine_status(server_pdf_fallback, "mineru_precision")
    if server_mineru == "ready":
        return "mineru_ready"
    if local_mineru:
        return "mineru_ready_local"
    return "mineru_unconfigured"


def _doctor_pdf_fallback_row_detail(*, server_pdf_fallback: dict[str, Any] | None = None) -> str:
    grobid_enabled = str(os.environ.get("MDTERO_ENABLE_GROBID_PDF_PROVIDER") or "").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }
    local_mineru = bool(str(os.environ.get("MINERU_API_TOKEN") or "").strip())
    server_mineru = _doctor_server_engine_status(server_pdf_fallback, "mineru_precision")
    server_grobid = _doctor_server_engine_status(server_pdf_fallback, "grobid")
    if server_mineru == "ready":
        base = "Server MinerU precision is ready"
    elif local_mineru:
        base = "MinerU precision is configured locally"
    else:
        base = "Server MinerU is checked after Mdtero login; no local parser key is required"
    if server_pdf_fallback and server_pdf_fallback.get("status") == "ok":
        if server_grobid == "disabled":
            return f"{base}; server GROBID PDF is retired unless opted in"
        if server_grobid in {"ready", "unhealthy", "unreachable", "unconfigured"}:
            return f"{base}; server GROBID PDF status={server_grobid}"
    if grobid_enabled:
        return f"{base}; GROBID opt-in enabled locally (server-managed)"
    return f"{base}; GROBID PDF is temporarily retired unless explicitly opted in"


def _doctor_server_engine_status(server_pdf_fallback: dict[str, Any] | None, engine: str) -> str | None:
    if not isinstance(server_pdf_fallback, dict) or server_pdf_fallback.get("status") != "ok":
        return None
    engines = server_pdf_fallback.get("engines")
    if not isinstance(engines, dict):
        return None
    payload = engines.get(engine)
    if not isinstance(payload, dict):
        return None
    return str(payload.get("status") or "").strip() or None


def _doctor_server_pdf_fallback(cfg: MdteroConfig, *, remote_auth: dict[str, Any]) -> dict[str, Any] | None:
    if not cfg.is_authenticated or remote_auth.get("status") == "failed":
        return None
    try:
        payload = MdteroClient(config=cfg, timeout=10.0).pdf_providers_health()
    except (MdteroApiError, httpx.HTTPError) as exc:
        failure = _relay_failure_payload(exc) if isinstance(exc, (MdteroApiError, httpx.HTTPError)) else {"message": str(exc)}
        return {
            "status": "unverified",
            "reason_code": failure.get("reason_code") or failure.get("error_code") or "pdf_providers_unavailable",
            "action_hint": "Could not verify server PDF provider health.",
            "next_commands": ["mdtero doctor --json"],
            "detail": failure,
        }
    return {"status": "ok", **payload}


def _doctor_pdf_fallback_payload(*, server_pdf_fallback: dict[str, Any] | None = None) -> dict[str, Any]:
    grobid_enabled = str(os.environ.get("MDTERO_ENABLE_GROBID_PDF_PROVIDER") or "").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }
    mineru_configured = bool(str(os.environ.get("MINERU_API_TOKEN") or "").strip())
    provider_order = str(os.environ.get("MDTERO_PDF_PROVIDER_ORDER") or "").strip()
    payload: dict[str, Any] = {
        "default_provider": "mineru_precision",
        "automatic_fallback_enabled": False,
        "configured_provider_order": [item.strip() for item in provider_order.split(",") if item.strip()]
        or ["mineru_precision"],
        "grobid_opt_in_required": not grobid_enabled,
        "local": {
            "mineru_configured": mineru_configured,
            "grobid_opt_in_enabled": grobid_enabled,
        },
        "engines": {
            "mineru_precision": {
                "status": "ready" if mineru_configured else "unconfigured",
                "configured": mineru_configured,
                "reason": "available" if mineru_configured else "MINERU_API_TOKEN is not configured",
            },
            "grobid": {
                "status": "disabled" if not grobid_enabled else "server_managed",
                "reason": "temporarily_retired" if not grobid_enabled else "requires_server_health",
                "detail": "Set MDTERO_ENABLE_GROBID_PDF_PROVIDER=1 to opt in on the server",
            },
        },
    }
    if isinstance(server_pdf_fallback, dict):
        payload["server"] = server_pdf_fallback
        if server_pdf_fallback.get("status") == "ok":
            payload["default_provider"] = str(server_pdf_fallback.get("default_engine") or payload["default_provider"])
            payload["automatic_fallback_enabled"] = bool(server_pdf_fallback.get("automatic_fallback_enabled"))
            server_order = server_pdf_fallback.get("configured_provider_order")
            if isinstance(server_order, list) and server_order:
                payload["configured_provider_order"] = server_order
            payload["grobid_opt_in_required"] = bool(server_pdf_fallback.get("grobid_opt_in_required"))
            server_engines = server_pdf_fallback.get("engines")
            if isinstance(server_engines, dict):
                payload["engines"] = server_engines
    return payload


def _doctor_remote_auth(cfg: MdteroConfig) -> dict[str, Any]:
    if not cfg.is_authenticated:
        return {
            "status": "missing",
            "action_hint": AUTH_MISSING_ACTION_HINT,
            "next_commands": list(AUTH_MISSING_NEXT_COMMANDS),
        }
    try:
        usage = MdteroClient(config=cfg, timeout=10.0).usage()
    except MdteroApiError as exc:
        return {**exc.payload, "status": "failed"}
    except httpx.HTTPError as exc:
        return {
            "status": "unverified",
            "error_code": "api_connectivity_failed",
            "reason_code": "api_connectivity_failed",
            "detail": str(exc),
            "action_hint": "API key exists locally, but Mdtero could not verify it against the server. Check connectivity and rerun `mdtero doctor --json`.",
            "next_commands": ["mdtero doctor --json"],
        }
    return {
        "status": "ok",
        "email": usage.get("email"),
        "wallet_balance_display": usage.get("wallet_balance_display"),
    }


def _relay_failure_payload(exc: MdteroApiError | httpx.HTTPError) -> dict[str, Any]:
    if isinstance(exc, MdteroApiError):
        return exc.payload
    if isinstance(exc, httpx.HTTPStatusError):
        return api_failure_payload(exc, method=exc.request.method, path=exc.request.url.path)
    return {
        "status": "failed",
        "reason_code": "relay_status_unavailable",
        "error_code": "relay_status_unavailable",
        "message": str(exc),
    }


def _doctor_relay_status(cfg: MdteroConfig, *, remote_auth: dict[str, Any]) -> dict[str, Any]:
    if not cfg.is_authenticated or remote_auth.get("status") == "failed":
        return {
            "status": "skipped",
            "connected": False,
            "action_hint": "Configure Mdtero auth before checking campus relay status.",
            "next_commands": [*AUTH_MISSING_NEXT_COMMANDS, "mdtero relay serve"],
        }
    try:
        payload = MdteroClient(config=cfg, timeout=10.0)._request("GET", "/api/v1/relay/status")
    except (MdteroApiError, httpx.HTTPError) as exc:
        failure = _relay_failure_payload(exc)
        return {
            "status": "unverified",
            "connected": False,
            "reason_code": failure.get("reason_code") or failure.get("error_code") or "relay_status_unavailable",
            "action_hint": "Could not verify campus relay status against the server.",
            "next_commands": ["mdtero relay status --json", "mdtero relay serve"],
            "detail": failure,
        }
    return {
        "status": "online" if payload.get("connected") else "offline",
        **payload,
    }


def _relay_config_detail(relay_status: dict[str, Any]) -> str:
    if relay_status.get("status") == "skipped":
        return "auth required"
    if relay_status.get("connected"):
        outlet = relay_status.get("outlet") if isinstance(relay_status.get("outlet"), dict) else {}
        label = str(relay_status.get("label") or "").strip()
        parts = [part for part in (label or None, outlet.get("asn"), outlet.get("city")) if part]
        return " / ".join(str(part) for part in parts) or "connected"
    return str(relay_status.get("action_hint") or "run mdtero relay serve on campus")


def _doctor_server_rag_status(cfg: MdteroConfig, root: Path, *, remote_auth: dict[str, Any]) -> dict[str, Any] | None:
    if not cfg.is_authenticated or remote_auth.get("status") == "failed":
        return None
    try:
        state = load_project(root)
    except Exception:
        return None
    project_id = str(state.server_project_id or "").strip()
    if not project_id:
        return None
    try:
        status = MdteroClient(config=cfg, timeout=10.0).rag_status(project_id)
    except (MdteroApiError, httpx.HTTPError) as exc:
        return {
            "status": "unavailable",
            "reason_code": "server_rag_status_unavailable",
            "server_project_id": project_id,
            "error_type": exc.__class__.__name__,
            "action_hint": "Server RAG status could not be fetched during doctor. Rerun `mdtero rag status --json` or check API connectivity.",
            "next_commands": ["mdtero rag status --json"],
        }
    sanitized = redact_sensitive_payload(status)
    if isinstance(sanitized, dict):
        sanitized.setdefault("server_project_id", project_id)
        return ensure_rag_contract(sanitized)
    return None


def _doctor_auth_next_commands(cfg: MdteroConfig, remote_auth: dict[str, Any]) -> list[str]:
    if not cfg.is_authenticated:
        return list(AUTH_MISSING_NEXT_COMMANDS)
    if remote_auth.get("status") == "failed":
        return [str(command) for command in remote_auth.get("next_commands") or AUTH_REPAIR_NEXT_COMMANDS]
    return ["mdtero doctor --json"]


def _proxy_config_payload(cfg: MdteroConfig) -> dict[str, Any]:
    settings = proxy_settings_from_config(cfg)
    return {
        "configured": bool(settings.proxy_url),
        "proxy_url_present": bool(settings.proxy_url),
        "require_campus_proxy": settings.require_campus_proxy,
        "outlet_check": "required_before_network" if settings.require_campus_proxy else "not_required",
        "action_hint": (
            "Campus proxy is required; Mdtero will verify the campus egress outlet before discovery or route acquisition."
            if settings.require_campus_proxy
            else "Proxy is optional. Set MDTERO_PROXY_URL or run `mdtero config proxy --proxy-url <url>` for guarded campus-network paper acquisition."
        ),
    }


def _proxy_config_detail(cfg: MdteroConfig) -> str:
    payload = _proxy_config_payload(cfg)
    if payload["require_campus_proxy"]:
        return "campus outlet check required; proxy configured" if payload["configured"] else "campus outlet check required; proxy missing"
    if payload["configured"]:
        return "proxy configured"
    return "set MDTERO_PROXY_URL or run mdtero config proxy --proxy-url <url>"


def _doctor_row_status(rows: list[tuple[str, str, str]], check: str) -> dict[str, str] | None:
    for row_check, status, detail in rows:
        if row_check == check:
            return {"status": status, "detail": detail}
    return None


def _doctor_project_payload(root: Path, *, server_rag_status: dict[str, Any] | None = None) -> dict[str, Any]:
    target = project_path(root)
    if not target.exists():
        return {
            "initialized": False,
            "path": str(target),
            "next_commands": ["mdtero project init --name <name>", "mdtero parse <doi-or-url> --trace --wait --timeout 300 --json"],
        }
    try:
        state = load_project(root)
    except Exception as exc:
        return {
            "initialized": True,
            "path": str(target),
            "readable": False,
            "error_type": exc.__class__.__name__,
            "next_commands": ["mdtero project status --json"],
        }
    pending = sum(1 for paper in state.papers if paper.status in {"pending", "created"} and not paper.task_id)
    running = sum(1 for paper in state.papers if paper.task_id and paper.status not in {"succeeded", "failed"})
    succeeded = sum(1 for paper in state.papers if paper.status == "succeeded")
    failed = sum(1 for paper in state.papers if paper.status == "failed")
    coverage = project_rag_local_coverage(state)
    ready_for_ingest = int(coverage.get("ready_for_ingest_count") or 0)
    if server_rag_status:
        readiness = server_rag_status.get("readiness") if isinstance(server_rag_status.get("readiness"), dict) else {}
        ready_for_query = bool(readiness.get("ready_for_query"))
        provider_blocked = bool(readiness.get("provider_blocked"))
        needs_build = bool(readiness.get("needs_build"))
        needs_ingest = bool(readiness.get("needs_ingest"))
        if ready_for_query:
            rag_status = "ready"
        elif provider_blocked:
            rag_status = "provider_blocked"
        elif needs_build:
            rag_status = "needs_build"
        elif needs_ingest:
            rag_status = "needs_ingest"
        else:
            rag_status = str(server_rag_status.get("status") or "check")
        rag_next = [str(command) for command in server_rag_status.get("next_commands") or ["mdtero rag status --json"]]
    elif state.server_project_id and ready_for_ingest:
        rag_next = ["mdtero project ingest --json", ONE_COMMAND_RAG_BOOTSTRAP, "mdtero rag status --json", "mdtero rag build --wait --json"]
        rag_status = "check"
    elif state.server_project_id:
        rag_next = ["mdtero project parse --wait --timeout 300 --json", "mdtero project ingest --json"]
        rag_status = "needs_papers"
    elif ready_for_ingest:
        rag_next = [ONE_COMMAND_RAG_BOOTSTRAP, "mdtero rag status --json", "mdtero rag build --wait --json", "mdtero rag query \"<question>\" --build-if-needed --json"]
        rag_status = "not_linked"
    else:
        rag_next = ["mdtero discover \"<topic>\" --interactive", "mdtero project parse --wait --timeout 300 --json"]
        rag_status = "not_ready"
    return {
        "initialized": True,
        "readable": True,
        "path": str(target),
        "name": state.name,
        "server_project_id": state.server_project_id,
        "paper_count": len(state.papers),
        "pending_count": pending,
        "running_count": running,
        "succeeded_count": succeeded,
        "failed_count": failed,
        "ready_for_ingest_count": ready_for_ingest,
        "full_text_ready_count": int(coverage.get("full_text_ready_count") or ready_for_ingest),
        "partial_text_count": int(coverage.get("partial_text_count") or 0),
        "citation_only_count": int(coverage.get("citation_only_count") or 0),
        "blocked_from_default_ingest_count": int(coverage.get("blocked_from_default_ingest_count") or 0),
        "rag_status": rag_status,
        "server_rag_status": server_rag_status,
        "next_commands": rag_next,
    }


def _dedupe_string_list(values: list[Any]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for value in values:
        cleaned = str(value or "").strip()
        if not cleaned or cleaned in seen:
            continue
        seen.add(cleaned)
        result.append(cleaned)
    return result


def _doctor_project_rows(root: Path, *, server_rag_status: dict[str, Any] | None = None) -> list[tuple[str, str, str]]:
    try:
        state = load_project(root)
    except Exception as exc:
        return [("Project state", "unreadable", f"{exc.__class__.__name__}: {exc}")]
    pending = sum(1 for paper in state.papers if paper.status in {"pending", "created"} and not paper.task_id)
    running = sum(1 for paper in state.papers if paper.task_id and paper.status not in {"succeeded", "failed"})
    succeeded = sum(1 for paper in state.papers if paper.status == "succeeded")
    failed = sum(1 for paper in state.papers if paper.status == "failed")
    coverage = project_rag_local_coverage(state)
    ready_for_ingest = int(coverage.get("ready_for_ingest_count") or 0)
    rows = [
        (
            "Project papers",
            "ok" if state.papers else "empty",
            f"{len(state.papers)} total / {pending} pending / {running} running / {succeeded} succeeded / {failed} failed",
        ),
        (
            "Server project",
            "ok" if state.server_project_id else "not linked",
            state.server_project_id or f"run {ONE_COMMAND_RAG_BOOTSTRAP}",
        ),
    ]
    if server_rag_status:
        reason_code = str(server_rag_status.get("reason_code") or "unknown")
        readiness = server_rag_status.get("readiness") if isinstance(server_rag_status.get("readiness"), dict) else {}
        agent_summary = server_rag_status.get("agent_summary") if isinstance(server_rag_status.get("agent_summary"), dict) else {}
        if readiness.get("ready_for_query"):
            rows.append(("RAG readiness", "ready", f"{reason_code}; query with mdtero rag query \"<question>\" --build-if-needed --json"))
        elif readiness.get("provider_blocked"):
            rows.append(("RAG readiness", "blocked", f"{reason_code}; {server_rag_status.get('action_hint') or 'check backend RAG provider'}"))
        else:
            next_step = str(readiness.get("next_step") or "inspect_status")
            next_commands = server_rag_status.get("next_commands") if isinstance(server_rag_status.get("next_commands"), list) else ["mdtero rag status --json"]
            rows.append(("RAG readiness", next_step, f"{reason_code}; next: {next_commands[0]}"))
        provider = str(agent_summary.get("selected_provider") or server_rag_status.get("selected_provider") or "unknown")
        provider_state = str(agent_summary.get("provider_state") or server_rag_status.get("provider_state") or "unknown")
        embedding_model = str(agent_summary.get("embedding_model") or server_rag_status.get("embedding_model") or "unknown")
        rows.append(("Server RAG provider", provider_state, f"{provider} / {embedding_model}"))
    elif state.server_project_id and ready_for_ingest:
        rows.append(("RAG readiness", "check", "run mdtero project ingest --json, then mdtero rag status --json"))
    elif state.server_project_id:
        rows.append(("RAG readiness", "needs papers", "parse papers before mdtero project ingest --json"))
    elif ready_for_ingest:
        rows.append(("RAG readiness", "not linked", f"run {ONE_COMMAND_RAG_BOOTSTRAP}"))
    else:
        rows.append(("RAG readiness", "not ready", "add and parse papers before RAG"))
    return rows


def _dependency_check_row(label: str, *, import_name: str, ok_detail: str, missing_detail: str) -> tuple[str, str, str]:
    try:
        available = importlib.util.find_spec(import_name) is not None
    except (ImportError, AttributeError, ValueError):
        available = False
    return (label, "ok" if available else "missing", ok_detail if available else missing_detail)


def _zotero_configured(cfg: MdteroConfig) -> bool:
    return bool(cfg.zotero.library_id and cfg.zotero.api_key)


def _zotero_config_detail(cfg: MdteroConfig) -> str:
    if not cfg.zotero.library_id and not cfg.zotero.api_key:
        return "run mdtero config zotero"
    if not cfg.zotero.library_id:
        return "missing library id"
    if not cfg.zotero.api_key:
        return "missing API key"
    return f"{cfg.zotero.library_type}:{cfg.zotero.library_id}"


def cmd_config_academic(_args: argparse.Namespace) -> int:
    cfg = load_config()
    explicit = {
        "elsevier_api_key": getattr(_args, "elsevier_key", None),
        "wiley_tdm_token": getattr(_args, "wiley_tdm_token", None),
        "openalex_api_key": getattr(_args, "openalex_key", None),
        "semantic_scholar_api_key": getattr(_args, "semantic_scholar_key", None),
        "unpaywall_email": getattr(_args, "unpaywall_email", None),
        "core_api_key": getattr(_args, "core_key", None),
        "doaj_api_key": getattr(_args, "doaj_key", None),
        "zenodo_access_token": getattr(_args, "zenodo_token", None),
        "ieee_api_key": getattr(_args, "ieee_key", None),
        "acm_api_key": getattr(_args, "acm_key", None),
    }
    provided = {field: str(value).strip() for field, value in explicit.items() if value is not None and str(value).strip()}
    if provided or getattr(_args, "json", False):
        path = config_path()
        if provided:
            for field, value in provided.items():
                setattr(cfg.academic, field, value)
            path = save_config(cfg)
        payload = _academic_config_summary(cfg, path=path, saved=bool(provided))
        if getattr(_args, "json", False):
            print(json.dumps(payload, indent=2, ensure_ascii=False))
        else:
            console = Console()
            console.print(f"Saved academic config to {path}")
            console.print(payload["discover_source"])
        return 0
    _configure_academic(cfg, Console())
    return 0


def cmd_config_zotero(args: argparse.Namespace) -> int:
    cfg = load_config()
    console = Console()
    cfg.zotero.library_id = args.library_id or Prompt.ask("Zotero library id", default=cfg.zotero.library_id or "")
    cfg.zotero.library_type = args.library_type or Prompt.ask("Zotero library type", choices=["user", "group"], default=cfg.zotero.library_type or "user")
    cfg.zotero.api_key = args.api_key or Prompt.ask("Zotero API key", password=True, default=cfg.zotero.api_key or "")
    path = save_config(cfg)
    console.print(f"Saved Zotero config to {path}")
    return 0


def cmd_config_proxy(args: argparse.Namespace) -> int:
    cfg = load_config()
    console = Console()
    saved = False
    path = config_path()

    if getattr(args, "clear", False):
        cfg.proxy_url = None
        cfg.require_campus_proxy = False
        path = save_config(cfg)
        saved = True
    else:
        if getattr(args, "proxy_url", None) is not None:
            raw = str(args.proxy_url or "").strip()
            cfg.proxy_url = normalize_proxy_url(raw) if raw else None
            saved = True
        if getattr(args, "require_campus_proxy", None) is not None:
            cfg.require_campus_proxy = bool(args.require_campus_proxy)
            saved = True

    if saved:
        path = save_config(cfg)

    payload = _proxy_config_summary(cfg, path=path, saved=saved)
    if getattr(args, "json", False):
        print(json.dumps(payload, indent=2, ensure_ascii=False))
        return 0

    if saved:
        console.print(f"Saved proxy config to {path}")
    console.print(payload["action_hint"])
    if payload["configured"]:
        console.print(f"Proxy URL: {payload['proxy_url_masked']}")
    if payload["require_campus_proxy"]:
        console.print("Campus outlet check: required before local discovery or acquisition.")
    console.print("Supported schemes: http, https, socks4, socks4a, socks5, socks5h")
    console.print("Browser OAuth still uses your browser proxy settings; CLI local acquisition uses this saved proxy.")
    return 0


def _proxy_config_summary(cfg: MdteroConfig, *, path: Path, saved: bool) -> dict[str, Any]:
    settings = proxy_settings_from_config(cfg)
    proxy_url = settings.proxy_url
    masked = _mask_proxy_url(proxy_url)
    return {
        "saved": saved,
        "config_path": str(path),
        "configured": bool(proxy_url),
        "proxy_url_present": bool(proxy_url),
        "proxy_url_masked": masked,
        "require_campus_proxy": settings.require_campus_proxy,
        "supported_schemes": sorted(SUPPORTED_PROXY_SCHEMES),
        "action_hint": _proxy_config_payload(cfg)["action_hint"],
    }


def _mask_proxy_url(proxy_url: str | None) -> str | None:
    if not proxy_url:
        return None
    try:
        parsed = httpx.URL(proxy_url)
        host = str(parsed.host or "")
        if parsed.username:
            return f"{parsed.scheme}://***@{host}:{parsed.port or ''}".rstrip(":")
        return proxy_url
    except Exception:
        return "***"


def cmd_extension_install_host(args: argparse.Namespace) -> int:
    payload = install_native_host(extension_ids=list(getattr(args, "extension_id", None) or []))
    _print_result(payload, json_output=args.json)
    return 0 if payload.get("ok") else 2


def cmd_extension_doctor(args: argparse.Namespace) -> int:
    payload = native_host_doctor()
    _print_result(payload, json_output=args.json)
    return 0 if payload.get("ok") else 2


def cmd_capture(args: argparse.Namespace) -> int:
    payload = request_native_capture(
        input_value=args.input,
        open_url=getattr(args, "open_url", None),
        timeout=float(args.timeout),
        open_browser=not bool(getattr(args, "no_open", False)),
        wait=bool(getattr(args, "wait", False)),
        interval=float(getattr(args, "interval", 1.0) or 1.0),
    )
    _print_result(payload, json_output=args.json)
    if payload.get("status") == "succeeded" and payload.get("task_id"):
        return 0
    if payload.get("status") == "pending" and not getattr(args, "wait", False):
        return 0
    return 2


def cmd_route(args: argparse.Namespace) -> int:
    client = MdteroClient()
    try:
        route = client.route(args.input)
    except MdteroApiError as exc:
        _print_result(exc.payload, json_output=args.json)
        return 2
    except httpx.HTTPStatusError as exc:
        _print_result(api_failure_payload(exc, method=exc.request.method, path=exc.request.url.path), json_output=args.json)
        return 2
    acquisition_path = classify_acquisition_path(route)
    payload = {
        "status": "ok",
        "input": args.input,
        "acquisition_path": acquisition_path,
        "cli_only": acquisition_path in {"cli_server", "cli_local"},
        "route_kind": route.get("route_kind"),
        "requires_browser_capture": bool(route.get("requires_browser_capture")),
        "requires_raw_upload": bool(route.get("requires_raw_upload")),
        "action_hint": route.get("action_hint") or route.get("user_message"),
    }
    if acquisition_path == "extension_required":
        if getattr(args, "native_capture", False):
            capture_payload = request_native_capture(
                input_value=args.input,
                open_url=preferred_open_url(route, args.input) or None,
                timeout=float(getattr(args, "timeout", 300.0) or 300.0),
                open_browser=True,
                wait=True,
                interval=1.0,
            )
            payload["native_capture"] = capture_payload
            if capture_payload.get("status") == "succeeded" and capture_payload.get("task_id"):
                payload["status"] = "ok"
                payload["task_id"] = capture_payload.get("task_id")
                payload["cli_only"] = False
                payload["action_hint"] = capture_payload.get("action_hint")
                payload["next_commands"] = [
                    f"mdtero status {capture_payload['task_id']} --wait --timeout 600 --json",
                ]
                _print_result(payload, json_output=args.json)
                return 0
            payload = attach_extension_handoff(
                payload,
                input_value=args.input,
                route=route,
                reason_code="browser_extension_required",
                open_browser=False,
            )
            payload["status"] = "extension_required"
            payload["action_hint"] = capture_payload.get("action_hint") or payload.get("action_hint")
            _print_result(payload, json_output=args.json)
            return 2
        payload = attach_extension_handoff(
            payload,
            input_value=args.input,
            route=route,
            reason_code="browser_extension_required",
            open_browser=bool(getattr(args, "open_extension_handoff", False)),
        )
        payload["status"] = "extension_required"
        payload["action_hint"] = (
            "This route needs a logged-in browser session. Prefer the unpackaged/dev extension + "
            "`mdtero extension install-host` then `mdtero capture <input> --wait --json`; "
            "or open the article and Parse from the extension popup "
            "(or upload a saved PDF/EPUB/HTML/XML with `mdtero parse --file ...`)."
        )
        payload["next_commands"] = [
            "mdtero extension install-host --json",
            f"mdtero capture {shlex.quote(args.input)} --wait --timeout 300 --json",
        ]
    else:
        payload["action_hint"] = (
            "CLI can handle this route without the browser extension."
            if acquisition_path == "cli_server"
            else "CLI will try local fetch/upload for this route; if the publisher challenges the request, install the browser extension."
        )
        payload["next_commands"] = [
            f"mdtero parse {shlex.quote(args.input)} --trace --wait --timeout 300 --json",
        ]
    _print_result(payload, json_output=args.json)
    return 0 if payload.get("cli_only") else 2


def cmd_parse(args: argparse.Namespace) -> int:
    client = MdteroClient()
    submissions: list[tuple[dict[str, Any], str, str]] = []
    traces = []
    if args.batch:
        batch_files, failure = _validated_parse_batch_files(args.batch)
        if failure:
            _print_result(failure, json_output=wants_json_output(args), compact=wants_json_compact(args))
            return 2
        for path in batch_files:
            result = client.upload(path)
            submissions.append((result, str(path), f"file:{path.suffix.lower().lstrip('.')}"))
            traces.append(upload_trace(path, result).to_dict())
    elif args.file:
        failure = _validated_parse_file_failure(args.file)
        if failure:
            _print_result(failure, json_output=wants_json_output(args), compact=wants_json_compact(args))
            return 2
        result = client.upload(args.file, source_input=args.input)
        submissions.append((result, args.input or str(args.file), f"file:{args.file.suffix.lower().lstrip('.')}"))
        traces.append(upload_trace(args.file, result).to_dict())
    else:
        if not args.input:
            failure = _parse_input_failure(
                "parse_input_missing",
                action_hint="Provide one DOI/URL, one local PDF/EPUB/XML/HTML file, or a directory of supported files.",
            )
            _print_result(failure, json_output=wants_json_output(args), compact=wants_json_compact(args))
            return 2
        try:
            route, result, acquisition = client.parse_with_route(args.input)
        except AcquisitionError as exc:
            if (
                exc.reason_code == "browser_extension_required"
                or reason_needs_extension_handoff(exc.reason_code)
            ):
                diagnostics = dict(exc.diagnostics or {})
                route_payload = diagnostics.get("route") if isinstance(diagnostics.get("route"), dict) else None
                capture_payload = request_native_capture(
                    input_value=args.input,
                    open_url=preferred_open_url(route_payload, args.input) or None,
                    timeout=float(getattr(args, "timeout", 300.0) or 300.0),
                    open_browser=True,
                    wait=bool(getattr(args, "wait", False)),
                    interval=float(getattr(args, "interval", 1.0) or 1.0),
                )
                if capture_payload.get("status") == "succeeded" and capture_payload.get("task_id"):
                    result = {"task_id": capture_payload["task_id"], "status": "queued", "route": route_payload}
                    submissions.append((result, args.input, "native_capture"))
                    if getattr(args, "wait", False):
                        task = client.wait(
                            str(result["task_id"]),
                            interval=float(getattr(args, "interval", 3.0) or 3.0),
                            timeout=float(getattr(args, "timeout", 300.0) or 300.0),
                        )
                        _enrich_task_status(task)
                        task["native_capture"] = capture_payload
                        _print_result(task, json_output=wants_json_output(args), compact=wants_json_compact(args))
                        return 0 if str(task.get("status") or "") in {"succeeded", "completed"} else 2
                    result["native_capture"] = capture_payload
                    _print_result(result, json_output=wants_json_output(args), compact=wants_json_compact(args))
                    return 0
                failure = _acquisition_failure_payload(
                    args.input,
                    exc,
                    open_browser=bool(getattr(args, "open_extension_handoff", False)),
                )
                failure["native_capture"] = capture_payload
                _print_result(failure, json_output=wants_json_output(args), compact=wants_json_compact(args))
                return 2
            failure = _acquisition_failure_payload(
                args.input,
                exc,
                open_browser=bool(getattr(args, "open_extension_handoff", False)),
            )
            _print_result(failure, json_output=wants_json_output(args), compact=wants_json_compact(args))
            return 2
        except ProxyValidationError as exc:
            _print_result(exc.payload, json_output=wants_json_output(args), compact=wants_json_compact(args))
            return 2
        except MdteroApiError as exc:
            _print_result(exc.payload, json_output=wants_json_output(args), compact=wants_json_compact(args))
            return 2
        except httpx.HTTPStatusError as exc:
            _print_result(api_failure_payload(exc, method=exc.request.method, path=exc.request.url.path), json_output=wants_json_output(args), compact=wants_json_compact(args))
            return 2
        submissions.append((result, args.input, "manual"))
        traces.append(parse_trace_from_route(args.input, route, result).to_dict())
    for result, input_value, source in submissions:
        _enrich_parse_submission(result)
        if result.get("task_id"):
            add_paper(Path.cwd(), paper_from_submission(input_value, result, source=source))
            if args.wait:
                task = _wait_for_task(client, str(result["task_id"]), args=args)
                _enrich_task_status(task)
                if task.get("status") != "timeout":
                    update_task(Path.cwd(), task)
                _merge_waited_task_into_submission(result, task)
    results = [result for result, _, _ in submissions]
    payload = results[0] if len(results) == 1 else {"items": results}
    if args.trace:
        payload = {"result": payload, "workflow": traces[0] if len(traces) == 1 else traces}
    _print_result(payload, json_output=wants_json_output(args), compact=wants_json_compact(args))
    return 2 if any((result.get("final_task") or {}).get("status") == "timeout" for result in results) else 0


def cmd_parse_batch(args: argparse.Namespace) -> int:
    targets, failure = _validated_parse_batch_targets(args.path)
    if failure:
        _print_result(failure, json_output=args.json)
        return 2
    client = MdteroClient()
    items: list[dict[str, Any]] = []
    for index, target in enumerate(targets, start=1):
        item: dict[str, Any] = {"index": index, "input": target, "status": "submitted"}
        try:
            route, result, acquisition = client.parse_with_route(target)
            _enrich_parse_submission(result)
            item.update({"task_id": result.get("task_id"), "route_kind": route.get("route_kind")})
            if acquisition:
                item["client_acquisition"] = acquisition
            if result.get("task_id"):
                add_paper(Path.cwd(), paper_from_submission(target, result, source="parse-batch"))
            if args.wait and result.get("task_id"):
                task = _wait_for_task(client, str(result["task_id"]), args=args)
                _enrich_task_status(task)
                if task.get("status") != "timeout":
                    update_task(Path.cwd(), task)
                _merge_waited_task_into_submission(result, task)
                item.update(_batch_item_summary(target, result, route_kind=item.get("route_kind")))
                if args.download and task.get("status") == "succeeded":
                    # The status endpoint may omit the DOI/title metadata that
                    # was present in the original submission.  Use the merged
                    # submission as the filename source so batch downloads do
                    # not fall back to the server's ``unknown_*`` basename.
                    result.setdefault("paper_input", target)
                    download = _download_task_artifact(
                        client,
                        str(result["task_id"]),
                        str(args.download),
                        args.output_dir,
                        task=result,
                        filename_template=args.filename_template,
                    )
                    item["download"] = download
                    item["path"] = download.get("path")
            else:
                item.update(_batch_item_summary(target, result, route_kind=item.get("route_kind")))
        except Exception as exc:
            item.update(_batch_exception_payload(target, exc))
        items.append(item)
    failed_rows = [_failed_manifest_row(item) for item in items if item.get("status") in {"failed", "cancelled", "timeout"}]
    payload = {
        "status": "completed" if not failed_rows else "completed_with_failures",
        "input_path": str(args.path),
        "total_count": len(items),
        "succeeded_count": sum(1 for item in items if item.get("status") == "succeeded"),
        "failed_count": len(failed_rows),
        "downloaded_count": sum(1 for item in items if item.get("download")),
        "items": items,
        "failures": failed_rows,
    }
    if args.manifest:
        payload["manifest"] = _write_batch_manifests(args.output_dir, items)
    if args.json:
        print(json.dumps(redact_sensitive_payload(payload), indent=2, ensure_ascii=False))
    else:
        _print_parse_batch_summary(payload)
    return 1 if failed_rows else 0


def _validated_parse_batch_targets(path: Path) -> tuple[list[str], dict[str, Any] | None]:
    if not path.exists():
        return [], _parse_input_failure("batch_path_not_found", path=path, action_hint="Create the DOI/URL text file or pass the correct path.")
    if not path.is_file():
        return [], _parse_input_failure("batch_path_not_file", path=path, action_hint="Pass a text file with one DOI or URL per line. For local files use `mdtero parse --batch <directory>`.")
    targets = []
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        targets.append(line)
    if not targets:
        return [], _parse_input_failure("batch_no_targets", path=path, action_hint="Add one DOI or URL per line, then rerun `mdtero parse-batch <dois.txt> --wait --download paper_md --json`.")
    return targets, None


def _batch_item_summary(input_value: str, result: dict[str, Any], *, route_kind: Any = None) -> dict[str, Any]:
    task = result.get("final_task") if isinstance(result.get("final_task"), dict) else result
    parse_outcome = _task_parse_outcome(task)
    route_summary = _task_quality_route_summary(task)
    route_formats = _task_route_format_summary(task)
    quality_metrics = _task_quality_metrics(task)
    visual_assets = _task_visual_asset_summary(task)
    next_action = _task_next_action(task, parse_outcome=parse_outcome)
    return {
        "input": input_value,
        "task_id": result.get("task_id") or task.get("task_id"),
        "status": result.get("status") or task.get("status"),
        "quality_label": _task_quality_label(task),
        "reason_code": result.get("reason_code") or task.get("reason_code") or task.get("error_code"),
        "action_hint": result.get("action_hint") or task.get("action_hint"),
        "next_action": next_action,
        "route_kind": result.get("route_kind") or task.get("route_kind") or _task_result(task).get("route_kind") or route_kind,
        "provider_id": task.get("provider_id") or _task_result(task).get("provider_id"),
        "top_connector": task.get("top_connector") or _task_result(task).get("top_connector"),
        "publisher_family": task.get("publisher_family") or _task_result(task).get("publisher_family"),
        "selected_provider": task.get("selected_provider") or _task_result(task).get("selected_provider"),
        "parser_strategy": task.get("parser_strategy") or _task_result(task).get("parser_strategy"),
        "parse_outcome": parse_outcome.get("outcome_code") if parse_outcome else None,
        "parse_billable": parse_outcome.get("billable") if parse_outcome else None,
        "parse_reason_codes": _join_values(parse_outcome.get("reason_codes") if parse_outcome else []),
        "route_best_connector": route_summary.get("best_connector") if route_summary else None,
        "route_best_source_format": route_summary.get("best_source_format") if route_summary else None,
        "route_best_quality_label": route_summary.get("best_quality_label") if route_summary else None,
        "route_needs_followup": route_summary.get("needs_followup") if route_summary else None,
        "route_next_action": route_summary.get("next_action") if route_summary else None,
        **route_formats,
        **quality_metrics,
        **visual_assets,
        "title": _task_title(task),
        "doi": _task_doi(task) or _doi_from_input(input_value),
        "preferred_artifact": _preferred_parse_artifact(task),
    }


def _acquisition_failure_payload(
    input_value: str,
    exc: AcquisitionError,
    *,
    open_browser: bool = False,
) -> dict[str, Any]:
    diagnostics = dict(exc.diagnostics or {})
    route = diagnostics.get("route") if isinstance(diagnostics.get("route"), dict) else None
    failure = {
        "status": "failed",
        "input": input_value,
        "reason_code": exc.reason_code,
        "action_hint": exc.action_hint,
        "diagnostics": diagnostics,
    }
    if reason_needs_extension_handoff(exc.reason_code) or classify_acquisition_path(route) == "extension_required":
        failure = attach_extension_handoff(
            failure,
            input_value=input_value,
            route=route,
            reason_code=exc.reason_code,
            action_hint=exc.action_hint,
            open_browser=open_browser,
        )
    return failure


def _batch_exception_payload(input_value: str, exc: Exception) -> dict[str, Any]:
    if isinstance(exc, ProxyValidationError):
        payload = dict(exc.payload)
        payload.setdefault("input", input_value)
        payload.setdefault("status", "failed")
        return payload
    if isinstance(exc, AcquisitionError):
        return _acquisition_failure_payload(input_value, exc)
    if isinstance(exc, MdteroApiError):
        payload = dict(exc.payload)
        payload.setdefault("input", input_value)
        payload.setdefault("status", "failed")
        payload.setdefault("reason_code", payload.get("error_code") or "api_request_failed")
        return payload
    if isinstance(exc, httpx.HTTPStatusError):
        payload = api_failure_payload(exc, method=exc.request.method, path=exc.request.url.path)
        payload["input"] = input_value
        return payload
    return {
        "input": input_value,
        "status": "failed",
        "reason_code": exc.__class__.__name__,
        "next_action": "retry_with_trace_or_upload_source",
        "action_hint": "Check the target with `mdtero parse <doi-or-url> --trace --wait --timeout 300 --json`, then retry the batch.",
        "message": str(exc),
    }


def _failed_manifest_row(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "input": item.get("input"),
        "task_id": item.get("task_id"),
        "status": item.get("status"),
        "quality_label": item.get("quality_label"),
        "reason_code": item.get("reason_code") or item.get("error_code"),
        "parse_outcome": item.get("parse_outcome"),
        "parse_reason_codes": item.get("parse_reason_codes"),
        "next_action": item.get("next_action"),
        "action_hint": item.get("action_hint"),
    }


def _enrich_parse_submission(result: dict[str, Any]) -> dict[str, Any]:
    task_id = str(result.get("task_id") or result.get("id") or "").strip()
    if not task_id:
        return result
    result.setdefault("task_id", task_id)
    result.setdefault("task_api", "/api/v1/tasks/{task_id}")
    result.setdefault("download_api", "/api/v1/tasks/{task_id}/download/{artifact}")
    _apply_quality_label(result)
    preferred_artifact = _preferred_parse_artifact(result)
    result.setdefault("preferred_artifact", preferred_artifact)
    next_commands = [str(command).strip() for command in result.get("next_commands") or [] if str(command).strip()]
    defaults = [
        f"mdtero status {task_id} --wait --timeout 300 --json",
        f"mdtero download {task_id} {preferred_artifact} --output-dir ./mdtero-output --json",
    ]
    for command in defaults:
        if command not in next_commands:
            next_commands.append(command)
    result["next_commands"] = next_commands
    return result


def _validated_parse_batch_files(batch_path: Path) -> tuple[list[Path], dict[str, Any] | None]:
    if not batch_path.exists():
        return [], _parse_input_failure(
            "batch_path_not_found",
            path=batch_path,
            action_hint="Create the directory or pass the correct path to a folder containing PDF, EPUB, XML, or HTML files.",
        )
    if not batch_path.is_dir():
        return [], _parse_input_failure(
            "batch_path_not_directory",
            path=batch_path,
            action_hint="Pass a directory to `--batch`, or use `--file` for a single PDF, EPUB, XML, or HTML file.",
        )
    files = [path for path in sorted(batch_path.iterdir()) if path.is_file() and path.suffix.lower() in SUPPORTED_PARSE_FILE_SUFFIXES]
    if not files:
        return [], _parse_input_failure(
            "batch_no_supported_files",
            path=batch_path,
            action_hint="Add PDF, EPUB, XML, or HTML files to the batch directory, or parse one supported file with `--file`.",
        )
    return files, None


def _validated_parse_file_failure(file_path: Path) -> dict[str, Any] | None:
    if not file_path.exists():
        return _parse_input_failure(
            "file_path_not_found",
            path=file_path,
            action_hint="Pass an existing PDF, EPUB, XML, or HTML file path, or use a DOI/URL without `--file`.",
        )
    if not file_path.is_file():
        return _parse_input_failure(
            "file_path_not_file",
            path=file_path,
            action_hint="Pass a file to `--file`; for directories use `mdtero parse --batch <directory> --wait --timeout 300 --json`.",
        )
    if file_path.suffix.lower() not in SUPPORTED_PARSE_FILE_SUFFIXES:
        return _parse_input_failure(
            "file_type_not_supported",
            path=file_path,
            action_hint="Mdtero upload parse currently accepts PDF, EPUB, XML, HTML, or HTM files. Convert or export the source first, then retry.",
        )
    return None


def _parse_input_failure(reason_code: str, *, path: Path | None = None, action_hint: str) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "status": "failed",
        "error_code": reason_code,
        "reason_code": reason_code,
        "action_hint": action_hint,
        "supported_extensions": SUPPORTED_PARSE_FILE_EXTENSIONS,
        "next_commands": [
            "mdtero parse <doi-or-url> --trace --wait --timeout 300 --json",
            "mdtero parse --file <paper.pdf|paper.epub|paper.html|paper.xml> --trace --wait --timeout 600 --json",
            "mdtero parse --batch <directory> --wait --timeout 300 --json",
        ],
    }
    if path is not None:
        payload["path"] = str(path)
    return payload


def _merge_waited_task_into_submission(result: dict[str, Any], task: dict[str, Any]) -> dict[str, Any]:
    _promote_task_result_fields(task)
    submission_status = str(result.get("status") or "").strip()
    if submission_status:
        result.setdefault("submission_status", submission_status)
    result["final_task"] = task
    for key in (
        "status",
        "stage",
        "reason_code",
        "error_code",
        "error_message",
        "selected_provider",
        "parser_strategy",
        "client_acquisition",
        "parse_outcome",
        "download_artifacts",
        "quality_label",
        "quality_warning",
        "result",
        "preferred_artifact",
        "next_commands",
    ):
        if key in task:
            result[key] = task[key]
    if "task_id" in task:
        result["task_id"] = task["task_id"]
    result.setdefault("task_api", "/api/v1/tasks/{task_id}")
    result.setdefault("download_api", "/api/v1/tasks/{task_id}/download/{artifact}")
    return result


def _preferred_parse_artifact(result: dict[str, Any]) -> str:
    nested = result.get("result") if isinstance(result.get("result"), dict) else {}
    task_kind = str(result.get("task_kind") or nested.get("task_kind") if isinstance(nested, dict) else "").strip()
    candidates = [
        result.get("preferred_artifact"),
        nested.get("preferred_artifact") if isinstance(nested, dict) else None,
        result.get("artifact"),
        nested.get("artifact") if isinstance(nested, dict) else None,
    ]
    artifacts = nested.get("artifacts") if isinstance(nested, dict) and isinstance(nested.get("artifacts"), dict) else {}
    if isinstance(artifacts, dict):
        candidates.extend([
            "translated_md" if "translated_md" in artifacts else None,
            "paper_md" if "paper_md" in artifacts else None,
            "paper_bundle" if "paper_bundle" in artifacts else None,
        ])
    for candidate in candidates:
        cleaned = str(candidate or "").strip()
        if cleaned:
            return cleaned
    if task_kind == "translate":
        return "translated_md"
    return "paper_md"


def cmd_discover(args: argparse.Namespace) -> int:
    query = _discover_query(args.query)
    page = max(1, int(getattr(args, "page", 1) or 1))
    source = str(getattr(args, "source", "auto") or "auto")
    providers = str(getattr(args, "sources", "openalex") or "openalex")
    enrich = str(getattr(args, "enrich", "semantic_scholar") or "semantic_scholar")
    entity_type = str(getattr(args, "entity_type", "publication") or "publication")
    relevance = str(getattr(args, "relevance", "baseline") or "baseline")
    relax = bool(getattr(args, "relax", False))
    try:
        result = MdteroClient().discover(
            query,
            limit=args.limit,
            page=page,
            source=source,
            providers=providers,
            enrich=enrich,
            entity_type=entity_type,
            relevance=relevance,
            relax=relax,
        )
    except ProxyValidationError as exc:
        if wants_json_output(args):
            payload = compact_agent_payload(exc.payload) if wants_json_compact(args) else exc.payload
            print(json.dumps(payload, indent=2, ensure_ascii=False))
        else:
            Console().print(f"Discovery failed: {exc.payload.get('reason_code')}")
            Console().print(str(exc.payload.get("action_hint") or ""))
        return 2
    except DiscoveryError as exc:
        if wants_json_output(args):
            payload = compact_agent_payload(exc.payload) if wants_json_compact(args) else exc.payload
            print(json.dumps(payload, indent=2, ensure_ascii=False))
        else:
            Console().print(f"Discovery failed: {exc.payload.get('error_code')}")
            Console().print(str(exc.payload.get("action_hint") or ""))
        return 2
    project_add = None
    if args.interactive:
        try:
            result = _run_discovery_interactive_session(
                query=query,
                page_size=args.limit,
                initial_result=result,
                initial_page=page,
                source=source,
                providers=providers,
                enrich=enrich,
                entity_type=entity_type,
                relevance=relevance,
                relax=relax,
            )
            selection = str(result.get("interactive_selection") or "")
            project_add = _add_discovery_results_to_project(result, selection=selection)
        except ValueError as exc:
            if wants_json_output(args):
                payload = {"status": "failed", "error_code": "invalid_discovery_selection", "message": str(exc)}
                print(json.dumps(compact_agent_payload(payload) if wants_json_compact(args) else payload, indent=2, ensure_ascii=False))
            else:
                Console().print(f"Invalid selection: {exc}")
            return 2
        except (ProxyValidationError, DiscoveryError) as exc:
            payload = exc.payload
            if args.json:
                print(json.dumps(payload, indent=2, ensure_ascii=False))
            else:
                Console().print(f"Discovery failed: {payload.get('reason_code') or payload.get('error_code')}")
                Console().print(str(payload.get("action_hint") or ""))
            return 2
        result["project_add"] = project_add
    elif args.add:
        try:
            project_add = _add_discovery_results_to_project(result, selection=args.select or "all")
        except ValueError as exc:
            if wants_json_output(args):
                payload = {"status": "failed", "error_code": "invalid_discovery_selection", "message": str(exc)}
                print(json.dumps(compact_agent_payload(payload) if wants_json_compact(args) else payload, indent=2, ensure_ascii=False))
            else:
                Console().print(f"Invalid selection: {exc}")
            return 2
        result["project_add"] = project_add
    if not args.interactive:
        _annotate_discovery_session(
            result,
            query=query,
            page=page,
            page_size=max(int(args.limit or 1), 1),
            loaded_limit=max(int(args.limit or 1), 1),
        )
    if wants_json_output(args):
        payload = compact_agent_payload(result) if wants_json_compact(args) else result
        print(json.dumps(payload, indent=2, ensure_ascii=False))
        return 0
    _print_discovery_table(result)
    if project_add is not None:
        Console().print(f"Added {project_add['added_count']} discovery result(s) to project; skipped {project_add['skipped_count']}.")
    return 0


def _discover_query(value: Any) -> str:
    if isinstance(value, list):
        return " ".join(str(part).strip() for part in value if str(part).strip()).strip()
    return str(value or "").strip()


def _discovery_item_key(item: dict[str, Any]) -> str:
    for key in ("doi", "external_id", "parse_input_value", "id", "title"):
        value = str(item.get(key) or "").strip()
        if value:
            return f"{key}:{value.lower()}"
    return f"row:{id(item)}"


def _merge_discovery_items(accumulated: list[dict[str, Any]], items: list[dict[str, Any]], seen: set[str]) -> None:
    for item in items:
        if not isinstance(item, dict):
            continue
        key = _discovery_item_key(item)
        if key in seen:
            continue
        seen.add(key)
        accumulated.append(item)


def _run_discovery_interactive_session(
    *,
    query: str,
    page_size: int,
    initial_result: dict[str, Any],
    initial_page: int = 1,
    source: str = "auto",
    providers: str = "openalex",
    enrich: str = "semantic_scholar",
    entity_type: str = "publication",
    relevance: str = "baseline",
    relax: bool = False,
) -> dict[str, Any]:
    console = Console(stderr=True)
    client = MdteroClient()
    session_query = query
    safe_page_size = max(int(page_size or 1), 1)
    page = max(1, int(initial_page or 1))
    discovery_source = str(source or "auto")
    discovery_providers = str(providers or "openalex")
    discovery_relevance = str(relevance or "baseline")
    discovery_relax = bool(relax)
    discovery_enrich = str(enrich or "semantic_scholar")
    discovery_entity_type = str(entity_type or "publication")
    result = dict(initial_result)
    selection = ""
    action = "skip"
    accumulated: list[dict[str, Any]] = []
    seen: set[str] = set()
    _merge_discovery_items(accumulated, [item for item in result.get("items") or [] if isinstance(item, dict)], seen)

    while True:
        _annotate_discovery_session(result, query=session_query, page=page, page_size=safe_page_size, loaded_limit=safe_page_size)
        _print_discovery_table(result, console=console)
        session = result.get("discovery_session") if isinstance(result.get("discovery_session"), dict) else {}
        nav = []
        if session.get("has_previous"):
            nav.append("`p` previous")
        if session.get("has_next"):
            nav.append("`n` next")
        nav_text = "; ".join(nav) + "; " if nav else ""
        console.print(
            f"Commands: numbers add selected results; `a` adds this page; `all` adds visited results; {nav_text}`r <query>` refine; Enter/q skip."
        )
        reply = Prompt.ask("Discover", default="", console=console).strip()
        lowered = reply.lower()
        if lowered in {"", "q", "quit", "skip"}:
            selection = ""
            action = "skip"
            break
        if lowered in {"n", "next"}:
            if not session.get("has_next"):
                console.print("No more pages.")
                continue
            page += 1
            result = client.discover(
                session_query,
                limit=safe_page_size,
                page=page,
                source=discovery_source,
                providers=discovery_providers,
                enrich=discovery_enrich,
                entity_type=discovery_entity_type,
                relevance=discovery_relevance,
                relax=discovery_relax,
            )
            _merge_discovery_items(accumulated, [item for item in result.get("items") or [] if isinstance(item, dict)], seen)
            continue
        if lowered in {"p", "prev", "previous"}:
            if page <= 1:
                console.print("Already on the first page.")
                continue
            page -= 1
            result = client.discover(
                session_query,
                limit=safe_page_size,
                page=page,
                source=discovery_source,
                providers=discovery_providers,
                enrich=discovery_enrich,
                entity_type=discovery_entity_type,
                relevance=discovery_relevance,
                relax=discovery_relax,
            )
            _merge_discovery_items(accumulated, [item for item in result.get("items") or [] if isinstance(item, dict)], seen)
            continue
        if lowered.startswith("r ") or lowered.startswith("refine "):
            _, refined = reply.split(maxsplit=1)
            session_query = refined.strip()
            if not session_query:
                continue
            page = 1
            result = client.discover(
                session_query,
                limit=safe_page_size,
                page=page,
                source=discovery_source,
                providers=discovery_providers,
                enrich=discovery_enrich,
                entity_type=discovery_entity_type,
                relevance=discovery_relevance,
                relax=discovery_relax,
            )
            accumulated = []
            seen = set()
            _merge_discovery_items(accumulated, [item for item in result.get("items") or [] if isinstance(item, dict)], seen)
            continue
        if lowered in {"a", "page"}:
            selection = _discovery_current_page_selection(result)
            action = "add_page"
            break
        if lowered in {"all", "*"}:
            selection = "all"
            action = "add_loaded"
            result = dict(result)
            result["items"] = list(accumulated)
            break
        selection = reply
        action = "add_selection"
        break

    _annotate_discovery_session(result, query=session_query, page=page, page_size=safe_page_size, loaded_limit=safe_page_size)
    result["interactive_selection"] = selection
    result["interactive_action"] = action
    result["visited_count"] = len(accumulated)
    return result


def _annotate_discovery_session(result: dict[str, Any], *, query: str, page: int, page_size: int, loaded_limit: int) -> None:
    items = [item for item in result.get("items") or [] if isinstance(item, dict)]
    total = len(items)
    safe_page_size = max(page_size, 1)
    safe_page = max(page, 1)
    meta = result.get("meta") if isinstance(result.get("meta"), dict) else {}
    total_count = int(meta.get("count") or total)
    per_page = max(1, int(meta.get("per_page") or safe_page_size))
    # Server-page mode: result.items are already one page.
    start = (safe_page - 1) * per_page
    end = start + total
    has_previous = bool(meta.get("has_previous")) if "has_previous" in meta else safe_page > 1
    if "has_next" in meta:
        has_next = bool(meta.get("has_next"))
    else:
        has_next = end < total_count and total >= min(safe_page_size, per_page)
    query_arg = shlex.quote(query)
    result["discovery_session"] = {
        "query": query,
        "page": int(meta.get("page") or safe_page),
        "page_size": safe_page_size,
        "loaded_limit": loaded_limit,
        "loaded_count": total,
        "total_count": total_count,
        "visible_range": [start + 1 if total else 0, end],
        "pagination_mode": "server_page",
        "has_previous": has_previous,
        "has_next": has_next,
        "commands": {
            "next": f"mdtero discover {query_arg} --limit {safe_page_size} --page {safe_page + 1}",
            "previous": f"mdtero discover {query_arg} --limit {safe_page_size} --page {max(1, safe_page - 1)}",
            "refine": f"mdtero discover \"<refined query>\" --limit {safe_page_size} --interactive",
            "add_current_page": f"mdtero discover {query_arg} --limit {safe_page_size} --page {safe_page} --add --select {_discovery_current_page_selection(result)} --json",
            "add_loaded": f"mdtero discover {query_arg} --limit {safe_page_size} --page {safe_page} --add --select all --json",
        },
    }


def _print_discovery_table(result: dict[str, Any], *, console: Console | None = None) -> None:
    table = Table("No", "Year", "Title", "DOI", "Source")
    session = result.get("discovery_session") if isinstance(result.get("discovery_session"), dict) else {}
    items = [item for item in result.get("items") or [] if isinstance(item, dict)]
    start, end = _discovery_visible_bounds(result)
    for index, item in enumerate(items[start:end], start=1):
        table.add_row(str(index), str(item.get("year") or ""), str(item.get("title") or ""), str(item.get("doi") or ""), str(item.get("source") or "openalex"))
    target = console or Console()
    if session:
        total_count = session.get("total_count")
        visible = session.get("visible_range") or ["-", "-"]
        total_label = f" of {total_count} total" if total_count is not None else f" of {session.get('loaded_count', 0)} loaded"
        target.print(
            f"Discovery: {session.get('query') or ''} · page {session.get('page')} · showing {visible[0]}-{visible[1]}{total_label}"
        )
    target.print(table)


def _discovery_visible_bounds(result: dict[str, Any]) -> tuple[int, int]:
    items = [item for item in result.get("items") or [] if isinstance(item, dict)]
    session = result.get("discovery_session") if isinstance(result.get("discovery_session"), dict) else None
    if not session:
        return 0, len(items)
    # Server page payloads already contain only the current page; select locally by index 0..n.
    if session.get("pagination_mode") == "server_page":
        return 0, len(items)
    page_size = max(int(session.get("page_size") or len(items) or 1), 1)
    page = max(int(session.get("page") or 1), 1)
    start = min((page - 1) * page_size, len(items))
    end = min(start + page_size, len(items))
    return start, end


def _discovery_current_page_selection(result: dict[str, Any]) -> str:
    start, end = _discovery_visible_bounds(result)
    if end <= start:
        return ""
    return ",".join(str(index) for index in range(1, (end - start) + 1))


def _add_discovery_results_to_project(result: dict[str, Any], *, selection: str) -> dict[str, Any]:
    items = [item for item in result.get("items") or [] if isinstance(item, dict)]
    selected_indices = _parse_result_selection(selection, max_count=len(items))
    state = load_project(Path.cwd()) if project_path(Path.cwd()).exists() else None
    existing_inputs = {paper.input for paper in state.papers} if state else set()
    added: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    for index in selected_indices:
        item = items[index - 1]
        target = _discovery_parse_target(item)
        if not target:
            skipped.append({"index": index, "reason_code": "missing_doi_or_url", "title": item.get("title")})
            continue
        if target in existing_inputs:
            skipped.append({"index": index, "reason_code": "already_in_project", "input": target})
            continue
        add_paper(
            Path.cwd(),
            PaperRecord(
                input=target,
                title=str(item.get("title") or "") or None,
                doi=str(item.get("doi") or "") or None,
                source=f"discover:{item.get('source') or result.get('source') or 'unknown'}",
            ),
        )
        existing_inputs.add(target)
        added.append({"index": index, "input": target, "title": item.get("title"), "doi": item.get("doi")})
    source = str(result.get("source") or "openalex_server")
    summary = {
        "selection": selected_indices,
        "source": source,
        "source_mode": "openalex_server",
        "added_count": len(added),
        "skipped_count": len(skipped),
        "added": added,
        "skipped": skipped,
        "next_commands": _discovery_project_next_commands(len(added)),
    }
    if state is not None:
        summary["project"] = _project_payload(load_project(Path.cwd()))
    return summary


def _discovery_project_next_commands(added_count: int) -> list[str]:
    if added_count <= 0:
        return ["mdtero project status --json", "mdtero discover \"<topic>\" --limit 5 --interactive", "mdtero discover \"<topic>\" --limit 5 --add --select 1,3 --json"]
    return ["mdtero project parse --wait --timeout 300 --json", "mdtero project refresh --wait --timeout 300 --json", "mdtero project download --output-dir ./mdtero-output --json"]


def _parse_result_selection(selection: str, *, max_count: int) -> list[int]:
    if max_count <= 0:
        return []
    cleaned = str(selection or "").strip().lower()
    if not cleaned:
        return []
    if cleaned in {"all", "a", "*"}:
        return list(range(1, max_count + 1))
    values: list[int] = []
    for token in cleaned.replace(",", " ").split():
        try:
            value = int(token)
        except ValueError as exc:
            raise ValueError(f"selection `{token}` is not a number") from exc
        if value < 1 or value > max_count:
            raise ValueError(f"selection `{value}` is outside 1..{max_count}")
        if value not in values:
            values.append(value)
    return values


def _discovery_parse_target(item: dict[str, Any]) -> str | None:
    doi = str(item.get("doi") or "").strip()
    if doi:
        return doi
    url = str(item.get("url") or "").strip()
    return url or None


def _project_payload(state: Any) -> dict[str, Any]:
    succeeded = [paper for paper in state.papers if paper.status == "succeeded" and paper.task_id]
    ready = [paper for paper in succeeded if paper_is_ready_for_ingest(paper)]
    coverage = project_rag_local_coverage(state)
    pending = [paper for paper in state.papers if paper.status in {"pending", "created"} and not paper.task_id]
    failed = [paper for paper in state.papers if paper.status == "failed"]
    running = [paper for paper in state.papers if paper.task_id and paper.status not in {"succeeded", "failed", "cancelled"}]
    return {
        "name": state.name,
        "server_project_id": state.server_project_id,
        "paper_count": len(state.papers),
        "pending_count": len(pending),
        "running_count": len(running),
        "succeeded_count": len(succeeded),
        "failed_count": len(failed),
        "ready_for_ingest_count": len(ready),
        "full_text_ready_count": int(coverage.get("full_text_ready_count") or len(ready)),
        "partial_text_count": int(coverage.get("partial_text_count") or 0),
        "citation_only_count": int(coverage.get("citation_only_count") or 0),
        "blocked_from_default_ingest_count": int(coverage.get("blocked_from_default_ingest_count") or 0),
        "papers": [paper_to_document(paper).to_dict() for paper in state.papers],
    }


def cmd_project_init(args: argparse.Namespace) -> int:
    path = init_project(Path.cwd(), name=args.name)
    state = load_project(Path.cwd())
    payload = _project_payload(state)
    payload["project_path"] = str(path)
    if args.json:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
    else:
        Console().print(f"Initialized Mdtero project at {path}")
    return 0


def cmd_project_status(args: argparse.Namespace) -> int:
    state = load_project(Path.cwd())
    if getattr(args, "json", False):
        print(json.dumps(_project_payload(state), indent=2, ensure_ascii=False))
        return 0
    table = Table("Input", "Task", "Status", "Reason")
    for paper in state.papers:
        table.add_row(paper.input, paper.task_id or "", paper.status, paper.reason_code or "")
    Console().print(f"Project: {state.name}")
    Console().print(f"Server project: {state.server_project_id or 'not linked'}")
    Console().print(table)
    return 0


def cmd_project_add(args: argparse.Namespace) -> int:
    state = add_paper(Path.cwd(), PaperRecord(input=args.input, source="manual"))
    if args.json:
        print(json.dumps({"status": "added", "input": args.input, "project": _project_payload(state)}, indent=2, ensure_ascii=False))
    else:
        Console().print(f"Added {args.input} to project {state.name}")
    return 0


def cmd_project_pull(args: argparse.Namespace) -> int:
    state = load_project(Path.cwd())
    if not state.server_project_id:
        payload = {"status": "failed", "reason_code": "server_project_not_linked", "action_hint": "mdtero project link --server-project-id <id>"}
        if args.json:
            print(json.dumps(payload, indent=2, ensure_ascii=False))
        else:
            Console().print("Link a server project before pulling cloud papers.")
        return 1
    client = MdteroClient()
    manifest = client.project_sync(state.server_project_id)
    result = pull_project_documents(
        Path.cwd(),
        manifest=manifest,
        read_text=lambda document_id: client.read_library_document(document_id),
    )
    if args.json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        Console().print(f"Pulled {sum(1 for item in result['items'] if item['status'] == 'pulled')} papers from project {state.server_project_id}")
    return 0


def cmd_project_link(args: argparse.Namespace) -> int:
    state = bind_server_project(Path.cwd(), args.server_project_id)
    if args.json:
        print(json.dumps({"status": "linked", "server_project_id": state.server_project_id, "project": _project_payload(state)}, indent=2, ensure_ascii=False))
    else:
        Console().print(f"Project {state.name} linked to server project {state.server_project_id}")
    return 0


def cmd_project_create_server(args: argparse.Namespace) -> int:
    root = Path.cwd()
    state = load_project(root)
    name = args.name or state.name
    client = MdteroClient()
    try:
        result, reused = _find_or_create_server_project(client, name, description=args.description or f"Mdtero local project: {state.name}")
    except Exception as exc:
        payload = _project_create_server_failure(state, exc)
        _print_project_create_server_failure(payload, json_output=args.json)
        return 1
    server_project_id = str(result.get("id") or "").strip()
    if not server_project_id:
        payload = _project_create_server_failure(state, RuntimeError("server_project_id_missing"), project=result)
        _print_project_create_server_failure(payload, json_output=args.json)
        return 1
    state = bind_server_project(root, server_project_id)
    payload = {"server_project_id": state.server_project_id, "project": result, "reused_server_project": reused}
    if args.json:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
    else:
        verb = "Linked existing" if reused else "Created"
        Console().print(f"{verb} server project {state.server_project_id} for {state.name}")
    return 0


def cmd_project_remove(args: argparse.Namespace) -> int:
    state = remove_paper(Path.cwd(), args.input)
    if args.json:
        print(json.dumps({"status": "removed", "input": args.input, "project": _project_payload(state)}, indent=2, ensure_ascii=False))
    else:
        Console().print(f"Project {state.name}: {len(state.papers)} paper(s) remain")
    return 0


def cmd_project_import_bib(args: argparse.Namespace) -> int:
    summary = import_bib(Path.cwd(), args.paths)
    if getattr(args, "json", False):
        summary["project"] = _project_payload(load_project(Path.cwd()))
        print(json.dumps(summary, indent=2, ensure_ascii=False))
    else:
        Console().print(
            f"Imported {summary['imported_count']} BibTeX target(s); skipped {summary['skipped_count']}; project now has {summary['paper_count']} paper(s)."
        )
    return 0


def cmd_project_parse(args: argparse.Namespace) -> int:
    root = Path.cwd()
    state = load_project(root)
    pending = project_pending_papers(state, include_failed=args.include_failed)
    if args.limit and args.limit > 0:
        pending = pending[: args.limit]
    client = MdteroClient()
    results = []
    for paper in pending:
        result = _submit_project_paper(client, paper)
        _enrich_parse_submission(result)
        update_paper_submission(root, paper.input, result)
        if args.wait and result.get("task_id"):
            task = _wait_for_task(client, str(result["task_id"]), args=args)
            _enrich_task_status(task)
            if task.get("status") != "timeout":
                update_task(root, task)
            result["final_task"] = task
        results.append({"input": paper.input, "task": result})
    payload = {"submitted_count": len(results), "items": results}
    if args.json:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
    else:
        table = Table("Input", "Task", "Status", "Reason")
        for item in results:
            task = item["task"]
            table.add_row(item["input"], str(task.get("task_id") or ""), str(task.get("status") or ""), str(task.get("reason_code") or ""))
        Console().print(table)
    return 2 if any((item["task"].get("final_task") or {}).get("status") == "timeout" for item in results) else 0


def cmd_project_refresh(args: argparse.Namespace) -> int:
    root = Path.cwd()
    state = load_project(root)
    client = MdteroClient()
    results = []
    for task_id in project_task_ids(state):
        task = _wait_for_task(client, task_id, args=args) if args.wait else client.task(task_id)
        _enrich_task_status(task)
        if task.get("status") != "timeout":
            update_task(root, task)
        results.append(task)
    payload = {"refreshed_count": len(results), "items": results}
    if args.json:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
    else:
        table = Table("Task", "Status", "Reason")
        for task in results:
            table.add_row(str(task.get("task_id") or ""), str(task.get("status") or ""), str(task.get("reason_code") or ""))
        Console().print(table)
    return 2 if any(task.get("status") == "timeout" for task in results) else 0


def cmd_project_download(args: argparse.Namespace) -> int:
    state = load_project(Path.cwd())
    client = MdteroClient()
    downloaded = []
    for paper in state.papers:
        if paper.status != "succeeded" or not paper.task_id:
            continue
        artifact = paper.artifact or args.artifact
        path = client.download(paper.task_id, artifact, args.output_dir)
        downloaded.append({"input": paper.input, "task_id": paper.task_id, "artifact": artifact, "path": str(path)})
    payload = {"downloaded_count": len(downloaded), "items": downloaded}
    if args.json:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
    else:
        table = Table("Input", "Artifact", "Path")
        for item in downloaded:
            table.add_row(item["input"], item["artifact"], item["path"])
        Console().print(table)
    return 0


def cmd_project_ingest(args: argparse.Namespace) -> int:
    root = Path.cwd()
    state = load_project(root)
    project_id = _server_project_id_or_report(args, command="project_ingest")
    if project_id is None:
        return 1
    client = MdteroClient()
    ingest = _import_succeeded_tasks_to_server_project(client, state, project_id, include_low_confidence=bool(getattr(args, "include_low_confidence", False)))
    results = ingest["items"]
    failures = ingest["failures"]
    payload = {
        "server_project_id": project_id,
        "imported_count": len(results),
        "failed_count": len(failures),
        "blocked_count": int(ingest.get("blocked_count") or 0),
        "blocked": ingest.get("blocked") or [],
        "include_low_confidence": bool(getattr(args, "include_low_confidence", False)),
        "items": results,
        "failures": failures,
    }
    if args.json:
        print(json.dumps(redact_sensitive_payload(payload), indent=2, ensure_ascii=False))
    else:
        table = Table("Input", "Task", "Document", "Status")
        for item in results:
            result = item["result"]
            table.add_row(item["input"], item["task_id"], str(result.get("document_id") or ""), str(result.get("import_status") or ""))
        for item in failures:
            table.add_row(item["input"], item["task_id"], "", f"failed: {item['error_code']}")
        Console().print(table)
        if not results:
            Console().print("No verified full-text project tasks are ready to import.")
        for item in ingest.get("blocked") or []:
            Console().print(f"Blocked from default RAG: {item['task_id']} ({item['reason_code']}); use --include-low-confidence only after review.")
        for item in failures:
            Console().print(f"Hint for {item['task_id']}: {item['action_hint']}")
    return 1 if failures or (ingest.get("blocked_count") and not getattr(args, "include_low_confidence", False)) else 0


def cmd_paper_summary(args: argparse.Namespace) -> int:
    path = Path(args.path).expanduser()
    if not path.exists() or not path.is_file():
        payload = {
            "status": "failed",
            "reason_code": "paper_markdown_missing",
            "action_hint": "Pass a local Markdown path from `mdtero download <task> paper_md`.",
            "path": str(path),
        }
        _print_result(payload, json_output=True, compact=wants_json_compact(args))
        return 2
    try:
        summary = summarize_markdown_file(path, range_spec=getattr(args, "line_range", None))
    except Exception as exc:
        payload = {
            "status": "failed",
            "reason_code": "paper_summary_failed",
            "action_hint": "Ensure the file is UTF-8 Markdown produced by Mdtero.",
            "message": str(exc),
            "path": str(path),
        }
        _print_result(payload, json_output=True, compact=wants_json_compact(args))
        return 2
    summary["status"] = "ok"
    print(json.dumps(compact_agent_payload(summary) if wants_json_compact(args) else summary, indent=2, ensure_ascii=False))
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    client = MdteroClient()
    task = _wait_for_task(client, args.task_id, args=args) if args.wait else client.task(args.task_id)
    _enrich_task_status(task)
    if task.get("status") != "timeout":
        update_task(Path.cwd(), task)
    payload = {"task": task, "workflow": status_trace(task).to_dict()} if args.trace else task
    _print_result(payload, json_output=wants_json_output(args), compact=wants_json_compact(args))
    return 2 if task.get("status") == "timeout" else 0


def _wait_for_task(client: MdteroClient, task_id: str, *, args: argparse.Namespace) -> dict[str, Any]:
    interval = max(0.25, float(getattr(args, "interval", DEFAULT_WAIT_INTERVAL_SECONDS) or DEFAULT_WAIT_INTERVAL_SECONDS))
    timeout = max(0.25, float(getattr(args, "timeout", DEFAULT_WAIT_TIMEOUT_SECONDS) or DEFAULT_WAIT_TIMEOUT_SECONDS))
    try:
        return client.wait(task_id, interval=interval, timeout=timeout)
    except TimeoutError:
        return _task_wait_timeout_payload(task_id, timeout=timeout, interval=interval)


def _task_wait_timeout_payload(task_id: str, *, timeout: float, interval: float) -> dict[str, Any]:
    return {
        "task_id": task_id,
        "status": "timeout",
        "stage": "waiting",
        "reason_code": "task_wait_timeout",
        "action_hint": "The task is still running or queued after the local wait timeout. Poll again later or use a larger --timeout value.",
        "wait": {"timeout_seconds": timeout, "interval_seconds": interval},
        "task_api": "/api/v1/tasks/{task_id}",
        "download_api": "/api/v1/tasks/{task_id}/download/{artifact}",
        "next_commands": [
            f"mdtero status {task_id} --wait --timeout {int(timeout)} --json",
            f"mdtero status {task_id} --json",
        ],
    }


def _enrich_task_status(task: dict[str, Any]) -> dict[str, Any]:
    task_id = str(task.get("task_id") or task.get("id") or "").strip()
    if not task_id:
        return task
    _promote_task_result_fields(task)
    _apply_quality_label(task)
    task.setdefault("task_id", task_id)
    task.setdefault("task_api", "/api/v1/tasks/{task_id}")
    task.setdefault("download_api", "/api/v1/tasks/{task_id}/download/{artifact}")
    status = str(task.get("status") or "").strip().lower()
    preferred_artifact = _preferred_parse_artifact(task)
    if status == "succeeded":
        selected_artifact = str(task.get("preferred_artifact") or preferred_artifact or "").strip()
        if selected_artifact:
            task.setdefault("preferred_artifact", selected_artifact)
            result = task.get("result") if isinstance(task.get("result"), dict) else {}
            result.setdefault("preferred_artifact", selected_artifact)
            task["result"] = result
    next_commands = [str(command).strip() for command in task.get("next_commands") or [] if str(command).strip()]
    if next_commands:
        task["next_commands"] = next_commands
        return task
    defaults: list[str]
    if status == "succeeded":
        defaults = [f"mdtero download {task_id} {preferred_artifact} --output-dir ./mdtero-output --json"]
    elif status in {"failed", "cancelled"}:
        is_translation = str(task.get("task_kind") or "").strip() == "translate" or bool(task.get("translation_attempts"))
        defaults = [f"mdtero status {task_id} --json"]
        if is_translation:
            defaults.extend([
                "mdtero translate <parse-task-id-or-paper.md> --to zh-CN --wait --timeout 600 --json",
                "mdtero smoke --skip-translate --json",
            ])
        else:
            defaults.append("mdtero project parse --include-failed --wait --timeout 300 --json")
    else:
        defaults = [f"mdtero status {task_id} --wait --timeout 300 --json"]
    for command in defaults:
        if command not in next_commands:
            next_commands.append(command)
    task["next_commands"] = next_commands
    return task


def _promote_task_result_fields(task: dict[str, Any]) -> dict[str, Any]:
    result = task.get("result") if isinstance(task.get("result"), dict) else {}
    if not isinstance(result, dict):
        return task
    quality = result.get("quality") if isinstance(result.get("quality"), dict) else {}
    parse_outcome = result.get("parse_outcome") if isinstance(result.get("parse_outcome"), dict) else None
    promotions = {
        "selected_provider": result.get("selected_provider") or quality.get("selected_pdf_provider") or quality.get("provider"),
        "parser_strategy": result.get("parser_strategy") or quality.get("parser_strategy"),
        "reason_code": result.get("reason_code"),
        "action_hint": result.get("action_hint"),
        "next_commands": result.get("next_commands"),
        "client_acquisition": result.get("client_acquisition"),
        "parse_outcome": parse_outcome,
        "download_artifacts": result.get("download_artifacts"),
        "translation_attempts": result.get("translation_attempts"),
    }
    for key, value in promotions.items():
        if value not in (None, "", [], {}):
            task.setdefault(key, value)
    return task


def cmd_download(args: argparse.Namespace) -> int:
    client = MdteroClient()
    task: dict[str, Any] | None = None
    try:
        task = client.task(args.task_id)
        _enrich_task_status(task)
        _enrich_task_metadata_for_filename(task)
    except Exception:
        task = None
    filename_template = getattr(args, "filename_template", "{author}_{year}_{shorttitle}")
    download = _download_task_artifact(client, args.task_id, args.artifact, args.output_dir, task=task, filename_template=filename_template)
    payload = {
        "status": "downloaded",
        "task_id": args.task_id,
        "artifact": args.artifact,
        "path": download["path"],
        "original_filename": download.get("original_filename"),
        "quality_label": download.get("quality_label"),
        "quality_warning_code": download.get("quality_warning_code"),
        "quality_warning": download.get("quality_warning"),
        "parse_outcome": download.get("parse_outcome"),
        "parse_billable": download.get("parse_billable"),
        "parse_reason_codes": download.get("parse_reason_codes") or [],
    }
    if task:
        payload["task"] = _download_task_summary(task)
    if getattr(args, "manifest", False):
        payload["manifest"] = _append_download_manifest(args.output_dir, _manifest_row_from_task(task or {}, artifact=args.artifact, path=download["path"], input_value=None, original_filename=download.get("original_filename"), download=download))
    if args.json:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
    else:
        Console().print(f"Downloaded {args.artifact} to {download['path']}")
        Console().print(f"Output directory: {Path(args.output_dir).expanduser().resolve()}")
        warning = download.get("quality_warning") or _quality_warning(str(download.get("quality_label") or ""))
        if warning or download.get("parse_billable") is False:
            Console().print(f"Warning: {warning or 'downloaded artifact is not marked billable full text; verify before citing it.'}")
    return 0


def cmd_translate(args: argparse.Namespace) -> int:
    target = Path(args.task_or_file)
    client = MdteroClient()
    try:
        if target.exists():
            result = client.translate_text(target.read_text(encoding="utf-8"), filename=target.name, target_language=args.to)
        else:
            result = client.translate_task(args.task_or_file, target_language=args.to)
    except MdteroApiError as exc:
        payload = dict(exc.payload or {})
        payload.setdefault("status", "failed")
        payload.setdefault("command", "translate")
        payload.setdefault("task_or_file", args.task_or_file)
        _print_result(redact_sensitive_payload(payload), json_output=args.json)
        return 1
    except ValueError as exc:
        if str(exc) == "translation_source_artifact_missing":
            payload = {
                "status": "failed",
                "error_code": "translation_source_artifact_missing",
                "task_id": args.task_or_file,
                "action_hint": "The parse task does not expose a server-side paper_md path for translation. Run `mdtero status <task-id> --json`; if only a download artifact is available, download paper_md and run `mdtero translate <paper.md> --to zh-CN --wait --timeout 600 --json`.",
                "next_commands": [
                    f"mdtero status {args.task_or_file} --json",
                    f"mdtero download {args.task_or_file} paper_md --output-dir ./mdtero-output --json",
                    "mdtero translate <paper.md> --to zh-CN --wait --timeout 600 --json",
                ],
            }
            _print_result(payload, json_output=args.json)
            return 1
        raise
    _enrich_translate_submission(result)
    if getattr(args, "wait", False) and result.get("task_id"):
        final_task = _wait_for_task(client, str(result["task_id"]), args=args)
        _enrich_task_status(final_task)
        result["final_task"] = final_task
    _print_result(result, json_output=args.json)
    final_status = str((result.get("final_task") or {}).get("status") or "").lower()
    if final_status == "timeout":
        return 2
    if final_status in {"failed", "cancelled"}:
        return 1
    return 0


def _enrich_translate_submission(result: dict[str, Any]) -> dict[str, Any]:
    task_id = str(result.get("task_id") or result.get("id") or "").strip()
    if not task_id:
        return result
    result.setdefault("task_id", task_id)
    result.setdefault("task_api", "/api/v1/tasks/{task_id}")
    result.setdefault("download_api", "/api/v1/tasks/{task_id}/download/{artifact}")
    result.setdefault("preferred_artifact", "translated_md")
    next_commands = [str(command).strip() for command in result.get("next_commands") or [] if str(command).strip()]
    defaults = [
        f"mdtero status {task_id} --wait --timeout 300 --json",
        f"mdtero download {task_id} translated_md --output-dir ./mdtero-output --json",
    ]
    for command in defaults:
        if command not in next_commands:
            next_commands.append(command)
    result["next_commands"] = next_commands
    return result


def cmd_zotero_collections(args: argparse.Namespace) -> int:
    from .zotero import list_zotero_collections, make_zotero_client

    cfg = _zotero_config_from_args(args)
    try:
        client = make_zotero_client(cfg)
        collections = list_zotero_collections(client)
    except Exception as exc:
        payload = _zotero_failure_payload(exc, command="collections")
        _print_result(payload, json_output=args.json)
        return 2
    payload = {
        "status": "ok",
        "collection_count": len(collections),
        "collections": collections,
        "action_hint": "Pick a collection with `mdtero zotero parse --collection <index|name|key> --wait --json`.",
        "next_commands": [
            "mdtero zotero parse --collection <index|name|key> --wait --json",
            "mdtero zotero parse",
        ],
    }
    if args.json:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
    else:
        _print_zotero_collections_table(collections)
        Console().print("Next: mdtero zotero parse   # interactive picker")
        Console().print("Or:   mdtero zotero parse --collection <index|name|key> --wait")
    return 0


def cmd_zotero_import(args: argparse.Namespace) -> int:
    from .zotero import list_zotero_collections, list_zotero_items, make_zotero_client, paper_from_zotero_item, resolve_collection_selector, zotero_item_skip_reason

    cfg = _zotero_config_from_args(args)
    try:
        client = make_zotero_client(cfg)
        collections = list_zotero_collections(client)
        collection = _resolve_zotero_collection(
            collections,
            getattr(args, "collection", None),
            interactive=not bool(args.json),
            json_output=bool(args.json),
        )
    except Exception as exc:
        payload = _zotero_failure_payload(exc, command="import")
        _print_result(payload, json_output=args.json)
        return 2
    if collection is None:
        payload = {
            "status": "failed",
            "command": "zotero_import",
            "reason_code": "zotero_collection_required",
            "error_code": "zotero_collection_required",
            "collections": collections if args.json else None,
            "action_hint": "Pass --collection <index|name|key>, or run without --json to pick interactively.",
            "next_commands": ["mdtero zotero collections --json", "mdtero zotero import --collection <index|name|key> --json"],
        }
        _print_result(payload, json_output=args.json)
        return 2
    imported = 0
    skipped = 0
    imported_items: list[dict[str, Any]] = []
    skipped_items: list[dict[str, Any]] = []
    for item in list_zotero_items(client, collection_id=str(collection["key"]), limit=args.limit):
        paper = paper_from_zotero_item(item)
        if paper is None:
            skipped += 1
            skipped_items.append(zotero_item_skip_reason(item))
            continue
        add_paper(Path.cwd(), paper)
        imported += 1
        imported_items.append({"input": paper.input, "title": paper.title, "doi": paper.doi, "zotero_key": paper.zotero_key})
    payload = {
        "imported_count": imported,
        "skipped_count": skipped,
        "collection": collection,
        "imported": imported_items,
        "skipped": skipped_items,
    }
    if args.json:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
    else:
        Console().print(f"Imported {imported} Zotero item(s) from {collection['name']}; skipped {skipped}.")
    return 0


def cmd_zotero_parse(args: argparse.Namespace) -> int:
    from .zotero import export_collection_pdfs, list_zotero_collections, make_zotero_client

    cfg = _zotero_config_from_args(args)
    console = Console(stderr=True)
    try:
        zotero_client = make_zotero_client(cfg)
        collections = list_zotero_collections(zotero_client)
        collection = _resolve_zotero_collection(
            collections,
            getattr(args, "collection", None),
            interactive=not bool(args.json),
            json_output=bool(args.json),
        )
    except Exception as exc:
        payload = _zotero_failure_payload(exc, command="parse")
        _print_result(payload, json_output=args.json)
        return 2
    if collection is None:
        payload = {
            "status": "failed",
            "command": "zotero_parse",
            "reason_code": "zotero_collection_required",
            "error_code": "zotero_collection_required",
            "collections": collections,
            "action_hint": "Pass --collection <index|name|key>, or run without --json to pick from the interactive list.",
            "next_commands": [
                "mdtero zotero collections --json",
                "mdtero zotero parse --collection <index|name|key> --wait --json",
            ],
        }
        _print_result(payload, json_output=True if args.json else False)
        if not args.json:
            _print_zotero_collections_table(collections)
        return 2

    output_dir = Path(args.output_dir).expanduser().resolve()
    pdf_dir = output_dir / "pdfs"
    if not args.json:
        console.print(f"Collection: [{collection['index']}] {collection['name']} ({collection['key']})")
        console.print(f"Exporting PDF attachments to {pdf_dir} ...")
    export_payload = export_collection_pdfs(
        zotero_client,
        collection_id=str(collection["key"]),
        output_dir=pdf_dir,
        limit=int(args.limit or 50),
    )
    exported = [item for item in export_payload.get("exported") or [] if isinstance(item, dict) and item.get("path")]
    if not exported:
        payload = {
            "status": "failed",
            "command": "zotero_parse",
            "reason_code": "zotero_collection_no_pdfs",
            "error_code": "zotero_collection_no_pdfs",
            "collection": collection,
            "export": export_payload,
            "action_hint": "This collection has no exportable PDF attachments. Sync files in Zotero desktop, or use `mdtero zotero import` for DOI/URL metadata.",
            "next_commands": [
                "mdtero zotero collections --json",
                "mdtero zotero import --collection <index|name|key> --json",
            ],
        }
        _print_result(payload, json_output=args.json)
        return 2

    api = MdteroClient(config=cfg)
    items: list[dict[str, Any]] = []
    download_artifact = "" if bool(getattr(args, "no_download", False)) else str(getattr(args, "download", "paper_md") or "").strip()
    for exported_item in exported:
        path = Path(str(exported_item["path"]))
        source_input = str(exported_item.get("doi") or exported_item.get("url") or path.name)
        submission = api.upload(path, source_input=source_input, source_doi=exported_item.get("doi"))
        _enrich_parse_submission(submission)
        paper = paper_from_submission(source_input, submission, source="zotero-attachment")
        paper.title = str(exported_item.get("title") or paper.title or "") or None
        paper.doi = str(exported_item.get("doi") or paper.doi or "") or None
        paper.zotero_key = str(exported_item.get("parent_key") or "") or None
        paper.source = "zotero"
        add_paper(Path.cwd(), paper)
        row: dict[str, Any] = {
            "title": exported_item.get("title"),
            "doi": exported_item.get("doi"),
            "zotero_key": exported_item.get("parent_key"),
            "attachment_key": exported_item.get("attachment_key"),
            "pdf_path": str(path),
            "pdf_source": exported_item.get("source"),
            "task_id": submission.get("task_id"),
            "status": submission.get("status"),
            "submission": submission,
        }
        if args.wait and submission.get("task_id"):
            task = _wait_for_task(api, str(submission["task_id"]), args=args)
            _enrich_task_status(task)
            if task.get("status") != "timeout":
                update_task(Path.cwd(), task)
            _merge_waited_task_into_submission(submission, task)
            row["status"] = task.get("status") or row["status"]
            row["final_task"] = task
            if (
                download_artifact
                and str(task.get("status") or "") in {"succeeded", "completed"}
                and task.get("task_id")
            ):
                output_dir.mkdir(parents=True, exist_ok=True)
                downloaded = api.download(str(task["task_id"]), download_artifact, output_dir)
                row["download"] = {
                    "artifact": download_artifact,
                    "path": str(downloaded.path) if getattr(downloaded, "path", None) else None,
                    "filename": getattr(downloaded, "filename", None),
                    "status": "downloaded",
                }
        items.append(row)

    succeeded = sum(1 for item in items if str(item.get("status") or "") in {"succeeded", "completed"})
    payload = {
        "status": "succeeded" if succeeded == len(items) and items else ("partial" if succeeded else "failed"),
        "command": "zotero_parse",
        "collection": collection,
        "export": export_payload,
        "parsed_count": len(items),
        "succeeded_count": succeeded,
        "items": items,
        "output_dir": str(output_dir),
        "next_commands": [
            "mdtero zotero sync --json",
            f"mdtero download <task-id> {download_artifact or 'paper_md'} --output-dir {output_dir}",
        ],
    }
    if args.json:
        print(json.dumps(payload, indent=2, ensure_ascii=False, default=str))
    else:
        console.print(
            f"Parsed {succeeded}/{len(items)} PDF attachment(s) from {collection['name']} → {output_dir}"
        )
        for item in items:
            console.print(
                f"- {item.get('status')}: {item.get('title') or item.get('doi') or item.get('pdf_path')} "
                f"({item.get('task_id')})"
            )
    return 0 if payload["status"] == "succeeded" else 2


def cmd_zotero_sync(_args: argparse.Namespace) -> int:
    from .zotero import make_zotero_client, sync_project_to_zotero

    cfg = load_config()
    state = load_project(Path.cwd())
    client = make_zotero_client(cfg)
    payload = sync_project_to_zotero(client, state.papers)
    save_project(Path.cwd(), state)
    if _args.json:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
    else:
        Console().print(f"Synced {payload['synced_count']} Zotero item(s); skipped {payload['skipped_count']}.")
    return 0


def _zotero_config_from_args(args: argparse.Namespace):
    from .config import load_config

    cfg = load_config()
    if getattr(args, "library_id", None):
        cfg.zotero.library_id = args.library_id
    if getattr(args, "library_type", None):
        cfg.zotero.library_type = args.library_type
    if getattr(args, "api_key", None):
        cfg.zotero.api_key = args.api_key
    return cfg


def _zotero_failure_payload(exc: Exception, *, command: str) -> dict[str, Any]:
    message = str(exc)
    reason = "zotero_unavailable"
    if "Configure Zotero" in message or "API_KEY" in message or "library" in message.lower():
        reason = "zotero_not_configured"
    elif "pyzotero" in message:
        reason = "pyzotero_missing"
    return {
        "status": "failed",
        "command": f"zotero_{command}",
        "reason_code": reason,
        "error_code": reason,
        "message": message,
        "action_hint": (
            "Run `mdtero config zotero` and ensure `pyzotero` is installed (`uv tool install mdtero` / pip install pyzotero)."
        ),
        "next_commands": ["mdtero config zotero", "mdtero doctor --json", "mdtero zotero collections --json"],
    }


def _print_zotero_collections_table(collections: list[dict[str, Any]]) -> None:
    from rich.table import Table

    table = Table(title="Zotero collections")
    table.add_column("#", justify="right")
    table.add_column("Name")
    table.add_column("Key")
    table.add_column("Items", justify="right")
    for item in collections:
        table.add_row(
            str(item.get("index") or ""),
            str(item.get("name") or ""),
            str(item.get("key") or ""),
            str(item.get("num_items") or 0),
        )
    Console(stderr=True).print(table)


def _resolve_zotero_collection(
    collections: list[dict[str, Any]],
    selector: str | None,
    *,
    interactive: bool,
    json_output: bool,
) -> dict[str, Any] | None:
    from .zotero import resolve_collection_selector

    cleaned = str(selector or "").strip()
    if cleaned:
        match = resolve_collection_selector(collections, cleaned)
        if match is not None:
            return match
        if not interactive or json_output:
            raise RuntimeError(
                f"Zotero collection not found or not unique: {cleaned!r}. "
                "Use `mdtero zotero collections` and pass an index, exact name, or key."
            )
    if not interactive or json_output:
        return None
    if not collections:
        raise RuntimeError("No Zotero collections found in this library.")
    _print_zotero_collections_table(collections)
    console = Console(stderr=True)
    console.print("Enter collection number, exact name, unique name substring, or key.")
    reply = Prompt.ask("Zotero collection", default="", console=console).strip()
    if not reply:
        return None
    match = resolve_collection_selector(collections, reply)
    if match is None:
        raise RuntimeError(f"Zotero collection not found or not unique: {reply!r}.")
    return match


def cmd_rag_build(_args: argparse.Namespace) -> int:
    root = Path.cwd()
    state = load_project(root)
    client = MdteroClient()
    local_ready_count = _local_ready_for_rag_count(state)
    if local_ready_count == 0:
        payload = _rag_no_succeeded_tasks_payload(state, command="build")
        _print_rag_command_failure(payload, json_output=_args.json)
        return 1
    try:
        project_id, bootstrap = _ensure_server_project_for_rag(client, root, state, getattr(_args, "project_id", None))
    except Exception as exc:
        payload = _rag_bootstrap_failure("build", exc)
        _print_rag_command_failure(payload, json_output=_args.json)
        return 1
    ingest = _import_succeeded_tasks_to_server_project(client, state, project_id)
    if ingest["failures"] or ingest.get("blocked_count"):
        payload = {
            "status": "failed",
            "command": "rag_build",
            "reason_code": "server_project_import_failed" if ingest["failures"] else "low_confidence_tasks_blocked",
            "error_code": "rag_precondition_failed",
            "server_project_id": project_id,
            "bootstrap": bootstrap,
            "ingest": ingest,
            "action_hint": f"Only verified full-text tasks enter RAG by default. Review the blocked items, then rerun `{RAG_INGEST_COMMAND} --include-low-confidence` only when an explicit override is intended.",
            "next_commands": [RAG_INGEST_COMMAND, ONE_COMMAND_RAG_BOOTSTRAP, RAG_STATUS_COMMAND, RAG_BUILD_COMMAND],
        }
        _print_rag_command_failure(payload, json_output=_args.json)
        return 1
    try:
        result = client.rag_build(project_id)
    except Exception as exc:
        payload = _rag_command_failure("build", project_id, exc)
        payload["bootstrap"] = bootstrap
        payload["ingest"] = ingest
        _print_rag_command_failure(payload, json_output=_args.json)
        return 1
    result.setdefault("server_project_id", project_id)
    result.setdefault("bootstrap", bootstrap)
    result.setdefault("ingest", ingest)
    if getattr(_args, "wait", False):
        status_after_build = _wait_for_rag_ready(client, project_id, args=_args)
        result.setdefault("status_after_build", status_after_build)
        if _rag_status_payload_is_ready(status_after_build):
            result.setdefault("status", status_after_build.get("status", "ready"))
            result.setdefault("reason_code", status_after_build.get("reason_code", "indexed"))
            ensure_rag_contract(result)
            _print_result(redact_sensitive_payload(result), json_output=_args.json)
            return 0
        readiness = status_after_build.get("readiness") if isinstance(status_after_build.get("readiness"), dict) else {}
        pending = readiness.get("pending_embedding_count", (status_after_build.get("summary") or {}).get("pending_embedding_count"))
        eta = readiness.get("estimated_embed_seconds_remaining", (status_after_build.get("summary") or {}).get("estimated_embed_seconds_remaining"))
        result.setdefault(
            "action_hint",
            (
                "RAG build finished the HTTP call, but the index is not query-ready yet "
                f"(pending_embedding={pending}, eta_seconds≈{eta}). "
                "Poll `mdtero rag status --json`, then retry `mdtero rag query \"<question>\" --build-if-needed --json`."
            ),
        )
        result.setdefault("next_commands", [RAG_STATUS_COMMAND, ONE_COMMAND_RAG_BOOTSTRAP, RAG_BUILD_COMMAND, GENERIC_RAG_QUERY_COMMAND])
        result["status"] = str(status_after_build.get("status") or "partial")
        result["reason_code"] = str(status_after_build.get("reason_code") or "rag_index_not_ready")
        ensure_rag_contract(result)
        _print_result(redact_sensitive_payload(result), json_output=_args.json)
        return 1
    ensure_rag_contract(result)
    _print_result(redact_sensitive_payload(result), json_output=_args.json)
    return 0


def cmd_rag_query(args: argparse.Namespace) -> int:
    bootstrap: dict[str, Any] | None = None
    console = Console()
    json_output = bool(getattr(args, "json", False))
    # Argparse defaults build-if-needed to True; hand-built test namespaces omit it and stay False.
    build_if_needed = bool(getattr(args, "build_if_needed", False))
    synthesize = bool(getattr(args, "synthesize", True))
    limit = max(1, min(int(getattr(args, "limit", 5) or 5), 20))
    dois = [str(item).strip() for item in (getattr(args, "doi", None) or []) if str(item).strip()]
    document_ids = [int(item) for item in (getattr(args, "document_id", None) or []) if int(item) > 0]
    if build_if_needed:
        client = MdteroClient()
        root = Path.cwd()
        state = load_project(root)
        if _local_ready_for_rag_count(state) == 0:
            payload = _rag_no_succeeded_tasks_payload(state, command="query", question=args.question)
            _print_rag_command_failure(payload, json_output=json_output)
            return 1
        if not json_output:
            console.print("[dim]Preparing project for RAG…[/dim]")
        try:
            project_id, bootstrap_meta = _ensure_server_project_for_rag(client, root, state, getattr(args, "project_id", None))
        except Exception as exc:
            payload = _rag_bootstrap_failure("query", exc)
            payload["question"] = args.question
            _print_rag_command_failure(payload, json_output=json_output)
            return 1
        if not json_output:
            console.print(f"[dim]Server project {project_id}: importing completed papers…[/dim]")
        ingest = _import_succeeded_tasks_to_server_project(client, load_project(root), project_id)
        bootstrap = {"bootstrap": bootstrap_meta, "ingest": ingest}
        if ingest["failures"] or ingest.get("blocked_count"):
            payload = _rag_query_bootstrap_not_ready(project_id, args.question, bootstrap, reason_code="server_project_import_failed")
            if ingest.get("blocked_count") and not ingest["failures"]:
                payload["reason_code"] = "low_confidence_tasks_blocked"
                payload["action_hint"] = "Only verified full-text tasks enter RAG by default. Review blocked items and explicitly ingest them with `mdtero project ingest --include-low-confidence` if appropriate."
            _print_rag_command_failure(payload, json_output=json_output)
            return 1
        if not json_output:
            console.print("[dim]Building or refreshing server RAG index…[/dim]")
        try:
            build = client.rag_build(project_id)
        except Exception as exc:
            payload = _rag_command_failure("build", project_id, exc)
            payload["command"] = "rag_query"
            payload["question"] = args.question
            payload["bootstrap"] = bootstrap
            _print_rag_command_failure(payload, json_output=json_output)
            return 1
        bootstrap["build"] = build
        if not _rag_status_payload_is_ready(build):
            status_after_build = _wait_for_rag_ready(client, project_id, args=args)
            bootstrap["status_after_build"] = status_after_build
            if not _rag_status_payload_is_ready(status_after_build):
                reason_code = str(status_after_build.get("reason_code") or "rag_index_not_ready")
                payload = _rag_query_build_not_ready(project_id, args.question, bootstrap, reason_code=reason_code)
                payload["status_after_build"] = status_after_build
                _print_rag_command_failure(payload, json_output=json_output)
                return 1
    else:
        client = MdteroClient()
        project_id = _server_project_id_or_report(args, command="query")
    if project_id is None:
        return 1
    if not json_output:
        console.print(f"[dim]Querying project {project_id}…[/dim]")
    try:
        result = client.rag_query(
            project_id,
            args.question,
            limit=limit,
            synthesize=synthesize,
            document_ids=document_ids or None,
            dois=dois or None,
        )
    except Exception as exc:
        payload = _rag_command_failure("query", project_id, exc)
        if bootstrap is not None:
            payload["bootstrap"] = bootstrap
            payload.setdefault("question", args.question)
        if not build_if_needed:
            payload.setdefault(
                "action_hint",
                f"Index may be missing. Retry with `mdtero rag ask \"{args.question}\"` or enable `--build-if-needed`.",
            )
            payload.setdefault(
                "next_commands",
                [f'mdtero rag ask "{args.question}"', RAG_STATUS_COMMAND, ONE_COMMAND_RAG_BOOTSTRAP, GENERIC_RAG_QUERY_COMMAND],
            )
        _print_rag_command_failure(payload, json_output=json_output)
        return 1
    result = _normalize_rag_query_payload(result, project_id=project_id, question=args.question)
    if bootstrap is not None:
        result.setdefault("bootstrap", bootstrap)
    _print_rag_query_result(result, json_output=json_output)
    return 0


def cmd_rag_ask(args: argparse.Namespace) -> int:
    """Human-friendly query path: always bootstrap when needed."""
    args.build_if_needed = True
    if not hasattr(args, "synthesize"):
        args.synthesize = True
    if not hasattr(args, "limit"):
        args.limit = 5
    return cmd_rag_query(args)


def _rag_query_bootstrap_not_ready(project_id: str, question: str, bootstrap: dict[str, Any], *, reason_code: str) -> dict[str, Any]:
    return {
        "status": "failed",
        "command": "rag_query",
        "reason_code": reason_code,
        "error_code": "rag_precondition_failed",
        "server_project_id": project_id,
        "question": question,
        "bootstrap": bootstrap,
        "action_hint": f"RAG query bootstrap could not import every succeeded parse task. Fix the import failures, rerun `{RAG_INGEST_COMMAND}`, then retry `{ONE_COMMAND_RAG_BOOTSTRAP}`.",
        "next_commands": [RAG_INGEST_COMMAND, ONE_COMMAND_RAG_BOOTSTRAP, RAG_STATUS_COMMAND, RAG_BUILD_COMMAND, GENERIC_RAG_QUERY_COMMAND],
    }


def _rag_query_build_not_ready(project_id: str, question: str, bootstrap: dict[str, Any], *, reason_code: str) -> dict[str, Any]:
    return {
        "status": "failed",
        "command": "rag_query",
        "reason_code": reason_code,
        "error_code": "rag_precondition_failed",
        "server_project_id": project_id,
        "question": question,
        "bootstrap": bootstrap,
        "action_hint": "Server-side RAG build has not become query-ready yet. Keep polling `mdtero rag status --json`, then retry the one-command RAG query.",
        "next_commands": [RAG_STATUS_COMMAND, ONE_COMMAND_RAG_BOOTSTRAP, RAG_BUILD_COMMAND, GENERIC_RAG_QUERY_COMMAND],
    }


def _rag_status_payload_is_ready(payload: dict[str, Any]) -> bool:
    if not isinstance(payload, dict):
        return False
    readiness = payload.get("readiness") if isinstance(payload.get("readiness"), dict) else None
    if readiness is not None and "ready_for_query" in readiness:
        return bool(readiness.get("ready_for_query"))
    ensure_rag_contract(payload)
    readiness = payload.get("readiness") if isinstance(payload.get("readiness"), dict) else {}
    return bool(readiness.get("ready_for_query"))


def _local_ready_for_rag_count(state: Any) -> int:
    return sum(1 for paper in state.papers if paper_is_ready_for_ingest(paper))


def _rag_local_coverage_payload(state: Any) -> dict[str, Any]:
    try:
        return project_rag_local_coverage(state)
    except Exception:
        return {
            "paper_count": len(getattr(state, "papers", []) or []),
            "ready_for_ingest_count": _local_ready_for_rag_count(state),
            "blocked_count": 0,
            "pending_count": 0,
            "failed_count": 0,
            "ready": [],
            "blocked": [],
        }


def _rag_recovery_commands() -> list[str]:
    return [
        "mdtero parse 10.48550/arXiv.1706.03762 --trace --wait --timeout 300 --json",
        "mdtero parse --file <paper.pdf|paper.epub|paper.html|paper.xml> --trace --wait --timeout 600 --json",
        "mdtero parse <doi-or-url> --trace --wait --timeout 300 --json",
        "mdtero project refresh --wait --timeout 300 --json",
        "mdtero rag query \"<question>\" --build-if-needed --json",
    ]


def _smoke_add_step(payload: dict[str, Any], name: str, status: str, **fields: Any) -> dict[str, Any]:
    step = {
        "name": name,
        "status": status,
        "duration_ms": fields.pop("duration_ms", None),
    }
    step.update({key: value for key, value in fields.items() if value not in (None, "", [], {})})
    payload.setdefault("steps", []).append(redact_sensitive_payload(step))
    return step


def _smoke_coverage_contract(args: argparse.Namespace) -> dict[str, Any]:
    timeout = int(float(getattr(args, "timeout", DEFAULT_WAIT_TIMEOUT_SECONDS) or DEFAULT_WAIT_TIMEOUT_SECONDS))
    translate_to = str(getattr(args, "translate_to", "zh-CN") or "zh-CN")
    skipped = []
    if getattr(args, "skip_discovery", False):
        skipped.append("discovery")
    if getattr(args, "skip_download", False):
        skipped.append("artifact_download")
    if getattr(args, "skip_translate", False):
        skipped.append("translation")
    if getattr(args, "skip_rag", False):
        skipped.extend(["rag", "mcp_briefing"])
    return {
        "schema_version": "2026-05-27",
        "goal": "production_cli_smoke",
        "covered_by_this_command": [
            "auth_config_presence",
            "local_multi_source_discovery"
            if not getattr(args, "skip_discovery", False)
            else "discovery_skipped",
            "doi_or_url_route_parse_status",
            "artifact_download" if not getattr(args, "skip_download", False) else "artifact_download_skipped",
            "translation_task" if not getattr(args, "skip_translate", False) else "translation_skipped",
            "server_rag_build_query" if not getattr(args, "skip_rag", False) else "rag_skipped",
            "document_content_evidence" if not getattr(args, "skip_rag", False) else "document_content_skipped",
            "mcp_agent_briefing_contract" if not getattr(args, "skip_rag", False) else "mcp_briefing_skipped",
        ],
        "requires_separate_smoke": [
            {
                "id": "pdf_upload",
                "command": f"mdtero parse --file <paper.pdf> --trace --wait --timeout {timeout} --json",
                "reason": "PDF upload requires a user-selected local PDF and should not be implied by DOI smoke.",
            },
            {
                "id": "epub_upload",
                "command": f"mdtero parse --file <paper.epub> --trace --wait --timeout {timeout} --json",
                "reason": "EPUB upload is a separate raw-file path from DOI/native-source parsing.",
            },
            {
                "id": "browser_extension_mv3",
                "command": "npm --prefix extension test -- --run && npm --prefix extension run build && python3 scripts/ci/extension_dist_smoke.py",
                "reason": "Extension OAuth, current-page capture, PDF/EPUB upload UI, polling, translation, and download are packaged in the MV3 bundle.",
            },
        ],
        "post_success_next_commands": _dedupe_string_list([
            "mdtero doctor --json",
            f"mdtero parse --file <paper.pdf> --trace --wait --timeout {timeout} --json",
            f"mdtero translate <task-id-or-paper.md> --to {translate_to} --wait --timeout {timeout} --json",
            "mdtero rag query \"<question>\" --build-if-needed --json",
            "mdtero mcp briefing --json",
            "mdtero mcp serve",
        ]),
        "skipped_by_flags": skipped,
        "artifact_expectations": {
            "parse": ["paper_md", "paper_bundle"],
            "translate": ["translated_md"],
            "source": ["paper_pdf", "paper_xml"],
        },
        "evidence_fields": ["reason_code", "action_hint", "download_artifacts", "selected_provider", "parser_strategy", "client_acquisition", "citation_contract", "citations", "source_nodes"],
    }


def _smoke_document_content_step(
    client: MdteroClient,
    project_id: str,
    query: dict[str, Any],
) -> tuple[str, dict[str, Any]]:
    citations = query.get("citations") if isinstance(query.get("citations"), list) else []
    first = next((item for item in citations if isinstance(item, dict) and item.get("document_id") not in (None, "")), None)
    if first is None:
        return (
            "failed",
            {
                "server_project_id": project_id,
                "reason_code": "citation_locator_missing",
                "action_hint": "RAG query returned no document_id citation locator for evidence expansion.",
            },
        )
    document_id = first.get("document_id")
    offset = int(first.get("offset") or first.get("char_start") or 0)
    try:
        content = client.document_content(project_id, document_id, offset=offset, limit=500)
    except Exception as exc:
        return ("failed", {"server_project_id": project_id, "document_id": document_id, "offset": offset, **_smoke_exception_payload(exc, default_reason="document_content_failed")})
    text = str(content.get("text") or "")
    if not text.strip():
        return (
            "failed",
            {
                "server_project_id": project_id,
                "document_id": document_id,
                "offset": offset,
                "reason_code": "document_content_empty",
                "action_hint": "Document content slice was empty; verify the citation offset and project import.",
            },
        )
    return (
        "succeeded",
        {
            "server_project_id": project_id,
            "document_id": document_id,
            "doc_id": content.get("doc_id") or first.get("doc_id"),
            "offset": content.get("offset", offset),
            "text_preview": text[:240],
            "reason_code": "document_content_succeeded",
            "result": content,
        },
    )


def _enrich_smoke_failure_summary(payload: dict[str, Any]) -> dict[str, Any]:
    failed_steps = [
        step
        for step in payload.get("steps") or []
        if isinstance(step, dict) and str(step.get("status") or "").lower() == "failed"
    ]
    payload["reason_code"] = "smoke_failed"
    payload["failed_steps"] = [_smoke_failed_step_summary(step) for step in failed_steps]
    first_failed = failed_steps[0] if failed_steps else {}
    first_name = str(first_failed.get("name") or "unknown")
    first_reason = _smoke_step_reason_code(first_failed)
    first_hint = _smoke_step_action_hint(first_failed, first_reason)
    payload["primary_failure"] = {
        "step": first_name,
        "reason_code": first_reason,
        "action_hint": first_hint,
    }
    payload["action_hint"] = (
        f"Smoke failed at `{first_name}` with `{first_reason}`. "
        f"{payload['primary_failure']['action_hint']}"
    )
    recovery_commands: list[str] = []
    for step in failed_steps:
        recovery_commands.extend(_smoke_step_next_commands(step))
    if not recovery_commands:
        recovery_commands = _smoke_failure_next_commands(first_reason)
    payload["next_commands"] = _dedupe_string_list([*recovery_commands, *payload.get("next_commands", [])])
    return payload


def _smoke_failed_step_summary(step: dict[str, Any]) -> dict[str, Any]:
    reason_code = _smoke_step_reason_code(step)
    summary: dict[str, Any] = {
        "name": step.get("name"),
        "reason_code": reason_code,
        "action_hint": _smoke_step_action_hint(step, reason_code),
        "next_commands": _smoke_step_next_commands(step),
    }
    for key in ("task_id", "http_status", "server_project_id"):
        if step.get(key) not in (None, "", [], {}):
            summary[key] = step.get(key)
    return summary


def _smoke_step_reason_code(step: dict[str, Any]) -> str:
    result = step.get("result") if isinstance(step.get("result"), dict) else {}
    final_task = result.get("final_task") if isinstance(result.get("final_task"), dict) else {}
    return str(
        step.get("reason_code")
        or step.get("error_code")
        or final_task.get("reason_code")
        or final_task.get("error_code")
        or result.get("reason_code")
        or result.get("error_code")
        or "step_failed"
    )


def _smoke_step_action_hint(step: dict[str, Any], reason_code: str) -> str:
    result = step.get("result") if isinstance(step.get("result"), dict) else {}
    final_task = result.get("final_task") if isinstance(result.get("final_task"), dict) else {}
    hint = str(step.get("action_hint") or final_task.get("action_hint") or result.get("action_hint") or "").strip()
    return hint or _smoke_action_hint(reason_code)


def _smoke_step_next_commands(step: dict[str, Any]) -> list[str]:
    reason_code = _smoke_step_reason_code(step)
    result = step.get("result") if isinstance(step.get("result"), dict) else {}
    final_task = result.get("final_task") if isinstance(result.get("final_task"), dict) else {}
    if reason_code.startswith("translation_provider"):
        return _smoke_failure_next_commands(reason_code)
    commands = _detail_next_commands(step) or _detail_next_commands(result)
    if commands:
        return commands
    return _dedupe_string_list([*_smoke_failure_next_commands(reason_code), *_detail_next_commands(final_task)])


def _smoke_exception_payload(exc: Exception, *, default_reason: str) -> dict[str, Any]:
    detail = _http_error_detail(exc)
    message = str(detail.get("message") or exc)
    reason_code = str(detail.get("reason_code") or detail.get("error_code") or default_reason)
    if default_reason == "mcp_briefing_failed" and message.startswith("mcp_briefing_missing_tools"):
        reason_code = message
    status_code = _exception_status_code(exc)
    if status_code in {401, 403} or reason_code in {"authentication_required", "missing_or_invalid_credentials"}:
        reason_code = "authentication_required" if status_code != 403 else "forbidden"
    action_hint = str(detail.get("action_hint") or _smoke_action_hint(reason_code))
    payload = {
        "reason_code": reason_code,
        "error_code": reason_code,
        "error_type": exc.__class__.__name__,
        "http_status": status_code,
        "message": message,
        "action_hint": action_hint,
        "next_commands": _detail_next_commands(detail) or _smoke_failure_next_commands(reason_code),
    }
    return redact_sensitive_payload(payload)


def _smoke_action_hint(reason_code: str) -> str:
    if reason_code in {"auth_missing", "authentication_required", "unauthorized", "forbidden"}:
        return "Production auth failed. Configure a valid Mdtero API key, verify with `mdtero doctor --json`, then rerun smoke."
    if reason_code in {"rag_index_not_built", "project_has_no_chunks", "server_project_import_failed"}:
        return "Check server RAG with `mdtero rag status --json`, then rerun `mdtero smoke --json`."
    if reason_code.startswith("translation_provider") or reason_code in {"translate_failed", "translation_task_id_missing"}:
        return "Check backend translation provider diagnostics, quota, and API keys, then rerun `mdtero smoke --json`."
    if reason_code in {"task_wait_timeout", "rag_wait_timeout"}:
        return "The backend is still processing. Rerun smoke with a larger --timeout, or poll the task/RAG status directly."
    if reason_code == "mcp_briefing_failed" or reason_code.startswith("mcp_briefing_missing_tools"):
        return "Check local project state with `mdtero mcp briefing --json`; the CLI should expose agent_briefing, server_rag_status, server_rag_build, and rag_query before launch."
    return "Inspect this smoke step and rerun after fixing the reported backend or client path."


def _smoke_failure_next_commands(reason_code: str) -> list[str]:
    if reason_code in {"auth_missing", "authentication_required", "unauthorized", "forbidden"}:
        return ["mdtero setup --api-key --json", "mdtero doctor --json", "mdtero smoke --json --timeout 600 --interval 2"]
    if reason_code in {"rag_index_not_built", "project_has_no_chunks", "server_project_import_failed", "rag_failed"}:
        return [ONE_COMMAND_RAG_BOOTSTRAP, RAG_STATUS_COMMAND, RAG_BUILD_COMMAND, GENERIC_RAG_QUERY_COMMAND, RAG_MCP_BRIEFING_COMMAND, RAG_MCP_SERVE_COMMAND]
    if reason_code == "mcp_briefing_failed" or reason_code.startswith("mcp_briefing_missing_tools"):
        return ["mdtero mcp briefing --json", "mdtero rag status --json", "mdtero mcp serve"]
    if reason_code in {"parse_failed", "task_wait_timeout"}:
        return ["mdtero parse 10.48550/arXiv.1706.03762 --trace --wait --timeout 600 --json", "mdtero status <task-id> --json"]
    if reason_code.startswith("translation_provider") or reason_code in {"translate_failed", "translation_task_id_missing"}:
        return [
            "mdtero status <translation-task-id> --json",
            "mdtero translate <task-id-or-paper.md> --to zh-CN --wait --timeout 600 --json",
            "mdtero smoke --skip-translate --json",
        ]
    return ["mdtero doctor --json", "mdtero smoke --json"]


def _wait_for_rag_ready(client: MdteroClient, project_id: str, *, args: argparse.Namespace) -> dict[str, Any]:
    interval = max(0.5, float(getattr(args, "interval", DEFAULT_WAIT_INTERVAL_SECONDS) or DEFAULT_WAIT_INTERVAL_SECONDS))
    timeout = max(0.5, float(getattr(args, "timeout", DEFAULT_WAIT_TIMEOUT_SECONDS) or DEFAULT_WAIT_TIMEOUT_SECONDS))
    deadline = time.monotonic() + timeout
    last_status: dict[str, Any] = {}
    while True:
        last_status = client.rag_status(project_id)
        ensure_rag_contract(last_status)
        if _rag_status_payload_is_ready(last_status):
            return last_status
        status = str(last_status.get("status") or "").lower()
        if status in {"failed", "cancelled", "error"}:
            return last_status
        if time.monotonic() >= deadline:
            last_status.setdefault("status", "timeout")
            last_status.setdefault("reason_code", "rag_wait_timeout")
            readiness = last_status.get("readiness") if isinstance(last_status.get("readiness"), dict) else {}
            pending = readiness.get("pending_embedding_count")
            eta = readiness.get("estimated_embed_seconds_remaining")
            last_status.setdefault(
                "action_hint",
                (
                    "RAG build did not become ready within the local wait timeout "
                    f"(pending_embedding={pending}, eta_seconds≈{eta}). "
                    "Poll again later with `mdtero rag status --json`."
                ),
            )
            last_status.setdefault("next_commands", ["mdtero rag status --json", "mdtero rag query \"<question>\" --build-if-needed --json"])
            ensure_rag_contract(last_status)
            return last_status
        time.sleep(interval)


def _print_smoke_result(payload: dict[str, Any], *, json_output: bool) -> None:
    payload = redact_sensitive_payload(payload)
    if json_output:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
        return
    console = Console()
    console.print(f"Smoke: {payload.get('status')} ({payload.get('reason_code')})")
    console.print(f"Workdir: {payload.get('workdir')}")
    table = Table("Step", "Status", "Reason")
    for step in payload.get("steps") or []:
        table.add_row(str(step.get("name") or ""), str(step.get("status") or ""), str(step.get("reason_code") or step.get("error_code") or ""))
    console.print(table)
    action_hint = str(payload.get("action_hint") or "").strip()
    if action_hint:
        console.print(f"Hint: {action_hint}")
    next_commands = [str(command).strip() for command in payload.get("next_commands") or [] if str(command).strip()]
    if next_commands:
        console.print("Next:")
        for command in next_commands:
            console.print(f"  {command}")


def _rag_no_succeeded_tasks_payload(state: Any, *, command: str, question: str | None = None) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "status": "not_ready",
        "command": f"rag_{command}",
        "reason_code": "no_succeeded_tasks",
        "error_code": "rag_precondition_failed",
        "server_project_id": state.server_project_id,
        "project": state.name,
        "local_ready_for_ingest_count": 0,
        "local_paper_count": len(state.papers),
        "action_hint": "Parse at least one paper successfully before building or querying server-side RAG. Use the arXiv smoke DOI, direct file upload, or browser-extension handoff, then refresh the local project.",
        "next_commands": _rag_recovery_commands(),
    }
    if question is not None:
        payload["question"] = question
        payload["answer"] = None
    return payload


def _parse_content_target(raw: str) -> tuple[int, int | None]:
    text = str(raw or "").strip()
    if not text:
        raise ValueError("document target is required")
    offset: int | None = None
    if "@" in text:
        left, right = text.rsplit("@", 1)
        text = left.strip()
        if right.strip():
            offset = int(right.strip())
    lowered = text.lower()
    if lowered.startswith("mdtero-doc-"):
        text = text.split("-", 2)[-1]
    document_id = int(str(text).strip())
    if document_id <= 0:
        raise ValueError("document_id must be a positive integer")
    return document_id, offset


def cmd_content(args: argparse.Namespace) -> int:
    console = Console()
    json_output = bool(getattr(args, "json", False))
    try:
        document_id, target_offset = _parse_content_target(str(args.target))
    except Exception as exc:
        payload = {
            "status": "failed",
            "command": "content",
            "reason_code": "invalid_document_target",
            "error_code": "invalid_document_target",
            "message": str(exc),
            "action_hint": "Pass a document_id from RAG citations, or `mdtero-doc-<id>@<offset>`.",
            "next_commands": ['mdtero rag query "<question>" --build-if-needed --json'],
        }
        _print_result(redact_sensitive_payload(payload), json_output=json_output)
        return 1

    offset = int(args.offset) if getattr(args, "offset", None) is not None else (target_offset or 0)
    limit = max(1, min(int(getattr(args, "limit", 2000) or 2000), 8192))
    root = Path.cwd()
    try:
        state = load_project(root)
    except Exception:
        state = None
    project_id = str(getattr(args, "project_id", None) or (state.server_project_id if state else "") or "").strip()
    if not project_id:
        payload = {
            "status": "failed",
            "command": "content",
            "reason_code": "project_not_linked",
            "error_code": "project_not_linked",
            "action_hint": "Bind a server project first (`mdtero rag query ... --build-if-needed`) or pass --project-id.",
            "next_commands": ['mdtero rag query "<question>" --build-if-needed --json', "mdtero project status --json"],
        }
        _print_result(redact_sensitive_payload(payload), json_output=json_output)
        return 1

    client = MdteroClient()
    try:
        result = client.document_content(
            project_id,
            document_id,
            offset=offset,
            limit=limit,
            line_start=getattr(args, "line_start", None),
            line_end=getattr(args, "line_end", None),
        )
    except Exception as exc:
        payload = {
            "status": "failed",
            "command": "content",
            "reason_code": "document_content_failed",
            "error_code": "document_content_failed",
            "project_id": project_id,
            "document_id": document_id,
            "offset": offset,
            "message": str(exc),
            "action_hint": "Confirm the document is imported into this project and the offset comes from a RAG citation.",
            "next_commands": ['mdtero rag query "<question>" --build-if-needed --json', "mdtero project status --json"],
        }
        if isinstance(exc, MdteroApiError):
            payload.update({k: v for k, v in (exc.payload or {}).items() if k not in payload})
        _print_result(redact_sensitive_payload(payload), json_output=json_output)
        return 1

    result.setdefault("command", "content")
    result.setdefault("project_id", project_id)
    if json_output:
        _print_result(redact_sensitive_payload(result), json_output=True)
        return 0

    citation = result.get("citation") if isinstance(result.get("citation"), dict) else {}
    doc_id = str(result.get("doc_id") or citation.get("doc_id") or f"mdtero-doc-{document_id}")
    used_offset = citation.get("offset", result.get("offset", offset))
    console.print(f"[bold]{doc_id}@{used_offset}[/bold]  project={project_id}")
    text = str(result.get("text") or "")
    if text:
        console.print(text)
    else:
        console.print("[dim](empty slice)[/dim]")
    if result.get("more") and result.get("next_offset") is not None:
        console.print(
            f"[dim]more=true next_offset={result.get('next_offset')}; "
            f"continue with `mdtero content {doc_id}@{result.get('next_offset')} --limit {limit}`[/dim]"
        )
    return 0


def cmd_rag_status(args: argparse.Namespace) -> int:
    state = load_project(Path.cwd())
    indexed = sum(1 for paper in state.papers if paper_is_ready_for_ingest(paper))
    local_coverage = _rag_local_coverage_payload(state)
    console = Console()
    project_id = args.project_id or state.server_project_id
    if project_id:
        try:
            result = MdteroClient().rag_status(project_id)
        except Exception as exc:
            http_status = exc.response.status_code if isinstance(exc, httpx.HTTPStatusError) else None
            next_commands = [RAG_INGEST_COMMAND]
            if indexed:
                next_commands.append(ONE_COMMAND_RAG_BOOTSTRAP)
            next_commands.append(RAG_STATUS_COMMAND)
            if indexed:
                next_commands.append(RAG_BUILD_COMMAND)
            payload = {
                "status": "unavailable",
                "reason_code": "server_rag_status_unavailable",
                "project": state.name,
                "server_project_id": project_id,
                "local_ready_for_ingest_count": indexed,
                "local_paper_count": len(state.papers),
                "local_rag_coverage": local_coverage,
                "error_type": exc.__class__.__name__,
                "http_status": http_status,
                "action_hint": f"Server RAG status is unavailable. Deploy the backend /api/v1 project RAG routes, then rerun `{ONE_COMMAND_RAG_BOOTSTRAP}` or inspect with `{RAG_STATUS_COMMAND}`.",
                "next_commands": next_commands,
            }
            ensure_rag_contract(payload)
            payload = redact_sensitive_payload(payload)
            if args.json:
                print(json.dumps(payload, indent=2, ensure_ascii=False))
            else:
                console.print(f"Project {state.name}: {indexed}/{len(state.papers)} local paper(s) have downloadable artifacts for server RAG.")
                console.print(f"Server project: {project_id}; status unavailable ({exc.__class__.__name__}).")
                console.print(f"Hint: {payload['action_hint']}")
                console.print("Next:")
                for command in next_commands:
                    console.print(f"  {command}")
                _print_rag_agent_tool_plan(payload, console=console)
            return 1
        summary = result.get("summary") if isinstance(result.get("summary"), dict) else {}
        result.setdefault("project", state.name)
        result.setdefault("server_project_id", str(project_id))
        result.setdefault("local_ready_for_ingest_count", indexed)
        result.setdefault("local_paper_count", len(state.papers))
        result.setdefault("local_rag_coverage", local_coverage)
        ensure_rag_contract(result)
        if args.json:
            print(json.dumps(redact_sensitive_payload(result), indent=2, ensure_ascii=False))
            return 0
        from rich.panel import Panel
        from rich.table import Table

        status = str(result.get("status") or "unknown")
        reason = str(result.get("reason_code") or "unknown")
        readiness = result.get("readiness") if isinstance(result.get("readiness"), dict) else {}
        ready = bool(readiness.get("ready_for_query"))
        console.print(
            Panel(
                f"{state.name} · {status} ({reason})",
                title="RAG status",
                border_style="green" if ready else "yellow",
            )
        )
        table = Table(show_header=False, box=None, padding=(0, 1))
        table.add_column("k", style="dim")
        table.add_column("v")
        table.add_row("Server project", str(project_id))
        table.add_row("Ready for query", "yes" if ready else "no")
        table.add_row("Next step", str(readiness.get("next_step") or "inspect_status"))
        table.add_row("Provider", f"{result.get('selected_provider') or 'voyage'} · {result.get('provider_state') or 'unknown'}")
        table.add_row("Model", str(summary.get("embedding_model") or result.get("embedding_model") or "unknown"))
        table.add_row(
            "Chunks",
            (
                f"{readiness.get('embedded_count', summary.get('embedded_count', 0))}/"
                f"{readiness.get('chunk_count', summary.get('chunk_count', 0))} embeddable embedded"
            ),
        )
        table.add_row("Pending embed", str(readiness.get("pending_embedding_count", summary.get("pending_embedding_count", 0))))
        table.add_row("Empty chunks skipped", str(readiness.get("empty_chunk_count", summary.get("empty_chunk_count", 0))))
        table.add_row(
            "ETA (embed)",
            f"~{readiness.get('estimated_embed_seconds_remaining', summary.get('estimated_embed_seconds_remaining', 0))}s",
        )
        table.add_row("Local ready", f"{indexed}/{len(state.papers)} paper artifact(s)")
        console.print(table)
        action_hint = redact_sensitive_text(result.get("action_hint")).strip()
        if action_hint:
            console.print(f"\nHint: {action_hint}")
        next_commands = [str(command).strip() for command in result.get("next_commands") or [] if str(command).strip()]
        if next_commands:
            console.print("\n[bold]Next[/bold]")
            human_first = next(
                (command for command in next_commands if "rag ask" in command or ("rag query" in command and "--json" not in command)),
                None,
            )
            if human_first is None:
                # Offer a terminal-friendly ask command alongside agent JSON commands.
                console.print('  mdtero rag ask "What are the strongest findings?"')
            elif "rag ask" not in human_first:
                console.print('  mdtero rag ask "What are the strongest findings?"')
            for command in next_commands[:5]:
                console.print(f"  {command}")
        _print_rag_agent_tool_plan(redact_sensitive_payload(result), console=console)
        return 0
    payload = {
        "status": "not_ready",
        "reason_code": "server_project_not_linked",
        "project": state.name,
        "server_project_id": None,
        "local_ready_for_ingest_count": indexed,
        "local_paper_count": len(state.papers),
        "local_rag_coverage": local_coverage,
        "action_hint": f"Run `{ONE_COMMAND_RAG_BOOTSTRAP}` to create and bind a server project, import succeeded parse tasks, build server-side RAG, and query without copying a server project id.",
        "next_commands": [ONE_COMMAND_RAG_BOOTSTRAP, RAG_STATUS_COMMAND, RAG_BUILD_COMMAND, GENERIC_RAG_QUERY_COMMAND],
    }
    ensure_rag_contract(payload)
    if args.json:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
        return 0
    console.print(f"Project {state.name}: {indexed}/{len(state.papers)} local paper(s) have downloadable artifacts for server RAG.")
    console.print(f"Server project: not linked. Hint: {payload['action_hint']}")
    console.print("Next:")
    for command in payload["next_commands"]:
        console.print(f"  {command}")
    _print_rag_agent_tool_plan(payload, console=console)
    return 0


def cmd_mcp_serve(_args: argparse.Namespace) -> int:
    from .mcp import serve_project_context

    serve_project_context(Path.cwd())
    return 0


def cmd_relay_serve(args: argparse.Namespace) -> int:
    import asyncio

    from .relay import run_relay_server

    cfg = load_config()
    if not cfg.is_authenticated:
        payload = {
            "status": "failed",
            "reason_code": "auth_missing",
            "action_hint": AUTH_MISSING_ACTION_HINT,
            "next_commands": list(AUTH_MISSING_NEXT_COMMANDS),
        }
        if args.json:
            print(json.dumps(payload, indent=2, ensure_ascii=False))
        else:
            Console().print(payload["action_hint"])
            for command in payload["next_commands"][:4]:
                Console().print(f"  {command}")
        return 1

    console = Console()
    json_events: list[dict[str, Any]] = []

    def on_status(event: str, detail: dict[str, Any]) -> None:
        if args.json:
            json_events.append({"event": event, **detail})
            return
        if event == "outlet_checked":
            summary = detail.get("summary") if isinstance(detail.get("summary"), dict) else {}
            if detail.get("campus_ok"):
                console.print(
                    f"Campus network: ok ({summary.get('asn') or 'unknown ASN'}, {summary.get('city') or 'unknown city'})"
                )
            else:
                console.print(
                    "[yellow]Warning:[/yellow] this machine does not look like the expected campus outlet "
                    f"({summary.get('asn') or 'unknown ASN'}, {summary.get('city') or 'unknown city'}). "
                    "Relay will still start, but publisher access may fail."
                )
            return
        if event == "connecting":
            console.print(f"Connecting campus relay to {cfg.api_base_url} ...")
            return
        if event == "registered":
            console.print("Campus relay is live. Keep this window open while cloud agents fetch papers.")
            console.print("Press Ctrl+C to stop.")
            return
        if event == "reconnecting":
            console.print(f"Relay disconnected. Reconnecting in {detail.get('delay_seconds', 5)}s ...")
            return
        if event == "error":
            console.print(f"[yellow]Relay error:[/yellow] {detail.get('message')}")
            return
        if event == "stopped":
            console.print("Campus relay stopped.")

    try:
        asyncio.run(run_relay_server(cfg, label=getattr(args, "label", None), on_status=on_status))
    except KeyboardInterrupt:
        if args.json:
            print(json.dumps({"status": "stopped", "events": json_events}, indent=2, ensure_ascii=False))
        return 0
    if args.json:
        print(json.dumps({"status": "stopped", "events": json_events}, indent=2, ensure_ascii=False))
    return 0


def cmd_access_status(args: argparse.Namespace) -> int:
    cfg = load_config()
    relay_connected = None
    if cfg.is_authenticated:
        try:
            relay_payload = MdteroClient(config=cfg, timeout=10.0)._request("GET", "/api/v1/relay/status")
            relay_connected = bool(relay_payload.get("connected"))
        except Exception:
            relay_connected = False
    payload = access_status(cfg, relay_connected=relay_connected)
    payload["local_access"] = local_access_status()
    if args.json:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
        return 0
    console = Console()
    local_access = payload.get("local_access") if isinstance(payload.get("local_access"), dict) else {}
    console.print(f"Local access helper: {local_access.get('status') or 'unknown'}")
    console.print("Access outlets (campus relay ≈ remote egress; CARSI ≈ local SSO cookies)")
    for row in payload.get("outlets") or []:
        console.print(f"- {row.get('outlet')}: enabled={row.get('enabled')} ready={row.get('ready')} — {row.get('detail')}")
    if payload.get("carsi_suggested"):
        console.print("Hint: Chinese locale detected; CARSI is optional via `mdtero access carsi enable`.")
    return 0


def cmd_access_ensure(args: argparse.Namespace) -> int:
    """Internal installer hook; keep the user-facing workflow on `mdtero setup`."""

    cfg = load_config()
    payload = ensure_local_access(cfg)
    if getattr(args, "json", False):
        print(json.dumps(payload, indent=2, ensure_ascii=False))
    else:
        Console().print(str(payload.get("action_hint") or "Local access helper checked."))
    return 0 if payload.get("status") not in {"unavailable", "error"} else 1


def cmd_access_carsi_enable(args: argparse.Namespace) -> int:
    cfg = load_config()
    access = cfg.access if isinstance(cfg.access, AccessOutletConfig) else AccessOutletConfig()
    access.carsi_enabled = True
    if args.institution:
        access.carsi_institution = str(args.institution).strip() or None
    if getattr(args, "entity_id", None):
        access.carsi_entity_id = str(args.entity_id).strip() or None
    cfg.access = access
    save_config(cfg)
    cookies = load_carsi_cookies()
    payload = {
        "status": "ok",
        "carsi_enabled": True,
        "institution": access.carsi_institution,
        "entity_id": access.carsi_entity_id,
        "cookie_count": len(cookies),
        "suggested_locale": suggest_carsi_locale(),
        "next_commands": (
            ["mdtero access status --json"]
            if cookies
            else ["mdtero access carsi import-cookies --file cookies.json", "mdtero access status --json"]
        ),
        "note": "CARSI cookies stay local and are injected only when this outlet is enabled.",
    }
    if args.json:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
    else:
        Console().print("CARSI outlet enabled." + ("" if cookies else " Import cookies next: mdtero access carsi import-cookies --file cookies.json"))
    return 0


def cmd_access_carsi_disable(args: argparse.Namespace) -> int:
    cfg = load_config()
    access = cfg.access if isinstance(cfg.access, AccessOutletConfig) else AccessOutletConfig()
    access.carsi_enabled = False
    cfg.access = access
    save_config(cfg)
    payload = {"status": "ok", "carsi_enabled": False}
    if args.json:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
    else:
        Console().print("CARSI outlet disabled.")
    return 0


def cmd_access_carsi_import_cookies(args: argparse.Namespace) -> int:
    try:
        path = import_carsi_cookies_file(Path(args.file))
        cookies = load_carsi_cookies(path)
    except Exception as exc:
        payload = {"status": "failed", "reason_code": "carsi_cookie_import_failed", "message": str(exc)}
        if args.json:
            print(json.dumps(payload, indent=2, ensure_ascii=False))
        else:
            Console().print(str(exc))
        return 1
    cfg = load_config()
    if not cfg.access.carsi_enabled:
        cfg.access.carsi_enabled = True
        save_config(cfg)
    payload = {
        "status": "ok",
        "cookie_count": len(cookies),
        "path": str(path),
        "carsi_enabled": True,
        "next_commands": ["mdtero access status --json", "mdtero doctor --json"],
    }
    if args.json:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
    else:
        Console().print(f"Imported {len(cookies)} CARSI cookies to {path}")
    return 0


def cmd_access_carsi_clear_cookies(args: argparse.Namespace) -> int:
    clear_carsi_cookies()
    payload = {"status": "ok", "cleared": True}
    if args.json:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
    else:
        Console().print("Local CARSI cookies cleared.")
    return 0


def cmd_relay_status(args: argparse.Namespace) -> int:
    cfg = load_config()
    if not cfg.is_authenticated:
        payload = {
            "status": "failed",
            "reason_code": "auth_missing",
            "action_hint": AUTH_MISSING_ACTION_HINT,
            "next_commands": list(AUTH_MISSING_NEXT_COMMANDS),
        }
        if args.json:
            print(json.dumps(payload, indent=2, ensure_ascii=False))
        else:
            Console().print(payload["action_hint"])
        return 1

    target_outlet = str(getattr(args, "outlet", "") or "").strip() or None
    status_path = f"/api/v1/relay/status?outlet={quote(target_outlet)}" if target_outlet else "/api/v1/relay/status"
    try:
        payload = MdteroClient(config=cfg, timeout=20.0)._request("GET", status_path)
    except (MdteroApiError, httpx.HTTPError) as exc:
        failure = _relay_failure_payload(exc)
        if args.json:
            print(json.dumps(failure, indent=2, ensure_ascii=False))
        else:
            Console().print(str(failure.get("action_hint") or failure.get("message") or exc))
        return 1

    if args.json:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
        return 0

    console = Console()
    if payload.get("connected"):
        outlet = payload.get("outlet") if isinstance(payload.get("outlet"), dict) else {}
        label = str(payload.get("label") or "").strip()
        console.print("Campus relay: connected")
        if label:
            console.print(f"Label: {label}")
        city = str(outlet.get("city") or "").strip()
        console.print(f"Network: {city}" if city else "Network: campus outlet detected")
        outlets = payload.get("outlets") if isinstance(payload.get("outlets"), list) else []
        if len(outlets) > 1:
            console.print(f"Connected outlets ({len(outlets)}):")
            for o in outlets:
                if isinstance(o, dict):
                    star = "*" if o.get("is_active") else " "
                    lbl = o.get("label") or o.get("relay_id") or "unlabeled"
                    console.print(f" {star} {lbl} (id: {o.get('relay_id')})")
        browser = payload.get("browser") if isinstance(payload.get("browser"), dict) else {}
        if browser.get("fulltext"):
            console.print("Browser capture: ready")
        elif browser.get("enabled"):
            console.print("Browser capture: configured")
        else:
            console.print("Browser capture: not configured")
        console.print(str(payload.get("action_hint") or "Cloud agents can fetch publisher URLs through this relay."))
    else:
        console.print("Campus relay: offline")
        console.print(str(payload.get("action_hint") or "Run `mdtero relay serve` on a campus-network machine."))
        for command in payload.get("next_commands") or []:
            console.print(f"  {command}")
    return 0 if payload.get("connected") else 1


RELAY_CHECK_SUCCESS_VERDICTS = {"full_text_ok", "entitled"}


def cmd_relay_check(args: argparse.Namespace) -> int:
    """Layered relay validity check via POST /api/v1/relay/entitlement-check."""
    cfg = load_config()
    if not cfg.is_authenticated:
        payload = {
            "status": "failed",
            "reason_code": "auth_missing",
            "action_hint": AUTH_MISSING_ACTION_HINT,
            "next_commands": list(AUTH_MISSING_NEXT_COMMANDS),
        }
        if args.json:
            print(json.dumps(payload, indent=2, ensure_ascii=False))
        else:
            Console().print(payload["action_hint"])
        return 1

    body: dict[str, Any] = {}
    if not getattr(args, "confirm_fulltext", True):
        body["confirm_fulltext"] = False
    if getattr(args, "outlet", None):
        body["outlet"] = str(args.outlet).strip()
    try:
        payload = MdteroClient(config=cfg, timeout=120.0)._request(
            "POST", "/api/v1/relay/entitlement-check", json=body
        )
    except (MdteroApiError, httpx.HTTPError) as exc:
        failure = _relay_failure_payload(exc)
        failure["reason_code"] = "relay_check_unavailable"
        failure["action_hint"] = "Could not run the relay entitlement check; check `mdtero relay status`."
        if args.json:
            print(json.dumps(failure, indent=2, ensure_ascii=False))
        else:
            Console().print(str(failure["action_hint"]))
        return 1

    ok = bool(payload.get("effective")) or str(payload.get("verdict") or "") in RELAY_CHECK_SUCCESS_VERDICTS
    if args.json:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
        return 0 if ok else 1

    console = Console()
    cli_block = payload.get("cli") if isinstance(payload.get("cli"), dict) else {}
    lines = [str(line) for line in (cli_block.get("human_lines") or []) if str(line).strip()]
    if lines:
        for line in lines:
            console.print(line, markup=False)
    else:
        console.print(f"Relay check: {payload.get('verdict') or 'unknown'}", markup=False)
        hints = payload.get("action_hints") or ([payload["action_hint"]] if payload.get("action_hint") else [])
        for hint in hints:
            console.print(f"  hint: {hint}", markup=False)
    return 0 if ok else 1


def cmd_mcp_briefing(args: argparse.Namespace) -> int:
    from .mcp import build_agent_briefing

    payload = build_agent_briefing(Path.cwd())
    if args.json:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
    else:
        console = Console()
        console.print(f"Project: {payload['project']['name']}")
        console.print(f"RAG: {payload['rag']['status']} ({payload['rag']['reason_code']})")
        console.print("Next:")
        for command in payload.get("recommended_next_commands", [])[:8]:
            console.print(f"  {command}")
    return 0


def cmd_agent_detect(_args: argparse.Namespace) -> int:
    from .agent import detect_target_status, detections_to_json

    results = detect_target_status(root=_args.root)
    if _args.json:
        print(detections_to_json(results))
        return 0
    table = Table("Agent", "Detected", "Installed", "Workspace", "Install command")
    for result in results:
        table.add_row(
            result.label,
            "yes" if result.detected else "no",
            "yes" if result.installed else "no",
            result.workspace_path,
            result.install_command,
        )
    Console().print(table)
    return 0


def cmd_agent_install(_args: argparse.Namespace) -> int:
    from .agent import detect_target_status, install_targets, results_to_json

    try:
        target_names = _args.target
        if _args.interactive:
            detections = detect_target_status(root=_args.root)
            target_names = _prompt_agent_targets(detections)
            if not target_names:
                raise ValueError("No agent target selected. Pass --target <target> or create an agent workspace directory first.")
        results = install_targets(target_names, root=_args.root, install_all=_args.all, dry_run=_args.dry_run)
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc
    if _args.json:
        print(results_to_json(results))
        return 0
    console = Console()
    table = Table("Agent", "Action", "Path")
    for result in results:
        table.add_row(result.label, result.action, result.path)
    console.print(table)
    console.print("Agent skill install uses the Python mdtero package; npm is no longer required for this path.")
    return 0


def _prompt_agent_targets(detections: list[Any], *, console: Console | None = None) -> list[str]:
    from .agent import default_interactive_targets, parse_agent_selection

    console = console or Console(stderr=True)
    table = Table("No", "Agent", "Detected", "Installed", "Workspace")
    for item in detections:
        table.add_row(
            str(item.selection_index),
            item.label,
            "yes" if item.detected else "no",
            "yes" if item.installed else "no",
            item.workspace_path,
        )
    console.print(table)
    defaults = default_interactive_targets(detections)
    default_hint = ",".join(defaults) if defaults else ""
    console.print("Select agent workspaces by number or target name. Use spaces for multi-select; Enter installs detected pending targets.")
    while True:
        selection = Prompt.ask("Agents", default=default_hint, console=console).strip()
        try:
            return parse_agent_selection(selection, detections)
        except ValueError as exc:
            console.print(f"[red]{exc}[/red]")


def _configure_detected_agent_skills(console: Console, *, skip_prompt: bool = False) -> None:
    if skip_prompt:
        console.print("\nStep 3: agent skill detection skipped for headless setup.")
        console.print("Run `mdtero agent install --interactive` later to detect and configure local agent workspaces.")
        return
    from .agent import detect_target_status, install_targets

    detections = detect_target_status()
    detected = [item for item in detections if item.detected]
    pending = [item for item in detections if item.detected and not item.installed]
    console.print("\nStep 3: local agent workspaces.")
    if not detected:
        console.print("No Codex, Claude Code, Gemini CLI, Hermes, or OpenCode workspace was detected.")
        console.print("Create an agent workspace, then run `mdtero agent install --interactive`.")
        return
    labels = ", ".join(item.label for item in detected)
    console.print(f"Detected: {labels}")
    if not pending:
        console.print("Mdtero skills are already installed for detected workspaces.")
        return
    if not Confirm.ask("Install Mdtero skills for detected agent workspaces now?", default=True):
        console.print("Skipped agent skill install. Run `mdtero agent install --interactive` later.")
        return
    targets = _prompt_agent_targets(detections, console=console)
    if not targets:
        console.print("No agent target selected. Run `mdtero agent install --interactive` later.")
        return
    results = install_targets(targets)
    table = Table("Agent", "Action", "Path")
    for result in results:
        table.add_row(result.label, result.action, result.path)
    console.print(table)


def cmd_agent_uninstall(_args: argparse.Namespace) -> int:
    from .agent import results_to_json, uninstall_targets

    try:
        results = uninstall_targets(_args.target, root=_args.root, dry_run=_args.dry_run)
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc
    if _args.json:
        print(results_to_json(results))
        return 0
    table = Table("Agent", "Action", "Path")
    for result in results:
        table.add_row(result.label, result.action, result.path)
    Console().print(table)
    return 0


def cmd_tui(_args: argparse.Namespace) -> int:
    from .tui import MdteroTui

    MdteroTui().run()
    return 0


def _submit_project_paper(client: MdteroClient, paper: PaperRecord) -> dict[str, Any]:
    path = Path(paper.input).expanduser()
    if path.exists() and path.is_file():
        return client.upload(path, source_input=paper.doi or paper.title)
    _route, result, _acquisition = client.parse_with_route(paper.input)
    return result


def _ensure_server_project_for_rag(client: MdteroClient, root: Path, state: Any, project_id: str | None) -> tuple[str, dict[str, Any]]:
    explicit_project_id = str(project_id or "").strip()
    if explicit_project_id:
        return explicit_project_id, {"created_server_project": False, "bound_local_project": False, "used_explicit_project_id": True}
    if state.server_project_id:
        return state.server_project_id, {"created_server_project": False, "bound_local_project": True, "used_explicit_project_id": False}
    result, reused = _find_or_create_server_project(client, state.name, description=f"Mdtero local project: {state.name}")
    server_project_id = str(result.get("id") or "").strip()
    if not server_project_id:
        raise RuntimeError("server_project_id_missing")
    bind_server_project(root, server_project_id)
    return server_project_id, {
        "created_server_project": not reused,
        "reused_server_project": reused,
        "bound_local_project": True,
        "used_explicit_project_id": False,
        "project": result,
    }


def _find_or_create_server_project(client: MdteroClient, name: str, *, description: str | None = None) -> tuple[dict[str, Any], bool]:
    normalized_name = str(name or "").strip()
    try:
        list_projects = getattr(client, "list_projects")
        projects = list_projects()
    except (AttributeError, httpx.HTTPStatusError, httpx.RequestError, MdteroApiError):
        projects = {}
    items = projects.get("items") if isinstance(projects, dict) else []
    if isinstance(items, list):
        for item in items:
            if isinstance(item, dict) and str(item.get("name") or "").strip() == normalized_name and str(item.get("id") or "").strip():
                return item, True
    return client.create_project(normalized_name, description=description), False


def _project_create_server_failure(state: Any, exc: Exception, *, project: dict[str, Any] | None = None) -> dict[str, Any]:
    detail = _http_error_detail(exc)
    status_code = _exception_status_code(exc)
    raw_reason = detail.get("reason_code") or detail.get("error_code")
    if raw_reason:
        reason_code = str(raw_reason)
    elif str(exc) == "server_project_id_missing":
        reason_code = "server_project_id_missing"
    elif status_code == 404:
        reason_code = "server_project_endpoint_missing"
    else:
        reason_code = "server_project_create_failed"
    if reason_code == "server_project_id_missing":
        action_hint = "The backend project creation response did not include an id. Check the /api/v1/projects contract, then rerun `mdtero project create-server --json`."
    elif status_code == 404:
        action_hint = "The backend /api/v1/projects endpoint is not deployed yet. Deploy the backend project/RAG routes, then rerun `mdtero project create-server --json`."
    else:
        action_hint = str(detail.get("action_hint") or "Check Mdtero API connectivity, authentication, and project permissions, then rerun `mdtero project create-server --json`.")
    payload: dict[str, Any] = {
        "status": "failed",
        "command": "project_create_server",
        "reason_code": reason_code,
        "error_code": str(detail.get("error_code") or "server_project_create_failed"),
        "project": state.name,
        "server_project_id": None,
        "http_status": status_code,
        "error_type": exc.__class__.__name__,
        "action_hint": action_hint,
        "next_commands": ["mdtero doctor --json", "mdtero project create-server --json", ONE_COMMAND_RAG_BOOTSTRAP, "mdtero rag status --json", "mdtero rag build --wait --json"],
    }
    if project is not None:
        payload["server_response"] = project
    return redact_sensitive_payload(payload)


def _print_project_create_server_failure(payload: dict[str, Any], *, json_output: bool) -> None:
    payload = redact_sensitive_payload(payload)
    if json_output:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
        return
    console = Console()
    console.print(f"Server project create failed: {payload['reason_code']}")
    console.print(f"Hint: {payload['action_hint']}")
    console.print("Next:")
    for command in payload.get("next_commands") or []:
        console.print(f"  {command}")


def _import_succeeded_tasks_to_server_project(client: MdteroClient, state: Any, project_id: str, *, include_low_confidence: bool = False) -> dict[str, Any]:
    results = []
    failures = []
    blocked = []
    for paper in state.papers:
        if paper.status != "succeeded" or not paper.task_id:
            continue
        if not paper_is_ready_for_ingest(paper, include_low_confidence=include_low_confidence):
            category, reason_code = paper_ingest_quality(paper)
            blocked.append({
                "input": paper.input,
                "task_id": paper.task_id,
                "status": "blocked",
                "quality_label": paper.quality_label,
                "quality_category": category,
                "reason_code": reason_code or "quality_unverified",
                "action_hint": "Review the artifact and rerun with `mdtero project ingest --include-low-confidence` only when citation-only or partial content is intentionally accepted.",
            })
            continue
        try:
            result = client.import_task_to_project(project_id, paper.task_id)
        except (httpx.HTTPStatusError, MdteroApiError) as exc:
            failures.append(_project_ingest_failure(project_id, paper, exc))
            continue
        results.append({"input": paper.input, "task_id": paper.task_id, "result": result})
    return {
        "server_project_id": project_id,
        "imported_count": len(results),
        "failed_count": len(failures),
        "blocked_count": len(blocked),
        "blocked": blocked,
        "items": results,
        "failures": failures,
    }


def _project_ingest_failure(project_id: str, paper: PaperRecord, exc: Exception) -> dict[str, Any]:
    status_code = _exception_status_code(exc)
    detail = _http_error_detail(exc)
    reason_code = str(detail.get("reason_code") or detail.get("error_code") or "server_project_import_failed")
    error_code = "server_project_import_unavailable" if status_code == 404 else "server_project_import_failed"
    action_hint = (
        "The backend did not expose the project task import endpoint yet. Deploy the backend branch with "
        "POST /api/v1/projects/{id}/tasks/{task_id}/import, then rerun `mdtero project ingest --json`; "
        "use `mdtero rag status --json` to verify the linked server project."
        if status_code == 404
        else str(detail.get("action_hint") or "Check the server project id, API key permissions, and task ownership, then rerun `mdtero project ingest --json`.")
    )
    return {
        "input": paper.input,
        "task_id": paper.task_id,
        "status": "failed",
        "error_code": error_code,
        "reason_code": reason_code,
        "http_status": status_code,
        "error_type": exc.__class__.__name__,
        "server_project_id": project_id,
        "action_hint": action_hint,
    }


def _rag_command_failure(command: str, project_id: str, exc: Exception) -> dict[str, Any]:
    detail = _http_error_detail(exc)
    reason_code = str(detail.get("reason_code") or "server_rag_command_failed")
    action_hint = _public_rag_action_hint(command, reason_code, detail.get("action_hint"))
    next_commands = _detail_next_commands(detail) or _rag_failure_next_commands(command, reason_code)
    return {
        "status": "failed",
        "command": f"rag_{command}",
        "reason_code": reason_code,
        "error_code": str(detail.get("error_code") or "server_rag_failed"),
        "server_project_id": project_id,
        "http_status": exc.response.status_code if isinstance(exc, httpx.HTTPStatusError) else None,
        "error_type": exc.__class__.__name__,
        "action_hint": action_hint,
        "next_commands": next_commands,
    }


def _rag_bootstrap_failure(command: str, exc: Exception) -> dict[str, Any]:
    detail = _http_error_detail(exc)
    reason_code = str(detail.get("reason_code") or detail.get("error_code") or exc)
    if reason_code == "server_project_id_missing":
        action_hint = f"The server project creation response did not include an id. Check the backend project API contract, then rerun `{ONE_COMMAND_RAG_BOOTSTRAP}`."
    else:
        action_hint = str(detail.get("action_hint") or f"Retry `{ONE_COMMAND_RAG_BOOTSTRAP}` so the CLI can create or link a server project before running server-side RAG.")
    next_commands = _detail_next_commands(detail) or [ONE_COMMAND_RAG_BOOTSTRAP, "mdtero project create-server --json", RAG_INGEST_COMMAND, RAG_STATUS_COMMAND, RAG_BUILD_COMMAND]
    return {
        "status": "failed",
        "command": f"rag_{command}",
        "reason_code": reason_code,
        "error_code": str(detail.get("error_code") or "rag_bootstrap_failed"),
        "server_project_id": None,
        "http_status": exc.response.status_code if isinstance(exc, httpx.HTTPStatusError) else None,
        "error_type": exc.__class__.__name__,
        "action_hint": action_hint,
        "next_commands": next_commands,
    }


def _public_rag_action_hint(command: str, reason_code: str, server_hint: object | None = None) -> str:
    if reason_code == "voyage_not_configured":
        return (
            "Server-side RAG is not available for this Mdtero deployment yet. "
            "This is a Mdtero backend operations issue, not a user-side API key setup step; "
            "rerun `mdtero rag status --json` after the backend RAG service is configured."
        )
    hint = redact_sensitive_text(server_hint).strip()
    if hint:
        return hint
    return _rag_action_hint(command, reason_code)


def _detail_next_commands(detail: dict[str, Any]) -> list[str]:
    return [str(command).strip() for command in detail.get("next_commands") or [] if str(command).strip()]


def _http_error_detail(exc: Exception) -> dict[str, Any]:
    if isinstance(exc, ProxyValidationError):
        return redact_sensitive_payload(exc.payload) if isinstance(exc.payload, dict) else {}
    if isinstance(exc, DiscoveryError):
        return redact_sensitive_payload(exc.payload) if isinstance(exc.payload, dict) else {}
    if isinstance(exc, MdteroApiError):
        detail = exc.payload.get("detail") if isinstance(exc.payload, dict) else None
        if isinstance(detail, dict):
            nested = detail.get("detail") if isinstance(detail.get("detail"), dict) else detail
            return redact_sensitive_payload(nested if isinstance(nested, dict) else detail)
        return redact_sensitive_payload(exc.payload) if isinstance(exc.payload, dict) else {}
    if not isinstance(exc, httpx.HTTPStatusError):
        return {}
    try:
        payload = exc.response.json()
    except ValueError:
        return {}
    detail = payload.get("detail") if isinstance(payload, dict) else None
    return redact_sensitive_payload(detail) if isinstance(detail, dict) else {}


def _exception_status_code(exc: Exception) -> int | None:
    if isinstance(exc, DiscoveryError):
        value = exc.payload.get("status_code") if isinstance(exc.payload, dict) else None
        return int(value) if isinstance(value, int) else None
    if isinstance(exc, MdteroApiError):
        value = exc.payload.get("status_code") if isinstance(exc.payload, dict) else None
        return int(value) if isinstance(value, int) else None
    if isinstance(exc, httpx.HTTPStatusError):
        return exc.response.status_code
    return None


def _rag_action_hint(command: str, reason_code: str) -> str:
    if reason_code == "voyage_not_configured":
        return _public_rag_action_hint(command, reason_code)
    if reason_code == "rag_index_not_built":
        return f"Run `{ONE_COMMAND_RAG_BOOTSTRAP}` from the local project so the CLI can build server-side RAG and query in one step."
    if reason_code == "project_has_no_chunks":
        return f"Import succeeded parse tasks with `{RAG_INGEST_COMMAND}`, then retry `{ONE_COMMAND_RAG_BOOTSTRAP}`."
    if reason_code == "forbidden":
        return "Use credentials for the owner of this server project."
    if reason_code in {"project_not_found", "invalid_project_id"}:
        return f"Run `{ONE_COMMAND_RAG_BOOTSTRAP}` from the local Mdtero project so the CLI can create or bind the correct server project without copying ids by hand."
    if command == "query":
        return f"Check `{RAG_STATUS_COMMAND}`, then retry `{ONE_COMMAND_RAG_BOOTSTRAP}` if the project is not ready."
    return f"Check `{RAG_STATUS_COMMAND}`, fix the reported precondition, then retry."


def _rag_failure_next_commands(command: str, reason_code: str) -> list[str]:
    if reason_code == "project_has_no_chunks":
        return [RAG_INGEST_COMMAND, ONE_COMMAND_RAG_BOOTSTRAP, RAG_STATUS_COMMAND, RAG_BUILD_COMMAND]
    if command == "query" and reason_code == "rag_index_not_built":
        return [ONE_COMMAND_RAG_BOOTSTRAP, RAG_STATUS_COMMAND, RAG_BUILD_COMMAND, GENERIC_RAG_QUERY_COMMAND]
    if reason_code in {"project_not_found", "invalid_project_id"}:
        return [ONE_COMMAND_RAG_BOOTSTRAP, RAG_STATUS_COMMAND, RAG_BUILD_COMMAND, GENERIC_RAG_QUERY_COMMAND]
    if reason_code in {"voyage_not_configured", "forbidden"}:
        return [RAG_STATUS_COMMAND]
    return [RAG_STATUS_COMMAND, ONE_COMMAND_RAG_BOOTSTRAP, RAG_BUILD_COMMAND]


def _print_rag_command_failure(payload: dict[str, Any], *, json_output: bool) -> None:
    ensure_rag_contract(payload)
    payload = redact_sensitive_payload(payload)
    if json_output:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
        return
    console = Console()
    console.print(f"RAG {payload['command'].removeprefix('rag_')} failed: {payload['reason_code']}")
    console.print(f"Hint: {payload['action_hint']}")
    next_commands = [str(command) for command in payload.get("next_commands") or [] if str(command).strip()]
    if next_commands:
        console.print("Next:")
        for command in next_commands:
            console.print(f"  {command}")
    _print_rag_agent_tool_plan(payload, console=console)


def _print_rag_query_result(payload: dict[str, Any], *, json_output: bool) -> None:
    ensure_rag_contract(payload)
    payload = redact_sensitive_payload(payload)
    if json_output:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
        return
    from rich.panel import Panel
    from rich.table import Table

    console = Console()
    interaction = payload.get("interaction") if isinstance(payload.get("interaction"), dict) else {}
    summary = payload.get("summary") if isinstance(payload.get("summary"), dict) else {}
    strategy = str(payload.get("retrieval_strategy") or "voyage")
    answer_kind = str(payload.get("answer_kind") or "extractive_evidence_pack")
    human_summary = str(interaction.get("human_summary") or "").strip()
    meta_bits = [
        str(payload.get("status") or "succeeded"),
        str(payload.get("reason_code") or "rag_query_succeeded"),
        strategy,
        answer_kind,
    ]
    if payload.get("used_rerank"):
        meta_bits.append("reranked")
    if payload.get("used_synthesis"):
        meta_bits.append("synthesized")
    scope = payload.get("scope") if isinstance(payload.get("scope"), dict) else {}
    if scope.get("scoped"):
        scoped_dois = [str(item) for item in (scope.get("resolved_dois") or scope.get("dois") or []) if str(item).strip()]
        scoped_docs = [str(item) for item in (scope.get("document_ids") or []) if str(item).strip()]
        if scoped_dois:
            meta_bits.append("doi=" + ",".join(scoped_dois[:3]))
        elif scoped_docs:
            meta_bits.append("doc=" + ",".join(scoped_docs[:3]))
        else:
            meta_bits.append("scoped")
    console.print(Panel(" · ".join(meta_bits), title="RAG query", border_style="cyan"))
    if human_summary:
        console.print(f"[dim]{human_summary}[/dim]")

    answer = str(payload.get("answer") or "").strip()
    if answer:
        console.print("\n[bold]Answer[/bold]")
        console.print(answer)

    citations = payload.get("citations") if isinstance(payload.get("citations"), list) else []
    matches = payload.get("matches") if isinstance(payload.get("matches"), list) else []
    if citations or matches:
        table = Table(title="Evidence", show_header=True, header_style="bold")
        table.add_column("#", style="cyan", width=3)
        table.add_column("Paper")
        table.add_column("Snippet")
        table.add_column("Score", justify="right")
        rows = citations[:5] if citations else []
        match_by_chunk = {
            int(match.get("chunk_id")): match
            for match in matches
            if isinstance(match, dict) and match.get("chunk_id") is not None
        }
        for citation in rows:
            if not isinstance(citation, dict):
                continue
            order = str(citation.get("citation_order") or "-")
            title = str(citation.get("document_title") or citation.get("document_id") or "document").strip()
            source_ref = str(citation.get("doi") or citation.get("source_url") or "").strip()
            if source_ref:
                title = f"{title} · {source_ref}"
            try:
                chunk_id = int(citation.get("chunk_id"))
            except (TypeError, ValueError):
                chunk_id = -1
            match = match_by_chunk.get(chunk_id, {})
            snippet = str(match.get("snippet") or citation.get("snippet") or "").strip()
            snippet = " ".join(snippet.split())[:160]
            score = citation.get("score")
            if score is None:
                score = match.get("score")
            score_text = f"{float(score):.3f}" if isinstance(score, (int, float)) else "-"
            table.add_row(order, title, snippet or "—", score_text)
        console.print(table)
        console.print(
            f"[dim]{summary.get('match_count', len(rows))} hit(s) · indexed {summary.get('indexed_chunk_count', '?')} chunk(s)[/dim]"
        )

    next_commands = [str(command) for command in payload.get("next_commands") or [] if str(command).strip()]
    if next_commands:
        console.print("\n[bold]Next[/bold]")
        for command in next_commands[:4]:
            console.print(f"  {command}")
    _print_rag_agent_tool_plan(payload, console=console)


def _print_rag_agent_tool_plan(payload: dict[str, Any], *, console: Console) -> None:
    plan = payload.get("agent_tool_plan") if isinstance(payload.get("agent_tool_plan"), list) else []
    if not plan:
        return
    console.print("\n[bold]Agent plan[/bold]")
    for step in plan[:4]:
        if not isinstance(step, dict):
            continue
        step_name = str(step.get("step") or "").strip()
        tool = str(step.get("tool") or "").strip()
        if step_name and tool:
            console.print(f"  {step_name} -> {tool}")
        elif step_name:
            console.print(f"  {step_name}")


def _normalize_rag_query_payload(payload: dict[str, Any], *, project_id: str, question: str) -> dict[str, Any]:
    if not isinstance(payload, dict):
        payload = {"answer": str(payload)}
    matches = payload.get("matches") if isinstance(payload.get("matches"), list) else []
    source_nodes = payload.get("source_nodes") if isinstance(payload.get("source_nodes"), list) else _rag_source_nodes_from_matches(matches)
    citations = payload.get("citations") if isinstance(payload.get("citations"), list) else _rag_citations_from_matches(matches)
    payload.setdefault("project_id", project_id)
    payload.setdefault("server_project_id", str(project_id))
    payload.setdefault("question", question)
    payload.setdefault("status", "succeeded")
    payload.setdefault("reason_code", "rag_query_succeeded" if matches or payload.get("answer") else "no_matches")
    payload.setdefault("answer_kind", "extractive_evidence_pack")
    payload.setdefault("answer", _extract_rag_answer(matches))
    payload.setdefault("citations", citations)
    payload.setdefault("source_nodes", source_nodes)
    payload.setdefault("evidence_pack", _rag_evidence_pack(question=question, source_nodes=source_nodes, citations=citations))
    payload.setdefault("action_hint", "RAG query completed. Review the returned answer, citations, and matches.")
    payload.setdefault(
        "next_commands",
        ["mdtero rag status --json", "mdtero rag query \"<question>\" --build-if-needed --json", "mdtero mcp briefing --json", "mdtero mcp serve"],
    )
    ensure_rag_contract(payload)
    return redact_sensitive_payload(payload)


def _extract_rag_answer(matches: list[Any]) -> str | None:
    snippets: list[str] = []
    for index, match in enumerate(matches[:3], start=1):
        if not isinstance(match, dict):
            continue
        snippet = " ".join(str(match.get("snippet") or "").split())
        if snippet:
            snippets.append(f"[{index}] {snippet}")
    return "\n\n".join(snippets) if snippets else None


def _rag_citations_from_matches(matches: list[Any]) -> list[dict[str, Any]]:
    citations: list[dict[str, Any]] = []
    for index, match in enumerate(matches, start=1):
        if not isinstance(match, dict):
            continue
        citations.append({
            "citation_order": match.get("citation_order") or index,
            "document_id": match.get("document_id"),
            "document_title": match.get("document_title"),
            "chunk_id": match.get("chunk_id"),
            "line_start": match.get("line_start"),
            "line_end": match.get("line_end"),
            "doi": match.get("doi"),
            "source_url": match.get("source_url"),
        })
    return citations


def _rag_source_nodes_from_matches(matches: list[Any]) -> list[dict[str, Any]]:
    source_nodes: list[dict[str, Any]] = []
    for index, match in enumerate(matches, start=1):
        if not isinstance(match, dict):
            continue
        document_id = match.get("document_id")
        chunk_id = match.get("chunk_id")
        source_nodes.append({
            "node_id": f"doc-{document_id}:chunk-{chunk_id}",
            "score": match.get("score"),
            "text": str(match.get("snippet") or ""),
            "metadata": {
                "citation_order": match.get("citation_order") or index,
                "document_id": document_id,
                "document_title": match.get("document_title"),
                "chunk_id": chunk_id,
                "line_start": match.get("line_start"),
                "line_end": match.get("line_end"),
                "doi": match.get("doi"),
                "source_url": match.get("source_url"),
                "year": match.get("year"),
                "venue": match.get("venue"),
                "external_source": match.get("external_source"),
                "external_key": match.get("external_key"),
            },
        })
    return source_nodes


def _rag_evidence_pack(*, question: str, source_nodes: list[dict[str, Any]], citations: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "question": question,
        "answer_kind": "extractive_evidence_pack",
        "source_nodes": source_nodes,
        "citations": citations,
        "context_markdown": _rag_context_markdown(source_nodes),
        "agent_instruction": (
            "Use source_nodes and citations as grounded evidence. Treat answer as an extractive summary, "
            "not a generated final synthesis, unless a downstream LLM rewrites it with citations preserved."
        ),
    }


def _rag_context_markdown(source_nodes: list[dict[str, Any]]) -> str:
    blocks: list[str] = []
    for node in source_nodes:
        metadata = node.get("metadata") if isinstance(node.get("metadata"), dict) else {}
        order = metadata.get("citation_order") or "?"
        title = str(metadata.get("document_title") or "Untitled document").strip()
        doi = str(metadata.get("doi") or metadata.get("source_url") or "").strip()
        location = ""
        if metadata.get("line_start") is not None and metadata.get("line_end") is not None:
            location = f":{metadata['line_start']}-{metadata['line_end']}"
        suffix = f" ({doi})" if doi else ""
        text = " ".join(str(node.get("text") or "").split())
        blocks.append(f"[{order}] {title}{location}{suffix}\n{text}")
    return "\n\n".join(blocks)


def _server_project_id(args: argparse.Namespace) -> str:
    value = getattr(args, "project_id", None)
    if value:
        return str(value)
    state = load_project(Path.cwd())
    if state.server_project_id:
        return state.server_project_id
    raise SystemExit(f"No server project is linked. Run `{ONE_COMMAND_RAG_BOOTSTRAP}` to create, bind, import, build, and query server-side RAG.")


def _server_project_id_or_report(args: argparse.Namespace, *, command: str) -> str | None:
    value = getattr(args, "project_id", None)
    if value:
        return str(value)
    state = load_project(Path.cwd())
    if state.server_project_id:
        return state.server_project_id
    payload = _unlinked_server_project_payload(command, state)
    if getattr(args, "json", False):
        print(json.dumps(payload, indent=2, ensure_ascii=False))
    else:
        console = Console()
        console.print(f"RAG {command} not ready: {payload['reason_code']}")
        console.print(f"Hint: {payload['action_hint']}")
        console.print("Next:")
        for next_command in payload["next_commands"]:
            console.print(f"  {next_command}")
    return None


def _unlinked_server_project_payload(command: str, state: Any) -> dict[str, Any]:
    return {
        "status": "not_ready",
        "command": command if command.startswith("project_") else f"rag_{command}",
        "reason_code": "server_project_not_linked",
        "error_code": "rag_precondition_failed",
        "server_project_id": None,
        "project": state.name,
        "local_ready_for_ingest_count": _local_ready_for_rag_count(state),
        "local_paper_count": len(state.papers),
        "action_hint": f"Run `{ONE_COMMAND_RAG_BOOTSTRAP}` to create and bind a server project, import succeeded parse tasks, build server-side RAG, and query without copying a server project id.",
        "next_commands": [ONE_COMMAND_RAG_BOOTSTRAP, RAG_STATUS_COMMAND, RAG_BUILD_COMMAND, GENERIC_RAG_QUERY_COMMAND],
    }


def _configure_academic(cfg: MdteroConfig, console: Console) -> None:
    console.print("\nStep 2: academic source keys (all optional — Enter skips).")
    console.print(
        "Local discover works without these keys. OpenAlex/Semantic Scholar keys mainly reduce 429s; "
        "Elsevier/Wiley help publisher routing and do not bypass licensed access. Keys stay on this machine."
    )
    for option in ACADEMIC_OPTIONS:
        hint = f" — {option['hint']}" if option.get("hint") else ""
        console.print(f"  ({option['index']}) {option['label']}: {option['url']}{hint}")
    console.print(
        "Examples: `3` for OpenAlex only; `3 4` for OpenAlex + Semantic Scholar; "
        "`1` first when Elsevier/ScienceDirect access matters; Enter to skip."
    )
    while True:
        selection = Prompt.ask("Configure optional keys", default="").strip()
        try:
            selected = _parse_academic_selection(selection)
            break
        except ValueError as exc:
            console.print(f"[red]{exc}[/red]")
    for option in ACADEMIC_OPTIONS:
        if str(option["index"]) not in selected:
            continue
        value = Prompt.ask(str(option["prompt"]), password=True).strip()
        if value:
            setattr(cfg.academic, str(option["field"]), value)
    path = save_config(cfg)
    console.print(f"Saved config to {path}")
    console.print(
        "Discover tries local OpenAlex first and automatically falls back to server OpenAlex when local "
        "access or anonymous quota is unavailable. Optional OpenAlex/S2 keys raise local quotas; use "
        "`--source local` or `--source server` to force one path."
    )
    if not (cfg.academic.openalex_api_key or "").strip():
        console.print(
            "Tip: OpenAlex without a key rate-limits quickly. Free key: https://openalex.org/settings/api "
            "then `mdtero config academic --openalex-key <key> --json`."
        )
    if cfg.academic.elsevier_api_key:
        console.print("Elsevier key configured. Use `mdtero parse <doi-or-url> --trace --wait --timeout 300 --json` to confirm the selected route per paper.")
    else:
        console.print("Elsevier key is not configured. Add later with `mdtero config academic --elsevier-key <key> --json` when needed.")


def _academic_config_summary(cfg: MdteroConfig, *, path: Path, saved: bool) -> dict[str, Any]:
    return build_academic_onboarding_summary(cfg, path=path, saved=saved)


def _doctor_discovery_keys_row(cfg: MdteroConfig) -> tuple[str, str, str]:
    openalex = bool((cfg.academic.openalex_api_key or "").strip())
    s2 = bool((cfg.academic.semantic_scholar_api_key or "").strip())
    if openalex and s2:
        return ("Discovery keys", "ready", "OpenAlex + Semantic Scholar configured")
    if openalex or s2:
        missing = "Semantic Scholar" if openalex else "OpenAlex"
        return (
            "Discovery keys",
            "partial",
            f"{missing} optional; discover still works. Tip: mdtero config academic",
        )
    return (
        "Discovery keys",
        "optional",
        "Works without keys; OpenAlex anonymous quota is tiny — free key at https://openalex.org/settings/api",
    )


def _discovery_key_hints(cfg: MdteroConfig) -> list[dict[str, str]]:
    hints: list[dict[str, str]] = []
    if not (cfg.academic.openalex_api_key or "").strip():
        hints.append(
            {
                "provider": "openalex",
                "status": "missing_optional_key",
                "action_hint": "Discover works without OpenAlex key, but 429s are common. Get a free key at https://openalex.org/settings/api then run `mdtero config academic --openalex-key <key> --json`.",
            }
        )
    if not (cfg.academic.semantic_scholar_api_key or "").strip():
        hints.append(
            {
                "provider": "semantic_scholar",
                "status": "missing_optional_key",
                "action_hint": "Default enrich uses Semantic Scholar strong-ID lookups; a free key reduces rate limits.",
            }
        )
    return hints


def _parse_academic_selection(selection: str) -> set[str]:
    cleaned = selection.strip().lower()
    if not cleaned:
        return set()
    if cleaned in {"all", "a", "*"}:
        return {str(option["index"]) for option in ACADEMIC_OPTIONS}
    allowed = {str(option["index"]) for option in ACADEMIC_OPTIONS}
    tokens = [token for token in cleaned.replace(",", " ").split() if token]
    invalid = [token for token in tokens if token not in allowed]
    if invalid:
        raise ValueError(
            f"Unknown academic key option(s): {', '.join(invalid)}. Choose 1-4, all, or Enter to skip."
        )
    return set(tokens)


def _print_next_steps(console: Console) -> None:
    console.print("\n[bold]Next commands[/bold]")
    for group in _next_step_command_groups():
        console.print(f"\n[bold]{group['title']}[/bold]")
        for command in group["commands"]:
            console.print(f"  {command}")


def _next_step_command_groups() -> list[dict[str, Any]]:
    return build_next_step_command_groups()


def _apply_quality_label(task: dict[str, Any]) -> dict[str, Any]:
    label = _task_quality_label(task)
    task["quality_label"] = label
    task["quality_warning"] = _quality_warning(label)
    result = task.get("result") if isinstance(task.get("result"), dict) else {}
    if result is not task:
        result.setdefault("quality_label", label)
        warning = _quality_warning(label)
        if warning:
            result.setdefault("quality_warning", warning)
        if result:
            task["result"] = result
    return task


def _task_quality_label(task: dict[str, Any]) -> str:
    outcome_label = _quality_label_from_parse_outcome(task)
    if outcome_label:
        return outcome_label
    for value in _quality_candidates(task):
        cleaned = str(value or "").strip().lower()
        if not cleaned:
            continue
        normalized = _normalize_quality_label(cleaned)
        if normalized in _known_quality_labels():
            return normalized
    status = str(task.get("status") or "").strip().lower()
    if status == "succeeded":
        return "full_text_good"
    if status in {"failed", "cancelled", "timeout"}:
        return "unavailable"
    return "unknown"


def _quality_label_from_parse_outcome(task: dict[str, Any]) -> str | None:
    result = task.get("result") if isinstance(task.get("result"), dict) else {}
    parse_outcome = task.get("parse_outcome") if isinstance(task.get("parse_outcome"), dict) else result.get("parse_outcome") if isinstance(result.get("parse_outcome"), dict) else {}
    outcome_code = str(parse_outcome.get("outcome_code") or "").strip().lower()
    reason_codes = {
        str(item).strip().lower()
        for item in (parse_outcome.get("reason_codes") or [])
        if str(item).strip()
    }
    if outcome_code == "fulltext_accepted":
        return None
    if outcome_code == "content_incomplete":
        if "metadata_only" in reason_codes or "doi_resolver_html_metadata_only" in reason_codes:
            return "metadata_only"
        if "abstract_only" in reason_codes:
            return "abstract_only"
        if "section_only_fulltext" in reason_codes:
            return "section_only_fulltext"
        return "low_confidence_parse"
    if outcome_code in {"artifact_rejected", "parser_failure"}:
        return "unavailable"
    return None


def _quality_candidates(task: dict[str, Any]) -> list[Any]:
    result = task.get("result") if isinstance(task.get("result"), dict) else {}
    quality = result.get("quality") if isinstance(result.get("quality"), dict) else {}
    parse_outcome = task.get("parse_outcome") if isinstance(task.get("parse_outcome"), dict) else result.get("parse_outcome") if isinstance(result.get("parse_outcome"), dict) else {}
    return [
        task.get("quality_label"),
        result.get("quality_label"),
        quality.get("quality_label"),
        quality.get("label"),
        parse_outcome.get("quality_label") if isinstance(parse_outcome, dict) else None,
        parse_outcome.get("outcome_code") if isinstance(parse_outcome, dict) else None,
        task.get("reason_code"),
        result.get("reason_code"),
        quality.get("reason_code"),
    ]


def _normalize_quality_label(value: str) -> str:
    if value in {"full_text_good", "fulltext_accepted", "full_text", "complete", "succeeded"}:
        return "full_text_good"
    if value in {"metadata_only", "no_fulltext", "no_full_text"}:
        return "metadata_only"
    if value in {"abstract_only", "abstract", "abstract_only_fulltext"}:
        return "abstract_only"
    if value in {"section_only_fulltext", "section_only", "sections_only"}:
        return "section_only_fulltext"
    if value in {"low_confidence_parse", "low_quality", "weak_fulltext", "weak_xml", "elsevier_xml_weak"}:
        return "low_confidence_parse"
    if "abstract" in value and "only" in value:
        return "abstract_only"
    if "metadata" in value and "only" in value:
        return "metadata_only"
    if "section_only" in value or "sections_only" in value:
        return "section_only_fulltext"
    if "low" in value or "weak" in value:
        return "low_confidence_parse"
    return value


def _known_quality_labels() -> set[str]:
    return {
        "full_text_good",
        "full_text_with_warnings",
        "metadata_only",
        "abstract_only",
        "section_only_fulltext",
        "low_confidence_parse",
        "unavailable",
        "unknown",
    }


def _quality_warning(label: str) -> str | None:
    if label == "full_text_good":
        return None
    if label == "full_text_with_warnings":
        return "Full text is available, but figures, tables, or other assets need inspection before citation or RAG use."
    if label in {"metadata_only", "abstract_only", "section_only_fulltext", "low_confidence_parse", "unavailable"}:
        return f"Artifact quality is {label}; verify the source before citing it as full text."
    return None


def _is_low_quality_label(label: str) -> bool:
    normalized = _normalize_quality_label(label)
    return normalized in {"metadata_only", "abstract_only", "section_only_fulltext", "low_confidence_parse", "unavailable"}


def _download_task_artifact(client: MdteroClient, task_id: str, artifact: str, output_dir: Path, *, task: dict[str, Any] | None, filename_template: str) -> dict[str, Any]:
    if task is not None:
        _enrich_task_metadata_for_filename(task)
    filename = _download_filename(task, artifact=artifact, filename_template=filename_template) if task else None
    try:
        result = client.download(task_id, artifact, output_dir, filename=filename)
    except TypeError:
        result = client.download(task_id, artifact, output_dir)
    path = Path(os.fspath(result))
    return {
        "artifact": artifact,
        "path": str(path),
        "filename": path.name,
        "original_filename": getattr(result, "filename", path.name),
        "content_type": getattr(result, "content_type", None),
        "content_length": getattr(result, "content_length", None),
        "quality_label": getattr(result, "quality_label", None) or _task_quality_label(task or {}),
        "quality_warning_code": getattr(result, "quality_warning_code", None),
        "quality_warning": getattr(result, "quality_warning", None),
        "parse_outcome": getattr(result, "parse_outcome", None),
        "parse_billable": getattr(result, "parse_billable", None),
        "parse_reason_codes": list(getattr(result, "parse_reason_codes", ()) or ()),
    }


def _download_filename(task: dict[str, Any], *, artifact: str, filename_template: str) -> str | None:
    template = str(filename_template or "").strip()
    if not template:
        return None
    extension = ".md" if artifact.endswith("_md") or artifact == "paper_md" else ".zip" if "bundle" in artifact else ""
    label = _task_quality_label(task)
    values = {
        "author": _first_author(task) or "paper",
        "year": _task_year(task) or "nd",
        "shorttitle": _short_title(_task_title(task)) or _doi_slug(task) or artifact,
        "title": _slug(_task_title(task)) or artifact,
        "doi": _doi_slug(task) or "no-doi",
        "task_id": _slug(str(task.get("task_id") or task.get("id") or "")) or "task",
        "artifact": _slug(artifact) or artifact,
    }
    try:
        stem = template.format(**values)
    except (KeyError, ValueError):
        stem = "{author}_{year}_{shorttitle}".format(**values)
    stem = _slug(stem) or _default_download_stem(task, artifact=artifact)
    if _is_default_download_template(template):
        stem = _default_download_stem(task, artifact=artifact)
    if artifact.endswith("_md") and _is_low_quality_label(label):
        stem = f"{stem}.low_quality"
    return f"{stem}{extension}"


def _is_default_download_template(template: str) -> bool:
    return template == "{author}_{year}_{shorttitle}"


def _default_download_stem(task: dict[str, Any], *, artifact: str) -> str:
    """Build a readable name even when the server omitted parsed metadata.

    Metadata is preferred, but DOI-only tasks must still produce a stable name
    rather than inheriting the server's generic ``unknown_*`` artifact name.
    """
    author = _first_author(task)
    year = _task_year(task)
    short_title = _short_title(_task_title(task))
    parts = [part for part in (author, year, short_title) if part]
    if parts:
        return _slug("_".join(parts))
    doi_slug = _doi_slug(task)
    if doi_slug:
        return f"doi_{doi_slug}"
    original = _task_original_filename(task, artifact=artifact)
    if original:
        original_stem = _slug(Path(original).stem)
        if original_stem and original_stem not in {_slug(artifact), "unknown_n_d", "unknown"}:
            return original_stem
    return f"task_{_slug(str(task.get('task_id') or task.get('id') or '')) or 'result'}"


def _doi_slug(task: dict[str, Any]) -> str:
    return _slug(_task_doi(task).replace("10.", "10_", 1))


def _task_original_filename(task: dict[str, Any], *, artifact: str) -> str:
    result = task.get("result") if isinstance(task.get("result"), dict) else {}
    candidates = [result.get("download_artifacts"), result.get("artifacts"), task.get("download_artifacts")]
    for collection in candidates:
        if isinstance(collection, dict):
            item = collection.get(artifact)
            if isinstance(item, dict):
                value = item.get("filename") or item.get("name")
                if value:
                    return str(value)
            elif isinstance(item, str) and item:
                return item
        elif isinstance(collection, list):
            for item in collection:
                if not isinstance(item, dict):
                    continue
                key = str(item.get("artifact") or item.get("key") or "").strip()
                if key and key != artifact:
                    continue
                value = item.get("filename") or item.get("name")
                if value:
                    return str(value)
    return ""


def _append_download_manifest(output_dir: Path, row: dict[str, Any]) -> dict[str, str]:
    output_dir.mkdir(parents=True, exist_ok=True)
    path = output_dir / "manifest.csv"
    _append_csv_rows(path, [row], _manifest_fieldnames())
    return {"manifest_csv": str(path)}


def _write_batch_manifests(output_dir: Path, items: list[dict[str, Any]]) -> dict[str, str]:
    output_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = output_dir / "manifest.csv"
    failed_path = output_dir / "failed.csv"
    summary_path = output_dir / "manifest_summary.json"
    route_quality_path = output_dir / "route_quality.csv"
    retry_fulltext_path = output_dir / "retry_fulltext.csv"
    repair_visual_assets_path = output_dir / "repair_visual_assets.csv"
    repair_tables_path = output_dir / "repair_tables.csv"
    rows = [_manifest_row_from_batch_item(item) for item in items]
    failures = [_failed_manifest_row(item) for item in items if item.get("status") in {"failed", "cancelled", "timeout"}]
    route_quality_rows = _route_quality_manifest_rows(rows)
    retry_fulltext_rows = [row for row in rows if _batch_row_needs_fulltext_retry(row)]
    repair_visual_asset_rows = [row for row in rows if _batch_row_needs_visual_asset_repair(row)]
    repair_table_rows = [row for row in rows if _batch_row_needs_table_repair(row)]
    _write_csv_rows(manifest_path, rows, _manifest_fieldnames())
    _write_csv_rows(failed_path, failures, ["input", "task_id", "status", "quality_label", "reason_code", "parse_outcome", "parse_reason_codes", "next_action", "action_hint"])
    _write_csv_rows(route_quality_path, route_quality_rows, _route_quality_manifest_fieldnames())
    _write_csv_rows(retry_fulltext_path, retry_fulltext_rows, _follow_up_manifest_fieldnames())
    _write_csv_rows(repair_visual_assets_path, repair_visual_asset_rows, _follow_up_manifest_fieldnames())
    _write_csv_rows(repair_tables_path, repair_table_rows, _follow_up_manifest_fieldnames())
    summary_path.write_text(json.dumps(_batch_manifest_summary(items), indent=2, ensure_ascii=False), encoding="utf-8")
    return {
        "manifest_csv": str(manifest_path),
        "failed_csv": str(failed_path),
        "summary_json": str(summary_path),
        "route_quality_csv": str(route_quality_path),
        "retry_fulltext_csv": str(retry_fulltext_path),
        "repair_visual_assets_csv": str(repair_visual_assets_path),
        "repair_tables_csv": str(repair_tables_path),
    }


def _batch_manifest_summary(items: list[dict[str, Any]]) -> dict[str, Any]:
    summary: dict[str, Any] = {
        "total_count": len(items),
        "succeeded_count": 0,
        "failed_count": 0,
        "downloaded_count": 0,
        "by_status": {},
        "by_quality_label": {},
        "quality_issues": {"by_code": {}},
        "failures": {"by_reason_code": {}},
        "artifacts": {
            "with_download_count": 0,
            "missing_download_count": 0,
            "by_artifact": {},
            "by_preferred_artifact": {},
        },
        "content": {
            "abstract_only_count": 0,
            "partial_or_low_confidence_count": 0,
            "short_body_count": 0,
            "min_body_token_count": None,
            "max_body_token_count": None,
        },
        "tables": {
            "total_table_count": 0,
            "structured_table_count": 0,
            "renderable_table_count": 0,
            "needs_structure_retry_count": 0,
            "needs_renderable_retry_count": 0,
            "unstructured_table_count": 0,
            "unrenderable_table_count": 0,
        },
        "formulas": {"total_formula_count": 0},
        "visual_assets": {
            "needs_retry_count": 0,
            "missing_figure_asset_count": 0,
            "missing_table_asset_count": 0,
            "missing_local_figure_file_count": 0,
            "missing_local_table_file_count": 0,
            "by_repair_hint": {},
        },
        "follow_up": {
            "by_tag": {},
            "by_next_action": {},
            "by_route_next_action": {},
        },
        "route_quality": {
            "best_source_formats": {},
            "by_source_format": {
                "xml": _empty_cli_route_format_summary(),
                "html": _empty_cli_route_format_summary(),
                "pdf": _empty_cli_route_format_summary(),
            },
        },
    }
    for item in items:
        status = str(item.get("status") or "unknown").strip() or "unknown"
        summary["by_status"][status] = summary["by_status"].get(status, 0) + 1
        if status == "succeeded":
            summary["succeeded_count"] += 1
        if status in {"failed", "cancelled", "timeout"}:
            summary["failed_count"] += 1
            reason_code = str(item.get("reason_code") or item.get("error_code") or "unknown").strip() or "unknown"
            failure_reasons = summary["failures"]["by_reason_code"]
            failure_reasons[reason_code] = failure_reasons.get(reason_code, 0) + 1
        if item.get("download"):
            summary["downloaded_count"] += 1
        _accumulate_cli_artifact_summary(summary["artifacts"], item)
        quality_label = str(item.get("quality_label") or "unknown").strip() or "unknown"
        summary["by_quality_label"][quality_label] = summary["by_quality_label"].get(quality_label, 0) + 1
        _accumulate_cli_counter(summary["quality_issues"]["by_code"], item.get("quality_issue_codes"))
        _accumulate_cli_content_summary(summary["content"], item)
        _accumulate_cli_table_summary(summary["tables"], item)
        summary["formulas"]["total_formula_count"] += _integer_value(item.get("formula_count") or item.get("equation_count"))
        _accumulate_cli_visual_asset_summary(summary["visual_assets"], item)
        _accumulate_cli_counter(summary["follow_up"]["by_tag"], item.get("follow_up_tags"))
        next_action = str(item.get("next_action") or "none").strip() or "none"
        summary["follow_up"]["by_next_action"][next_action] = summary["follow_up"]["by_next_action"].get(next_action, 0) + 1
        route_next_action = str(item.get("route_next_action") or "none").strip() or "none"
        summary["follow_up"]["by_route_next_action"][route_next_action] = summary["follow_up"]["by_route_next_action"].get(route_next_action, 0) + 1
        best_source_format = str(item.get("route_best_source_format") or "").strip().lower()
        if best_source_format:
            winners = summary["route_quality"]["best_source_formats"]
            winners[best_source_format] = winners.get(best_source_format, 0) + 1
        for source_format in ("xml", "html", "pdf"):
            _accumulate_cli_route_format_summary(summary["route_quality"]["by_source_format"][source_format], item, source_format)
    return summary


def _route_quality_manifest_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    output: list[dict[str, Any]] = []
    for row in rows:
        for source_format in ("xml", "html", "pdf"):
            prefix = f"route_{source_format}_"
            output.append(
                {
                    "input": row.get("input"),
                    "doi": row.get("doi"),
                    "title": row.get("title"),
                    "task_id": row.get("task_id"),
                    "status": row.get("status"),
                    "route_kind": row.get("route_kind"),
                    "provider_id": row.get("provider_id"),
                    "top_connector": row.get("top_connector"),
                    "publisher_family": row.get("publisher_family"),
                    "parser_strategy": row.get("parser_strategy"),
                    "selected_provider": row.get("selected_provider"),
                    "source_format": source_format,
                    "route_best_connector": row.get("route_best_connector"),
                    "route_best_source_format": row.get("route_best_source_format"),
                    "route_best_quality_label": row.get("route_best_quality_label"),
                    "route_next_action": row.get("route_next_action"),
                    "candidate_count": row.get(f"{prefix}candidate_count"),
                    "accepted_count": row.get(f"{prefix}accepted_count"),
                    "incomplete_count": row.get(f"{prefix}incomplete_count"),
                    "failed_count": row.get(f"{prefix}failed_count"),
                    "best_quality_label": row.get(f"{prefix}best_quality_label"),
                    "section_count": row.get(f"{prefix}section_count"),
                    "paragraph_count": row.get(f"{prefix}paragraph_count"),
                    "body_token_count": row.get(f"{prefix}body_token_count"),
                    "reference_count": row.get(f"{prefix}reference_count"),
                    "figure_usable_asset_rate": row.get(f"{prefix}figure_usable_asset_rate"),
                    "structured_table_rate": row.get(f"{prefix}structured_table_rate"),
                    "table_renderable_rate": row.get(f"{prefix}table_renderable_rate"),
                    "reason_codes": row.get(f"{prefix}reason_codes"),
                    "selected_quality_label": row.get("quality_label"),
                    "selected_content_level": row.get("content_level"),
                    "selected_body_token_count": row.get("body_token_count"),
                    "selected_quality_issue_codes": row.get("quality_issue_codes"),
                    "selected_next_action": row.get("next_action"),
                    "artifact": row.get("artifact"),
                    "path": row.get("path"),
                }
            )
    return output


def _batch_row_needs_fulltext_retry(row: dict[str, Any]) -> bool:
    quality_label = str(row.get("quality_label") or "").strip()
    content_level = str(row.get("content_level") or "").strip()
    issue_codes = set(_split_cli_values(row.get("quality_issue_codes")))
    parse_reason_codes = set(_split_cli_values(row.get("parse_reason_codes")))
    route_next_action = str(row.get("route_next_action") or "").strip()
    if quality_label in {"metadata_only", "abstract_only", "partial_fulltext", "low_confidence_parse"}:
        return True
    if content_level in {"metadata_only", "abstract_only", "partial_fulltext"}:
        return True
    if issue_codes & {"short_body", "section_only_fulltext"}:
        return True
    if parse_reason_codes & {"content_incomplete", "abstract_only", "partial_fulltext", "short_body", "short_sparse_markdown"}:
        return True
    return route_next_action in {"retry_with_pdf_or_html_fulltext", "try_pdf_or_html_fulltext_fallback", "retry_with_fulltext_fallback"}


def _batch_row_needs_visual_asset_repair(row: dict[str, Any]) -> bool:
    issue_codes = set(_split_cli_values(row.get("quality_issue_codes")))
    if "missing_figure_assets" in issue_codes:
        return True
    if str(row.get("visual_asset_retry") or "").strip().lower() == "true":
        return True
    return _integer_value(row.get("missing_figure_asset_count")) > 0 or _integer_value(row.get("figure_missing_local_file_count")) > 0


def _batch_row_needs_table_repair(row: dict[str, Any]) -> bool:
    issue_codes = set(_split_cli_values(row.get("quality_issue_codes")))
    if issue_codes & {"unstructured_tables", "unrenderable_tables"}:
        return True
    table_count = _integer_value(row.get("table_count"))
    structured_table_count = _integer_value(row.get("structured_table_count"))
    renderable_table_count = _optional_integer_value(row.get("renderable_table_count"))
    if table_count > structured_table_count:
        return True
    return renderable_table_count is not None and table_count > renderable_table_count


def _empty_cli_route_format_summary() -> dict[str, Any]:
    return {
        "candidate_count": 0,
        "accepted_count": 0,
        "incomplete_count": 0,
        "failed_count": 0,
        "best_quality_labels": {},
        "reason_codes": {},
    }


def _accumulate_cli_artifact_summary(summary: dict[str, Any], item: dict[str, Any]) -> None:
    download = item.get("download") if isinstance(item.get("download"), dict) else {}
    artifact = str(download.get("artifact") or item.get("artifact") or "").strip()
    preferred_artifact = str(item.get("preferred_artifact") or "").strip()
    if download:
        summary["with_download_count"] += 1
    else:
        summary["missing_download_count"] += 1
    if artifact:
        by_artifact = summary["by_artifact"]
        by_artifact[artifact] = by_artifact.get(artifact, 0) + 1
    if preferred_artifact:
        by_preferred = summary["by_preferred_artifact"]
        by_preferred[preferred_artifact] = by_preferred.get(preferred_artifact, 0) + 1


def _accumulate_cli_content_summary(summary: dict[str, Any], item: dict[str, Any]) -> None:
    quality_label = str(item.get("quality_label") or "").strip()
    content_level = str(item.get("content_level") or "").strip()
    issue_codes = {str(value).strip() for value in _split_cli_values(item.get("quality_issue_codes")) if str(value).strip()}
    if item.get("abstract_only") is True or str(item.get("abstract_only") or "").lower() == "true" or quality_label == "abstract_only" or content_level == "abstract_only":
        summary["abstract_only_count"] += 1
    if quality_label in {"partial_fulltext", "low_confidence_parse"} or content_level == "partial_fulltext":
        summary["partial_or_low_confidence_count"] += 1
    body_token_count = _optional_integer_value(item.get("body_token_count"))
    if body_token_count is None:
        return
    if body_token_count < 1200 or "short_body" in issue_codes or "section_only_fulltext" in issue_codes:
        summary["short_body_count"] += 1
    current_min = summary.get("min_body_token_count")
    current_max = summary.get("max_body_token_count")
    summary["min_body_token_count"] = body_token_count if current_min is None else min(current_min, body_token_count)
    summary["max_body_token_count"] = body_token_count if current_max is None else max(current_max, body_token_count)


def _accumulate_cli_table_summary(summary: dict[str, Any], item: dict[str, Any]) -> None:
    table_count = _integer_value(item.get("table_count"))
    structured_table_count = _integer_value(item.get("structured_table_count"))
    explicit_renderable_table_count = _optional_integer_value(item.get("renderable_table_count"))
    renderable_table_count = explicit_renderable_table_count if explicit_renderable_table_count is not None else structured_table_count
    unstructured_count = max(table_count - structured_table_count, 0)
    unrenderable_count = max(table_count - renderable_table_count, 0)
    summary["total_table_count"] += table_count
    summary["structured_table_count"] += structured_table_count
    summary["renderable_table_count"] += renderable_table_count
    summary["unstructured_table_count"] += unstructured_count
    summary["unrenderable_table_count"] += unrenderable_count
    issue_codes = {str(value).strip() for value in _split_cli_values(item.get("quality_issue_codes")) if str(value).strip()}
    if "unstructured_tables" in issue_codes or unstructured_count > 0:
        summary["needs_structure_retry_count"] += 1
    if "unrenderable_tables" in issue_codes or unrenderable_count > 0:
        summary["needs_renderable_retry_count"] += 1


def _accumulate_cli_visual_asset_summary(summary: dict[str, Any], item: dict[str, Any]) -> None:
    if item.get("visual_asset_retry") is True:
        summary["needs_retry_count"] += 1
    summary["missing_figure_asset_count"] += _integer_value(item.get("missing_figure_asset_count"))
    summary["missing_table_asset_count"] += _integer_value(item.get("missing_table_asset_count"))
    summary["missing_local_figure_file_count"] += _integer_value(item.get("figure_missing_local_file_count"))
    summary["missing_local_table_file_count"] += _integer_value(item.get("table_missing_local_file_count"))
    repair_hint = str(item.get("visual_asset_repair_hint") or "").strip()
    if repair_hint:
        by_repair_hint = summary["by_repair_hint"]
        by_repair_hint[repair_hint] = by_repair_hint.get(repair_hint, 0) + 1


def _accumulate_cli_route_format_summary(summary: dict[str, Any], item: dict[str, Any], source_format: str) -> None:
    prefix = f"route_{source_format}_"
    summary["candidate_count"] += _integer_value(item.get(f"{prefix}candidate_count"))
    summary["accepted_count"] += _integer_value(item.get(f"{prefix}accepted_count"))
    summary["incomplete_count"] += _integer_value(item.get(f"{prefix}incomplete_count"))
    summary["failed_count"] += _integer_value(item.get(f"{prefix}failed_count"))
    label = str(item.get(f"{prefix}best_quality_label") or "").strip()
    if label:
        labels = summary["best_quality_labels"]
        labels[label] = labels.get(label, 0) + 1
    _accumulate_cli_counter(summary["reason_codes"], item.get(f"{prefix}reason_codes"))


def _accumulate_cli_counter(counter: dict[str, int], values: Any) -> None:
    if isinstance(values, str):
        iterable = values.split(",")
    else:
        iterable = values or []
    for value in iterable:
        normalized = str(value or "").strip()
        if normalized:
            counter[normalized] = counter.get(normalized, 0) + 1


def _manifest_row_from_batch_item(item: dict[str, Any]) -> dict[str, Any]:
    download = item.get("download") if isinstance(item.get("download"), dict) else {}
    return {
        "input": item.get("input"),
        "doi": item.get("doi") or _doi_from_input(str(item.get("input") or "")),
        "title": item.get("title"),
        "task_id": item.get("task_id"),
        "status": item.get("status"),
        "quality_label": item.get("quality_label"),
        "reason_code": item.get("reason_code"),
        "action_hint": item.get("action_hint"),
        "next_action": item.get("next_action"),
        "route_kind": item.get("route_kind"),
        "provider_id": item.get("provider_id"),
        "top_connector": item.get("top_connector"),
        "publisher_family": item.get("publisher_family"),
        "selected_provider": item.get("selected_provider"),
        "parser_strategy": item.get("parser_strategy"),
        "parse_outcome": download.get("parse_outcome") or item.get("parse_outcome"),
        "parse_billable": download.get("parse_billable") if download.get("parse_billable") is not None else item.get("parse_billable"),
        "parse_reason_codes": _join_values(download.get("parse_reason_codes") or item.get("parse_reason_codes")),
        "quality_warning_code": download.get("quality_warning_code"),
        "quality_warning": download.get("quality_warning"),
        "route_best_connector": item.get("route_best_connector"),
        "route_best_source_format": item.get("route_best_source_format"),
        "route_best_quality_label": item.get("route_best_quality_label"),
        "route_needs_followup": item.get("route_needs_followup"),
        "route_next_action": item.get("route_next_action"),
        **_route_format_manifest_values(item),
        **_quality_metric_manifest_values(item),
        "visual_asset_retry": item.get("visual_asset_retry"),
        "missing_figure_asset_count": item.get("missing_figure_asset_count"),
        "missing_table_asset_count": item.get("missing_table_asset_count"),
        "figure_usable_asset_rate": item.get("figure_usable_asset_rate"),
        "figure_missing_path_count": item.get("figure_missing_path_count"),
        "figure_missing_local_file_count": item.get("figure_missing_local_file_count"),
        "figure_remote_url_count": item.get("figure_remote_url_count"),
        "table_usable_asset_rate": item.get("table_usable_asset_rate"),
        "table_missing_local_file_count": item.get("table_missing_local_file_count"),
        "renderable_table_count": item.get("renderable_table_count"),
        "table_renderable_rate": item.get("table_renderable_rate"),
        "tables_missing_structure": item.get("tables_missing_structure"),
        "tables_missing_renderable_assets": item.get("tables_missing_renderable_assets"),
        "visual_asset_repair_hint": item.get("visual_asset_repair_hint"),
        "follow_up_tags": item.get("follow_up_tags"),
        "artifact": str(download.get("artifact") or item.get("preferred_artifact") or ""),
        "path": download.get("path") or item.get("path"),
        "original_filename": download.get("original_filename"),
    }


def _manifest_row_from_task(task: dict[str, Any], *, artifact: str, path: str, input_value: str | None, original_filename: str | None, download: dict[str, Any] | None = None) -> dict[str, Any]:
    download = download or {}
    parse_outcome = _task_parse_outcome(task)
    route_summary = _task_quality_route_summary(task)
    route_formats = _task_route_format_summary(task)
    quality_metrics = _task_quality_metrics(task)
    visual_assets = _task_visual_asset_summary(task)
    next_action = _task_next_action(task, parse_outcome=parse_outcome)
    return {
        "input": input_value or task.get("paper_input") or task.get("input_summary") or _task_doi(task),
        "doi": _task_doi(task),
        "title": _task_title(task),
        "task_id": task.get("task_id") or task.get("id"),
        "status": task.get("status"),
        "quality_label": _task_quality_label(task),
        "reason_code": task.get("reason_code") or task.get("error_code"),
        "action_hint": task.get("action_hint"),
        "next_action": next_action,
        "route_kind": task.get("route_kind") or _task_result(task).get("route_kind"),
        "provider_id": task.get("provider_id") or _task_result(task).get("provider_id"),
        "top_connector": task.get("top_connector") or _task_result(task).get("top_connector"),
        "publisher_family": task.get("publisher_family") or _task_result(task).get("publisher_family"),
        "selected_provider": task.get("selected_provider") or _task_result(task).get("selected_provider"),
        "parser_strategy": task.get("parser_strategy") or _task_result(task).get("parser_strategy"),
        "parse_outcome": download.get("parse_outcome") or (parse_outcome.get("outcome_code") if parse_outcome else None),
        "parse_billable": download.get("parse_billable") if download.get("parse_billable") is not None else (parse_outcome.get("billable") if parse_outcome else None),
        "parse_reason_codes": _join_values(download.get("parse_reason_codes") or (parse_outcome.get("reason_codes") if parse_outcome else [])),
        "quality_warning_code": download.get("quality_warning_code"),
        "quality_warning": download.get("quality_warning"),
        "route_best_connector": route_summary.get("best_connector") if route_summary else None,
        "route_best_source_format": route_summary.get("best_source_format") if route_summary else None,
        "route_best_quality_label": route_summary.get("best_quality_label") if route_summary else None,
        "route_needs_followup": route_summary.get("needs_followup") if route_summary else None,
        "route_next_action": route_summary.get("next_action") if route_summary else None,
        **route_formats,
        **quality_metrics,
        **visual_assets,
        "artifact": artifact,
        "path": path,
        "original_filename": original_filename,
    }


def _download_task_summary(task: dict[str, Any]) -> dict[str, Any]:
    quality_label = _task_quality_label(task)
    return {
        "task_id": task.get("task_id") or task.get("id"),
        "status": task.get("status"),
        "title": _task_title(task),
        "doi": _task_doi(task),
        "quality_label": quality_label,
        "quality_warning": _quality_warning(quality_label),
        "reason_code": task.get("reason_code") or task.get("error_code"),
        "action_hint": task.get("action_hint"),
    }


def _task_result(task: dict[str, Any]) -> dict[str, Any]:
    return task.get("result") if isinstance(task.get("result"), dict) else {}


def _task_parse_outcome(task: dict[str, Any]) -> dict[str, Any]:
    result = _task_result(task)
    if isinstance(task.get("parse_outcome"), dict):
        return task["parse_outcome"]
    if isinstance(result.get("parse_outcome"), dict):
        return result["parse_outcome"]
    return {}


def _task_next_action(task: dict[str, Any], *, parse_outcome: dict[str, Any] | None = None) -> str | None:
    result = _task_result(task)
    parse_outcome = parse_outcome if isinstance(parse_outcome, dict) else _task_parse_outcome(task)
    for value in (
        parse_outcome.get("next_action") if isinstance(parse_outcome, dict) else None,
        task.get("next_action"),
        result.get("next_action"),
    ):
        normalized = str(value or "").strip()
        if normalized:
            return normalized
    return None


def _task_quality_route_summary(task: dict[str, Any]) -> dict[str, Any]:
    result = _task_result(task)
    if isinstance(task.get("quality_route_summary"), dict):
        return task["quality_route_summary"]
    if isinstance(result.get("quality_route_summary"), dict):
        return result["quality_route_summary"]
    return {}


def _task_route_format_summary(task: dict[str, Any]) -> dict[str, Any]:
    summary = _task_quality_route_summary(task)
    if not summary:
        return {}
    values = {
        "route_candidate_count": summary.get("candidate_count"),
        "route_accepted_count": summary.get("accepted_count"),
        "route_incomplete_count": summary.get("incomplete_count"),
        "route_failed_count": summary.get("failed_count"),
    }
    by_source_format = summary.get("by_source_format") if isinstance(summary.get("by_source_format"), dict) else {}
    for source_format in ("xml", "html", "pdf"):
        values.update(_route_source_format_values(source_format, by_source_format.get(source_format)))
    return values


def _route_source_format_values(source_format: str, summary: Any) -> dict[str, Any]:
    prefix = f"route_{source_format}"
    if not isinstance(summary, dict):
        return {
            f"{prefix}_candidate_count": 0,
            f"{prefix}_accepted_count": 0,
            f"{prefix}_incomplete_count": 0,
            f"{prefix}_failed_count": 0,
            f"{prefix}_best_quality_label": None,
            f"{prefix}_section_count": None,
            f"{prefix}_paragraph_count": None,
            f"{prefix}_body_token_count": None,
            f"{prefix}_reference_count": None,
            f"{prefix}_figure_usable_asset_rate": None,
            f"{prefix}_structured_table_rate": None,
            f"{prefix}_table_renderable_rate": None,
            f"{prefix}_reason_codes": "",
        }
    return {
        f"{prefix}_candidate_count": summary.get("candidate_count"),
        f"{prefix}_accepted_count": summary.get("accepted_count"),
        f"{prefix}_incomplete_count": summary.get("incomplete_count"),
        f"{prefix}_failed_count": summary.get("failed_count"),
        f"{prefix}_best_quality_label": summary.get("best_quality_label"),
        f"{prefix}_section_count": summary.get("best_section_count"),
        f"{prefix}_paragraph_count": summary.get("best_paragraph_count"),
        f"{prefix}_body_token_count": summary.get("best_body_token_count"),
        f"{prefix}_reference_count": summary.get("best_reference_count"),
        f"{prefix}_figure_usable_asset_rate": summary.get("best_figure_usable_asset_rate"),
        f"{prefix}_structured_table_rate": summary.get("best_structured_table_rate"),
        f"{prefix}_table_renderable_rate": summary.get("best_table_renderable_rate"),
        f"{prefix}_reason_codes": _join_values(summary.get("reason_codes") or []),
    }


def _route_format_manifest_values(item: dict[str, Any]) -> dict[str, Any]:
    return {field: item.get(field) for field in (*_route_count_fieldnames(), *_route_format_fieldnames())}


def _task_quality_metrics(task: dict[str, Any]) -> dict[str, Any]:
    result = _task_result(task)
    quality = result.get("quality") if isinstance(result.get("quality"), dict) else {}
    metrics = {field: quality.get(field) for field in _quality_metric_fieldnames()}
    metrics["quality_issue_codes"] = _join_values(quality.get("quality_issue_codes") or [])
    return metrics


def _quality_metric_manifest_values(item: dict[str, Any]) -> dict[str, Any]:
    return {field: item.get(field) for field in _quality_metric_fieldnames()}


def _task_visual_asset_summary(task: dict[str, Any]) -> dict[str, Any]:
    manifest_row = task.get("manifest_row") if isinstance(task.get("manifest_row"), dict) else {}
    visual_assets = manifest_row.get("visual_assets") if isinstance(manifest_row.get("visual_assets"), dict) else {}
    follow_up_tags = manifest_row.get("follow_up_tags") if isinstance(manifest_row.get("follow_up_tags"), list) else []
    if not visual_assets:
        visual_assets = _visual_assets_from_quality(_task_result(task))
    figure = visual_assets.get("figure") if isinstance(visual_assets.get("figure"), dict) else {}
    table = visual_assets.get("table") if isinstance(visual_assets.get("table"), dict) else {}
    repair_hint = _visual_asset_repair_hint_from_follow_up(task) or _visual_asset_repair_hint(visual_assets)
    return {
        "visual_asset_retry": visual_assets.get("needs_visual_asset_retry"),
        "missing_figure_asset_count": len(visual_assets.get("missing_figure_asset_ids") or []),
        "missing_table_asset_count": len(visual_assets.get("missing_table_asset_ids") or []),
        "figure_usable_asset_rate": figure.get("usable_asset_rate"),
        "figure_missing_path_count": _integer_value(figure.get("missing_path_count")),
        "figure_missing_local_file_count": _integer_value(figure.get("missing_local_file_count")),
        "figure_remote_url_count": _integer_value(figure.get("remote_url_count")),
        "table_usable_asset_rate": table.get("usable_asset_rate"),
        "table_missing_local_file_count": _integer_value(table.get("missing_local_file_count")),
        "visual_asset_repair_hint": repair_hint,
        "follow_up_tags": _join_values(follow_up_tags),
    }


def _visual_assets_from_quality(result: dict[str, Any]) -> dict[str, Any]:
    quality = result.get("quality") if isinstance(result.get("quality"), dict) else {}
    diagnostics = quality.get("visual_asset_diagnostics") if isinstance(quality.get("visual_asset_diagnostics"), dict) else {}
    if not diagnostics:
        return {}
    figure = diagnostics.get("figure") if isinstance(diagnostics.get("figure"), dict) else {}
    table = diagnostics.get("table") if isinstance(diagnostics.get("table"), dict) else {}
    return {
        "needs_visual_asset_retry": diagnostics.get("needs_visual_asset_retry"),
        "missing_figure_asset_ids": diagnostics.get("missing_figure_asset_ids") or [],
        "missing_table_asset_ids": diagnostics.get("missing_table_asset_ids") or [],
        "figure": figure,
        "table": table,
    }


def _visual_asset_repair_hint_from_follow_up(task: dict[str, Any]) -> str | None:
    for source in (task.get("manifest_row"), task):
        if not isinstance(source, dict):
            continue
        follow_up = source.get("follow_up")
        if isinstance(follow_up, dict):
            for item in follow_up.get("repair_visual_assets") or []:
                if isinstance(item, dict) and item.get("repair_hint"):
                    return str(item.get("repair_hint"))
        if source.get("repair_hint"):
            return str(source.get("repair_hint"))
    return None


def _visual_asset_repair_hint(visual_assets: dict[str, Any]) -> str | None:
    if not visual_assets:
        return None
    figure = visual_assets.get("figure") if isinstance(visual_assets.get("figure"), dict) else {}
    table = visual_assets.get("table") if isinstance(visual_assets.get("table"), dict) else {}
    if _number_value(figure.get("missing_path_count")):
        return "retry_with_publisher_html_or_pdf_asset_fusion"
    if _number_value(figure.get("missing_local_file_count")) or _number_value(table.get("missing_local_file_count")):
        return "repair_or_regenerate_artifact_bundle_assets"
    if visual_assets.get("missing_figure_asset_ids") or visual_assets.get("missing_table_asset_ids"):
        return "retry_visual_asset_localization"
    return None


def _number_value(value: Any) -> float:
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def _integer_value(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _optional_integer_value(value: Any) -> int | None:
    if value in (None, ""):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _split_cli_values(values: Any) -> list[str]:
    if isinstance(values, str):
        iterable = values.split(",")
    else:
        iterable = values or []
    return [str(value).strip() for value in iterable if str(value).strip()]


def _join_values(values: Any) -> str:
    if isinstance(values, str):
        return values
    return ",".join(str(value).strip() for value in (values or []) if str(value).strip())


def _manifest_fieldnames() -> list[str]:
    return [
        "input",
        "doi",
        "title",
        "task_id",
        "status",
        "quality_label",
        "reason_code",
        "action_hint",
        "next_action",
        "route_kind",
        "provider_id",
        "top_connector",
        "publisher_family",
        "selected_provider",
        "parser_strategy",
        "parse_outcome",
        "parse_billable",
        "parse_reason_codes",
        "quality_warning_code",
        "quality_warning",
        "route_best_connector",
        "route_best_source_format",
        "route_best_quality_label",
        "route_needs_followup",
        "route_next_action",
        *_route_count_fieldnames(),
        *_route_format_fieldnames(),
        *_quality_metric_fieldnames(),
        "visual_asset_retry",
        "missing_figure_asset_count",
        "missing_table_asset_count",
        "figure_usable_asset_rate",
        "figure_missing_path_count",
        "figure_missing_local_file_count",
        "figure_remote_url_count",
        "table_usable_asset_rate",
        "table_missing_local_file_count",
        "visual_asset_repair_hint",
        "follow_up_tags",
        "artifact",
        "path",
        "original_filename",
    ]


def _follow_up_manifest_fieldnames() -> list[str]:
    return [
        "input",
        "doi",
        "title",
        "task_id",
        "status",
        "quality_label",
        "content_level",
        "quality_issue_codes",
        "next_action",
        "route_best_connector",
        "route_best_source_format",
        "route_best_quality_label",
        "route_next_action",
        "section_count",
        "body_token_count",
        "figure_count",
        "figures_missing_assets",
        "missing_figure_asset_count",
        "figure_missing_local_file_count",
        "visual_asset_repair_hint",
        "table_count",
        "structured_table_count",
        "structured_table_rate",
        "renderable_table_count",
        "table_renderable_rate",
        "tables_missing_structure",
        "tables_missing_renderable_assets",
        "formula_count",
        "parse_outcome",
        "parse_reason_codes",
        "reason_code",
        "action_hint",
        "path",
    ]


def _route_quality_manifest_fieldnames() -> list[str]:
    return [
        "input",
        "doi",
        "title",
        "task_id",
        "status",
        "route_kind",
        "provider_id",
        "top_connector",
        "publisher_family",
        "parser_strategy",
        "selected_provider",
        "source_format",
        "route_best_connector",
        "route_best_source_format",
        "route_best_quality_label",
        "route_next_action",
        "candidate_count",
        "accepted_count",
        "incomplete_count",
        "failed_count",
        "best_quality_label",
        "section_count",
        "paragraph_count",
        "body_token_count",
        "reference_count",
        "figure_usable_asset_rate",
        "structured_table_rate",
        "table_renderable_rate",
        "reason_codes",
        "selected_quality_label",
        "selected_content_level",
        "selected_body_token_count",
        "selected_quality_issue_codes",
        "selected_next_action",
        "artifact",
        "path",
    ]


def _route_count_fieldnames() -> list[str]:
    return [
        "route_candidate_count",
        "route_accepted_count",
        "route_incomplete_count",
        "route_failed_count",
    ]


def _route_format_fieldnames() -> list[str]:
    fields = []
    suffixes = (
        "candidate_count",
        "accepted_count",
        "incomplete_count",
        "failed_count",
        "best_quality_label",
        "section_count",
        "paragraph_count",
        "body_token_count",
        "reference_count",
        "figure_usable_asset_rate",
        "structured_table_rate",
        "table_renderable_rate",
        "reason_codes",
    )
    for source_format in ("xml", "html", "pdf"):
        fields.extend(f"route_{source_format}_{suffix}" for suffix in suffixes)
    return fields


def _quality_metric_fieldnames() -> list[str]:
    return [
        "content_level",
        "quality_issue_codes",
        "abstract_only",
        "section_count",
        "paragraph_count",
        "body_token_count",
        "reference_count",
        "figure_count",
        "figures_missing_assets",
        "figure_asset_missing_rate",
        "table_count",
        "structured_table_count",
        "structured_table_rate",
        "renderable_table_count",
        "table_renderable_rate",
        "tables_missing_structure",
        "tables_missing_renderable_assets",
        "formula_count",
        "equation_count",
    ]


def _write_csv_rows(path: Path, rows: list[dict[str, Any]], fieldnames: list[str]) -> None:
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def _append_csv_rows(path: Path, rows: list[dict[str, Any]], fieldnames: list[str]) -> None:
    exists = path.exists()
    with path.open("a", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames, extrasaction="ignore")
        if not exists:
            writer.writeheader()
        writer.writerows(rows)


def _task_title(task: dict[str, Any]) -> str:
    for value in _metadata_values(task, "title", "paper_title", "article_title", "document_title", "articleTitle"):
        cleaned = str(value or "").strip()
        if cleaned:
            return cleaned
    return ""


def _task_doi(task: dict[str, Any]) -> str:
    for value in _metadata_values(task, "doi", "source_doi", "paper_input", "input_summary", "source_input"):
        doi = _doi_from_input(str(value or ""))
        if doi:
            return doi
    return ""


def _doi_from_input(value: str) -> str:
    match = re.search(r"(10\.\d{4,9}/\S+)", value, flags=re.I)
    if not match:
        return ""
    return match.group(1).rstrip(".,;)")


def _task_year(task: dict[str, Any]) -> str:
    for value in _metadata_values(
        task,
        "year",
        "published_year",
        "publication_year",
        "coverDate",
        "publicationDate",
        "date",
        "published",
        "published_date",
    ):
        match = re.search(r"(19|20)\d{2}", str(value or ""))
        if match:
            return match.group(0)
    return ""


def _first_author(task: dict[str, Any]) -> str:
    authors = next(
        (
            value
            for value in _metadata_values(
                task,
                "authors",
                "author",
                "creators",
                "first_author",
                "firstAuthor",
                "author_name",
                "authorName",
            )
            if value
        ),
        None,
    )
    first: Any = None
    if isinstance(authors, list) and authors:
        first = authors[0]
    elif isinstance(authors, dict):
        first = authors.get("family") or authors.get("surname") or authors.get("last") or authors.get("name")
    elif isinstance(authors, str):
        first = authors.split(",", 1)[0].split(";", 1)[0]
    if isinstance(first, dict):
        first = first.get("family") or first.get("surname") or first.get("last") or first.get("name")
    cleaned = str(first or "").strip()
    if not cleaned:
        return ""
    return _slug(cleaned.split()[-1])


def _short_title(title: str, *, words: int = 6) -> str:
    tokens = re.findall(r"[A-Za-z0-9]+", title.lower())
    return "_".join(tokens[:words])


def _slug(value: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9]+", "_", str(value or "").strip().lower())
    return cleaned.strip("_")


def _metadata_values(task: dict[str, Any], *keys: str) -> list[Any]:
    """Read task metadata across the response shapes used by old/new APIs."""
    values: list[Any] = []
    wanted = set(keys)
    seen: set[int] = set()
    queue: list[Any] = [task]
    while queue and len(seen) < 64:
        current = queue.pop(0)
        if not isinstance(current, dict) or id(current) in seen:
            continue
        seen.add(id(current))
        for key in keys:
            if key in current and current.get(key) not in (None, "", [], {}):
                values.append(current.get(key))
        for key, value in current.items():
            if key in wanted:
                continue
            if isinstance(value, dict):
                queue.append(value)
            elif isinstance(value, list):
                queue.extend(item for item in value if isinstance(item, dict))
    return values


def _enrich_task_metadata_for_filename(task: dict[str, Any]) -> None:
    """Best-effort DOI metadata repair for tasks whose parser omitted metadata.

    This only runs for downloads and never changes the server task state. A
    failed metadata lookup simply falls through to a DOI-derived filename.
    """
    if _task_title(task) and _task_year(task) and _first_author(task):
        return
    doi = _task_doi(task)
    if not doi or doi.lower().startswith("10.48550/arxiv."):
        return
    try:
        response = httpx.get(
            f"https://api.crossref.org/works/{quote(doi, safe='')}",
            headers={"Accept": "application/json", "User-Agent": "mdtero-cli/0.3 (+https://mdtero.com)"},
            timeout=5.0,
        )
        if response.status_code != 200:
            return
        payload = response.json()
        message = payload.get("message") if isinstance(payload, dict) else None
        if not isinstance(message, dict):
            return
    except (httpx.HTTPError, ValueError, TypeError):
        return

    result = task.setdefault("result", {})
    if not isinstance(result, dict):
        result = {}
        task["result"] = result
    metadata = result.setdefault("metadata", {})
    if not isinstance(metadata, dict):
        metadata = {}
        result["metadata"] = metadata
    titles = message.get("title") if isinstance(message.get("title"), list) else []
    if not _task_title(task) and titles and str(titles[0]).strip():
        metadata["title"] = str(titles[0]).strip()
    if not _task_year(task):
        issued = message.get("issued") if isinstance(message.get("issued"), dict) else {}
        date_parts = issued.get("date-parts") if isinstance(issued.get("date-parts"), list) else []
        if date_parts and isinstance(date_parts[0], list) and date_parts[0]:
            metadata["year"] = date_parts[0][0]
    if not _first_author(task):
        authors = message.get("author") if isinstance(message.get("author"), list) else []
        if authors:
            metadata["authors"] = authors
    metadata["doi"] = doi


def _print_parse_batch_summary(payload: dict[str, Any]) -> None:
    console = Console()
    console.print(
        f"Parse batch: {payload.get('succeeded_count')}/{payload.get('total_count')} succeeded; "
        f"{payload.get('downloaded_count')} downloaded; {payload.get('failed_count')} failed."
    )
    table = Table("Input", "Task", "Status", "Quality", "Path")
    for item in payload.get("items") or []:
        table.add_row(
            str(item.get("input") or ""),
            str(item.get("task_id") or ""),
            str(item.get("status") or ""),
            str(item.get("quality_label") or ""),
            str(item.get("path") or ""),
        )
    console.print(table)


def _print_result(payload: dict[str, Any], *, json_output: bool, compact: bool = False) -> None:
    payload = redact_sensitive_payload(payload)
    if json_output:
        if compact:
            payload = compact_agent_payload(payload)
        print(json.dumps(payload, indent=2, ensure_ascii=False))
        return
    console = Console()
    if "task_id" in payload:
        console.print(f"Task: {payload.get('task_id')} ({payload.get('status')})")
        quality_label = str(payload.get("quality_label") or "").strip()
        if quality_label:
            console.print(f"Quality: {quality_label}")
        _print_quality_summary(payload, console)
        warning = payload.get("quality_warning") or _quality_warning(quality_label)
        if warning:
            console.print(f"Warning: {warning}")
        reason = payload.get("reason_code") or payload.get("action_hint")
        if reason:
            console.print(str(reason))
        _print_translation_attempts(payload, console)
    else:
        console.print(payload)


def _print_quality_summary(payload: dict[str, Any], console: Console) -> None:
    summary = payload.get("quality_summary") if isinstance(payload.get("quality_summary"), dict) else {}
    if not summary and isinstance(payload.get("result"), dict):
        quality = payload["result"].get("quality") if isinstance(payload["result"].get("quality"), dict) else {}
        summary = quality if isinstance(quality, dict) else {}
    if not summary:
        return
    metrics = []
    for label, key in (
        ("sections", "section_count"),
        ("tokens", "body_token_count"),
        ("figures", "figure_count"),
        ("missing figures", "figures_missing_assets"),
        ("tables", "table_count"),
        ("structured tables", "structured_table_count"),
        ("formulas", "formula_count"),
    ):
        value = summary.get(key)
        if value not in (None, ""):
            metrics.append(f"{label}: {value}")
    for label, key in (("structured table rate", "structured_table_rate"), ("table renderable rate", "table_renderable_rate")):
        value = summary.get(key)
        if value not in (None, ""):
            metrics.append(f"{label}: {value}")
    if metrics:
        console.print("Quality metrics: " + "; ".join(metrics))
    issue_codes = summary.get("quality_issue_codes")
    if issue_codes:
        console.print("Quality issues: " + _join_values(issue_codes))
    next_action = str(summary.get("next_action") or "").strip()
    if next_action and next_action != "none":
        console.print(f"Quality next action: {next_action}")


def _print_translation_attempts(payload: dict[str, Any], console: Console) -> None:
    attempts = payload.get("translation_attempts")
    if attempts is None and isinstance(payload.get("result"), dict):
        attempts = payload["result"].get("translation_attempts")
    if not isinstance(attempts, list) or not attempts:
        return
    table = Table("Provider", "Reason", "Status", "Message")
    for attempt in attempts:
        if not isinstance(attempt, dict):
            continue
        status = ""
        if attempt.get("provider_status_code") is not None:
            status = str(attempt.get("provider_status_code"))
        elif attempt.get("status"):
            status = str(attempt.get("status"))
        table.add_row(
            redact_sensitive_text(attempt.get("provider") or "provider"),
            redact_sensitive_text(attempt.get("reason_code") or attempt.get("provider_error_code") or "failed"),
            status,
            redact_sensitive_text(attempt.get("message") or ""),
        )
    console.print(table)


if __name__ == "__main__":
    raise SystemExit(main())
