# DuzkBrowser (`duzkbrowser`) v7.0 — Validated Architecture & Implementation Design

> **Ghi chú tên gọi**: app này trước đây tên `CloakBrowserApp`. Chữ `CloakBrowser` còn lại trong tài liệu chỉ sản phẩm/mã nguồn của CloakHQ, không phải tên app.

> **Date**: 2026-12-25  
> **Baseline**: `CloakBrowserApp v6.2.0` (`git commit 933c430`)  
> **Reference Research**: [roadmap-deep-system.md](file:///d:/VIBECODE/DuzkBrowser/docs/roadmap-deep-system.md), [research-antidetect-algorithms.md](file:///d:/VIBECODE/DuzkBrowser/docs/research-antidetect-algorithms.md)

---

## 1. Understanding Summary

- **Goal**: Transform `CloakBrowserApp` into an independent standalone desktop app branded **DuzkBrowser** (`duzkbrowser`, `v7.0`) with **zero runtime dependency** on the `cloakbrowser` SDK, license keys, or `cloakbrowser.dev`.
- **Target User**: Single-operator Windows 64-bit desktop workspace managing 32+ social/content/affiliate profiles (Facebook, TikTok, YouTube) and AI-Agent control via Antigravity MCP + Local REST API (`127.0.0.1:19995`).
- **Engine Strategy**: Build internal package `duzk_engine/` with an `EngineAdapter` registry supporting:
  1. `Legacy146Adapter` (default offline keyless `chromium-146.0.7680.177.5` already on disk, preserving all 32 profiles),
  2. `FingerprintChromiumAdapter` (open-source `adryfish/fingerprint-chromium` on GitHub Releases, SHA-256 verified, keyless), and
  3. Clean slot interface for future `CamoufoxAdapter` (YAGNI: deferred to Wave 2/3).
- **Compatibility**: Keep `data/` 32 profiles untouched (`Cookies`, `Local Storage`, `IndexedDB`, `History`, `Login Data`, `Preferences`, `.cloakbrowser-seed` fallback), preserve MCP `"cloakbrowser"` server key alongside `duzkbrowser` branding so Antigravity continues working seamlessly.
- **Scope (`v7.0` Wave 1 P0)**: Complete SDK decoupling + Wave 1 P0 security & stealth fixes + safe refactor of `extensions/affiliate-clipper` to `127.0.0.1:19995` Bearer auth + offline `GeoLite2-City.mmdb` support in `data/geoip/`.
- **Explicit Non-Goals**: Zero license/DRM circumvention of CloakBrowser Pro; defer Wave 2 (ARIA `[eN]`, MCP Streamable HTTP/Tasks, passive network analytics, rate-limiter) and Wave 3 (Cookie Robot, Recorder, Proxy Pool, `yt-dlp`, custom C++ Chrome compilation on `E:\`) until `v7.0` is green.

---

## 2. Non-Functional Requirements & Assumptions

- **Performance**: GUI startup/readiness `< 1.5s`; profile launch `< 3–4s` (excluding optional first-time GeoIP download).
- **Scale**: Single-PC Windows 64-bit managing ~32–200 profiles (`profiles.json` atomic writes, DPAPI secrets, `activity.jsonl`).
- **Security & Privacy**: Loopback-only (`127.0.0.1`) CDP & REST API; zero calls to `cloakbrowser.dev` or `http://ip-api.com`; CGNAT-safe `ipaddress.is_global` filtering; DPAPI secrets intact; MIT license attribution retained for adapted `CloakBrowser` MIT utilities (`geoip`, `humanize`).
- **Reliability**: Universal `ProfileLock` across GUI, MCP, Cookie, and Warmup paths; SHA-256 staged downloads (`.partial-<uuid>`) with automatic fallback to `chromium-146.0.7680.177.5`.
- **Ownership**: Standalone PyInstaller `.exe` built without `cloakbrowser` SDK (`DuzkBrowserManager.spec` updated), verified with full `unittest` regression suite + live smoke tests.

---

## 3. Decision Log

| # | Decision | Alternatives Considered | Rationale |
|---|---|---|---|
| 1 | Self-contained `duzk_engine/` Adapter Registry (`chromium-146` offline default + GitHub `fingerprint-chromium` + `Camoufox` slot) | Pin fixed `v146` forever; or migrate immediately to `Camoufox`/`adryfish` dropping `v146` | Preserves all 32 existing profiles/cookies zero-friction while unlocking keyless Chromium upgrades (`148+`/`150+`). |
| 2 | Rebrand UI/runtime to **DuzkBrowser** (`duzkbrowser`), remove License Key UI, keep `data/` & MCP alias | Keep `CloakBrowser` branding; or break all paths/MCP config names | Full ownership without breaking existing Antigravity MCP config or 32 profiles. |
| 3 | Bundle **Wave 1 (P0)** first in `v7.0`, then Wave 2–3 & Phase 3 C++ later | Implement all 3 waves at once; or only remove imports without P0 fixes | Fast, verifiable milestone shipping critical CDP/Lock/FP/GeoIP security fixes immediately. |
| 4 | Modular `duzk_engine/` package vs inline edits in `manager_core.py` vs Node/sidecar daemon | Append to 3,559-line `manager_core.py`; or separate sidecar daemon | Keeps `manager_core.py` clean, prevents adapter flag mixing, avoids dual-process PyInstaller complexity (YAGNI). |
| 5 | Refactor `extensions/affiliate-clipper` to `127.0.0.1:19995` Bearer auth (`POST /api/v2/affiliate/clip`), drop port `8000` / `world: "MAIN"` / hidden tabs / `clipboardRead`; keep `cleanview-blocker` opt-in | Quarantine/delete `affiliate-clipper` completely | Preserves Shopee affiliate product clipping workflow safely with explicit user trigger & Bearer auth. |
| 6 | Cache `GeoLite2-City.mmdb` (~70 MB, P3TERX GitHub mirror, zero key) inside `data/geoip/` on `auto_geo` | Online HTTP geo APIs only | Eliminates recurring third-party GeoIP leaks and offline failures while preserving clean `is_global` egress checks. |

---

## 4. Final Design

### 4.1 `duzk_engine/` Architecture
- `duzk_engine/engines.py`: `EngineAdapter` interface, `Legacy146Adapter`, `FingerprintChromiumAdapter`, `CamoufoxSlotAdapter`, unified `resolve_browser_binary()`, SHA-256 staged downloader to `DuzkBrowserData/cache`.
- `duzk_engine/geoip.py`: Uses `.venv`'s `geoip2` + `maxminddb` + `data/geoip/GeoLite2-City.mmdb`, HTTPS egress lookup (`api.ipify.org`, `checkip.amazonaws.com`, `ifconfig.me/ip`), `ipaddress.is_global` validation.
- `duzk_engine/human/`: MIT-licensed behavioral engine (Fitts/Minimum-Jerk mouse, Aalto 136M keyboard timing, whole-notch scroller, `Page.createIsolatedWorld` + `"grantUniveralAccess": True` driver with `Playwright` `InjectedScript`), completely decoupled from `cloakbrowser.license`.
- `duzk_engine/launcher.py`: Single entry point exposing `launch_persistent_context()`, `humanize_browser()`, `build_args()`, `build_proxy_config()` (last-`@` password escaping), atomic seed resolution (`.duzkbrowser-seed` with `.cloakbrowser-seed` fallback), and thread-local `time.sleep` event-loop pumping.

### 4.2 Unified Launch, P0 Security & Fingerprint Fixes
- Always pass `--remote-debugging-address=127.0.0.1` alongside `--remote-debugging-port` and normalize `ws_endpoint` to `127.0.0.1:<port>`.
- Enforce `core.ProfileLock` in `duzk_mcp_server.py:StandaloneBrowserManager`.
- Run GeoIP + `--fingerprint-webrtc-ip=<exit_ip>` on **both** authenticated and unauthenticated proxies (and SOCKS5) in GUI & MCP.
- Replace `http://ip-api.com` in `manager_core.py:test_proxy()` with HTTPS check + `ipaddress.is_global` filter.
- `secure_browser_args()` + `fingerprint_pool.py`: deterministic `storage-quota` from `fingerprint_seed` (`10000/20000/50000/100000`); emit `--fingerprint-noise=false` when `fp_noise=False`; omit `v148+`-only Pro flags on legacy `146`; enable `--fingerprint-taskbar-height` (`40`/`48`) and optional `--fingerprint-fonts-dir`; auto-align `fp_brand_version` Chrome major version to active engine binary; strip `-pro` & `fingerprint-chromium-` prefixes cleanly.
- Fix `creator_ops.py`: avoid `wait_for_timeout` CDP tell & ensure `execute_seeding_task_cdp` closes temporary pages safely.

### 4.3 `DuzkBrowser` Branding, Packaging & `affiliate-clipper`
- Rebrand GUI strings, `build_api_schema()`, `mcp_config` metadata to `DuzkBrowser Manager 7.0` (`duzkbrowser`), removing `"Nhập License Key"` and replacing it with Engine Manager (Keyless); update `DuzkBrowserManager.spec` & `run_app.bat`.
- Fix `synchronizer.py` cache path detection dynamically for DuzkBrowser engine folders.
- Refactor `extensions/affiliate-clipper`: remove `clipboardRead`, `page_hook.js` (`world: "MAIN"`), silent background `chrome.tabs.create({ active: false })`, unauthenticated handshake, and unsafe `innerHTML`; add explicit Bearer Token setting connecting to new `POST /api/v2/affiliate/clip` in `api_server.py`.

### 4.4 Error Handling & Testing
- Atomic staging `.partial-<uuid>` + SHA-256 verification + retry rename + automatic fallback to `chromium-146.0.7680.177.5`.
- New `test_duzk_engine.py` + regression coverage across all 169+ tests + `/api/v2/affiliate/clip` + `ProfileLock` MCP test + `--smoke-test` / `--ui-smoke-test` / `--mcp` / PyInstaller `.exe` verification.
