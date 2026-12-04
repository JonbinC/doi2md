"""Compatibility Python campus Relay client.

Desktop installs should use the Go ``mdtero-relay`` binary (install via
``mdtero setup`` / ``curl https://mdtero.com/relay | bash``). This module remains
for tests, MCP helpers, and older Python-only environments. Keep its ticket /
allowlist behavior aligned with the Go client and the Cloudflare gateway.
"""

from __future__ import annotations

import asyncio
import base64
import json
import signal
from typing import Any, Callable
from urllib.parse import quote, urljoin, urlsplit

import httpx
import websockets
from websockets.exceptions import ConnectionClosed

from .config import MdteroConfig
from .network import CAMPUS_PROXY_CHECK_URL, _is_expected_campus_outlet, _proxy_public_summary
from .relay_domains import relay_url_rejection_reason

MAX_RELAY_BODY_BYTES = 32 * 1024 * 1024
DEFAULT_RECONNECT_SECONDS = 5.0
MAX_RELAY_REDIRECTS = 10
_REDIRECT_STATUS_CODES = {301, 302, 303, 307, 308}
ELSEVIER_API_HOST = "api.elsevier.com"
WILEY_API_HOST = "api.wiley.com"
ELSEVIER_CREDENTIAL_HEADERS = frozenset({"x-els-apikey", "x-els-insttoken"})
WILEY_CREDENTIAL_HEADERS = frozenset({"wiley-tdm-client-token"})


def _is_exact_https_api_url(url: str, expected_host: str) -> bool:
    try:
        parts = urlsplit(str(url or ""))
        return (
            parts.scheme == "https" and (parts.hostname or "").lower() == expected_host
            and parts.port in (None, 443) and parts.username is None and parts.password is None
        )
    except ValueError:
        return False


def _is_elsevier_api_url(url: str) -> bool:
    return _is_exact_https_api_url(url, ELSEVIER_API_HOST)


def _is_wiley_api_url(url: str) -> bool:
    return _is_exact_https_api_url(url, WILEY_API_HOST)


def _same_host_and_secure_scheme(prev_url: str, next_url: str) -> bool:
    try:
        prev = urlsplit(str(prev_url or ""))
        nxt = urlsplit(str(next_url or ""))
    except ValueError:
        return False
    prev_host = (prev.hostname or "").lower()
    next_host = (nxt.hostname or "").lower()
    if not prev_host or prev_host != next_host:
        return False
    if prev.scheme.lower() == "https" and nxt.scheme.lower() != "https":
        return False
    return True


def headers_for_url(
    url: str,
    headers: dict[str, str],
    *,
    crossed_host: bool = False,
) -> dict[str, str]:
    """Return headers safe to send to ``url``.

    Elsevier credentials (X-ELS-APIKey / X-ELS-Insttoken) are only ever sent to
    https://api.elsevier.com, Wiley TDM credentials (Wiley-TDM-Client-Token)
    are only ever sent to https://api.wiley.com, and Cookie headers are dropped
    after any cross-host redirect or HTTPS->HTTP downgrade. Never log the
    returned values.
    """
    keep_elsevier = (not crossed_host) and _is_elsevier_api_url(url)
    keep_wiley = (not crossed_host) and _is_wiley_api_url(url)
    filtered: dict[str, str] = {}
    for key, value in headers.items():
        lowered = key.lower()
        if lowered in ELSEVIER_CREDENTIAL_HEADERS and not keep_elsevier:
            continue
        if lowered in WILEY_CREDENTIAL_HEADERS and not keep_wiley:
            continue
        if lowered == "cookie" and crossed_host:
            continue
        filtered[key] = value
    return filtered


def relay_ws_url(api_base_url: str) -> str:
    base = str(api_base_url or "").strip().rstrip("/")
    if base.startswith("https://"):
        return f"wss://{base.removeprefix('https://')}/api/v1/relay/ws"
    if base.startswith("http://"):
        return f"ws://{base.removeprefix('http://')}/api/v1/relay/ws"
    return f"{base}/api/v1/relay/ws"


