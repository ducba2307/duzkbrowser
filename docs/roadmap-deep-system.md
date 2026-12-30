# Deep System Research & Next-Gen Roadmap — DuzkBrowser (v6.2.0 → v7.0)

> **Ghi chú tên gọi**: app này trước đây tên `CloakBrowserApp`. Chữ `CloakBrowser` còn lại trong tài liệu chỉ sản phẩm/mã nguồn của CloakHQ, không phải tên app.

> **Date**: 2026-12-24  
> **Scope**: Primary-source research & shipped-artifact analysis covering upstream `CloakHQ/CloakBrowser`, local `chrome.dll` (`146.0.7680.177.5`), REA static JS analysis of unassigned MV3 extensions, 7 local sibling repos in `D:\VIBECODE`, competitive antidetect platforms (`AdsPower`, `Dolphin{anty}`, `GoLogin`, `Multilogin`, `Camoufox`, `Patchright`, `Browser-Use`, `Stagehand`), Playwright/CDP stealth, and MCP 2025–2026 specifications.  
> **Tooling transparency**: `firecrawl` MCP is not connected in this session; external web evidence was gathered via `search_web` (returning cited primary sources), binary/extension evidence via `rea` MCP (`analyze_javascript_application` + `inspect_analysis_view`) and direct PE/DLL string scan, and repository evidence via a read-only `research` subagent plus parent verification.

---

## 1. Executive Summary — Top 5 Highest-Impact Discoveries

1. **Critical Runtime / Version Skew (VERIFIED)**: `cloakbrowser` imports as **`0.7.3`** (`D:\VIBECODE\DuzkBrowser\archive\cloakbrowser-upstream\cloakbrowser\__init__.py`), while `.venv` `dist-info` metadata is stale at **`0.5.11`**. `stealth_dom.py` was **removed** in `0.6.0`, `binary_info()` no longer returns `tier` or sees the legacy `chromium-146.0.7680.177.5` cache (`installed: False`), and **no license key** exists (`CLOAKBROWSER_LICENSE_KEY=False`, `~/.cloakbrowser/license.key=False`). Meanwhile upstream `CloakHQ/CloakBrowser` has reached **Chromium `159.0.8154.58.1` (`v0.8.1`)**.
2. **Shipped `chrome.dll` (`281.3 MB`) Flag Audit (VERIFIED)**: Binary string scan found **19 `--fingerprint-*` flags** compiled inside our local `146.0.7680.177.5\chrome.dll`. Two valuable flags (**`--fingerprint-fonts-dir`**, **`--fingerprint-taskbar-height`**) are **unused** in `manager_core.py`, while `--fingerprint-storage-quota=5000` is **hardcoded identically across all 32 profiles**, and bare `--fingerprint-noise` conflicts with `0.7.3` docs (noise is ON by default; opt-out is `--fingerprint-noise=false`).
3. **Live Security & Anti-Detect Gaps in `DuzkBrowser` (VERIFIED)**:
   - Missing **`--remote-debugging-address=127.0.0.1`** in `app.py:_run_standalone` and `duzk_mcp_server.py:StandaloneBrowserManager`.
   - Missing **`ProfileLock`** in `StandaloneBrowserManager` (risk of concurrent GUI + MCP DB corruption).
   - Unauthenticated proxy launches in `StandaloneBrowserManager` bypass `geoip=True` & WebRTC exit-IP spoofing.
   - `manager_core.py:test_proxy` sends plaintext `http://ip-api.com` requests.
   - `extensions/affiliate-clipper` (**Shopee Affiliate Clipper v2.0.0**) performs an **unauthenticated handshake** on `127.0.0.1:8000` (not `19995`), injects `world: "MAIN"` `fetch`/`XHR` hooks posting via `window.postMessage(..., "*")`, silently opens hidden tabs, and reads clipboard (`clipboardRead`).
