"""DuzkEngine v2 Runtime Anti-Detect Bridge for open-source Fingerprint-Chromium engines.

Provides deterministic, native-toString-masked runtime parity for capabilities
absent from adryfish/fingerprint-chromium C++ flags (WebGL GPU vendor/renderer,
screen/avail geometry + taskbar coherence, deterministic StorageManager quota,
crash-free Canvas 2D noise, and WebDriver cleanliness) while leaving
Legacy146Adapter untouched (100% pure C++).
"""

from __future__ import annotations

from contextlib import suppress
import json
import os
from pathlib import Path
import secrets
import shutil
import tempfile
from typing import Any

from .engines import (
    FingerprintChromiumAdapter,
    _resolve_platform_value,
    _resolve_storage_quota,
    _resolve_taskbar_height,
)


BRIDGE_DIR_NAME = ".duzk-runtime-bridge"


def _to_int(val: Any) -> int | None:
    if val in (None, "", 0, "0"):
        return None
    try:
        n = int(str(val).strip())
        return n if n > 0 else None
    except (TypeError, ValueError):
        return None


def _to_float(val: Any) -> float | None:
    if val in (None, "", 0, "0", "0.0"):
        return None
    try:
        f = float(str(val).strip())
        return f if 0.5 <= f <= 4.0 else None
    except (TypeError, ValueError):
        return None


def needs_runtime_bridge(engine_kind: str | None) -> bool:
    """Return True when the active engine benefits from DuzkEngine v2 runtime parity."""
    return str(engine_kind or "").strip() == FingerprintChromiumAdapter.kind