async def check_campus_outlet(*, timeout: float = 20.0) -> dict[str, Any]:
    async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as client:
        response = await client.get(CAMPUS_PROXY_CHECK_URL)
        response.raise_for_status()
        payload = response.json()
    summary = _proxy_public_summary(payload)
    if isinstance(summary, dict) and summary.get("ip"):
        # Backend entitlement checks read outlet.egress_ip to name the relay egress.
        summary["egress_ip"] = summary["ip"]
    return {
        "summary": summary,
        "campus_ok": _is_expected_campus_outlet(payload),
    }


async def execute_relay_fetch(
    *,
    url: str,
    method: str,
    headers: dict[str, str],
    timeout: float,
) -> dict[str, Any]:
    current_url = str(url or "").strip()
    current_method = method
    crossed_host = False
    try:
        async with httpx.AsyncClient(timeout=timeout, follow_redirects=False) as client:
            for _redirect_count in range(MAX_RELAY_REDIRECTS + 1):
                reason_code = relay_url_rejection_reason(current_url)
                if reason_code:
                    return {
                        "error": "Relay fetch is limited to approved research publisher domains over HTTP/HTTPS.",
                        "reason_code": reason_code,
                    }
                if crossed_host and hasattr(client, "cookies") and getattr(client, "cookies", None) is not None:
                    client.cookies.clear()
                response = await client.request(
                    current_method,
                    current_url,
                    headers=headers_for_url(current_url, headers, crossed_host=crossed_host),
                )
                if response.status_code not in _REDIRECT_STATUS_CODES:
                    break
                location = response.headers.get("location")
                if not location:
                    break
                next_url = urljoin(str(response.url), location)
                if not _same_host_and_secure_scheme(current_url, next_url):
                    crossed_host = True
                if response.status_code == 303 or (response.status_code in {301, 302} and current_method != "HEAD"):
                    current_method = "GET"
                current_url = next_url
            else:
                return {
                    "error": "Relay fetch exceeded the maximum redirect count.",
                    "reason_code": "relay_fetch_too_many_redirects",
                }
            body = response.content
            if len(body) > MAX_RELAY_BODY_BYTES:
                return {
                    "error": "Relay response exceeded the maximum allowed body size.",
                    "reason_code": "relay_fetch_body_too_large",
                }
            return {
                "status_code": response.status_code,
                "headers": {key: value for key, value in response.headers.items()},
                "body_b64": base64.b64encode(body).decode("ascii"),
            }
    except Exception as exc:
        return {
            "error": str(exc),
            "reason_code": "relay_fetch_failed",
        }


async def _handle_message(message: dict[str, Any]) -> dict[str, Any] | None:
    message_type = str(message.get("type") or "").strip()
    if message_type != "fetch":
        return None
    request_id = str(message.get("request_id") or "").strip()
    url = str(message.get("url") or "").strip()
    method = str(message.get("method") or "GET").strip().upper()
    timeout = float(message.get("timeout") or 60.0)
    raw_headers = message.get("headers")
    headers: dict[str, str] = {}
    if isinstance(raw_headers, dict):
        headers = {str(key): str(value) for key, value in raw_headers.items()}

    result = await execute_relay_fetch(url=url, method=method, headers=headers, timeout=timeout)
    payload: dict[str, Any] = {
        "type": "fetch_result",
        "request_id": request_id,
    }
    if result.get("error") or result.get("reason_code"):
        payload["error"] = str(result.get("error") or "Relay fetch failed.")
        payload["reason_code"] = str(result.get("reason_code") or "relay_fetch_failed")
    else:
        payload["status_code"] = result.get("status_code")
        payload["headers"] = result.get("headers") or {}
        payload["body_b64"] = result.get("body_b64") or ""
    return payload