4. **Massive Reusable Code Sitting Inside `D:\VIBECODE`**: Five sibling repos already contain battle-tested solutions for our exact gaps — notably **`camofox-browser` (`[eN]` ARIA snapshots, `x-ref` JSON-Schema extraction, MCP↔HTTP parity test, backconnect sticky proxy, download capture, safe Windows PID kill)**, **`browser-harness` (`checkVisibility`, `wait_for_network_idle`, secret-scrubbing recorder)**, **`SocialHub-AllInOne` (`PROCESSING`/`PUBLISHED`/`FAILED` idempotency, cross-run per-account rate limiter, `yt-dlp` intake)**, **`Agent-Reach` (loopback-only WS path pinning, `--remote-debugging-pipe`, strict domain cookie matching)**, and **`flownhanh-extension` (`setSlateEditorValue` + `PointerEvent` clicks for React/Draft/Slate editors)**.
5. **External Ecosystem Benchmark (2025–2026)**: Antidetect leaders and MCP spec `2025-06-18` / `2026-07-28` have converged on **ARIA `[eN]` snapshots**, **CDP network-JSON interception** (instead of brittle `innerText` regexes), **Streamable HTTP MCP**, **Structured Tool Output (`outputSchema` + `structuredContent`)**, and **Async MCP Tasks (`io.modelcontextprotocol/tasks`)** for long-running campaigns/warm-ups.

---

## 2. Claim & Evidence Ledger

| ID | Area | Finding / Claim | Status | Primary Source / Evidence Locator |
|---|---|---|---|---|
| C1 | Engine | Local Python imports `cloakbrowser 0.7.3` (editable) while `importlib.metadata` reports `0.5.11`; `binary_info()` returns `installed: False` & no `tier` key; no `CLOAKBROWSER_LICENSE_KEY` or `license.key`; `stealth_dom.py` absent. | **Observed** | Direct verification in `.venv`: `D:\VIBECODE\DuzkBrowser\archive\cloakbrowser-upstream\cloakbrowser\__init__.py`, `binary_info()`, `CHANGELOG.md` |
| C2 | Engine | Upstream `CloakHQ/CloakBrowser` upgraded to **Chromium `159.0.8154.58.1` (`v0.8.1`)**, adding `--fingerprint-network=<rtt>,<downlink>,<effectiveType>`, `--fingerprint-battery=...`, native SOCKS5 transparent proxy, headless desktop scrollbars, realistic media device names. | **Reported** | https://github.com/CloakHQ/CloakBrowser releases (`search_web`) |
| C3 | Binary (`chrome.dll`) | `D:\VIBECODE\DuzkBrowser\engines\chromium-146.0.7680.177.5\chrome.dll` (`281.3 MB`) contains 19 `--fingerprint-*` flags including `--fingerprint-fonts-dir`, `--fingerprint-taskbar-height`, `--fingerprint-storage-quota`, `--fingerprint-brand`, `--fingerprint-brand-version`, `--fingerprint-gpu-renderer`, `--fingerprint-location`. | **Observed** | Direct PE binary regex scan (`task-1284`) |
| C4 | Security (`manager_core.py`) | `secure_browser_args()` (`537-600`) hardcodes `--fingerprint-storage-quota=5000`, emits bare `--fingerprint-noise`, omits `--fingerprint-fonts-dir`/`--fingerprint-taskbar-height`/`--license-route`/`--fingerprint-transparent-proxy-dns`/`--fingerprint-max-touch-points`/`--fingerprint-search-engine`/`--fingerprint-sapi-voices=false`; `resolve_browser_binary()` (`2527`) does not strip `-pro` suffix. | **Observed** | `manager_core.py:537-600, 2510-2545, 2581-2622` |
| C5 | Security (CDP & Lock) | `app.py:_run_standalone` (`4134`) and `duzk_mcp_server.py:StandaloneBrowserManager` (`206, 279`) omit `--remote-debugging-address=127.0.0.1`; `StandaloneBrowserManager` omits `ProfileLock`; unauth proxy launches skip `geoip`/WebRTC IP spoofing. | **Observed** | Subagent audit (`app.py:4108-4320`, `duzk_mcp_server.py:153-325`) |
| C6 | Extensions (REA) | `affiliate-clipper` (`sha256: ad538f00...b710`, 8 files, 6 JS, 84.7 KB, 12 modules, 2 findings) talks to `http://127.0.0.1:8000` (not `19995`), uses `world: "MAIN"` `fetch`/`XHR` hooks + `postMessage(..., "*")`, silent hidden tabs, unauthenticated handshake, and `clipboardRead`. | **Observed** | REA `ev_5d8a55877eee6c42df5ef6bc6c06f9579fc284d152540aba7ec049d18168d3bd`, `ev_7509ff13f3c6eb1e812768403ee90d83a61b6de76615fd0a9d773c1e2776e16c`, `manifest.json`, `background.js`, `content_shopee.js` |
| C7 | Extensions (REA) | `cleanview-blocker` (`sha256: a9469438...f5e`, 2 files, 0 JS, 2.8 KB, 15 `declarativeNetRequest` rules) is safe & saves proxy bandwidth, though blocking GTM/GA uniformly across all profiles creates an adblock network signature. | **Observed / Inferred (trade-off)** | REA `ev_f458552e0ca4d7f1f3f3e2872d7c85619c8ec1554600ea95d5c89cdabc03c3de`, `rules.json:1-17` |
| C8 | Anti-Detect / Transport | Modern anti-bot stacks cross-validate **JA4 TLS**, **HTTP/2 SETTINGS**, **HTTP/3 QUIC (UDP)**, **WebRTC/STUN IP leaks**, **DNS resolver region**, and `navigator.webdriver` / CDP `Runtime.enable` leaks. | **Reported** | `browserleaks.com`, `scrapfly.io`, `cleanip.io`, `dev.to` (`search_web`) |
| C9 | AI Agent Automation | Playwright `1.61.0` supports native `aria_snapshot()`; `camofox-browser` annotates YAML with `[eN]` refs + `x-ref` JSON-Schema extraction; **MCP** `2025-03-26` / `2025-06-18` / `2026-07-28` standardized **Streamable HTTP**, **`outputSchema`/`structuredContent`**, and **Tasks (`io.modelcontextprotocol/tasks`)**. | **Observed + Reported** | `pip show playwright`, `camofox-browser/lib/{aria-annotate,extract}.js`, `modelcontextprotocol.io` (`search_web`) |
| C10 | Sibling Repos | `SocialHub-AllInOne` has `IdempotencyManager` (`PROCESSING`/`PUBLISHED`/`FAILED`), cross-run `AccountRateLimiter`, `yt-dlp` intake; `browser-harness` has `checkVisibility`, `wait_for_network_idle`, secret-scrubbing recorder; `Agent-Reach` has loopback WS path pinning & `--remote-debugging-pipe`; `flownhanh-extension` has `setSlateEditorValue` & `PointerEvent` click helper. | **Observed** | Subagent read-only audit of `D:\VIBECODE\*` |

