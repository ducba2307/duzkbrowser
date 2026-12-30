# Deep Reverse-Engineering & Algorithm Blueprint: CloakBrowser → Standalone `duzkbrowser`

> **Ghi chú tên gọi**: app này trước đây tên `CloakBrowserApp`. Chữ `CloakBrowser` còn lại trong tài liệu chỉ sản phẩm/mã nguồn của CloakHQ, không phải tên app.

> **Date**: 2026-12-24  
> **Scope & Compliance**: Zero license/DRM circumvention (`cloakbrowser.dev/api/license/*`, exit codes 76–79 excluded) and zero vulnerability hunting. Findings distinguish **Observed** (local files in `D:\VIBECODE\DuzkBrowser\archive\cloakbrowser-upstream` & `DuzkBrowser`, PE scans of `chrome.dll`, live probes on `chromium-146.0.7680.177.5`, direct HTTP fetches of `https://cloakbrowser.dev/`, and GitHub source tags of `adryfish/fingerprint-chromium` & `ungoogled-software/ungoogled-chromium-windows`) from **Reported** and **Unknown**.

---

## 1. Public `cloakbrowser.dev` Architecture & Licensing Boundary

### 1.1 Evolution Across Shipped Releases (**Observed** & **Reported**)
- **Public positioning (`https://cloakbrowser.dev/`, **Observed** live HTML/JS fetch)**:
  - Advertises **Chromium `v159`** (Dec 2026) and **108 C++ source-level patches** across 25 capability areas (Canvas, WebGL, WebGPU adapter, Audio, Font enumeration & metrics, GPU vendor/renderer, Hardware concurrency, Device memory, ClientRects, Screen, System colors, Media queries, Timezone, Locale, UA & Client Hints, Speech voices, Media devices, Media/DRM capabilities, WebRTC IP, Storage quota, WebAuthn, Bluetooth & Web Share, Driver input behavior, Automation signals).
  - Public JS bundles fetched: `/fp.js` (`427,701 B`), `PricingPro...CbIxSpnf.js` (`19,984 B`), `free-key-analytics.js` (shows GitHub OAuth CTA `/api/license/free/github/start` alongside email onboarding).