async def run_relay_server(
    config: MdteroConfig,
    *,
    label: str | None = None,
    on_status: Callable[[str, dict[str, Any]], None] | None = None,
) -> None:
    api_key = config.effective_api_key
    if not api_key:
        raise RuntimeError("Mdtero API key is missing. Run `mdtero login` or `mdtero login --api-key` first.")

    stop_event = asyncio.Event()

    def _request_stop(*_args: object) -> None:
        stop_event.set()

    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, _request_stop)
        except NotImplementedError:
            signal.signal(sig, _request_stop)  # type: ignore[arg-type]

    outlet_payload = await check_campus_outlet()
    if on_status:
        on_status("outlet_checked", outlet_payload)

    while not stop_event.is_set():
        try:
            ws_url, headers = await _relay_connection_target(config, api_key)
            if on_status:
                on_status("connecting", {"ws_url": ws_url})
            async with websockets.connect(ws_url, additional_headers=headers, ping_interval=20, ping_timeout=20) as websocket:
                hello = json.loads(await websocket.recv())
                if str(hello.get("type") or "") != "hello":
                    raise RuntimeError("Relay handshake failed: expected hello message from server.")

                register_payload = {
                    "type": "register",
                    "label": label,
                    "outlet": outlet_payload.get("summary"),
                }
                await websocket.send(json.dumps(register_payload))
                registered = json.loads(await websocket.recv())
                if str(registered.get("type") or "") != "registered":
                    raise RuntimeError(str(registered.get("action_hint") or registered.get("reason_code") or "Relay registration failed."))

                if on_status:
                    on_status("registered", registered)

                while not stop_event.is_set():
                    raw = await websocket.recv()
                    message = json.loads(raw)
                    if not isinstance(message, dict):
                        continue
                    response = await _handle_message(message)
                    if response is not None:
                        await websocket.send(json.dumps(response))
        except ConnectionClosed:
            if stop_event.is_set():
                break
            if on_status:
                on_status("reconnecting", {"delay_seconds": DEFAULT_RECONNECT_SECONDS})
            await asyncio.sleep(DEFAULT_RECONNECT_SECONDS)
        except Exception as exc:
            if stop_event.is_set():
                break
            if on_status:
                on_status("error", {"message": str(exc), "delay_seconds": DEFAULT_RECONNECT_SECONDS})
            await asyncio.sleep(DEFAULT_RECONNECT_SECONDS)

    if on_status:
        on_status("stopped", {})


async def _relay_connection_target(config: MdteroConfig, api_key: str) -> tuple[str, dict[str, str]]:
    """Mint a short-lived DO ticket, falling back to the legacy origin WS."""
    api_base = str(config.api_base_url or "").rstrip("/")
    api_headers = {"Authorization": f"ApiKey {api_key}", "X-Client-Channel": "python-relay"}
    try:
        async with httpx.AsyncClient(timeout=20.0) as client:
            response = await client.post(f"{api_base}/api/v1/relay/ticket", headers=api_headers, json={})
        payload = response.json() if response.content else {}
        if response.status_code < 400 and isinstance(payload, dict):
            ticket = str(payload.get("ticket") or "").strip()
            ws_url = str(payload.get("ws_url") or "").strip()
            if ticket and ws_url:
                separator = "&" if "?" in ws_url else "?"
                return f"{ws_url}{separator}ticket={quote(ticket, safe='')}" , {"X-Client-Channel": "python-relay"}
        # A backend without the gateway keeps the old WebSocket contract.
        if response.status_code in {404, 405, 503}:
            return relay_ws_url(config.api_base_url), api_headers
        reason = payload.get("detail") if isinstance(payload, dict) else None
        raise RuntimeError(str(reason or f"Relay ticket request failed: HTTP {response.status_code}"))
    except (httpx.HTTPError, ValueError) as exc:
        raise RuntimeError(f"Relay ticket request failed: {exc}") from exc