def build_runtime_profile_spec(
    seed: int,
    profile: dict[str, Any] | None = None,
    *,
    engine_kind: str = FingerprintChromiumAdapter.kind,
) -> dict[str, Any]:
    """Build deterministic runtime spoofing payload from a profile dict."""
    prof = profile or {}
    platform_val = _resolve_platform_value(prof)
    device_mode = str(prof.get("device_mode") or "desktop").strip().lower()

    sw = _to_int(prof.get("fp_screen_width"))
    sh = _to_int(prof.get("fp_screen_height"))
    if sw and sh and device_mode == "desktop" and sw < sh:
        sw, sh = sh, sw

    taskbar = 0
    if platform_val == "windows" and device_mode == "desktop":
        taskbar = _resolve_taskbar_height(prof)
    elif platform_val == "macos" and device_mode == "desktop":
        taskbar = 25

    avail_w = sw if sw else None
    avail_h = max(200, sh - taskbar) if sh else None
    if sw and sh and avail_h is not None and avail_h > sh:
        avail_h = sh

    quota_mb = _resolve_storage_quota(int(seed), prof)
    dpr = _to_float(prof.get("fp_dpr"))
    gpu_renderer = str(prof.get("fp_gpu_renderer") or "").strip()
    gpu_low = gpu_renderer.lower()
    is_high_gpu = any(k in gpu_low for k in ("rtx 40", "rtx 30", "rx 7", "rx 68", "rx 67", "arc(tm) a7"))
    seed_int = int(seed)
    rtt_buckets = (50, 50, 100, 100, 150)
    downlink_buckets = (6.4, 7.8, 8.9, 10.0, 10.0, 9.45)

    return {
        "engine_kind": str(engine_kind or ""),
        "seed": seed_int,
        "platform": platform_val,
        "device_mode": device_mode,
        "gpu_vendor": str(prof.get("fp_gpu_vendor") or "").strip(),
        "gpu_renderer": gpu_renderer,
        "gpu_max_tex": 16384 if is_high_gpu else 8192,
        "screen_width": sw,
        "screen_height": sh,
        "avail_width": avail_w,
        "avail_height": avail_h,
        "storage_quota_bytes": int(quota_mb) * 1024 * 1024,
        "dpr": dpr,
        "max_touch_points": 5 if device_mode.startswith("mobile_") else 0,
        "net_rtt": rtt_buckets[seed_int % len(rtt_buckets)],
        "net_downlink": downlink_buckets[(seed_int // 7) % len(downlink_buckets)],
        "canvas_noise": bool(prof.get("fp_noise", True)),
        "webrtc_policy": str(prof.get("fp_webrtc_policy") or "default").strip().lower(),
    }


def build_stealth_init_script(
    seed: int,
    profile: dict[str, Any] | None = None,
    *,
    engine_kind: str = FingerprintChromiumAdapter.kind,
) -> str:
    """Return MAIN-world JS init script for Fingerprint-Chromium parity, or '' if unneeded."""
    if not needs_runtime_bridge(engine_kind):
        return ""
    spec = build_runtime_profile_spec(seed, profile, engine_kind=engine_kind)
    cfg_json = json.dumps(spec, ensure_ascii=False, separators=(",", ":"))
    return (
        "(function(){\n"
        "'use strict';\n"
        "// Run once per window. No global marker: any website could read it.\n"
        f"const RUN_KEY = {json.dumps(secrets.token_hex(16))};\n"
        "try { if (Function.prototype.toString.call(RUN_KEY) === RUN_KEY) return; } catch (_) {}\n"
        f"const CFG = {cfg_json};\n"
        "\n"
        "// Native Function.prototype.toString masker\n"
        "const _nativeMap = new WeakMap();\n"
        "const _origToString = Function.prototype.toString;\n"
        "const _markNative = function(fn, label) {\n"
        "  if (typeof fn === 'function') _nativeMap.set(fn, 'function ' + (label || fn.name || '') + '() { [native code] }');\n"
        "  return fn;\n"
        "};\n"
        "const _patchedToString = function toString() {\n"
        "  if (this === RUN_KEY) return RUN_KEY;\n"
        "  if (_nativeMap.has(this)) return _nativeMap.get(this);\n"
        "  return _origToString.call(this);\n"
        "};\n"
        "_markNative(_patchedToString, 'toString');\n"
        "try { Object.defineProperty(Function.prototype, 'toString', { value: _patchedToString, writable: true, configurable: true }); } catch (_) {}\n"
        "\n"
        "const _defineGetter = function(proto, prop, val) {\n"
        "  if (!proto || val === null || val === undefined) return;\n"
        "  const fn = function() { return val; };\n"
        "  _markNative(fn, 'get ' + prop);\n"
        "  try { Object.defineProperty(proto, prop, { get: fn, configurable: true, enumerable: true }); } catch (_) {}\n"
        "};\n"
        "\n"
        "// 1. Clean navigator.webdriver\n"
        "try {\n"
        "  if (navigator.webdriver) _defineGetter(Navigator.prototype, 'webdriver', false);\n"
        "} catch (_) {}\n"
        "\n"
        "// 2. Screen geometry + taskbar coherence (guarantees availWidth <= width & availHeight <= height)\n"
        "try {\n"
        "  const sp = window.Screen && window.Screen.prototype;\n"
        "  if (sp && CFG.screen_width && CFG.screen_height) {\n"
        "    _defineGetter(sp, 'width', CFG.screen_width);\n"
        "    _defineGetter(sp, 'height', CFG.screen_height);\n"
        "    _defineGetter(sp, 'availWidth', CFG.avail_width || CFG.screen_width);\n"
        "    _defineGetter(sp, 'availHeight', CFG.avail_height || CFG.screen_height);\n"
        "    _defineGetter(sp, 'availLeft', 0);\n"
        "    _defineGetter(sp, 'availTop', 0);\n"
        "    _defineGetter(sp, 'colorDepth', 24);\n"
        "    _defineGetter(sp, 'pixelDepth', 24);\n"
        "  }\n"
        "} catch (_) {}\n"
        "\n"
        "// 3. WebGL1 & WebGL2 GPU vendor/renderer + coherent tier limits\n"
        "try {\n"
        "  if (CFG.gpu_vendor || CFG.gpu_renderer) {\n"
        "    const _patchGL = function(Ctor) {\n"
        "      if (!Ctor || !Ctor.prototype || !Ctor.prototype.getParameter) return;\n"
        "      const orig = Ctor.prototype.getParameter;\n"
        "      const wrapped = function getParameter(param) {\n"
        "        if (param === 37445 && CFG.gpu_vendor) return CFG.gpu_vendor;\n"
        "        if (param === 37446 && CFG.gpu_renderer) return CFG.gpu_renderer;\n"
        "        if (param === 3379 && CFG.gpu_max_tex) return CFG.gpu_max_tex;\n"
        "        if (param === 34024 && CFG.gpu_max_tex) return CFG.gpu_max_tex;\n"
        "        return orig.apply(this, arguments);\n"
        "      };\n"
        "      _markNative(wrapped, 'getParameter');\n"
        "      Object.defineProperty(Ctor.prototype, 'getParameter', { value: wrapped, writable: true, configurable: true });\n"
        "    };\n"
        "    _patchGL(window.WebGLRenderingContext);\n"
        "    _patchGL(window.WebGL2RenderingContext);\n"
        "  }\n"
        "} catch (_) {}\n"
        "\n"
        "// 3b. Navigator maxTouchPoints & NetworkInformation realism\n"
        "try {\n"
        "  if (typeof CFG.max_touch_points === 'number') {\n"
        "    _defineGetter(Navigator.prototype, 'maxTouchPoints', CFG.max_touch_points);\n"
        "  }\n"
        "  const connProto = window.NetworkInformation && window.NetworkInformation.prototype;\n"
        "  if (connProto && CFG.net_rtt && CFG.net_downlink) {\n"
        "    _defineGetter(connProto, 'rtt', CFG.net_rtt);\n"
        "    _defineGetter(connProto, 'downlink', CFG.net_downlink);\n"
        "    _defineGetter(connProto, 'effectiveType', '4g');\n"
        "  }\n"
        "} catch (_) {}\n"
        "\n"
        "// 3c. Per-seed synthetic MediaDevices IDs (prevents cross-profile host mic/cam hash leak)\n"
        "try {\n"
        "  const mdProto = window.MediaDevices && window.MediaDevices.prototype;\n"
        "  if (mdProto && mdProto.enumerateDevices && CFG.seed) {\n"
        "    const _hexSeed = function(salt) {\n"
        "      let h = (CFG.seed ^ salt) >>> 0, out = '';\n"
        "      for (let i = 0; i < 8; i++) {\n"
        "        h = (Math.imul(h ^ (h >>> 15), 2246822519) + 3266489917) >>> 0;\n"
        "        out += h.toString(16).padStart(8, '0');\n"
        "      }\n"
        "      return out;\n"
        "    };\n"
        "    const origEnum = mdProto.enumerateDevices;\n"
        "    const wrappedEnum = function enumerateDevices() {\n"
        "      return origEnum.apply(this, arguments).then(function(list) {\n"
        "        const grpA = _hexSeed(101), grpV = _hexSeed(202);\n"
        "        const out = [\n"
        "          { deviceId: 'default', kind: 'audioinput', label: '', groupId: grpA },\n"
        "          { deviceId: 'communications', kind: 'audioinput', label: '', groupId: grpA },\n"
        "          { deviceId: 'default', kind: 'audiooutput', label: '', groupId: grpA },\n"
        "        ];\n"
        "        if ((CFG.seed % 3) !== 0) {\n"
        "          out.push({ deviceId: _hexSeed(303), kind: 'videoinput', label: '', groupId: grpV });\n"
        "        }\n"
        "        return out.map(function(d) { return Object.assign({ toJSON: function() { return d; } }, d); });\n"
        "      });\n"
        "    };\n"
        "    _markNative(wrappedEnum, 'enumerateDevices');\n"
        "    Object.defineProperty(mdProto, 'enumerateDevices', { value: wrappedEnum, writable: true, configurable: true });\n"
        "  }\n"
        "} catch (_) {}\n"
        "\n"
        "// 4. Deterministic StorageManager quota (replaces fixed 10240 MB in FP158)\n"
        "try {\n"
        "  const smProto = window.StorageManager && window.StorageManager.prototype;\n"
        "  if (smProto && smProto.estimate && CFG.storage_quota_bytes) {\n"
        "    const origEst = smProto.estimate;\n"
        "    const wrappedEst = function estimate() {\n"
        "      return origEst.apply(this, arguments).then(function(res) {\n"
        "        const out = Object.assign({}, res || {});\n"
        "        out.quota = CFG.storage_quota_bytes;\n"
        "        return out;\n"
        "      });\n"
        "    };\n"
        "    _markNative(wrappedEst, 'estimate');\n"
        "    Object.defineProperty(smProto, 'estimate', { value: wrappedEst, writable: true, configurable: true });\n"
        "  }\n"
        "} catch (_) {}\n"
        "\n"
        "// 5. Crash-free deterministic Canvas 2D subtle noise (replaces crashing C++ canvas patch in FP158)\n"
        "try {\n"
        "  if (CFG.canvas_noise && CFG.seed) {\n"
        "    const _prng = function(s) {\n"
        "      let a = (s >>> 0) || 1;\n"
        "      return function() {\n"
        "        a |= 0; a = (a + 0x6D2B79F5) | 0;\n"
        "        let t = Math.imul(a ^ (a >>> 15), 1 | a);\n"
        "        t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;\n"
        "        return ((t ^ (t >>> 14)) >>> 0) / 4294967296;\n"
        "      };\n"
        "    };\n"
        "    const _tweakImageData = function(img) {\n"
        "      if (!img || !img.data || img.data.length < 16) return;\n"
        "      const data = img.data;\n"
        "      const w = img.width || 1, h = img.height || 1;\n"
        "      if (w * h > 2097152) return;\n"
        "      const rand = _prng((CFG.seed ^ (w * 73856093) ^ (h * 19349663)) >>> 0);\n"
        "      const pixels = Math.min(6, Math.max(2, Math.floor((w * h) / 64)));\n"
        "      for (let i = 0; i < pixels; i++) {\n"
        "        const idx = (Math.floor(rand() * (w * h)) * 4);\n"
        "        const ch = Math.floor(rand() * 3);\n"
        "        const alpha = data[idx + 3];\n"
        "        if (alpha > 0) {\n"
        "          const delta = rand() > 0.5 ? 1 : -1;\n"
        "          const nv = data[idx + ch] + delta;\n"
        "          data[idx + ch] = nv < 0 ? 0 : (nv > 255 ? 255 : nv);\n"
        "        }\n"
        "      }\n"
        "    };\n"
        "    const c2d = window.CanvasRenderingContext2D && window.CanvasRenderingContext2D.prototype;\n"
        "    if (c2d && c2d.getImageData) {\n"
        "      const origGetImg = c2d.getImageData;\n"
        "      const wrappedGetImg = function getImageData() {\n"
        "        const img = origGetImg.apply(this, arguments);\n"
        "        try { _tweakImageData(img); } catch (_) {}\n"
        "        return img;\n"
        "      };\n"
        "      _markNative(wrappedGetImg, 'getImageData');\n"
        "      Object.defineProperty(c2d, 'getImageData', { value: wrappedGetImg, writable: true, configurable: true });\n"
        "    }\n"
        "    const hc = window.HTMLCanvasElement && window.HTMLCanvasElement.prototype;\n"
        "    if (hc && hc.toDataURL) {\n"
        "      const origToDataURL = hc.toDataURL;\n"
        "      const wrappedToDataURL = function toDataURL() {\n"
        "        try {\n"
        "          const w = this.width, h = this.height;\n"
        "          if (w > 0 && h > 0 && w * h <= 2097152) {\n"
        "            const ctx = this.getContext && this.getContext('2d');\n"
        "            if (ctx) {\n"
        "              const clone = document.createElement('canvas');\n"
        "              clone.width = w; clone.height = h;\n"
        "              const cctx = clone.getContext('2d');\n"
        "              if (cctx) {\n"
        "                cctx.drawImage(this, 0, 0);\n"
        "                const img = cctx.getImageData(0, 0, w, h);\n"
        "                cctx.putImageData(img, 0, 0);\n"
        "                return origToDataURL.apply(clone, arguments);\n"
        "              }\n"
        "            }\n"
        "          }\n"
        "        } catch (_) {}\n"
        "        return origToDataURL.apply(this, arguments);\n"
        "      };\n"
        "      _markNative(wrappedToDataURL, 'toDataURL');\n"
        "      Object.defineProperty(hc, 'toDataURL', { value: wrappedToDataURL, writable: true, configurable: true });\n"
        "    }\n"
        "  }\n"
        "} catch (_) {}\n"
        "})();\n"
    )


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".duzk-", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, path)
    except Exception:
        with suppress(OSError):
            os.unlink(tmp_name)
        raise


def ensure_runtime_bridge_extension(
    profile_dir: str | Path,
    seed: int,
    profile: dict[str, Any] | None = None,
    *,
    engine_kind: str | None = None,
) -> Path | None:
    """Create/update per-profile zero-permission MAIN-world runtime bridge extension when needed.

    Returns the extension directory path for ``fingerprint_chromium``, or ``None`` for
    ``chromium_legacy`` (removing any leftover bridge directory).
    """
    bridge_dir = Path(profile_dir) / BRIDGE_DIR_NAME
    if not needs_runtime_bridge(engine_kind):
        if bridge_dir.exists():
            shutil.rmtree(bridge_dir, ignore_errors=True)
        return None

    script = build_stealth_init_script(seed, profile, engine_kind=str(engine_kind or ""))
    if not script:
        return None

    manifest = {
        "manifest_version": 3,
        "name": "DuzkEngine Runtime Parity Bridge",
        "version": "2.0.0",
        "description": "Local zero-permission hardware & screen coherence bridge for DuzkBrowser.",
        "permissions": [],
        "content_scripts": [
            {
                "matches": ["<all_urls>"],
                "js": ["bridge.js"],
                "run_at": "document_start",
                "world": "MAIN",
                "all_frames": True,
                "match_about_blank": True,
            }
        ],
    }
    bridge_dir.mkdir(parents=True, exist_ok=True)
    _atomic_write_text(bridge_dir / "manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
    _atomic_write_text(bridge_dir / "bridge.js", script)
    return bridge_dir