---

## 3. Competitive & Technical Gap Matrix

| Capability | Leading Antidetect / Agent Tools (2026) | DuzkBrowser v6.2.0 Today | Gap Priority |
|---|---|---|---|
| **Chromium Core** | CloakBrowser Pro `159`, Orbita/SunBrowser current | `146.0.7680.177.5` (Free) + stale `0.7.3` editable mismatch | **P0** |
| **Proxy & Leak Isolation** | Sticky backconnect pool, WebRTC/DNS/QUIC match, CGNAT-safe check, `--remote-debugging-address=127.0.0.1` | `--disable-quic` OK; missing `127.0.0.1` bind, missing `ProfileLock` in MCP, plaintext `http://ip-api.com`, `0/32` proxies assigned | **P0** |
| **Fingerprint Consistency** | Per-seed derived quota, fonts-dir, taskbar-height, network, battery, multi-locale | Hardcoded `storage-quota=5000`, `fp_brand_version` hardcoded `146`, bare `--fingerprint-noise`, unused `--fingerprint-fonts-dir`/`taskbar-height` | **P0–P1** |
| **AI Agent Snapshots & Extraction** | Semantic ARIA `[eN]` refs + `x-ref` JSON-Schema extraction (`camofox`, `Playwright MCP`) | Truncated `innerText` + brittle CSS `:nth-of-type` (45 nodes max) | **P1** |
| **MCP Protocol Compliance** | `stdio` + **Streamable HTTP**, `outputSchema`/`structuredContent`, **Async Tasks** (`2026-07-28`) | `stdio` only (`2024-11-05`/`2025-03-26`), no `outputSchema`, blocking calls on long campaigns | **P1** |
| **MCP ↔ REST Parity** | Single declarative contract + parity test (`camofox-browser`) | Manual duplicate tool/route wiring; partial parity | **P1** |
| **Analytics & Scraping** | Passive CDP `Network.responseReceived` JSON intercept (`item_list`, `user/detail`, Studio APIs) | Brittle `innerText` regex only (`analytics_core.py`) | **P1** |
| **Publishing Safety** | Cross-run per-account cooldown/daily cap + `PROCESSING` idempotency + Slate/Draft editor input | Single-run delay only; `insert_text` drops React/Draft state; no `PROCESSING` state | **P1** |
| **Cookie Robot & Action Recorder** | Pre-login URL crawler accepting banners; secret-scrubbing recorder → Workflow | Logged-in warm-up only; no action recorder or cookie robot | **P2** |
| **Downloads, Macros & `yt-dlp`** | SHA-256 download capture (`blob:`), search macros, media intake | Not yet built | **P2** |
| **Process Safety & Health** | `Win32_Process` `CreationDate` check, `page-lease`, `.cloakbrowser-seed` drift check, IME Unicode sync | Raw terminate, hardcoded `CloakBrowserData/cache` in `synchronizer.py`, single-char `ToUnicode` | **P2** |

