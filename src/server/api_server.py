from __future__ import annotations

from contextlib import suppress
import hashlib
import hmac
import inspect
import ipaddress
import json
import logging
import re
import secrets
import socket
import threading
import time
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable
from urllib.parse import parse_qs, unquote, urlparse

logger = logging.getLogger(__name__)

API_VERSION = "1.0"
API_V2_VERSION = "2.0"
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 19995
MAX_BODY_BYTES = 32 * 1024 * 1024
_EXTENSION_ORIGIN_RE = re.compile(r"chrome-extension://[a-p]{32}")

ListCallback = Callable[[], list[dict[str, Any]] | dict[str, Any]]
StartCallback = Callable[[str, dict[str, Any]], dict[str, Any]]
StopCallback = Callable[[str], dict[str, Any] | bool | None]
StatusCallback = Callable[[str], dict[str, Any] | None]
WorkflowCallback = Callable[[str, dict[str, Any]], dict[str, Any]]
ExportCookiesCallback = Callable[[str], list[dict[str, Any]] | dict[str, Any]]
ImportCookiesCallback = Callable[[str, dict[str, Any]], dict[str, Any]]
GetProfileCallback = Callable[[str], dict[str, Any] | None]
CreateProfileCallback = Callable[[dict[str, Any]], dict[str, Any]]
UpdateProfileCallback = Callable[[str, dict[str, Any]], dict[str, Any]]
DeleteProfileCallback = Callable[[str, bool], dict[str, Any]]
CloneProfileCallback = Callable[[str], dict[str, Any]]
ScanAccountsCallback = Callable[[dict[str, Any]], dict[str, Any]]
GetOtpCallback = Callable[[str], dict[str, Any]]
ListProxiesCallback = Callable[[], list[dict[str, Any]] | dict[str, Any]]
CreateProxyCallback = Callable[[dict[str, Any]], dict[str, Any]]
TestProxyCallback = Callable[[str], dict[str, Any]]
HealthDetailsCallback = Callable[[], dict[str, Any]]


def _filter_profile_items(items: list[dict[str, Any]], query: dict[str, str]) -> list[dict[str, Any]]:
    """Filter profile summaries by query params (q, platform, group, status, account, limit)."""
    q = (query.get("q") or "").strip().lower()
    platform = (query.get("platform") or "").strip().lower()
    group = (query.get("group") or "").strip().lower()
    status = (query.get("status") or "").strip().lower()
    account = (query.get("account") or "").strip().lower()

    out: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        if platform and str(item.get("platform") or "").strip().lower() != platform:
            continue
        if group and str(item.get("group") or "").strip().lower() != group:
            continue
        if status and str(item.get("status") or "").strip().lower() != status:
            continue
        haystack = " ".join(
            [
                str(item.get("id") or ""),
                str(item.get("name") or ""),
                str(item.get("group") or ""),
                str(item.get("platform") or ""),
                str(item.get("detected_summary") or ""),
                str(item.get("detected_searchable") or ""),
                str(item.get("account_username") or ""),
                str(item.get("account_email") or ""),
                " ".join(str(t) for t in (item.get("tags") or [])),
            ]
        ).lower()
        if q and q not in haystack:
            continue
        if account and account not in haystack:
            continue
        out.append(item)

    raw_limit = (query.get("limit") or "").strip()
    if raw_limit:
        try:
            limit = max(0, int(raw_limit))
            if limit > 0:
                out = out[:limit]
        except ValueError:
            pass
    return out


def build_api_schema(base_url: str = f"http://{DEFAULT_HOST}:{DEFAULT_PORT}") -> dict[str, Any]:
    """Return a concise self-describing API manifest for HTTP/Agent clients."""
    return {
        "ok": True,
        "name": "DuzkBrowser Manager Local API",
        "version": API_V2_VERSION,
        "v1_version": API_VERSION,
        "base_url": base_url,
        "auth": {"type": "bearer", "header": "Authorization: Bearer <token>"},
        "endpoints": [
            {"method": "GET", "path": "/api/v1/health", "summary": "Liveness check"},
            {"method": "GET", "path": "/api/v2/health", "summary": "Detailed health & capabilities"},
            {"method": "GET", "path": "/api/v2/schema", "summary": "Self-describing API schema"},
            {"method": "GET", "path": "/api/v1/profiles", "query": ["q", "platform", "group", "status", "account", "limit"], "summary": "List/filter profiles"},
            {"method": "GET", "path": "/api/v2/profiles", "query": ["q", "platform", "group", "status", "account", "limit"], "summary": "List/filter profiles"},
            {"method": "POST", "path": "/api/v2/profiles", "summary": "Create profile"},
            {"method": "POST", "path": "/api/v2/profiles/scan-accounts", "summary": "Scan logged-in accounts"},
            {"method": "GET", "path": "/api/v2/profiles/{id}", "summary": "Get full profile details"},
            {"method": "PATCH", "path": "/api/v2/profiles/{id}", "summary": "Update profile fields"},
            {"method": "DELETE", "path": "/api/v2/profiles/{id}", "query": ["permanent"], "summary": "Move profile to Trash or purge permanently"},
            {"method": "POST", "path": "/api/v2/profiles/{id}/clone", "summary": "Clone profile config with fresh seed"},
            {"method": "GET", "path": "/api/v1/profiles/{id}/status", "summary": "Get runtime status & CDP endpoint"},
            {"method": "POST", "path": "/api/v1/profiles/{id}/start", "summary": "Start browser & return debug_port / ws_endpoint"},
            {"method": "POST", "path": "/api/v1/profiles/{id}/stop", "summary": "Stop running browser"},
            {"method": "GET", "path": "/api/v2/profiles/{id}/otp", "summary": "Generate current 2FA TOTP code"},
            {"method": "POST", "path": "/api/v1/profiles/{id}/workflow", "summary": "Queue async Playwright workflow"},
            {"method": "POST", "path": "/api/v2/profiles/{id}/workflow-sync", "summary": "Execute Playwright workflow synchronously and return results"},
            {"method": "GET", "path": "/api/v1/profiles/{id}/cookies", "summary": "Export profile cookies"},
            {"method": "POST", "path": "/api/v1/profiles/{id}/cookies", "summary": "Import profile cookies"},
            {"method": "GET", "path": "/api/v2/proxies", "summary": "List proxies"},
            {"method": "POST", "path": "/api/v2/proxies", "summary": "Create proxy"},
            {"method": "POST", "path": "/api/v2/proxies/{id}/test", "summary": "Test proxy health & IP"},
            {"method": "POST", "path": "/api/v2/profiles/sync-platforms", "summary": "Sync platform & tags from detected accounts"},
            {"method": "POST", "path": "/api/v2/profiles/diversify-fingerprints", "summary": "Diversify real-device hardware and runtime fingerprint parameters without altering seeds/cookies"},
            {"method": "POST", "path": "/api/v2/maintenance/clean-caches", "summary": "Clean disposable Chromium caches safely"},
            {"method": "GET", "path": "/api/v2/analytics/summary", "summary": "Get channel KPI summary with growth deltas"},
            {"method": "GET", "path": "/api/v2/analytics/history", "query": ["profile_id", "platform", "limit"], "summary": "List channel KPI history snapshots"},
            {"method": "GET", "path": "/api/v2/campaigns", "summary": "List seeding & affiliate campaigns"},
            {"method": "POST", "path": "/api/v2/campaigns", "summary": "Create or update a campaign"},
            {"method": "GET", "path": "/api/v2/warmup-schedule", "summary": "Get daily auto-warmup schedule & today summary"},
            {"method": "POST", "path": "/api/v2/warmup-schedule", "summary": "Update daily auto-warmup schedule"},
            {"method": "POST", "path": "/api/v2/affiliate/clip", "summary": "Save clipped product/affiliate link from extension into AffiliateLinkStore/ContentStore"},
            {"method": "POST", "path": "/api/v2/affiliate/pair-code", "summary": "Generate a short-lived 6-digit pairing PIN for Affiliate Clipper extension"},
            {"method": "POST", "path": "/api/v2/affiliate/pair", "auth": "loopback-pin", "summary": "Exchange 6-digit pairing PIN from loopback extension for hubUrl and extensionToken"},
            {"method": "GET", "path": "/api/v2/affiliate/links", "query": ["network"], "summary": "List saved affiliate links"},
            {"method": "POST", "path": "/api/v2/affiliate/links", "summary": "Create or update an affiliate link"},
            {"method": "GET", "path": "/api/v2/contents", "query": ["platform"], "summary": "List saved content templates"},
            {"method": "POST", "path": "/api/v2/contents", "summary": "Create or update a content template"},
            {"method": "POST", "path": "/api/v2/analytics/collect", "summary": "Collect channel KPIs via CDP for one or multiple profiles"},
            {"method": "GET", "path": "/api/v2/analytics/insights", "summary": "Compute portfolio totals, engagement rates, top movers, and channel alerts"},
            {"method": "GET", "path": "/api/v2/campaigns/{id}/plan", "summary": "Preview anti-duplicate task plan for a campaign"},
            {"method": "POST", "path": "/api/v2/campaigns/{id}/run", "summary": "Execute a saved seeding/affiliate campaign"},
            {"method": "POST", "path": "/api/v2/cookie-robot/run", "summary": "Run Cookie Robot trust-building batch across profiles"},
            {"method": "GET", "path": "/api/v2/schedules", "query": ["enabled_only", "target_type"], "summary": "List automation schedules"},
            {"method": "POST", "path": "/api/v2/schedules", "summary": "Create or update an automation schedule"},
            {"method": "DELETE", "path": "/api/v2/schedules/{id}", "summary": "Delete an automation schedule"},
            {"method": "POST", "path": "/api/v2/schedules/{id}/run", "summary": "Trigger an automation schedule immediately"},
            {"method": "POST", "path": "/api/v2/profiles/{id}/publish", "summary": "Build or pre-fill a multi-channel social post package for a profile"},
            {"method": "POST", "path": "/api/v2/profiles/{id}/health", "summary": "Check account health (Live/Checkpoint/Restricted/Die) on a running profile"},
            {"method": "POST", "path": "/mcp", "summary": "Streamable HTTP JSON-RPC 2.0 MCP endpoint (2025-06-18/2026)"},
        ],
    }


