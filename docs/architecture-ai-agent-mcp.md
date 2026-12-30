# Architecture & Design: AI-Agent-First DuzkBrowser (MCP Server + REST API v2)

## 1. Understanding Summary
- **Goal**: Optimize DuzkBrowser for seamless discovery, control, data extraction, and automation by AI Agents (Antigravity, Claude, Cursor, n8n, Python agents).
- **Primary Interface**: Standard **MCP (Model Context Protocol)** `stdio` JSON-RPC 2.0 server (`duzk_mcp_server.py`, also launchable via `DuzkBrowserManager.exe --mcp`).
- **Connection Model (Hybrid)**:
  - Automatically detects a running GUI `LocalAPIServer` on `127.0.0.1:19995` (bypassing system HTTP proxies via explicit empty `ProxyHandler({})`) and authenticates with the local Bearer token from `data/api_config.json` to share live running browser workers.
  - When the GUI is closed, transparently falls back to standalone in-process execution directly on `manager_core` stores and `duzk_engine` browser processes.
- **Permission Scope**: Full access as requested by user (profile CRUD, clone, delete to trash / permanent purge, proxy management, decrypted vault/2FA OTP retrieval, cookies, CDP automation, content/affiliate stores).

## 2. Assumptions
- Python environment `D:\VIBECODE\DuzkBrowser\.venv\Scripts\python.exe` includes `playwright` and `cryptography` (the engine is the in-repo `duzk_engine`), and does **not** include `mcp` or `pydantic`.
- System environments may configure global HTTP proxy variables that intercept `urllib.request` even on `127.0.0.1`; all local loopback API clients must bypass system proxies.
- AI Agents prefer compact, token-efficient DOM snapshots (text, links, interactive elements) and structured JSON from `eval_js`, plus optional base64 PNG screenshots, rather than raw multi-megabyte HTML.
- PyInstaller bundles `DuzkBrowserManager.exe` with `--mcp` mode bypassing `AppInstanceLock` and Tkinter initialization so compiled Windows users can point any MCP client directly at the `.exe`.

## 3. Decision Log

| # | Decision | Alternatives Considered | Rationale |
|---|----------|-------------------------|-----------|
| D1 | Zero-dependency pure Python JSON-RPC 2.0 MCP server (`stdio`) supporting newline-delimited JSON and `Content-Length` fallback | Install external `mcp` / `fastmcp` PyPI package | Avoids runtime dependency drift (`mcp`/`pydantic` absent in `.venv`), keeps EXE lean, 100% control over schemas & tool dispatch |
| D2 | Hybrid backend (`LocalAPIServer` when GUI open; standalone stores/CDP when GUI closed) | GUI-API-only or Standalone-only | Prevents `AppInstanceLock` conflict and live state drift when GUI is open, while still working 24/7 headless when GUI is shut |
| D3 | Direct CDP connection (`playwright.sync_api.connect_over_cdp`) for page snapshot, JS eval, interaction, and screenshots | Tunnel DOM/Playwright commands through Tkinter UI thread | Eliminates UI freezes, avoids blocking main event loop, allows synchronous rich extraction & base64 screenshot responses |
| D4 | Extend `api_server.py` (`GET/POST/PATCH/DELETE`) with `/api/v2/*` endpoints + `/api/v2/schema` alongside existing `/api/v1/*` | Replace `/api/v1/*` routes directly | Preserves 100% backward compatibility for existing tests & integrations while enabling full Hybrid parity |
| D5 | Default `delete_profile` to `Trash` (`move_profile_to_trash`) unless `permanent=True` is explicitly set | Hard-delete directory immediately | Supports user's full-access requirement while protecting against accidental irrecoverable data loss by an LLM |

## 4. Component Design