---

## 4. Prioritized Upgrade Roadmap (`v6.3 → v7.0`)

### Wave 1 — Foundation, Security & Stealth Hardening (`P0`)
1. **Resolve `CloakBrowser 0.7.3` vs `v146` Skew**
   - Either pin `cloakbrowser<0.7` for keyless `v146`, **or** add a Pro license key and align `resolve_browser_binary()` (strip `-pro`), `binary_capabilities()` (drop `tier`), `guard_browser()`, `license_denial()`, `build_launch_options()`, and `pip install -e . --no-deps` so `dist-info` matches `__version__`.
2. **Harden CDP Binding, Locks & Proxy Safety** (`app.py`, `duzk_mcp_server.py`, `manager_core.py`)
   - Pass `--remote-debugging-address=127.0.0.1` everywhere; adopt `Agent-Reach`'s **loopback-only WS path pinning** (`urlparse(ws).path` forced onto `127.0.0.1:<port>`).
   - Acquire `core.ProfileLock` inside `StandaloneBrowserManager.start()` / release on `stop()`.
   - Route unauthenticated proxy launches through `launch_persistent_context` (or inject `--fingerprint-webrtc-ip=auto` + GeoIP timezone/locale).
   - Replace plaintext `http://ip-api.com` in `test_proxy()` with HTTPS reputation check + `ipaddress.ip_address(ip).is_global` CGNAT filter + optional local MaxMind `.mmdb`.
3. **Fix `secure_browser_args` & Hardware Drift** (`manager_core.py`, `fingerprint_pool.py`)
   - Derive `--fingerprint-storage-quota` deterministically from `fingerprint_seed` (realistic buckets: `10000`, `20000`, `50000`, `100000` MB) instead of identical `5000`.
   - Fix `--fingerprint-noise` (opt-out `--fingerprint-noise=false`), expose `--fingerprint-fonts-dir`, `--fingerprint-taskbar-height` (`40` Win10 / `48` Win11), `--fingerprint-max-touch-points`, `--fingerprint-search-engine`, `--fingerprint-transparent-proxy-dns`, `--license-route`, and `--fingerprint-sapi-voices=false` (+ `--fingerprint-network` & `--fingerprint-battery` when upgraded to Chromium `159`).
   - Stop overriding `fp_brand_version` with hardcoded `146` when Chromium binary major version differs (auto-align to installed binary major version!).
4. **Extension Security Hygiene**
   - Keep `cleanview-blocker` **opt-in** per profile (bandwidth saver; avoid uniform adblock signature).
   - Audit decision on `affiliate-clipper`: either quarantine/remove from `DuzkBrowser\extensions` or patch it to target `127.0.0.1:19995` with explicit Bearer token, user-triggered clip (no silent hidden tabs / unprompted clipboard sniff), and isolated-world communication.

### Wave 2 — Next-Gen AI Agent, Stealth Automation & Creator Safety (`P1`)
5. **ARIA `[eN]` Snapshot + `x-ref` JSON-Schema Extraction** (`duzk_mcp_server.py`)
   - Port `camofox-browser/lib/aria-annotate.js` and `extract.js` to Python using Playwright `1.61.0`'s native `page.aria_snapshot()`.
   - Add `browser_click_ref`, `browser_type_ref`, `browser_upload_file`, `browser_wait_for_network_idle`, and `checkVisibility()` visibility checks (from `browser-harness`).