def _is_loopback_client(client_address: tuple[Any, ...] | None) -> bool:
    """Return True if the TCP peer address is loopback (127.0.0.1, ::1, or localhost)."""
    if not client_address:
        return False
    addr = str(client_address[0] or "").strip().lower()
    if addr in ("127.0.0.1", "::1", "localhost"):
        return True
    if addr.startswith("::ffff:"):
        addr = addr[len("::ffff:") :]
    try:
        return ipaddress.ip_address(addr).is_loopback
    except ValueError:
        return False


def _call_optional_args(cb: Callable[..., Any], *candidate_args: Any) -> Any:
    """Call *cb* with as many *candidate_args* as its signature explicitly accepts."""
    try:
        sig = inspect.signature(cb)
    except (TypeError, ValueError):
        return cb(*candidate_args)
    params = list(sig.parameters.values())
    if any(p.kind == inspect.Parameter.VAR_POSITIONAL for p in params):
        return cb(*candidate_args)
    pos_count = sum(
        1
        for p in params
        if p.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
    )
    return cb(*candidate_args[:pos_count])


class PairingCodeStore:
    """Thread-safe 6-digit single-use pairing PIN store with TTL and brute-force lockout."""

    def __init__(
        self,
        *,
        ttl_seconds: float = 120.0,
        max_attempts: int = 5,
        lockout_seconds: float = 300.0,
        time_fn: Callable[[], float] | None = None,
    ) -> None:
        self.ttl_seconds = max(10.0, float(ttl_seconds))
        self.max_attempts = max(1, int(max_attempts))
        self.lockout_seconds = max(10.0, float(lockout_seconds))
        self._time_fn = time_fn or time.monotonic
        self._lock = threading.Lock()
        self._active_code: str | None = None
        self._expires_at: float = 0.0
        self._failed_attempts: int = 0
        self._locked_until: float = 0.0

    def generate(self) -> dict[str, Any]:
        """Issue a fresh 6-digit numeric PIN and reset lockout state."""
        now = self._time_fn()
        code = f"{secrets.randbelow(1_000_000):06d}"
        with self._lock:
            self._active_code = code
            self._expires_at = now + self.ttl_seconds
            self._failed_attempts = 0
            self._locked_until = 0.0
        ttl_int = int(self.ttl_seconds)
        return {
            "ok": True,
            "code": code,
            "pin": code,
            "expires_in": ttl_int,
            "ttl_seconds": ttl_int,
        }

    def consume(self, pin: str) -> dict[str, Any]:
        """Verify and single-use consume *pin*; locks out after max_attempts failures."""
        clean = str(pin or "").strip()
        now = self._time_fn()
        with self._lock:
            if self._locked_until > now:
                retry_after = max(1, int(self._locked_until - now))
                return {
                    "ok": False,
                    "status_code": int(HTTPStatus.TOO_MANY_REQUESTS),
                    "error": "Too many failed pairing attempts; pairing temporarily locked.",
                    "locked": True,
                    "retry_after": retry_after,
                    "attempts_remaining": 0,
                }

            if self._locked_until and self._locked_until <= now:
                self._locked_until = 0.0
                self._failed_attempts = 0

            if self._active_code is None:
                self._failed_attempts += 1
                locked = self._failed_attempts >= self.max_attempts
                if locked:
                    self._locked_until = now + self.lockout_seconds
                return {
                    "ok": False,
                    "status_code": int(HTTPStatus.UNAUTHORIZED),
                    "error": "No active pairing PIN (already used or not generated).",
                    "locked": locked,
                    "attempts_remaining": max(0, self.max_attempts - self._failed_attempts),
                }

            if now >= self._expires_at:
                self._active_code = None
                self._failed_attempts += 1
                locked = self._failed_attempts >= self.max_attempts
                if locked:
                    self._locked_until = now + self.lockout_seconds
                return {
                    "ok": False,
                    "status_code": int(HTTPStatus.UNAUTHORIZED),
                    "error": "Pairing PIN has expired.",
                    "expired": True,
                    "locked": locked,
                    "attempts_remaining": max(0, self.max_attempts - self._failed_attempts),
                }

            valid_fmt = bool(re.fullmatch(r"\d{6}", clean))
            if not valid_fmt or not hmac.compare_digest(clean, self._active_code):
                self._failed_attempts += 1
                locked = self._failed_attempts >= self.max_attempts
                if locked:
                    self._locked_until = now + self.lockout_seconds
                    self._active_code = None
                return {
                    "ok": False,
                    "status_code": int(HTTPStatus.UNAUTHORIZED),
                    "error": "Invalid pairing PIN.",
                    "locked": locked,
                    "attempts_remaining": max(0, self.max_attempts - self._failed_attempts),
                }

            self._active_code = None
            self._expires_at = 0.0
            self._failed_attempts = 0
            self._locked_until = 0.0
            return {"ok": True, "status_code": int(HTTPStatus.OK)}