- **Local vs Upstream Skew (**Observed**)**:
  - `https://cloakbrowser.dev/` live: Chromium **`v159`**, `108` patches. Tiers: Free (`1` seat), Solo (`5`, `$19/$29`), Team (`20`, `$49/$79`), Business (`200`, `$199/$249`), Scale (`2,000`, `$499/$699`), Enterprise.
  - Local MIT repo [CloakBrowser/README.md](file:///d:/VIBECODE/DuzkBrowser/archive/cloakbrowser-upstream/README.md) (`v0.7.3`): Chromium `156.0.8078.47.8` (`87` patches).
  - Local cached binary [chrome.dll](file:///d:/VIBECODE/DuzkBrowser/engines/chromium-146.0.7680.177.5/chrome.dll) (`281.3 MB`): **`146.0.7680.177.5`** (`58` patches per [CHANGELOG.md](file:///d:/VIBECODE/DuzkBrowser/archive/cloakbrowser-upstream/CHANGELOG.md#L346)).
  - **Missing `CloakBrowser/docs/`**: `D:\VIBECODE\DuzkBrowser\archive\cloakbrowser-upstream\docs\` does **not** exist on disk or in git history ([.gitignore](file:///d:/VIBECODE/DuzkBrowser/archive/cloakbrowser-upstream/.gitignore#L52) excludes `docs/`); referenced investigation findings (`docs/chrome40-fpjs-font-minimum-set-investigation.md`) live inline as font allowlists in [browser.py](file:///d:/VIBECODE/DuzkBrowser/archive/cloakbrowser-upstream/cloakbrowser/browser.py#L1621-L1675) and [fonts.ts](file:///d:/VIBECODE/DuzkBrowser/archive/cloakbrowser-upstream/js/src/fonts.ts#L20-L79).

### 1.2 Legal Clean-Room Rule (**Observed**)
- Python/JS/.NET wrappers + `CloakBrowser-Manager` GUI are **MIT** ([LICENSE](file:///d:/VIBECODE/DuzkBrowser/archive/cloakbrowser-upstream/LICENSE)).
- CloakBrowser's compiled binaries (`BINARY-LICENSE.md`, `https://cloakbrowser.dev/legal/` §6) prohibit redistributing, embedding, reselling, or reverse engineering their Pro/binary artifacts.
- **Consequence for `duzkbrowser`**: Build our own independent engine on **open-source `ungoogled-chromium` + `adryfish/fingerprint-chromium` + clean-room C++ patches** (plus vendor MIT Python runtime utilities cleanly with MIT notice).

---

## 2. MIT Wrapper & Driver Algorithms (`D:\VIBECODE\DuzkBrowser\archive\cloakbrowser-upstream`)

### 2.1 Launch Hygiene, Window Coherence & Sync Event Pump
- **Ignored Playwright Defaults ([config.py](file:///d:/VIBECODE/DuzkBrowser/archive/cloakbrowser-upstream/cloakbrowser/config.py#L34))**: Strips `--enable-automation` and `--enable-unsafe-swiftshader`.
- **Priority Flag Dedup (`build_args`, [browser.py](file:///d:/VIBECODE/DuzkBrowser/archive/cloakbrowser-upstream/cloakbrowser/browser.py#L1534-L1602))**: Keys deduplication map by `arg.split("=", 1)[0]`:
  `stealth_args` (`--no-sandbox`, `--fingerprint=<seed>`, `--fingerprint-platform=windows|macos`) `<` `--ignore-gpu-blocklist` (auto on Windows / headed) `<` `extra_args` `<` explicit `timezone`/`locale` `<` `--load-extension` / `--disable-extensions-except` `<` `--start-maximized` (when no `--window-size`/`--window-position`).
- **No-Viewport Coherence ([browser.py](file:///d:/VIBECODE/DuzkBrowser/archive/cloakbrowser-upstream/cloakbrowser/browser.py#L310-L375))**: Forces `no_viewport=True` when `viewport` is omitted so Playwright's `1280x720` default does not violate `outerWidth >= innerWidth`.
- **Atomic Seed Locking ([config.py](file:///d:/VIBECODE/DuzkBrowser/archive/cloakbrowser-upstream/cloakbrowser/config.py#L39-L121))**: Writes decimal seed `10000..99999\n` (ASCII LF, `fsync`) via temp file + `os.link(tmp, path)` (`open("x")` fallback + `20 × 50ms` empty-file retry). Note `.duzkbrowser-seed` should fall back cleanly to reading existing `.cloakbrowser-seed` files across the 32 profiles.
- **Sync Event-Loop Sleep Pump ([browser.py](file:///d:/VIBECODE/DuzkBrowser/archive/cloakbrowser-upstream/cloakbrowser/browser.py#L59-L69))**: Replaces per-thread `time.sleep(s)` for `s >= 0.1s` with `owner._sync(asyncio.sleep(s))` so synchronous scripts pumping waits keep CDP events flowing (preventing Windows Turnstile stalls).

### 2.2 Proxy Normalization, Offline GeoIP & Free WebRTC Exit-IP
- **Last-`@` Credential Encoding ([browser.py](file:///d:/VIBECODE/DuzkBrowser/archive/cloakbrowser-upstream/cloakbrowser/browser.py#L1203-L1314,L1871-L1915))**: Splits `userinfo@host` at the **last `@`**, runs `unquote` → `quote(..., safe="")` so `=`, `@`, `%` inside passwords survive Chromium parsing. Routes SOCKS5 and authenticated HTTP(S) proxies directly via `--proxy-server=` (bypassing CDP `Fetch.authRequired`).
- **Single-Flight Offline GeoIP + WebRTC ([geoip.py](file:///d:/VIBECODE/DuzkBrowser/archive/cloakbrowser-upstream/cloakbrowser/geoip.py#L92-L383), [browser.py](file:///d:/VIBECODE/DuzkBrowser/archive/cloakbrowser-upstream/cloakbrowser/browser.py#L1424-L1531))**:
  - Downloads `GeoLite2-City.mmdb` (~70 MB, P3TERX GitHub mirror, no key, 30-day refresh) under `_GEOIP_DOWNLOAD_LOCK` + atomic `os.replace`. For `duzkbrowser`, store under `data/geoip/GeoLite2-City.mmdb`.
  - Queries egress IP via HTTPS (`api.ipify.org`, `checkip.amazonaws.com`, `ifconfig.me/ip`) through the proxy (`httpx` + `socksio`).
  - Validates hostname fallback using `ipaddress.ip_address(ip).is_global` (rejecting RFC1918, CGNAT `100.64.0.0/10`, ULA `fc00::/7`).
  - Reuses resolved `exit_ip` for `--fingerprint-webrtc-ip=<exit_ip>` with zero extra requests.

### 2.3 Behavioral Engine (`humanize` + CDP Isolated-World Driver)
- **Mouse Trajectory ([mouse.py](file:///d:/VIBECODE/DuzkBrowser/archive/cloakbrowser-upstream/cloakbrowser/human/mouse.py#L25-L207))**:
  - **Duration**: Fitts' law `median = base + per_bit * log2(1 + dist / 8)` with log-normal spread (`sigma=0.3`), clamped `>= 33.33ms` (`2 * 1000/60`).
  - **Time-Warped Minimum-Jerk**: `u = t^k` where `k = ln(0.5) / ln(peak)`, `peak ~ U(0.22, 0.38)`, then `s(u) = 10u^3 - 15u^4 + 6u^5` (fast early peak, slow deceleration tail).
  - **Path Geometry**: Same-side cubic Bézier (80% same-side bend) + lateral sine drift `amp * sin(pi * t) * sin(phi + 2*pi*waves*t)`, ~60 Hz jittered samples, deduplicated coordinates.
  - **Overshoot (`dist > 40px`)**: `35%` chance (`45%` careful) + `40–140ms` dwell + corrective Fitts stroke.
  - **Clock Compensation ([engine.py](file:///d:/VIBECODE/DuzkBrowser/archive/cloakbrowser-upstream/cloakbrowser/human/engine.py#L336-L350))**: Accumulates elapsed CDP round-trip latency so pointer speed stays physical.
- **Keyboard Timing ([keyboard.py](file:///d:/VIBECODE/DuzkBrowser/archive/cloakbrowser-upstream/cloakbrowser/human/keyboard.py#L72-L262))**:
  - Based on Aalto 136M Keystrokes dataset: `gap_factor` = `1.3` (after space), `0.9` (into space), `1.05` (repeat), `0.85` (alternating hands via `_LEFT_HAND`), `1.1` (same hand) + `15%` word-start thinking pauses (`300–1000ms`), independent `keyDown`/`keyUp` scheduling (~20% key rollover), `Shift` lead/lag, `4%` adjacent-key typo model verified via `activeValue()`.
  - Dispatches characters & `SHIFT_SYMBOLS` via `Input.dispatchKeyEvent` (`isTrusted === true`, zero JS stack trace); uses `insert_text` for non-ASCII / IME.
- **Whole-Notch Scroller & CSS Containing Block ([engine.py](file:///d:/VIBECODE/DuzkBrowser/archive/cloakbrowser-upstream/cloakbrowser/human/engine.py#L538-L684), [world.py](file:///d:/VIBECODE/DuzkBrowser/archive/cloakbrowser-upstream/cloakbrowser/human/world.py#L239-L263))**:
  - Uses whole platform notches (**Windows `100px`, macOS `40px`, Linux `120px`**) aligning `deltaY` with `wheelDeltaY = ±120`.
  - `_HELPERS_JS.scroller()` inspects `transform`, `perspective`, `filter`, `backdropFilter`, `contain`, `willChange`, `containerType` when climbing `position: fixed`/`absolute` ancestors.
- **Isolated-World Injection (`injected.py`, `world.py`)**:
  - Extracts Playwright's `InjectedScript` literal from `coreBundle.js` (`find_injected_literal`, [injected.py](file:///d:/VIBECODE/DuzkBrowser/archive/cloakbrowser-upstream/cloakbrowser/human/injected.py#L46-L75)), decodes via isolated `_raw_eval` ([world.py](file:///d:/VIBECODE/DuzkBrowser/archive/cloakbrowser-upstream/cloakbrowser/human/world.py#L514)), stubs `_setupGlobalListenersRemovalDetection` and `_setupHitTargetInterceptors`, and binds `globalThis.__cloakInjected` (`build_install_js`, [injected.py](file:///d:/VIBECODE/DuzkBrowser/archive/cloakbrowser-upstream/cloakbrowser/human/injected.py#L78-L112)).
  - **OOPIF & Same-Process Frames (`_locate_child`, [world.py](file:///d:/VIBECODE/DuzkBrowser/archive/cloakbrowser-upstream/cloakbrowser/human/world.py#L465-L480,L699-L723))**: Uses `page.context.new_cdp_session(frame)` for OOPIFs; on same-process iframes traverses parent `Page.getFrameTree` matching `url + urlFragment` + attach-order index (ignoring mutable `frame.name`).
  - Creates world via `Page.createIsolatedWorld` passing Chromium's spelling `"grantUniveralAccess": True` ([world.py](file:///d:/VIBECODE/DuzkBrowser/archive/cloakbrowser-upstream/cloakbrowser/human/world.py#L505)), pierces `<input type=date|time>` closed shadow DOM with `DOM.describeNode(depth=-1, pierce=True)`, checks nested iframe hit targets with `DOM.getFrameOwner`, and bounds awaits via `BoundedCalls` + `ACTION` `ContextVar` ([world.py](file:///d:/VIBECODE/DuzkBrowser/archive/cloakbrowser-upstream/cloakbrowser/human/world.py#L59-L102)).

### 2.4 Local CDP Multiplexer & Ed25519 Installer
- **`bin/cloakserve` ([cloakserve](file:///d:/VIBECODE/DuzkBrowser/archive/cloakbrowser-upstream/bin/cloakserve))**: Validates `Origin` (`devtools://`, loopback host, or None), passes `--remote-debugging-address=127.0.0.1` ([L387](file:///d:/VIBECODE/DuzkBrowser/archive/cloakbrowser-upstream/bin/cloakserve#L387)), rewrites WS URLs per `fingerprint` seed, sends `30s` heartbeats, terminates Chrome with `SIGINT` (ensuring cookie DB flush), and enforces idle timeouts.
- **Installer Verification ([download.py](file:///d:/VIBECODE/DuzkBrowser/archive/cloakbrowser-upstream/cloakbrowser/download.py#L553-L702))**: Ed25519 signature (`SHA256SUMS.sig`) + `version=<v>` manifest pinning + Windows retry rename (`TRANSIENT_RENAME_ATTEMPTS = 10`). Note `widevine.py:21-23` is **Linux-only** (no-op on Windows due to DRM host check).

---

## 3. Engine-Level C++ Algorithms: Local `v146` Probes vs `adryfish/fingerprint-chromium` (`v148` & `v142`)

### 3.1 Switch & Feature Inventory Comparison
- **Local `v146.0.7680.177.5` [chrome.dll](file:///d:/VIBECODE/DuzkBrowser/engines/chromium-146.0.7680.177.5/chrome.dll)** (**Observed** PE scan + live probes):
  - **19 `--fingerprint*` flags**: `fingerprint`, `fingerprint-brand`, `fingerprint-brand-version`, `fingerprint-gpu-vendor`, `fingerprint-gpu-renderer`, `fingerprint-hardware-concurrency`, `fingerprint-device-memory`, `fingerprint-fonts-dir`, `fingerprint-locale`, `fingerprint-storage-quota`, `fingerprint-noise`, `fingerprint-webrtc-ip`, `fingerprint-timezone`, `fingerprint-taskbar-height`, `fingerprint-screen-width`, `fingerprint-screen-height`, `fingerprint-platform`, `fingerprint-platform-version`, `fingerprint-location` (plus 3 Bromite switches & `disable-encryption`).
  - **Absent in `v146`**: `disable-spoofing`, `remote-debugging-address` (Chrome binds `127.0.0.1` unconditionally on Windows), `--fingerprint=off` (still spoofs `RTX 3080` + noise), `--fingerprint-network`, `--fingerprint-battery`, `--fingerprint-transparent-proxy*`, `--fingerprint-portable-cookies`, `--fingerprint-windows-font-metrics`, `--fingerprint-allow-3p-cookies`, `--fingerprint-sapi-voices`, `--fingerprint-max-touch-points`, `--fingerprint-search-engine`.
- **Open-Source `adryfish/fingerprint-chromium` (`148.0.7778.215` vs `150.0.7871.186`)**:
  - `150.0.7871.186` ships compiled binaries only (source patches withheld until Chrome 151 under delayed-source policy).
  - `148.0.7778.215` provides full source patches: 3 Bromite patches + 18 active `000..021` patches (`004`, `008`, `017`, `019` merged/retired; CPU/RAM live in `005` + `021`).

### 3.2 Subsystem Algorithms & Critical Bugs to Fix in `duzkbrowser`

| Subsystem | Observed CloakBrowser `v146` Behavior | `adryfish` `v148` (`v142`) C++ Algorithm | Clean-Room Design Rule for `duzkbrowser` C++ |
|---|---|---|---|
| **Canvas (`getImageData`, `toDataURL`, `OffscreenCanvas`, WebGL `readPixels`)** | Deterministic 10-pixel LSB changes keyed by `(seed, w, h)` across Canvas2D/Workers/WebGL2. **Sub-rect bug**: `(12,12,16,16)` returns `0` changes; `(5,5,16,16)` caps at `(10,9)`. `measureText()` perturbs width (`188.4368885...` vs `188.4375`). | `012` (`StaticBitmapImage::ShuffleSubchannelColorData`) caps changes `clamp((w*h)/128, 2, 10)` on edge pixels (`!= right \|\| != bottom`, skipping black/white), XOR/sets LSB via `hash(seed + "_x" + x + "_y" + y + "_" + ch) & 1`. **Three bugs**: (1) `w = info.width() - srcX` drops sub-rects & shifts coordinates; (2) `013` + `012` double-shuffles during `EncodeImage`; (3) `016` sends `GL_RGB` as `kRGB_888x_SkColorType`, which hits `default: break;`. `015` forgets `1.0 +` before `noise_x` in `TextMetrics::Shuffle()`. | Fix `012` loop to `0..info.width()-1` hashing **absolute coords `(x + srcX, y + srcY)`**; add `kRGB_888x_SkColorType`; remove double shuffle in `013`/`EncodeImage`; fix `015` to `Shuffle(1.0 + noise_x)`. |
| **Audio** | Keeps **exact** `length` & `sampleRate`; perturbs samples in **`[-5e-6, +5e-6]`**. `AnalyserNode` untouched. | `148` (`003`) shifts `sampleRate` by `±0.01 Hz` (**detectable**). `142` (`audio_buffer.cc`) quantizes samples to `1e-5` then applies LCG `seed = seed * 1664525 + 1013904223` adding `[-5e-6, +5e-6]`. | **Use `142`'s idempotent `AudioBuffer` LCG algorithm** (never alter `sampleRate` or `length`), and optionally mirror perturbation on `AnalyserNode`. |
| **ClientRects (`Element` & `Range`)** | Quantized `LayoutUnit` (`1/64 px = 0.015625`) translation across **all** `Element` and `Range` rects (even `position: absolute` at `2000px`). | `014` (`document.cc`, `element.cc`, `range.cc`) shifts by unaligned `±0.001 px` and skips `position: absolute` with deterministic offsets. | Use **exact `1/64 px` (`LayoutUnit`) multiples** uniformly across `Element` & `Range` so layout metrics align with Blink's internal unit grid. |
| **WebGL & WebGPU** | RTX 3050..5090 + M1..M4 tables; WebGL `0x9245`/`0x9246` spoofed. **WebGPU mismatch**: Dawn still reported host `intel / xe-lpg` even headed + `--ignore-gpu-blocklist`. | `011` (`webgl_config_data.h`: 13 Windows + 2 macOS presets) + `020` (`16µs` wait on `0x9245`/`0x9246`). **No Dawn WebGPU spoofing**. | Pair `011`+`020` with **Dawn `AdapterInfo` & limits spoofing** (`third_party/dawn/src/dawn/native/`) so WebGL and WebGPU always match vendor/arch/device. |
| **Fonts & Speech** | Windows host + `--fingerprint-platform=macos` hid `Segoe UI` and returned Apple voices (`Samantha`/`Alex`). | `006` (`font_cache.cc`): `IsBasicFont()` (**25 entries**), `windows` (**63**), `macos` (**543**), `linux` (**35**). Misses `base::ToLowerASCII()` on platform & puts `Segoe UI`/`Calibri` inside `IsBasicFont()`. | Normalize platform lowercase (`ToLowerASCII`), remove Windows-exclusive tells (`Segoe UI`, `Calibri`, `Consolas`, `MS UI Gothic`) from `IsBasicFont()` when spoofing `macos`, and implement `--fingerprint-fonts-dir`. |
| **CDP `Runtime.enable`** | Suppresses both `consoleAPICalled` **and** `Runtime.addBinding` (`typeof __testBind === 'undefined'`). | `001` deletes `addBindings` + comments `messageAdded` + returns `enabled() == false`. | **Contradiction guard**: Never run `rebrowser` `addBinding` mode atop `001`. Keep `Page.createIsolatedWorld` (`alwaysIsolated`) OR suppress `V8ConsoleMessage` serialization without killing `addBinding`. |
| **UA / Client Hints / CPU / RAM** | Unified coherent UA & hints per `--fingerprint`. (`navigator.connection` NOT seeded in `v146`). | `002` hooks `embedder_support` + `client_hints.cc` + `navigator_ua.cc` + `frame_fetch_context.cc`; `005`+`021` compute cores `{8..32}` and RAM `{8,16,32}`; `018` sets ICU timezone. | Replace `std::hash<std::string>` (differs MSVC vs libstdc++ vs libc++) with **64-bit FNV-1a or xxHash64**; implement `--duzk-network`, `--duzk-battery`, `--duzk-storage-quota`, `--duzk-portable-cookies` (`components/os_crypt`). |
| **Network / Proxy / Cookies** | Plain HTTP proxy GET on `v146` sends `Proxy-Connection: keep-alive` & non-zero `dns`/`tcp` nav timings; Windows writes `v10` DPAPI cookies despite `--disable-encryption`. | `adryfish` has no proxy header / `os_crypt` patch; `000` parses `--timezone` (whereas Cloak uses `--fingerprint-timezone`). | Run local loopback DoH/proxy tunnel (or `//net` patch) for HTTPS/UDP/header hygiene + replace DPAPI master key in `components/os_crypt` for portable cookies. |

---

## 4. Direct Decoupling Audit of `DuzkBrowser` (`v6.2.0`)

Verified dependencies & P0 bugs across [DuzkBrowser](file:///d:/VIBECODE/DuzkBrowser):
1. **[manager_core.py](file:///d:/VIBECODE/DuzkBrowser/src/core/manager_core.py)**: `../CloakBrowser` `sys.path` (`L108-110`), `CLOAKBROWSER_CACHE_DIR` (`L145`), `secure_browser_args()` (`L537-600`: hardcoded `storage-quota=5000`, skips `--fingerprint-noise=false` when `fp_noise=False`, passes inert `v148+` flags on `v146`, omits `fonts-dir`/`taskbar-height`), `test_proxy` plaintext `http://ip-api.com` (`L1774`), `resolve_browser_binary` missing `-pro` strip (`L2527`), `system_diagnostics`/`binary_capabilities`/`validate_browser_version`/`safe_browser_update`/`_launch_cookie_context` (`L2515-3184`).
2. **[app.py](file:///d:/VIBECODE/DuzkBrowser/app.py)**: `_set_license_key()` (`L1601-1627`), `_run_standalone()` (`L4108-4244`, omits `127.0.0.1` CDP bind), `run()` (`L4246-4401`), disposable launch (`L6532-6560`), update check (`L7371-7373`), smoke test (`L7891-7916` requiring `chromium_sandbox=True`).
3. **[duzk_mcp_server.py](file:///d:/VIBECODE/DuzkBrowser/src/server/duzk_mcp_server.py)**: `StandaloneBrowserManager` (`L156-319`) missing `ProfileLock`, auth branch uses `cloakbrowser` (`L203`), unauth branch (`L262-319`) skips `geoip`, `--fingerprint-webrtc-ip`, `humanize_mode`, mobile kwargs.
4. **[dialogs_creator.py](file:///d:/VIBECODE/DuzkBrowser/src/ui/dialogs_creator.py#L1668-L1700)**: Warmup runner imports `cloakbrowser.launch_persistent_context` directly.
5. **[account_discovery.py](file:///d:/VIBECODE/DuzkBrowser/src/core/account_discovery.py#L421-L440)**, **[synchronizer.py](file:///d:/VIBECODE/DuzkBrowser/src/automation/synchronizer.py#L169-L231)**, **[creator_ops.py](file:///d:/VIBECODE/DuzkBrowser/src/automation/creator_ops.py#L520,L538,L874,L894)** (`wait_for_timeout(1800)`, `insert_text`, unclosed seeding tab), **[fingerprint_pool.py](file:///d:/VIBECODE/DuzkBrowser/src/core/fingerprint_pool.py#L12-L227)** (`146` hardcoded), **[DuzkBrowserManager.spec](file:///d:/VIBECODE/DuzkBrowser/DuzkBrowserManager.spec)** (`collect_all('cloakbrowser')`), **[run_app.bat](file:///d:/VIBECODE/DuzkBrowser/scripts/run_app.bat)**.

---

## 5. Toolchain-Matched Windows Build Pipeline (`ungoogled-chromium-windows`)

- **Do NOT mix `adryfish 148` with `ungoogled-chromium-windows` `master`** (`master` targets Chromium `159+` with `LLVM 23.1.0`, `Crubit`, `Go 1.25.0`, `tsgo 7.0.2`, `pip install clang`).
- **Matched Tags**:
  - **Chromium `148` base (`148.0.7778.215-1.1`)** or **`150` (`150.0.7871.186-1.1`)**: Uses **LLVM `22.1.0`**, Rust `2026-02-28` (`148`) / `2026-04-10` (`150`), `Ninja 1.12.1`, `Git 2.52.0`, `esbuild 0.25.1` — NO `Crubit`/`Go`/`tsgo`/`pip clang`.
- **Host Status Checked**: `E:\` has `448 GB` free (`150–180 GB` needed on one NTFS volume with Win32 `MAX_PATH` unlocked); `git` + Python `3.12` present; missing **VS 2022 + Win 11 SDK + Debugging Tools**, **`7z`**, and **`httplib2==0.22.0`**.
- **Steps**:
  1. `clone.py -o build\src -p win64` + `gclient sync -f -D -R --no-history --nohooks` + `downloads.py retrieve & unpack`.
  2. Apply patch series (`patch.exe -p1`): `ungoogled-chromium` (`core`, `bromite`, `ungoogled-chromium`) → `ungoogled-chromium-windows` → **`duzkbrowser` C++ series (`000..021` fixes + Dawn WebGPU + `AudioBuffer` LCG + `LayoutUnit` rects + `os_crypt` + `--fingerprint-*` switches)** → `domain_substitution.py`.
  3. Generate `args.gn` (`is_official_build=true`, `is_clang=true`, `is_component_build=false`, `proprietary_codecs=true`, `ffmpeg_branding="Chrome"`, `enable_widevine=true`, `safe_browsing_mode=0`, `symbol_level=0`) → `bootstrap.py` → `gn.exe gen` → `build_bindgen.py` → `ninja.exe -C out\Default chrome chromedriver mini_installer`.
  4. Sign zip/installer with our own **Ed25519 keypair + `version=` manifest** (replaces CloakBrowser's `BINARY_SIGNING_PUBKEYS`).

---

## 6. Kiểm tra lõi `fingerprint-chromium` đang cài (2026-12-28)

Chỉ quét chuỗi trong `chrome.dll` và chạy thử với máy chủ nội bộ; không dịch ngược lõi 146 của CloakBrowser (giấy phép cấm).

- **Phiên bản thật**: thư mục và tag ghi `158.0.8127.107`, nhưng `chrome.exe` và `chrome.dll` đều là **`150.0.7871.186`**.
- **Cờ có trong binary**: `--fingerprint`, `-platform`, `-platform-version`, `-brand`, `-brand-version`, `-hardware-concurrency`, `-memory`, `-screen-width`, `-screen-height`, `-location`, `-device-scale-factor`, `--disable-spoofing`, `--timezone`.
- **Cờ app truyền nhưng binary không có**: `--fingerprint-webrtc-ip`, `--force-webrtc-ip-handling-policy`, `--edge-skip-compat-layer-relaunch`.
- **WebRTC** (đếm gói UDP tới STUN nội bộ khi có proxy):

| Cờ | Gói UDP đi ngoài proxy |
|---|---|
| Không có cờ | 0 |
| `--force-webrtc-ip-handling-policy=default_public_interface_only` | 0 (bị bỏ qua) |
| `--webrtc-ip-handling-policy=disable_non_proxied_udp` | 0 |
| `--webrtc-ip-handling-policy=default_public_interface_only` | **5 (lộ IP)** |

Không đổi `fp_webrtc_policy` sang tên cờ mới cho hồ sơ có proxy: hầu hết preset dùng `default_public_interface_only`. `duzk_engine.proxy_privacy_args` ghim giá trị an toàn.

---

## 7. Open Unknowns & Next Verification Steps

1. Exact C++ diff of `adryfish/fingerprint-chromium` **`150.0.7871.186`** (source withheld upstream until Chrome 151); live passive probe comparing `146.0.7680.177.5` vs `150.0.7871.186` pending.
2. Live behavior of `chrome.dll` `146` for `--fingerprint-fonts-dir`, `--fingerprint-taskbar-height`, and `--fingerprint-storage-quota` boundaries (flags verified compiled; exact edge values untested at runtime).
3. Local VS 2022 / `7z` / Win11 SDK installation if/when proceeding to Phase 3 custom Chromium compilation (`Phase 1` `duzk_core` extraction & `v7.0` works immediately with Python `3.12` + `chromium-146` + `Playwright 1.61.0`!).