### A. `duzk_mcp_server.py` (New Module)
- **Transport**: `McpStdioServer` reading UTF-8 lines (or `Content-Length` framed packets) from `sys.stdin.buffer` and writing single-line JSON-RPC responses strictly to `sys.stdout.buffer` (logs go only to `sys.stderr`).
- **Protocol Methods**: `initialize` (`2024-11-05`), `notifications/initialized`, `ping`, `tools/list`, `tools/call`, `resources/list`, `resources/read`, `prompts/list`, `prompts/get`.
- **Hybrid Client (`HybridBackend`)**:
  - Probes `GET http://127.0.0.1:<port>/api/v1/health` with `ProxyHandler({})` and Bearer token from `core.load_api_config()`.
  - Routes metadata/lifecycle ops through Local API `/api/v1/*` & `/api/v2/*` when GUI is active; otherwise executes directly via `core.ProfileStore`, `core.ProxyStore`, `StandaloneBrowserManager` (spawning DuzkBrowser binary with `--remote-debugging-port` and tracking processes).
- **Direct CDP Bridge (`CdpPageController`)**:
  - Connects to `http://127.0.0.1:<debug_port>` (or `ws_endpoint`) using Playwright, locates the active page (by `tab_index`), never closes the underlying browser process on disconnect, and provides:
    - `snapshot`: structured text, links (`href`, `text`), and interactive controls (`tag`, `role`, `text`, `placeholder`, suggested CSS/aria selector).
    - `eval_js`: executes arbitrary JS expression/function and returns JSON-serializable value.
    - `interact`: `click`, `type`, `press`, `hover`, `select`, `scroll`, `wait_for_selector` (with optional `humanize`).
    - `screenshot`: writes PNG under `data/screenshots/` and returns MCP image content + file path.
    - `tabs`: list / open / focus / close tabs.
- **Tool Catalog (22 cohesive tools)**:
  - Discovery: `health_check`, `find_profiles`, `get_profile_detail`, `scan_accounts`
  - Profile/Proxy CRUD & Auth: `create_profile`, `update_profile`, `clone_profile`, `delete_profile`, `list_proxies`, `create_proxy`, `test_proxy`, `get_2fa_otp`
  - Session & Cookies: `start_profile`, `stop_profile`, `get_cookies`, `set_cookies`
  - Browser Control & Data Extraction: `browser_navigate`, `browser_snapshot`, `browser_interact`, `browser_eval_js`, `browser_screenshot`, `browser_tabs`, `run_workflow`
  - Content & Warm-up: `list_warmup_presets`, `content_library`, `affiliate_links`

### B. `api_server.py` & `app.py` (REST API v2 + UI Hub + `--mcp` CLI)
- **`api_server.py`**:
  - Add `do_PATCH`, `do_DELETE` and include `PATCH, DELETE` in CORS headers.
  - Extend `LocalAPIServer` callbacks for `on_get_profile`, `on_create_profile`, `on_update_profile`, `on_delete_profile`, `on_clone_profile`, `on_scan_accounts`, `on_get_otp`, `on_list_proxies`, `on_create_proxy`, `on_test_proxy`, `on_workflow_sync`.
  - Enrich `/api/v1/profiles` with optional query filters (`q`, `platform`, `group`, `status`, `account`) and return `tags`, `account_status`, `detected_summary`, `detected_accounts`, `proxy_id`.
  - Expose `/api/v2/*` endpoints + `GET /api/v2/schema` (self-describing JSON manifest).
- **`app.py`**:
  - Support `python app.py --mcp` / `DuzkBrowserManager.exe --mcp` early in `main()` before `AppInstanceLock` and Tkinter initialization.
  - Wire new UI-thread-safe `_api_*` callbacks in `DuzkManager._start_api_server()`.
  - Implement synchronous workflow waiter on `BrowserWorker` (`submit_workflow_sync`) so `/api/v2/profiles/<id>/workflow-sync` returns step completion status, logs, screenshots, and errors directly.
  - Upgrade `LocalAPIDialog` to **"Local API & AI Agent (MCP)"** with 1-click **"Sao chép cấu hình MCP (JSON)"** ready for `.mcp.json` / Antigravity / Claude / Cursor.

### C. `DuzkBrowserManager.spec` & `test_duzk_mcp.py`
- Add `'duzk_mcp_server'` to `hiddenimports` in `DuzkBrowserManager.spec`.
- Unit & integration tests in `test_duzk_mcp.py` (JSON-RPC framing, tool schemas, Hybrid routing mock + real `LocalAPIServer`, standalone store CRUD, Trash soft-delete vs purge, 2FA TOTP, snapshot/CDP controller mocks, `--mcp` dispatch) + updates to `test_api_server.py`.