def is_allowed_origin(origin: str | None) -> bool:
    """Allow loopback origins and browser extensions (the Affiliate Clipper).

    Extensions still need the Bearer token, or a one-time PIN to pair.
    """
    if not origin:
        return True
    if _EXTENSION_ORIGIN_RE.fullmatch(origin.strip()):
        return True
    try:
        parsed = urlparse(origin.strip())
    except Exception:
        return False
    if parsed.scheme not in ("http", "https"):
        return False
    host = (parsed.hostname or "").lower()
    return host in ("localhost", "127.0.0.1", "::1")


# The only calls the Affiliate Clipper extension makes; its token opens nothing else.
CLIPPER_ROUTES = frozenset(
    {
        ("GET", "/api/v2/health"),
        ("GET", "/api/v2/affiliate/links"),
        ("POST", "/api/v2/affiliate/clip"),
    }
)


def clipper_token(auth_token: str | None) -> str:
    """Limited token for the clipper extension.

    Derived one-way from the main token: it cannot be turned back into the main token,
    and rotating the main token revokes it.
    """
    if not auth_token:
        return ""
    digest = hmac.new(auth_token.encode("utf-8"), b"duzk-affiliate-clipper-v1", hashlib.sha256)
    return f"clip_{digest.hexdigest()}"


def is_loopback_host_header(host: str | None) -> bool:
    """Reject foreign Host names, which indicate DNS rebinding from a web page."""
    if not host:
        return True
    try:
        name = (urlparse(f"//{host.strip()}").hostname or "").lower()
    except ValueError:
        return False
    return name in ("localhost", "127.0.0.1", "::1")


class APIError(Exception):
    """Error raised by API callbacks to return a specific HTTP status code."""

    def __init__(self, message: str, status_code: int = HTTPStatus.BAD_REQUEST) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = int(status_code)