6. **MCP 2026 Upgrade (Streamable HTTP + `outputSchema` + Async Tasks)**
   - Add optional **Streamable HTTP** endpoint (`/mcp` on `127.0.0.1:19995`) so multi-agent tools (n8n, Dify, Claude Web) connect without `stdio` spawning.
   - Add `outputSchema` + `structuredContent` on key tools (`find_profiles`, `get_channel_analytics`, `check_account_health`, `run_campaign`).
   - Implement **MCP Tasks (`io.modelcontextprotocol/tasks`)** for `run_campaign`, `scan_accounts`, and `collect_channel_metrics` (return `taskId`, poll state `working`/`completed`/`failed`, never time out).
   - Establish single-source MCP ↔ REST contract + parity unit test (from `camofox-browser`).
7. **Network-Intercept Analytics Collector** (`analytics_core.py`)
   - Add passive `page.on("response")` / CDP `Network.responseReceived` JSON interceptors for **TikTok Studio** (`item_list`, `user/detail`, creator analytics JSON), **YouTube Studio**, and **Facebook** — keeping `innerText` regex strictly as fallback!
8. **Cross-Run Idempotency, Rate Limiter & Slate/Draft Composer Fix** (`creator_ops.py`)
   - Add SHA-256 `PROCESSING` → `PUBLISHED`/`FAILED` idempotency state machine + cross-run **per-account** `min_interval_seconds` cooldown and `max_daily_posts` cap (from `SocialHub-AllInOne`).
   - Replace naive `keyboard.insert_text()` with `setSlateEditorValue()`-style `Selection`/`Range` + `execCommand('insertText')` + verification + `PointerEvent` click activation (from `flownhanh-extension`).

### Wave 3 — Workflow Velocity, Observability & Ecosystem Power (`P2`)
9. **Cookie Robot & Secret-Scrubbing Action Recorder** (`workflow_core.py`, `dialogs_creator.py`)
   - Pre-login Cookie Robot (visit VN/global trust URLs, accept banners, human scroll/dwell) to warm brand-new profiles before account login.
   - Action-only session recorder capturing `events.jsonl` + viewport thumbnails + `_URL_SECRETS` regex scrubbing + password field masking (from `browser-harness`).
   - Add missing workflow actions: `select_option`, `upload_file`, `wait_for_network_idle`, `switch_tab`, `extract_schema`, `assert_health`, `if_url_contains`, `retry`.
10. **Operational Resilience & UX Polish**
    - Sticky backconnect proxy pool builder (country/city/session TTL) from `camofox-browser/lib/proxy.js`.
    - `Win32_Process` `CreationDate`-verified safe child kill + `page-lease` tracking + fix `synchronizer.py` hardcoded cache marker & IME Unicode input.
    - Expand `preflight_profile` (license seats, font pack, Chromium↔`fp_brand_version` drift, WebRTC coverage) and `data_health_report` (`.cloakbrowser-seed` drift, screenshot bloat, JSONL sizes, broken extension paths).
    - Add `browser_downloads` (SHA-256 + TTL + `blob:` capture), `browser_macros` (`@tiktok_search`, `@youtube_search`, `@fb_search`, `@shopee_search`), and optional proxy-routed `yt-dlp` media intake.

---

## 5. Limitations & Open Unknowns
- `firecrawl` MCP was unavailable; external sources were gathered via `search_web` summaries pointing to primary URLs (`github.com/CloakHQ/CloakBrowser`, `modelcontextprotocol.io`, `playwright.dev`, `adspower.com`, `dolphin-anty.com`, `gologin.com`, `multilogin.com`, `browserleaks.com`, `scrapfly.io`).
- Live compatibility of legacy `chromium-146.0.7680.177.5` with `--fingerprint-fonts-dir`, `--fingerprint-taskbar-height`, and `--fingerprint-noise=false` must be tested empirically before enabling by default.
- Contents of `d:\VIBECODE\antidetect-browser\CloakBrowser-main.zip` were not extracted (archive is outdated reference only).
- Whether the user holds a paid CloakBrowser Pro license key (for Chromium `156`/`159`) is unknown; Wave 1 supports **both** paths (staying keyless on `v146` pinned `<0.7` vs upgrading cleanly to `v0.8.1` / Chromium `159` Pro).