def find_free_port(host: str = DEFAULT_HOST) -> int:
    """Bind an ephemeral TCP socket and return an available port number."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind((host, 0))
        return int(sock.getsockname()[1])


def _normalize_path(raw_path: str) -> tuple[str, dict[str, str]]:
    parsed = urlparse(raw_path)
    path = parsed.path.rstrip("/") or "/"
    query: dict[str, str] = {}
    for key, values in parse_qs(parsed.query, keep_blank_values=True).items():
        if values:
            query[key] = values[-1]
    return path, query


def _exception_status(exc: Exception) -> int:
    if isinstance(exc, APIError):
        return exc.status_code
    if isinstance(exc, (KeyError, LookupError, FileNotFoundError)):
        return int(HTTPStatus.NOT_FOUND)
    if isinstance(exc, ValueError):
        return int(HTTPStatus.BAD_REQUEST)
    return int(HTTPStatus.INTERNAL_SERVER_ERROR)


class _ThreadingHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, server_address: tuple[str, int], api_server: LocalAPIServer) -> None:
        self.api_server = api_server
        super().__init__(server_address, _APIRequestHandler)


class _APIRequestHandler(BaseHTTPRequestHandler):
    server: _ThreadingHTTPServer
    protocol_version = "HTTP/1.1"

    def log_message(self, format: str, *args: Any) -> None:
        logger.debug("%s - %s", self.address_string(), format % args)

    def _send_cors_headers(self, origin: str | None) -> None:
        self.send_header("Vary", "Origin")
        if origin and is_allowed_origin(origin):
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Access-Control-Allow-Methods", "GET, POST, PATCH, DELETE, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization")

    def _send_json(
        self,
        status_code: int,
        payload: dict[str, Any],
        *,
        extra_headers: dict[str, str] | None = None,
    ) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        origin = self.headers.get("Origin")
        self.send_response(status_code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self._send_cors_headers(origin)
        self.send_header("Cache-Control", "no-store")
        if int(status_code) >= 400:
            # Drain small unread request bodies before closing so Windows Winsock doesn't reset the socket (WinError 10053).
            if not getattr(self, "_body_consumed", False):
                with suppress(Exception):
                    rem = int((self.headers.get("Content-Length") or "0").strip() or "0")
                    if 0 < rem <= 65_536:
                        self.rfile.read(rem)
                self._body_consumed = True
            self.send_header("Connection", "close")
            self.close_connection = True
        if extra_headers:
            for k, v in extra_headers.items():
                self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)
        with suppress(OSError):
            self.wfile.flush()

    def _read_raw_body(self) -> bytes:
        raw_length = (self.headers.get("Content-Length") or "0").strip() or "0"
        try:
            content_length = int(raw_length)
        except ValueError as exc:
            raise APIError("Invalid Content-Length header", HTTPStatus.BAD_REQUEST) from exc
        if content_length > MAX_BODY_BYTES:
            raise APIError("Request body too large", HTTPStatus.REQUEST_ENTITY_TOO_LARGE)
        self._body_consumed = True
        return self.rfile.read(content_length) if content_length > 0 else b""

    def _read_json_body(self) -> dict[str, Any]:
        raw_bytes = self._read_raw_body()
        if not raw_bytes or not raw_bytes.strip():
            return {}
        try:
            data = json.loads(raw_bytes.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise APIError(f"Invalid JSON body: {exc}", HTTPStatus.BAD_REQUEST) from exc

        if not isinstance(data, dict):
            raise APIError("JSON body must be an object", HTTPStatus.BAD_REQUEST)
        return data

    def do_OPTIONS(self) -> None:
        origin = self.headers.get("Origin")
        if origin and not is_allowed_origin(origin):
            self._send_json(HTTPStatus.FORBIDDEN, {"ok": False, "error": "Origin not allowed"})
            return
        self.send_response(HTTPStatus.NO_CONTENT)
        self._send_cors_headers(origin)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self) -> None:
        self._dispatch("GET")

    def do_POST(self) -> None:
        self._dispatch("POST")

    def do_PATCH(self) -> None:
        self._dispatch("PATCH")

    def do_DELETE(self) -> None:
        self._dispatch("DELETE")

    def _token_scope(self, api: LocalAPIServer) -> str | None:
        """Return "full", "clipper", or None when the Bearer token is not valid."""
        expected = api.auth_token
        if not expected:
            return "full"
        auth_header = (self.headers.get("Authorization") or "").strip()
        if not auth_header.startswith("Bearer "):
            return None
        provided = auth_header[len("Bearer "):].strip().encode("utf-8")
        if hmac.compare_digest(provided, expected.encode("utf-8")):
            return "full"
        if hmac.compare_digest(provided, clipper_token(expected).encode("utf-8")):
            return "clipper"
        return None

    def _dispatch(self, method: str) -> None:
        self._body_consumed = False
        if not is_loopback_host_header(self.headers.get("Host")):
            self._send_json(HTTPStatus.FORBIDDEN, {"ok": False, "error": "Host not allowed"})
            return

        origin = self.headers.get("Origin")
        if origin and not is_allowed_origin(origin):
            self._send_json(HTTPStatus.FORBIDDEN, {"ok": False, "error": "Origin not allowed"})
            return

        path, query = _normalize_path(self.path)
        api = self.server.api_server

        is_loopback_pair = path == "/api/v2/affiliate/pair" and method == "POST"
        scope = self._token_scope(api)
        if not is_loopback_pair:
            error = "" if scope else "Unauthorized: valid Bearer token required"
            if scope == "full" and api.auth_token and origin and _EXTENSION_ORIGIN_RE.fullmatch(origin.strip()):
                error = "Extension đang giữ token toàn quyền cũ. Hãy ghép đôi lại bằng mã PIN 6 số."
            if error:
                self._send_json(
                    HTTPStatus.UNAUTHORIZED,
                    {"ok": False, "error": error},
                    extra_headers={"WWW-Authenticate": "Bearer"},
                )
                return
            if scope == "clipper" and (method, path) not in CLIPPER_ROUTES:
                self._send_json(
                    HTTPStatus.FORBIDDEN,
                    {"ok": False, "error": "Forbidden: this token only allows the Affiliate Clipper"},
                )
                return

        try:
            if path == "/api/v2/affiliate/pair":
                if method != "POST":
                    self._method_not_allowed(method)
                    return
                if not _is_loopback_client(self.client_address):
                    self._send_json(
                        HTTPStatus.FORBIDDEN,
                        {"ok": False, "error": "Forbidden: loopback client required for pairing"},
                    )
                    return
                body = self._read_json_body()
                pin = str(body.get("pin") or body.get("code") or body.get("pair_code") or "").strip()
                res = api.pairing_store.consume(pin)
                if not res.get("ok"):
                    status_code = int(res.get("status_code") or HTTPStatus.UNAUTHORIZED)
                    err_payload = {k: v for k, v in res.items() if k != "status_code"}
                    extra_headers = (
                        {"Retry-After": str(res["retry_after"])}
                        if status_code == HTTPStatus.TOO_MANY_REQUESTS and res.get("retry_after")
                        else None
                    )
                    self._send_json(status_code, err_payload, extra_headers=extra_headers)
                    return
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "ok": True,
                        "hubUrl": api.base_url,
                        "extensionToken": clipper_token(api.auth_token),
                    },
                )
                return

            if path == "/api/v2/affiliate/pair-code":
                if method != "POST":
                    self._method_not_allowed(method)
                    return
                self._read_json_body()
                self._send_json(HTTPStatus.OK, api.pairing_store.generate())
                return
            if path == "/mcp":
                if api.on_mcp_request is None:
                    self._send_json(
                        HTTPStatus.NOT_IMPLEMENTED,
                        {"ok": False, "error": "on_mcp_request callback is not configured"},
                    )
                    return
                if method == "GET":
                    self._send_json(
                        HTTPStatus.OK,
                        {"ok": True, "transport": "streamable-http", "endpoint": "/mcp"},
                    )
                    return
                if method != "POST":
                    self._method_not_allowed(method)
                    return
                raw_bytes = self._read_raw_body()
                if not raw_bytes.strip():
                    raise APIError("Empty /mcp JSON-RPC request body", HTTPStatus.BAD_REQUEST)
                parsed = json.loads(raw_bytes.decode("utf-8"))
                if isinstance(parsed, list):
                    responses = []
                    for item in parsed:
                        if isinstance(item, dict):
                            resp = api.on_mcp_request(item)
                            if resp is not None:
                                responses.append(resp)
                    if not responses:
                        self.send_response(HTTPStatus.ACCEPTED)
                        self._send_cors_headers(origin)
                        self.send_header("Content-Length", "0")
                        self.end_headers()
                        return
                    out_bytes = json.dumps(responses, ensure_ascii=False).encode("utf-8")
                    self.send_response(HTTPStatus.OK)
                    self.send_header("Content-Type", "application/json; charset=utf-8")
                    self.send_header("Content-Length", str(len(out_bytes)))
                    self._send_cors_headers(origin)
                    self.end_headers()
                    self.wfile.write(out_bytes)
                    return
                if not isinstance(parsed, dict):
                    raise APIError("/mcp payload must be JSON-RPC object or array", HTTPStatus.BAD_REQUEST)
                resp = api.on_mcp_request(parsed)
                if resp is None:
                    self.send_response(HTTPStatus.ACCEPTED)
                    self._send_cors_headers(origin)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                self._send_json(HTTPStatus.OK, resp)
                return

            if path == "/api/v1/health":
                if method != "GET":
                    self._method_not_allowed(method)
                    return
                self._send_json(HTTPStatus.OK, {"ok": True, "version": API_VERSION})
                return

            if path == "/api/v2/health":
                if method != "GET":
                    self._method_not_allowed(method)
                    return
                details = (api.on_health_details() if api.on_health_details else {}) or {}
                if scope == "clipper":
                    details = {k: v for k, v in details.items() if k == "active_profiles"}
                self._send_json(HTTPStatus.OK, {"ok": True, "version": API_V2_VERSION, "v1_version": API_VERSION, **(details or {})})
                return

            if path == "/api/v2/schema":
                if method != "GET":
                    self._method_not_allowed(method)
                    return
                self._send_json(HTTPStatus.OK, build_api_schema(api.base_url))
                return

            if path in ("/api/v1/profiles", "/api/v2/profiles"):
                if method == "GET":
                    self._handle_list(api, query)
                    return
                if path == "/api/v2/profiles" and method == "POST":
                    self._invoke_dict_callback(
                        api.on_create_profile,
                        "on_create_profile",
                        args=(self._read_json_body(),),
                        success_status=HTTPStatus.CREATED,
                    )
                    return
                self._method_not_allowed(method)
                return

            if path == "/api/v2/profiles/scan-accounts":
                if method != "POST":
                    self._method_not_allowed(method)
                    return
                self._invoke_dict_callback(
                    api.on_scan_accounts,
                    "on_scan_accounts",
                    args=(self._read_json_body(),),
                )
                return

            if path == "/api/v2/profiles/sync-platforms":
                if method != "POST":
                    self._method_not_allowed(method)
                    return
                self._invoke_dict_callback(
                    api.on_sync_platforms,
                    "on_sync_platforms",
                    args=(self._read_json_body(),),
                )
                return

            if path == "/api/v2/profiles/diversify-fingerprints":
                if method != "POST":
                    self._method_not_allowed(method)
                    return
                self._invoke_dict_callback(
                    api.on_diversify_fingerprints,
                    "on_diversify_fingerprints",
                    args=(self._read_json_body(),),
                )
                return

            if path == "/api/v2/maintenance/clean-caches":
                if method != "POST":
                    self._method_not_allowed(method)
                    return
                self._invoke_dict_callback(
                    api.on_clean_caches,
                    "on_clean_caches",
                    args=(self._read_json_body(),),
                )
                return

            if path == "/api/v2/analytics/summary":
                if method != "GET":
                    self._method_not_allowed(method)
                    return
                self._invoke_dict_callback(api.on_analytics_summary, "on_analytics_summary")
                return

            if path == "/api/v2/analytics/history":
                if method != "GET":
                    self._method_not_allowed(method)
                    return
                self._invoke_dict_callback(api.on_analytics_history, "on_analytics_history", args=(query,))
                return

            if path == "/api/v2/campaigns":
                if method == "GET":
                    self._invoke_dict_callback(api.on_list_campaigns, "on_list_campaigns")
                    return
                if method == "POST":
                    self._invoke_dict_callback(
                        api.on_upsert_campaign,
                        "on_upsert_campaign",
                        args=(self._read_json_body(),),
                        success_status=HTTPStatus.CREATED,
                    )
                    return
                self._method_not_allowed(method)
                return

            if path == "/api/v2/warmup-schedule":
                if method == "GET":
                    self._invoke_dict_callback(api.on_get_warmup_schedule, "on_get_warmup_schedule")
                    return
                if method == "POST":
                    self._invoke_dict_callback(
                        api.on_update_warmup_schedule,
                        "on_update_warmup_schedule",
                        args=(self._read_json_body(),),
                    )
                    return
                self._method_not_allowed(method)
                return

            if path == "/api/v2/affiliate/clip":
                if method != "POST":
                    self._method_not_allowed(method)
                    return
                self._invoke_dict_callback(
                    api.on_affiliate_clip,
                    "on_affiliate_clip",
                    args=(self._read_json_body(),),
                    success_status=HTTPStatus.CREATED,
                )
                return

            if path == "/api/v2/affiliate/links":
                if method == "GET":
                    self._handle_list_collection(
                        api.on_list_affiliate_links,
                        "on_list_affiliate_links",
                        list_key="links",
                        query=query,
                    )
                    return
                if method == "POST":
                    self._invoke_dict_callback(
                        api.on_upsert_affiliate_link,
                        "on_upsert_affiliate_link",
                        args=(self._read_json_body(),),
                        success_status=HTTPStatus.CREATED,
                    )
                    return
                self._method_not_allowed(method)
                return

            if path == "/api/v2/contents":
                if method == "GET":
                    self._handle_list_collection(
                        api.on_list_contents,
                        "on_list_contents",
                        list_key="contents",
                        query=query,
                    )
                    return
                if method == "POST":
                    self._invoke_dict_callback(
                        api.on_upsert_content,
                        "on_upsert_content",
                        args=(self._read_json_body(),),
                        success_status=HTTPStatus.CREATED,
                    )
                    return
                self._method_not_allowed(method)
                return

            if path == "/api/v2/analytics/collect":
                if method != "POST":
                    self._method_not_allowed(method)
                    return
                self._invoke_dict_callback(
                    api.on_analytics_collect,
                    "on_analytics_collect",
                    args=(self._read_json_body(),),
                )
                return

            if path == "/api/v2/analytics/insights":
                if method != "GET":
                    self._method_not_allowed(method)
                    return
                if api.on_analytics_insights is None:
                    self._send_json(
                        HTTPStatus.NOT_IMPLEMENTED,
                        {"ok": False, "error": "on_analytics_insights callback is not configured"},
                    )
                    return
                res = _call_optional_args(api.on_analytics_insights, query)
                self._send_callback_dict_result(res, "on_analytics_insights")
                return

            if path == "/api/v2/cookie-robot/run":
                if method != "POST":
                    self._method_not_allowed(method)
                    return
                self._invoke_dict_callback(
                    api.on_run_cookie_robot,
                    "on_run_cookie_robot",
                    args=(self._read_json_body(),),
                )
                return

            if path == "/api/v2/schedules":
                if method == "GET":
                    self._handle_list_collection(
                        api.on_list_schedules,
                        "on_list_schedules",
                        list_key="schedules",
                        query=query,
                    )
                    return
                if method == "POST":
                    self._invoke_dict_callback(
                        api.on_upsert_schedule,
                        "on_upsert_schedule",
                        args=(self._read_json_body(),),
                        success_status=HTTPStatus.CREATED,
                    )
                    return
                self._method_not_allowed(method)
                return

            if path == "/api/v2/proxies":
                if method == "GET":
                    self._handle_list_proxies(api)
                    return
                if method == "POST":
                    self._invoke_dict_callback(
                        api.on_create_proxy,
                        "on_create_proxy",
                        args=(self._read_json_body(),),
                        success_status=HTTPStatus.CREATED,
                    )
                    return
                self._method_not_allowed(method)
                return

            parts = path.split("/")
            # Expected: ["", "api", "v2", "campaigns", "<id>", "plan"|"run"]
            if len(parts) == 6 and parts[1] == "api" and parts[2] == "v2" and parts[3] == "campaigns":
                campaign_id = unquote(parts[4])
                c_action = parts[5]
                if not campaign_id:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "Missing campaign_id"})
                    return
                if c_action == "plan":
                    if method != "GET":
                        self._method_not_allowed(method)
                        return
                    if api.on_plan_campaign is None:
                        self._send_json(
                            HTTPStatus.NOT_IMPLEMENTED,
                            {"ok": False, "error": "on_plan_campaign callback is not configured"},
                        )
                        return
                    res = _call_optional_args(api.on_plan_campaign, campaign_id, query)
                    self._send_callback_dict_result(res, "on_plan_campaign", none_status=HTTPStatus.NOT_FOUND, none_error=f"Campaign '{campaign_id}' not found")
                    return
                if c_action == "run":
                    if method != "POST":
                        self._method_not_allowed(method)
                        return
                    self._invoke_dict_callback(
                        api.on_run_campaign,
                        "on_run_campaign",
                        args=(campaign_id, self._read_json_body()),
                    )
                    return

            # Expected: ["", "api", "v2", "schedules", "<id>"]
            if len(parts) == 5 and parts[1] == "api" and parts[2] == "v2" and parts[3] == "schedules":
                schedule_id = unquote(parts[4])
                if not schedule_id:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "Missing schedule_id"})
                    return
                if method != "DELETE":
                    self._method_not_allowed(method)
                    return
                if api.on_delete_schedule is None:
                    self._send_json(
                        HTTPStatus.NOT_IMPLEMENTED,
                        {"ok": False, "error": "on_delete_schedule callback is not configured"},
                    )
                    return
                res = api.on_delete_schedule(schedule_id)
                if isinstance(res, bool):
                    if not res:
                        self._send_json(
                            HTTPStatus.NOT_FOUND,
                            {"ok": False, "schedule_id": schedule_id, "error": f"Schedule '{schedule_id}' not found"},
                        )
                        return
                    self._send_json(HTTPStatus.OK, {"ok": True, "schedule_id": schedule_id, "removed": True})
                    return
                self._send_callback_dict_result(res, "on_delete_schedule")
                return

            # Expected: ["", "api", "v2", "schedules", "<id>", "run"]
            if len(parts) == 6 and parts[1] == "api" and parts[2] == "v2" and parts[3] == "schedules" and parts[5] == "run":
                schedule_id = unquote(parts[4])
                if not schedule_id:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "Missing schedule_id"})
                    return
                if method != "POST":
                    self._method_not_allowed(method)
                    return
                if api.on_run_schedule is None:
                    self._send_json(
                        HTTPStatus.NOT_IMPLEMENTED,
                        {"ok": False, "error": "on_run_schedule callback is not configured"},
                    )
                    return
                body = self._read_json_body()
                res = _call_optional_args(api.on_run_schedule, schedule_id, body)
                self._send_callback_dict_result(res, "on_run_schedule", none_status=HTTPStatus.NOT_FOUND, none_error=f"Schedule '{schedule_id}' not found")
                return

            # Expected: ["", "api", "v2", "proxies", "<id>", "test"]
            if len(parts) == 6 and parts[1] == "api" and parts[2] == "v2" and parts[3] == "proxies" and parts[5] == "test":
                proxy_id = unquote(parts[4])
                if not proxy_id:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "Missing proxy_id"})
                    return
                if method != "POST":
                    self._method_not_allowed(method)
                    return
                self._read_json_body()
                self._invoke_dict_callback(
                    api.on_test_proxy,
                    "on_test_proxy",
                    args=(proxy_id,),
                )
                return

            # Expected: ["", "api", "v2", "profiles", "<id>"]
            if len(parts) == 5 and parts[1] == "api" and parts[2] == "v2" and parts[3] == "profiles":
                profile_id = unquote(parts[4])
                if not profile_id:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "Missing profile_id"})
                    return
                if method == "GET":
                    self._invoke_dict_callback(
                        api.on_get_profile,
                        "on_get_profile",
                        args=(profile_id,),
                        profile_id=profile_id,
                        none_status=HTTPStatus.NOT_FOUND,
                        none_error=f"Profile '{profile_id}' not found",
                    )
                    return
                if method == "PATCH":
                    self._invoke_dict_callback(
                        api.on_update_profile,
                        "on_update_profile",
                        args=(profile_id, self._read_json_body()),
                        profile_id=profile_id,
                    )
                    return
                if method == "DELETE":
                    perm = (query.get("permanent") or "").strip().lower() in ("1", "true", "yes")
                    self._invoke_dict_callback(
                        api.on_delete_profile,
                        "on_delete_profile",
                        args=(profile_id, perm),
                        profile_id=profile_id,
                    )
                    return
                self._method_not_allowed(method)
                return

            # Expected: ["", "api", "v1"|"v2", "profiles", "<id>", "<action>"]
            if len(parts) == 6 and parts[1] == "api" and parts[2] in ("v1", "v2") and parts[3] == "profiles":
                profile_id = unquote(parts[4])
                action = parts[5]
                if not profile_id:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "Missing profile_id"})
                    return

                if action == "start":
                    if method != "POST":
                        self._method_not_allowed(method)
                        return
                    self._handle_start(api, profile_id, query)
                    return

                if action == "stop":
                    if method != "POST":
                        self._method_not_allowed(method)
                        return
                    self._read_json_body()
                    self._handle_stop(api, profile_id)
                    return

                if action == "status":
                    if method != "GET":
                        self._method_not_allowed(method)
                        return
                    self._handle_status(api, profile_id)
                    return

                if action == "workflow":
                    if method != "POST":
                        self._method_not_allowed(method)
                        return
                    self._handle_workflow(api, profile_id)
                    return

                if action == "workflow-sync":
                    if method != "POST":
                        self._method_not_allowed(method)
                        return
                    self._invoke_dict_callback(
                        api.on_workflow_sync,
                        "on_workflow_sync",
                        args=(profile_id, self._read_json_body()),
                        profile_id=profile_id,
                    )
                    return

                if action == "clone":
                    if method != "POST":
                        self._method_not_allowed(method)
                        return
                    self._read_json_body()
                    self._invoke_dict_callback(
                        api.on_clone_profile,
                        "on_clone_profile",
                        args=(profile_id,),
                        profile_id=profile_id,
                        success_status=HTTPStatus.CREATED,
                    )
                    return

                if action == "otp":
                    if method != "GET":
                        self._method_not_allowed(method)
                        return
                    self._invoke_dict_callback(
                        api.on_get_otp,
                        "on_get_otp",
                        args=(profile_id,),
                        profile_id=profile_id,
                    )
                    return

                if action == "cookies":
                    if method == "GET":
                        self._handle_export_cookies(api, profile_id)
                        return
                    if method == "POST":
                        self._handle_import_cookies(api, profile_id)
                        return
                    self._method_not_allowed(method)
                    return

                if parts[2] == "v2" and action == "publish":
                    if method != "POST":
                        self._method_not_allowed(method)
                        return
                    self._invoke_dict_callback(
                        api.on_publish_profile,
                        "on_publish_profile",
                        args=(profile_id, self._read_json_body()),
                        profile_id=profile_id,
                    )
                    return

                if parts[2] == "v2" and action == "health":
                    if method != "POST":
                        self._method_not_allowed(method)
                        return
                    if api.on_check_health is None:
                        self._send_json(
                            HTTPStatus.NOT_IMPLEMENTED,
                            {"ok": False, "profile_id": profile_id, "error": "on_check_health callback is not configured"},
                        )
                        return
                    body = self._read_json_body()
                    res = _call_optional_args(api.on_check_health, profile_id, body)
                    self._send_callback_dict_result(res, "on_check_health", profile_id=profile_id)
                    return

            self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": f"Not found: {path}"})
        except Exception as exc:
            status = _exception_status(exc)
            message = exc.message if isinstance(exc, APIError) else (str(exc) or exc.__class__.__name__)
            self._send_json(status, {"ok": False, "error": message})

    def _method_not_allowed(self, method: str) -> None:
        self._send_json(HTTPStatus.METHOD_NOT_ALLOWED, {"ok": False, "error": f"Method {method} not allowed"})

    def _invoke_dict_callback(
        self,
        callback: Callable[..., Any] | None,
        callback_name: str,
        *,
        args: tuple[Any, ...] = (),
        profile_id: str | None = None,
        success_status: int = HTTPStatus.OK,
        none_status: int | None = None,
        none_error: str | None = None,
    ) -> None:
        if callback is None:
            body: dict[str, Any] = {"ok": False, "error": f"{callback_name} callback is not configured"}
            if profile_id is not None:
                body["profile_id"] = profile_id
            self._send_json(HTTPStatus.NOT_IMPLEMENTED, body)
            return
        result = callback(*args)
        self._send_callback_dict_result(
            result,
            callback_name,
            profile_id=profile_id,
            success_status=success_status,
            none_status=none_status,
            none_error=none_error,
        )

    def _send_callback_dict_result(
        self,
        result: Any,
        callback_name: str,
        *,
        profile_id: str | None = None,
        success_status: int = HTTPStatus.OK,
        none_status: int | None = None,
        none_error: str | None = None,
    ) -> None:
        if result is None and none_status is not None:
            body: dict[str, Any] = {"ok": False, "error": none_error or "Not found"}
            if profile_id is not None:
                body["profile_id"] = profile_id
            self._send_json(none_status, body)
            return
        if not isinstance(result, dict):
            body = {"ok": False, "error": f"Invalid response from {callback_name}"}
            if profile_id is not None:
                body["profile_id"] = profile_id
            self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, body)
            return
        payload = dict(result)
        status_code = payload.pop("status_code", None)
        if payload.get("ok") is False:
            err_body = ({**({"profile_id": profile_id} if profile_id else {}), **payload})
            self._send_json(int(status_code or HTTPStatus.BAD_REQUEST), err_body)
            return
        payload.setdefault("ok", True)
        if profile_id is not None:
            payload.setdefault("profile_id", profile_id)
        self._send_json(int(status_code or success_status), payload)

    def _handle_list_collection(
        self,
        callback: Callable[..., Any] | None,
        callback_name: str,
        *,
        list_key: str,
        query: dict[str, str],
    ) -> None:
        if callback is None:
            self._send_json(
                HTTPStatus.NOT_IMPLEMENTED,
                {"ok": False, "error": f"{callback_name} callback is not configured"},
            )
            return
        result = _call_optional_args(callback, query)
        if isinstance(result, dict):
            payload = dict(result)
            payload.setdefault("ok", True)
            items = payload.get(list_key)
            if isinstance(items, list):
                payload.setdefault("count", len(items))
            status = int(payload.pop("status_code", HTTPStatus.OK if payload.get("ok") else HTTPStatus.BAD_REQUEST))
            self._send_json(status, payload)
            return
        items_list = list(result or [])
        self._send_json(HTTPStatus.OK, {"ok": True, list_key: items_list, "count": len(items_list)})

    def _handle_list_proxies(self, api: LocalAPIServer) -> None:
        if api.on_list_proxies is None:
            self._send_json(
                HTTPStatus.NOT_IMPLEMENTED,
                {"ok": False, "error": "on_list_proxies callback is not configured"},
            )
            return
        result = api.on_list_proxies()
        if isinstance(result, dict):
            payload = dict(result)
            payload.setdefault("ok", True)
            payload.setdefault("proxies", [])
            status = int(payload.pop("status_code", HTTPStatus.OK if payload.get("ok") else HTTPStatus.BAD_REQUEST))
            self._send_json(status, payload)
            return
        proxies_list = list(result or [])
        self._send_json(HTTPStatus.OK, {"ok": True, "proxies": proxies_list, "count": len(proxies_list)})

    def _handle_list(self, api: LocalAPIServer, query: dict[str, str] | None = None) -> None:
        if api.on_list is None:
            self._send_json(HTTPStatus.OK, {"ok": True, "profiles": []})
            return

        qmap = query or {}
        result = api.on_list()
        if isinstance(result, dict):
            payload = dict(result)
            payload.setdefault("ok", True)
            raw_profiles = list(payload.get("profiles") or [])
            payload["profiles"] = _filter_profile_items(raw_profiles, qmap) if qmap else raw_profiles
            status = int(payload.pop("status_code", HTTPStatus.OK if payload.get("ok") else HTTPStatus.BAD_REQUEST))
            self._send_json(status, payload)
            return

        raw_profiles = list(result or [])
        filtered = _filter_profile_items(raw_profiles, qmap) if qmap else raw_profiles
        self._send_json(HTTPStatus.OK, {"ok": True, "profiles": filtered})

    def _handle_start(self, api: LocalAPIServer, profile_id: str, query: dict[str, str]) -> None:
        if api.on_start is None:
            self._send_json(
                HTTPStatus.NOT_IMPLEMENTED,
                {"ok": False, "profile_id": profile_id, "error": "on_start callback is not configured"},
            )
            return

        options: dict[str, Any] = dict(query)
        options.update(self._read_json_body())

        result = api.on_start(profile_id, options)
        if not isinstance(result, dict):
            self._send_json(
                HTTPStatus.INTERNAL_SERVER_ERROR,
                {"ok": False, "profile_id": profile_id, "error": "Invalid response from on_start"},
            )
            return

        payload = dict(result)
        status_code = payload.pop("status_code", None)
        if payload.get("ok") is False:
            self._send_json(int(status_code or HTTPStatus.BAD_REQUEST), {"profile_id": profile_id, **payload})
            return

        debug_port = payload.get("debug_port")
        debug_address = payload.get("debug_address")
        if debug_address is None and debug_port is not None:
            addr_host = DEFAULT_HOST if api.host in ("0.0.0.0", "") else api.host
            debug_address = f"{addr_host}:{debug_port}"

        response = {
            **payload,
            "ok": True,
            "profile_id": payload.get("profile_id", profile_id),
            "debug_port": debug_port,
            "debug_address": debug_address,
            "ws_endpoint": payload.get("ws_endpoint"),
        }
        self._send_json(int(status_code or HTTPStatus.OK), response)

    def _handle_stop(self, api: LocalAPIServer, profile_id: str) -> None:
        if api.on_stop is None:
            self._send_json(
                HTTPStatus.NOT_IMPLEMENTED,
                {"ok": False, "profile_id": profile_id, "error": "on_stop callback is not configured"},
            )
            return

        result = api.on_stop(profile_id)
        if isinstance(result, dict):
            payload = dict(result)
            status_code = payload.pop("status_code", None)
            if payload.get("ok") is False:
                self._send_json(int(status_code or HTTPStatus.BAD_REQUEST), {"profile_id": profile_id, **payload})
                return
            payload.setdefault("ok", True)
            payload.setdefault("profile_id", profile_id)
            self._send_json(int(status_code or HTTPStatus.OK), payload)
            return

        if result is False:
            self._send_json(
                HTTPStatus.NOT_FOUND,
                {"ok": False, "profile_id": profile_id, "error": f"Profile '{profile_id}' not running or not found"},
            )
            return

        self._send_json(HTTPStatus.OK, {"ok": True, "profile_id": profile_id})

    def _handle_status(self, api: LocalAPIServer, profile_id: str) -> None:
        if api.on_status is None:
            self._send_json(
                HTTPStatus.NOT_IMPLEMENTED,
                {"ok": False, "profile_id": profile_id, "error": "on_status callback is not configured"},
            )
            return

        result = api.on_status(profile_id)
        if result is None:
            self._send_json(
                HTTPStatus.NOT_FOUND,
                {"ok": False, "profile_id": profile_id, "error": f"Profile '{profile_id}' not found"},
            )
            return

        if not isinstance(result, dict):
            self._send_json(
                HTTPStatus.INTERNAL_SERVER_ERROR,
                {"ok": False, "profile_id": profile_id, "error": "Invalid response from on_status"},
            )
            return

        payload = dict(result)
        status_code = payload.pop("status_code", None)
        if payload.get("ok") is False:
            self._send_json(int(status_code or HTTPStatus.NOT_FOUND), {"profile_id": profile_id, **payload})
            return

        payload.setdefault("ok", True)
        payload.setdefault("profile_id", profile_id)
        self._send_json(int(status_code or HTTPStatus.OK), payload)

    def _handle_workflow(self, api: LocalAPIServer, profile_id: str) -> None:
        if api.on_workflow is None:
            self._send_json(
                HTTPStatus.NOT_IMPLEMENTED,
                {"ok": False, "profile_id": profile_id, "error": "on_workflow callback is not configured"},
            )
            return

        body = self._read_json_body()
        result = api.on_workflow(profile_id, body)
        if not isinstance(result, dict):
            self._send_json(
                HTTPStatus.INTERNAL_SERVER_ERROR,
                {"ok": False, "profile_id": profile_id, "error": "Invalid response from on_workflow"},
            )
            return

        payload = dict(result)
        status_code = payload.pop("status_code", None)
        if payload.get("ok") is False:
            self._send_json(int(status_code or HTTPStatus.BAD_REQUEST), {"profile_id": profile_id, **payload})
            return

        payload.setdefault("ok", True)
        payload.setdefault("profile_id", profile_id)
        self._send_json(int(status_code or HTTPStatus.OK), payload)

    def _handle_export_cookies(self, api: LocalAPIServer, profile_id: str) -> None:
        if api.on_export_cookies is None:
            self._send_json(
                HTTPStatus.NOT_IMPLEMENTED,
                {"ok": False, "profile_id": profile_id, "error": "on_export_cookies callback is not configured"},
            )
            return

        result = api.on_export_cookies(profile_id)
        if isinstance(result, dict):
            payload = dict(result)
            status_code = payload.pop("status_code", None)
            if payload.get("ok") is False:
                self._send_json(int(status_code or HTTPStatus.BAD_REQUEST), {"profile_id": profile_id, **payload})
                return
            payload.setdefault("ok", True)
            payload.setdefault("profile_id", profile_id)
            cookies = payload.get("cookies", [])
            payload.setdefault("count", len(cookies) if isinstance(cookies, list) else 0)
            self._send_json(int(status_code or HTTPStatus.OK), payload)
            return

        cookies_list = list(result or [])
        self._send_json(
            HTTPStatus.OK,
            {"ok": True, "profile_id": profile_id, "cookies": cookies_list, "count": len(cookies_list)},
        )

    def _handle_import_cookies(self, api: LocalAPIServer, profile_id: str) -> None:
        if api.on_import_cookies is None:
            self._send_json(
                HTTPStatus.NOT_IMPLEMENTED,
                {"ok": False, "profile_id": profile_id, "error": "on_import_cookies callback is not configured"},
            )
            return

        body = self._read_json_body()
        result = api.on_import_cookies(profile_id, body)
        if not isinstance(result, dict):
            self._send_json(
                HTTPStatus.INTERNAL_SERVER_ERROR,
                {"ok": False, "profile_id": profile_id, "error": "Invalid response from on_import_cookies"},
            )
            return

        payload = dict(result)
        status_code = payload.pop("status_code", None)
        if payload.get("ok") is False:
            self._send_json(int(status_code or HTTPStatus.BAD_REQUEST), {"profile_id": profile_id, **payload})
            return

        payload.setdefault("ok", True)
        payload.setdefault("profile_id", profile_id)
        self._send_json(int(status_code or HTTPStatus.OK), payload)


class LocalAPIServer:
    """Lightweight Local REST API server for controlling DuzkBrowser profiles."""

    def __init__(
        self,
        host: str = DEFAULT_HOST,
        port: int = DEFAULT_PORT,
        on_list: ListCallback | None = None,
        on_start: StartCallback | None = None,
        on_stop: StopCallback | None = None,
        on_status: StatusCallback | None = None,
        on_workflow: WorkflowCallback | None = None,
        on_export_cookies: ExportCookiesCallback | None = None,
        on_import_cookies: ImportCookiesCallback | None = None,
        on_get_profile: GetProfileCallback | None = None,
        on_create_profile: CreateProfileCallback | None = None,
        on_update_profile: UpdateProfileCallback | None = None,
        on_delete_profile: DeleteProfileCallback | None = None,
        on_clone_profile: CloneProfileCallback | None = None,
        on_scan_accounts: ScanAccountsCallback | None = None,
        on_get_otp: GetOtpCallback | None = None,
        on_list_proxies: ListProxiesCallback | None = None,
        on_create_proxy: CreateProxyCallback | None = None,
        on_test_proxy: TestProxyCallback | None = None,
        on_workflow_sync: WorkflowCallback | None = None,
        on_health_details: HealthDetailsCallback | None = None,
        on_sync_platforms: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
        on_diversify_fingerprints: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
        on_clean_caches: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
        on_analytics_summary: Callable[[], dict[str, Any]] | None = None,
        on_analytics_history: Callable[[dict[str, str]], dict[str, Any]] | None = None,
        on_list_campaigns: Callable[[], dict[str, Any]] | None = None,
        on_upsert_campaign: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
        on_get_warmup_schedule: Callable[[], dict[str, Any]] | None = None,
        on_update_warmup_schedule: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
        on_affiliate_clip: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
        on_list_affiliate_links: Callable[..., Any] | None = None,
        on_upsert_affiliate_link: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
        on_list_contents: Callable[..., Any] | None = None,
        on_upsert_content: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
        on_analytics_collect: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
        on_analytics_insights: Callable[..., dict[str, Any]] | None = None,
        on_plan_campaign: Callable[..., dict[str, Any]] | None = None,
        on_run_campaign: Callable[[str, dict[str, Any]], dict[str, Any]] | None = None,
        on_run_cookie_robot: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
        on_list_schedules: Callable[..., Any] | None = None,
        on_upsert_schedule: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
        on_delete_schedule: Callable[[str], dict[str, Any] | bool] | None = None,
        on_run_schedule: Callable[..., dict[str, Any]] | None = None,
        on_publish_profile: Callable[[str, dict[str, Any]], dict[str, Any]] | None = None,
        on_check_health: Callable[..., dict[str, Any]] | None = None,
        on_mcp_request: Callable[[dict[str, Any]], dict[str, Any] | None] | None = None,
        pairing_store: PairingCodeStore | None = None,
        auth_token: str | None = None,
    ) -> None:
        self._host = host
        self._configured_port = int(port)
        self._bound_port: int | None = None
        self.on_list = on_list
        self.on_start = on_start
        self.on_stop = on_stop
        self.on_status = on_status
        self.on_workflow = on_workflow
        self.on_export_cookies = on_export_cookies
        self.on_import_cookies = on_import_cookies
        self.on_get_profile = on_get_profile
        self.on_create_profile = on_create_profile
        self.on_update_profile = on_update_profile
        self.on_delete_profile = on_delete_profile
        self.on_clone_profile = on_clone_profile
        self.on_scan_accounts = on_scan_accounts
        self.on_get_otp = on_get_otp
        self.on_list_proxies = on_list_proxies
        self.on_create_proxy = on_create_proxy
        self.on_test_proxy = on_test_proxy
        self.on_workflow_sync = on_workflow_sync
        self.on_health_details = on_health_details
        self.on_sync_platforms = on_sync_platforms
        self.on_diversify_fingerprints = on_diversify_fingerprints
        self.on_clean_caches = on_clean_caches
        self.on_analytics_summary = on_analytics_summary
        self.on_analytics_history = on_analytics_history
        self.on_list_campaigns = on_list_campaigns
        self.on_upsert_campaign = on_upsert_campaign
        self.on_get_warmup_schedule = on_get_warmup_schedule
        self.on_update_warmup_schedule = on_update_warmup_schedule
        self.on_affiliate_clip = on_affiliate_clip
        self.on_list_affiliate_links = on_list_affiliate_links
        self.on_upsert_affiliate_link = on_upsert_affiliate_link
        self.on_list_contents = on_list_contents
        self.on_upsert_content = on_upsert_content
        self.on_analytics_collect = on_analytics_collect
        self.on_analytics_insights = on_analytics_insights
        self.on_plan_campaign = on_plan_campaign
        self.on_run_campaign = on_run_campaign
        self.on_run_cookie_robot = on_run_cookie_robot
        self.on_list_schedules = on_list_schedules
        self.on_upsert_schedule = on_upsert_schedule
        self.on_delete_schedule = on_delete_schedule
        self.on_run_schedule = on_run_schedule
        self.on_publish_profile = on_publish_profile
        self.on_check_health = on_check_health
        self.on_mcp_request = on_mcp_request
        self.pairing_store = pairing_store or PairingCodeStore()
        self._auth_token = auth_token.strip() if isinstance(auth_token, str) and auth_token.strip() else None

        self._lock = threading.Lock()
        self._httpd: _ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    @property
    def auth_token(self) -> str | None:
        with self._lock:
            return self._auth_token

    def set_auth_token(self, token: str | None) -> None:
        with self._lock:
            self._auth_token = token.strip() if isinstance(token, str) and token.strip() else None

    @property
    def host(self) -> str:
        return self._host

    @property
    def port(self) -> int:
        if self._bound_port is not None:
            return self._bound_port
        return self._configured_port

    @property
    def base_url(self) -> str:
        addr_host = DEFAULT_HOST if self._host in ("0.0.0.0", "") else self._host
        return f"http://{addr_host}:{self.port}"

    def is_running(self) -> bool:
        with self._lock:
            return self._httpd is not None and self._thread is not None and self._thread.is_alive()

    def start(self) -> int:
        """Start the HTTP server in a background daemon thread and return the bound port."""
        with self._lock:
            if self._httpd is not None and self._thread is not None and self._thread.is_alive():
                return self.port

            httpd = _ThreadingHTTPServer((self._host, self._configured_port), self)
            self._bound_port = int(httpd.server_address[1])
            thread = threading.Thread(
                target=httpd.serve_forever,
                name=f"LocalAPIServer-{self._host}:{self._bound_port}",
                daemon=True,
            )
            self._httpd = httpd
            self._thread = thread
            thread.start()
            return self._bound_port

    def stop(self, timeout: float = 5.0) -> None:
        """Stop the HTTP server and wait for the background thread to exit."""
        with self._lock:
            httpd = self._httpd
            thread = self._thread
            self._httpd = None
            self._thread = None
            self._bound_port = None

        if httpd is not None:
            httpd.shutdown()
            httpd.server_close()
        if thread is not None and thread.is_alive():
            thread.join(timeout=timeout)
