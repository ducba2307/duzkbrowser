"""Keyless Engine Adapter Registry & GitHub Release Installer for DuzkBrowser."""

from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import shutil
import sys
import tempfile
import uuid
import zipfile
from contextlib import suppress
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import urlparse


APP_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_ENGINE_KIND = "chromium_legacy"
ADRYFISH_RELEASES_API = "https://api.github.com/repos/adryfish/fingerprint-chromium/releases?per_page=8"
STORAGE_QUOTA_BUCKETS: tuple[int, ...] = (
    8_192,
    12_288,
    16_384,
    20_480,
    24_576,
    32_768,
    40_960,
    49_152,
    65_536,
    81_920,
    98_304,
    131_072,
    163_840,
    196_608,
    262_144,
    327_680,
)
VALID_WEBRTC_POLICIES: tuple[str, ...] = (
    "default",
    "default_public_interface_only",
    "default_public_and_private_interfaces",
    "disable_non_proxied_udp",
)

_TRANSIENT_RENAME_ATTEMPTS = 10
_TRANSIENT_RENAME_DELAY = 0.25
_DOWNLOAD_TIMEOUT_S = 180.0


@dataclass(frozen=True)
class EngineInstall:
    """Represents a locally installed headless/headed browser binary."""

    kind: str
    version: str
    binary_path: str
    cache_dir: str
    label: str
    keyless: bool = True
    core_version: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class RemoteReleaseInfo:
    """Metadata for a downloadable keyless upstream release."""

    kind: str
    version: str
    tag_name: str
    download_url: str
    asset_name: str
    sha256: str = ""
    size_bytes: int = 0
    published_at: str = ""
    notes: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class EngineAdapter(Protocol):
    """Protocol for DuzkBrowser browser engine adapters."""

    kind: str
    label: str

    def detect_installed(self, cache_roots: list[Path]) -> list[EngineInstall]: ...

    def build_fingerprint_args(
        self,
        seed: int,
        profile: dict[str, Any] | None = None,
        *,
        binary_version: str = "",
        fonts_dir: Path | None = None,
    ) -> list[str]: ...

    def build_locale_timezone_args(
        self,
        locale: str | None,
        timezone: str | None,
    ) -> list[str]: ...


def default_cache_roots(app_root: Path | None = None) -> list[Path]:
    """Return ordered unique cache roots checking DuzkBrowserData and CloakBrowserData."""
    base = (app_root or APP_ROOT).resolve()
    candidates: list[Path] = []
    for env_name in ("DUZK_CACHE_DIR", "CLOAKBROWSER_CACHE_DIR"):
        raw = os.environ.get(env_name, "").strip()
        if raw:
            candidates.append(Path(raw).resolve())

    candidates.extend(
        [
            base / "engines",
            Path("D:/VIBECODE/DuzkBrowser/engines"),
            base.parent / "DuzkBrowserData" / "cache",
            base.parent / "CloakBrowserData" / "cache",
            Path("D:/VIBECODE/DuzkBrowserData/cache"),
            Path("D:/VIBECODE/CloakBrowserData/cache"),
            Path("D:/DuzkBrowserData/cache"),
            Path("D:/CloakBrowserData/cache"),
            base / "engine",
            Path.home() / ".duzkbrowser" / "cache",
        ]
    )
    local_app = os.environ.get("LOCALAPPDATA", "").strip()
    if local_app:
        candidates.append(Path(local_app) / "DuzkBrowser" / "cache")

    seen: set[str] = set()
    roots: list[Path] = []
    for path in candidates:
        norm = os.path.normcase(os.path.abspath(str(path)))
        if norm not in seen:
            seen.add(norm)
            roots.append(path)
    return roots


def preferred_download_cache_root(app_root: Path | None = None) -> Path:
    """Return writable primary cache directory for storing newly downloaded engines."""
    for root in default_cache_roots(app_root):
        if root.is_dir():
            return root
    base = (app_root or APP_ROOT).resolve()
    primary = base / "engines"
    primary.mkdir(parents=True, exist_ok=True)
    return primary


def engine_config_path(data_root: Path | None = None) -> Path:
    """Location of persisted engine adapter preference."""
    if data_root is not None:
        return Path(data_root) / "engine-config.json"
    env_data = os.environ.get("DUZK_DATA_DIR", "").strip()
    if env_data:
        return Path(env_data) / "engine-config.json"
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        for cand in (exe_dir.parent.parent / "data", exe_dir.parent / "data", exe_dir / "data"):
            if cand.exists():
                return cand / "engine-config.json"
    return (APP_ROOT / "data") / "engine-config.json"


def load_engine_config(data_root: Path | None = None) -> dict[str, Any]:
    """Load selected engine adapter preferences with safe defaults."""
    path = engine_config_path(data_root)
    defaults: dict[str, Any] = {
        "preferred_kind": DEFAULT_ENGINE_KIND,
        "preferred_version": "",
        "updated_at": "",
    }
    if not path.is_file():
        return defaults
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(loaded, dict):
            return {**defaults, **loaded}
    except (OSError, json.JSONDecodeError):
        pass
    return defaults


def save_engine_config(config: dict[str, Any], data_root: Path | None = None) -> dict[str, Any]:
    """Atomically persist engine adapter selection."""
    path = engine_config_path(data_root)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "preferred_kind": str(config.get("preferred_kind") or DEFAULT_ENGINE_KIND),
        "preferred_version": str(config.get("preferred_version") or "").strip(),
        "updated_at": datetime.now().isoformat(timespec="seconds"),
    }
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)
    return payload


def parse_version_tuple(version: str) -> tuple[int, ...]:
    """Extract numeric version tuple safely even when suffixes like '-pro' exist."""
    cleaned = re.split(r"[-+_a-zA-Z]", (version or "").strip(), maxsplit=1)[0]
    parts = [int(p) for p in cleaned.split(".") if p.isdigit()]
    return tuple(parts) if parts else (0,)


def extract_major_version(version: str) -> str:
    """Return leading Chromium major version string (e.g. '146', '150') or ''."""
    tup = parse_version_tuple(version)
    return str(tup[0]) if tup and tup[0] > 0 else ""


def deterministic_storage_quota(seed: int) -> int:
    """Compute realistic deterministic navigator.storage quota (MB) from seed."""
    return STORAGE_QUOTA_BUCKETS[abs(int(seed)) % len(STORAGE_QUOTA_BUCKETS)]


def align_brand_version(brand: str, configured_version: str, binary_version: str) -> str:
    """Align Chrome/Edge brand version major number to match active Chromium engine."""
    ver = (configured_version or "").strip()
    eng_major = extract_major_version(binary_version)
    if not eng_major:
        return ver
    brand_lower = (brand or "").strip().lower()
    if brand_lower not in ("chrome", "edge"):
        return ver
    if not ver:
        if brand_lower == "chrome":
            parts = [str(p) for p in parse_version_tuple(binary_version)[:4]]
            while len(parts) < 4:
                parts.append("0")
            return ".".join(parts)
        return ver
    parts = ver.split(".")
    if parts and parts[0].isdigit() and parts[0] != eng_major:
        if brand_lower == "chrome":
            eng_parts = [str(p) for p in parse_version_tuple(binary_version)[:4]]
            while len(eng_parts) < 4:
                eng_parts.append("0")
            return ".".join(eng_parts)
        parts[0] = eng_major
        return ".".join(parts)
    return ver


def _platform_executable_relpaths() -> tuple[Path, ...]:
    if platform.system() == "Darwin":
        return (Path("Chromium.app/Contents/MacOS/Chromium"), Path("chrome"))
    if platform.system() == "Windows":
        return (Path("chrome.exe"),)
    return (Path("chrome"),)


def _find_exe_in_dir(entry: Path) -> Path | None:
    for rel in _platform_executable_relpaths():
        cand = entry / rel
        if cand.is_file():
            return cand
    return None


_MANIFEST_VER_RE = re.compile(r"^(\d+\.\d+\.\d+\.\d+)\.manifest$", re.IGNORECASE)


def _detect_manifest_version(entry: Path) -> str:
    """Return actual Chromium PE/manifest version inside *entry* (e.g. '150.0.7871.186'), or ''."""
    with suppress(OSError):
        for child in entry.iterdir():
            if child.is_file():
                m = _MANIFEST_VER_RE.match(child.name)
                if m:
                    return m.group(1)
    return ""


def _resolve_storage_quota(seed: int, profile: dict[str, Any] | None = None) -> int:
    """Resolve storage quota (MB), honoring valid explicit override before deterministic bucket."""
    if profile:
        raw_quota = profile.get("fp_storage_quota")
        if raw_quota not in (None, "", 0, "0"):
            with suppress(TypeError, ValueError):
                quota = int(raw_quota)
                if 1_024 <= quota <= 2_097_152:
                    return quota
    return deterministic_storage_quota(seed)


def _resolve_taskbar_height(profile: dict[str, Any]) -> int:
    """Resolve Windows taskbar height (px), honoring explicit override when set."""
    raw_height = profile.get("fp_taskbar_height")
    if raw_height not in (None, "", "auto"):
        with suppress(TypeError, ValueError):
            height = int(raw_height)
            if 0 <= height <= 128:
                return height
    raw = str(profile.get("fp_platform_version") or "").strip()
    major = int(raw.split(".")[0]) if raw and raw.split(".")[0].isdigit() else 15
    # Win11 exposes 48px taskbar; Win10 (platformVersion 10.x) exposes 40px.
    return 48 if major >= 13 else 40


def _resolve_platform_value(profile: dict[str, Any] | None) -> str:
    persona = str((profile or {}).get("persona") or "windows").strip().lower()
    if persona == "macos":
        return "macos"
    if persona == "linux":
        return "linux"
    return "windows"


def _append_runtime_env_args(args: list[str], profile: dict[str, Any] | None) -> None:
    """Append coherent runtime environment flags shared across Chromium engine adapters."""
    if not profile:
        return

    color_scheme = str(profile.get("fp_color_scheme") or "").strip().lower()
    if color_scheme == "dark" and "--force-dark-mode" not in args:
        args.append("--force-dark-mode")

    device_mode = str(profile.get("device_mode") or "desktop").strip().lower()
    # Never zoom desktop Chromium UI via --force-device-scale-factor (causes 150-200% zoom on 1080p
    # monitors and breaks screen/availWidth geometry + triggers crashes on FP158). Only apply
    # --force-device-scale-factor for mobile emulation or explicit opt-in fp_force_scale_factor=True.
    raw_dpr = profile.get("fp_dpr")
    if (device_mode.startswith("mobile_") or bool(profile.get("fp_force_scale_factor"))) and raw_dpr not in (
        None,
        "",
        0,
        "0",
        "0.0",
    ):
        with suppress(TypeError, ValueError):
            dpr = float(raw_dpr)
            if 0.5 <= dpr <= 4.0 and not any(a.startswith("--force-device-scale-factor=") for a in args):
                args.append(f"--force-device-scale-factor={dpr:g}")

    webrtc_policy = str(profile.get("fp_webrtc_policy") or "").strip().lower()
    if webrtc_policy and webrtc_policy != "default" and webrtc_policy in VALID_WEBRTC_POLICIES:
        if not any(a.startswith("--force-webrtc-ip-handling-policy=") for a in args):
            args.append(f"--force-webrtc-ip-handling-policy={webrtc_policy}")

    if device_mode.startswith("mobile_") and "--touch-events=enabled" not in args:
        args.append("--touch-events=enabled")

    accept_lang = str(profile.get("fp_accept_lang") or "").strip()
    if accept_lang and not any(a.startswith("--accept-lang=") for a in args):
        args.append(f"--accept-lang={accept_lang}")


def proxy_privacy_args(engine_kind: str, proxy: Any) -> list[str]:
    """Flags that keep WebRTC inside the proxy on engines without a WebRTC IP override.

    fingerprint-chromium has no ``--fingerprint-webrtc-ip``, ignores the
    ``--force-webrtc-ip-handling-policy`` name, and sends UDP around the proxy when
    ``--webrtc-ip-handling-policy=default_public_interface_only`` is used.
    """
    if proxy and engine_kind == FingerprintChromiumAdapter.kind:
        return ["--webrtc-ip-handling-policy=disable_non_proxied_udp"]
    return []


class CloakLegacy146Adapter:
    """Adapter for bundled offline keyless Cloak-era Chromium builds (e.g. 146.0.7680.177.5)."""

    kind = "chromium_legacy"
    label = "Chromium 146 Offline (Keyless)"

    def detect_installed(self, cache_roots: list[Path]) -> list[EngineInstall]:
        found: list[EngineInstall] = []
        seen_paths: set[str] = set()
        for root in cache_roots:
            if not root.is_dir():
                continue
            for entry in root.iterdir():
                if not entry.is_dir() or not entry.name.startswith("chromium-"):
                    continue
                exe = _find_exe_in_dir(entry)
                if exe is None:
                    continue
                norm = os.path.normcase(os.path.abspath(str(exe)))
                if norm in seen_paths:
                    continue
                seen_paths.add(norm)
                ver = entry.name[len("chromium-"):]
                ver_clean = ver[:-4] if ver.endswith("-pro") else ver
                core_ver = _detect_manifest_version(entry) or ver_clean
                found.append(
                    EngineInstall(
                        kind=self.kind,
                        version=ver_clean,
                        binary_path=str(exe),
                        cache_dir=str(entry),
                        label=f"{self.label} ({ver_clean})",
                        keyless=True,
                        core_version=core_ver,
                    )
                )
        found.sort(key=lambda item: parse_version_tuple(item.version), reverse=True)
        return found

    def build_fingerprint_args(
        self,
        seed: int,
        profile: dict[str, Any] | None = None,
        *,
        binary_version: str = "",
        fonts_dir: Path | None = None,
    ) -> list[str]:
        if not isinstance(seed, int) or not 10_000 <= seed <= 99_999:
            raise ValueError("Fingerprint seed không hợp lệ.")
        quota = _resolve_storage_quota(seed, profile)
        platform_val = _resolve_platform_value(profile)
        args = [
            f"--fingerprint={seed}",
            f"--fingerprint-platform={platform_val}",
            f"--fingerprint-storage-quota={quota}",
            "--disable-quic",
        ]
        if not profile:
            if platform_val == "windows":
                args.append("--fingerprint-taskbar-height=48")
            return args

        device_mode = str(profile.get("device_mode") or "desktop").strip().lower()
        if platform_val == "windows" and device_mode == "desktop":
            args.append(f"--fingerprint-taskbar-height={_resolve_taskbar_height(profile)}")

        custom_fonts = str(profile.get("fp_fonts_dir") or profile.get("fonts_dir") or "").strip()
        if custom_fonts and Path(custom_fonts).is_dir():
            args.append(f"--fingerprint-fonts-dir={custom_fonts}")
        elif fonts_dir and fonts_dir.is_dir() and any(fonts_dir.iterdir()):
            args.append(f"--fingerprint-fonts-dir={fonts_dir}")

        for key, flag in (
            ("fp_gpu_vendor", "--fingerprint-gpu-vendor"),
            ("fp_gpu_renderer", "--fingerprint-gpu-renderer"),
            ("fp_webrtc_ip", "--fingerprint-webrtc-ip"),
            ("fp_location", "--fingerprint-location"),
            ("fp_platform_version", "--fingerprint-platform-version"),
        ):
            val = str(profile.get(key) or "").strip()
            if val:
                args.append(f"{flag}={val}")

        for key, flag in (
            ("fp_hardware_concurrency", "--fingerprint-hardware-concurrency"),
            ("fp_device_memory", "--fingerprint-device-memory"),
            ("fp_screen_width", "--fingerprint-screen-width"),
            ("fp_screen_height", "--fingerprint-screen-height"),
        ):
            raw_val = profile.get(key)
            if raw_val not in (None, "", 0, "0"):
                with suppress(TypeError, ValueError):
                    num = int(raw_val)
                    if num > 0:
                        args.append(f"{flag}={num}")

        if "fp_noise" in profile:
            args.append("--fingerprint-noise" if profile.get("fp_noise") else "--fingerprint-noise=false")

        fp_brand = str(profile.get("fp_brand") or "").strip()
        if fp_brand:
            args.append(f"--fingerprint-brand={fp_brand}")
        fp_brand_ver = align_brand_version(
            fp_brand, str(profile.get("fp_brand_version") or ""), binary_version
        )
        if fp_brand_ver:
            args.append(f"--fingerprint-brand-version={fp_brand_ver}")
        _append_runtime_env_args(args, profile)
        return args

    def build_locale_timezone_args(
        self,
        locale: str | None,
        timezone: str | None,
    ) -> list[str]:
        flags: list[str] = []
        if timezone:
            flags.append(f"--fingerprint-timezone={timezone}")
        if locale:
            flags.extend([f"--lang={locale}", f"--fingerprint-locale={locale}"])
        return flags


class FingerprintChromiumAdapter:
    """Adapter for open-source adryfish/fingerprint-chromium builds (keyless GitHub releases)."""

    kind = "fingerprint_chromium"
    label = "Fingerprint-Chromium Open Source (GitHub)"

    def detect_installed(self, cache_roots: list[Path]) -> list[EngineInstall]:
        found: list[EngineInstall] = []
        seen_paths: set[str] = set()
        for root in cache_roots:
            if not root.is_dir():
                continue
            for entry in root.iterdir():
                if not entry.is_dir() or not entry.name.startswith("fingerprint-chromium-"):
                    continue
                exe = _find_exe_in_dir(entry)
                if exe is None:
                    continue
                norm = os.path.normcase(os.path.abspath(str(exe)))
                if norm in seen_paths:
                    continue
                seen_paths.add(norm)
                ver = entry.name[len("fingerprint-chromium-"):]
                core_ver = _detect_manifest_version(entry) or ver
                core_note = f"{ver} · core {core_ver}" if core_ver != ver else ver
                found.append(
                    EngineInstall(
                        kind=self.kind,
                        version=ver,
                        binary_path=str(exe),
                        cache_dir=str(entry),
                        label=f"{self.label} ({core_note})",
                        keyless=True,
                        core_version=core_ver,
                    )
                )
        found.sort(key=lambda item: parse_version_tuple(item.version), reverse=True)
        return found

    def build_fingerprint_args(
        self,
        seed: int,
        profile: dict[str, Any] | None = None,
        *,
        binary_version: str = "",
        fonts_dir: Path | None = None,
    ) -> list[str]:
        del fonts_dir
        if not isinstance(seed, int) or not 10_000 <= seed <= 99_999:
            raise ValueError("Fingerprint seed không hợp lệ.")
        persona = str((profile or {}).get("persona") or "windows").strip().lower()
        platform_val = "macos" if persona == "macos" else ("linux" if persona == "linux" else "windows")
        args = [
            f"--fingerprint={seed}",
            f"--fingerprint-platform={platform_val}",
            "--disable-quic",
        ]
        if not profile:
            return args

        for key, flag in (
            ("fp_platform_version", "--fingerprint-platform-version"),
            ("fp_location", "--fingerprint-location"),
        ):
            val = str(profile.get(key) or "").strip()
            if val:
                args.append(f"{flag}={val}")

        for key, flag in (
            ("fp_hardware_concurrency", "--fingerprint-hardware-concurrency"),
            ("fp_device_memory", "--fingerprint-memory"),
            ("fp_screen_width", "--fingerprint-screen-width"),
            ("fp_screen_height", "--fingerprint-screen-height"),
        ):
            raw_val = profile.get(key)
            if raw_val not in (None, "", 0, "0"):
                with suppress(TypeError, ValueError):
                    num = int(raw_val)
                    if num > 0:
                        args.append(f"{flag}={num}")

        raw_dpr = profile.get("fp_dpr")
        if raw_dpr not in (None, "", 0, "0", "0.0"):
            with suppress(TypeError, ValueError):
                dpr = float(raw_dpr)
                if 0.5 <= dpr <= 4.0:
                    args.append(f"--fingerprint-device-scale-factor={dpr:g}")

        fp_brand = str(profile.get("fp_brand") or "").strip()
        if fp_brand:
            args.append(f"--fingerprint-brand={fp_brand}")
        fp_brand_ver = align_brand_version(
            fp_brand, str(profile.get("fp_brand_version") or ""), binary_version
        )
        if fp_brand_ver:
            args.append(f"--fingerprint-brand-version={fp_brand_ver}")

        if profile.get("fp_noise") is False:
            args.append("--disable-spoofing=canvas,audio,clientrects,gpu")
        else:
            # adryfish/fingerprint-chromium 158 C++ canvas patch crashes renderers on iphey.com;
            # disable ONLY C++ canvas spoofing here and let duzk_engine.stealth_runtime provide
            # safe, deterministic Canvas 2D noise while preserving C++ audio/clientrects/gpu/brand.
            args.append("--disable-spoofing=canvas")
        _append_runtime_env_args(args, profile)
        return args

    def build_locale_timezone_args(
        self,
        locale: str | None,
        timezone: str | None,
    ) -> list[str]:
        flags: list[str] = []
        if timezone:
            flags.append(f"--timezone={timezone}")
        if locale:
            flags.extend([f"--lang={locale}", f"--accept-lang={locale}"])
        return flags

    def fetch_remote_releases(
        self,
        api_url: str | None = None,
        timeout: float = 20.0,
    ) -> list[RemoteReleaseInfo]:
        import httpx

        target_url = api_url or os.environ.get("DUZK_UPSTREAM_RELEASES_URL") or ADRYFISH_RELEASES_API
        headers = {
            "Accept": "application/vnd.github+json",
            "User-Agent": "DuzkBrowser/7.0",
        }
        with httpx.Client(timeout=timeout, follow_redirects=True) as client:
            resp = client.get(target_url, headers=headers)
            resp.raise_for_status()
            data = resp.json()

        if not isinstance(data, list):
            return []

        releases: list[RemoteReleaseInfo] = []
        for rel in data:
            if not isinstance(rel, dict) or rel.get("draft"):
                continue
            tag = str(rel.get("tag_name") or "").strip()
            assets = list(rel.get("assets") or [])
            chosen = _pick_windows_zip_asset(assets)
            if not chosen:
                continue
            sha = _extract_asset_sha256(chosen, assets)
            ver = tag.lstrip("v")
            releases.append(
                RemoteReleaseInfo(
                    kind=self.kind,
                    version=ver,
                    tag_name=tag,
                    download_url=str(chosen.get("browser_download_url") or ""),
                    asset_name=str(chosen.get("name") or ""),
                    sha256=sha,
                    size_bytes=int(chosen.get("size") or 0),
                    published_at=str(rel.get("published_at") or ""),
                    notes=str(rel.get("name") or tag),
                )
            )
        releases.sort(key=lambda r: parse_version_tuple(r.version), reverse=True)
        return releases

    def install_release(
        self,
        release: RemoteReleaseInfo,
        *,
        cache_root: Path | None = None,
        require_sha256: bool = False,
        timeout: float = _DOWNLOAD_TIMEOUT_S,
    ) -> EngineInstall:
        import httpx

        _validate_download_url(release.download_url)
        dest_root = cache_root or preferred_download_cache_root()
        dest_root.mkdir(parents=True, exist_ok=True)
        target_dir = dest_root / f"fingerprint-chromium-{release.version}"

        expected_sha = (release.sha256 or "").strip().lower()
        if require_sha256 and not expected_sha:
            raise ValueError(f"Release {release.version} thiếu SHA-256 digest để kiểm chứng.")

        partial_root = dest_root / f".partial-{uuid.uuid4().hex}"
        partial_root.mkdir(parents=True, exist_ok=True)
        zip_path = partial_root / (release.asset_name or "engine.zip")
        extract_dir = partial_root / "extracted"
        extract_dir.mkdir(parents=True, exist_ok=True)

        try:
            digest = hashlib.sha256()
            with httpx.stream("GET", release.download_url, follow_redirects=True, timeout=timeout) as resp:
                resp.raise_for_status()
                with zip_path.open("wb") as fh:
                    for chunk in resp.iter_bytes(chunk_size=131_072):
                        fh.write(chunk)
                        digest.update(chunk)

            actual_sha = digest.hexdigest().lower()
            if expected_sha and actual_sha != expected_sha:
                raise RuntimeError(
                    f"SHA-256 mismatch for {release.asset_name}: expected {expected_sha}, got {actual_sha}"
                )

            _safe_extract_zip(zip_path, extract_dir)
            payload_dir = _locate_chrome_payload_dir(extract_dir)
            if payload_dir is None:
                raise RuntimeError("Gói tải về không chứa chrome.exe hợp lệ.")

            if target_dir.exists():
                backup_dir = dest_root / f".old-{target_dir.name}-{uuid.uuid4().hex[:6]}"
                _rename_with_retry(target_dir, backup_dir)
                shutil.rmtree(backup_dir, ignore_errors=True)
            _rename_with_retry(payload_dir, target_dir)

            exe = _find_exe_in_dir(target_dir)
            if exe is None:
                raise RuntimeError(f"Không tìm thấy executable trong {target_dir}")
            core_ver = _detect_manifest_version(target_dir) or release.version
            core_note = f"{release.version} · core {core_ver}" if core_ver != release.version else release.version
            return EngineInstall(
                kind=self.kind,
                version=release.version,
                binary_path=str(exe),
                cache_dir=str(target_dir),
                label=f"{self.label} ({core_note})",
                keyless=True,
                core_version=core_ver,
            )
        finally:
            shutil.rmtree(partial_root, ignore_errors=True)


class CamoufoxSlotAdapter:
    """Future-ready adapter slot for Camoufox (Gecko C++ antidetect)."""

    kind = "camoufox_slot"
    label = "Camoufox Firefox Slot (Tương lai)"

    def detect_installed(self, cache_roots: list[Path]) -> list[EngineInstall]:
        del cache_roots
        camoufox_root = Path.home() / ".cache" / "camoufox"
        exe = camoufox_root / ("camoufox.exe" if platform.system() == "Windows" else "camoufox")
        if exe.is_file():
            return [
                EngineInstall(
                    kind=self.kind,
                    version="local",
                    binary_path=str(exe),
                    cache_dir=str(camoufox_root),
                    label=self.label,
                    keyless=True,
                )
            ]
        return []

    def build_fingerprint_args(
        self,
        seed: int,
        profile: dict[str, Any] | None = None,
        *,
        binary_version: str = "",
        fonts_dir: Path | None = None,
    ) -> list[str]:
        del seed, profile, binary_version, fonts_dir
        return []

    def build_locale_timezone_args(
        self,
        locale: str | None,
        timezone: str | None,
    ) -> list[str]:
        del locale, timezone
        return []


ADAPTERS: dict[str, EngineAdapter] = {
    CloakLegacy146Adapter.kind: CloakLegacy146Adapter(),
    FingerprintChromiumAdapter.kind: FingerprintChromiumAdapter(),
    CamoufoxSlotAdapter.kind: CamoufoxSlotAdapter(),
}


def engine_capabilities(kind: str | None = None, *, with_runtime_bridge: bool = False) -> dict[str, bool]:
    """Return supported anti-detect spoofing capabilities for an engine kind."""
    norm = (kind or DEFAULT_ENGINE_KIND).strip()
    if norm == FingerprintChromiumAdapter.kind:
        if with_runtime_bridge:
            return {
                "gpu_spoof": True,
                "storage_quota": True,
                "taskbar_height": True,
                "fonts_dir": False,
                "webrtc_ip": False,
                "screen_override": True,
                "noise_flag": True,
                "timezone_flag": True,
                "locale_flag": True,
                "brand_override": True,
                "runtime_bridge": True,
            }
        return {
            "gpu_spoof": False,
            "storage_quota": False,
            "taskbar_height": False,
            "fonts_dir": False,
            "webrtc_ip": False,
            "screen_override": False,
            "noise_flag": True,
            "timezone_flag": True,
            "locale_flag": True,
            "brand_override": True,
            "runtime_bridge": False,
        }
    if norm == CamoufoxSlotAdapter.kind:
        return {
            "gpu_spoof": False,
            "storage_quota": False,
            "taskbar_height": False,
            "fonts_dir": False,
            "webrtc_ip": False,
            "screen_override": False,
            "noise_flag": False,
            "timezone_flag": False,
            "locale_flag": False,
            "brand_override": False,
            "runtime_bridge": False,
        }
    return {
        "gpu_spoof": True,
        "storage_quota": True,
        "taskbar_height": True,
        "fonts_dir": True,
        "webrtc_ip": True,
        "screen_override": True,
        "noise_flag": True,
        "timezone_flag": True,
        "locale_flag": True,
        "brand_override": True,
        "runtime_bridge": False,
    }


def get_adapter(kind: str | None = None) -> EngineAdapter:
    """Return engine adapter by kind, defaulting safely to CloakLegacy146Adapter."""
    return ADAPTERS.get((kind or "").strip(), ADAPTERS[DEFAULT_ENGINE_KIND])


def list_installed_engines(cache_roots: list[Path] | None = None) -> list[EngineInstall]:
    """Scan local cache roots across all registered adapters."""
    roots = cache_roots if cache_roots is not None else default_cache_roots()
    installs: list[EngineInstall] = []
    for adapter in ADAPTERS.values():
        installs.extend(adapter.detect_installed(roots))
    return installs


def resolve_browser_binary(
    info: dict[str, Any] | None = None,
    *,
    preferred_kind: str | None = None,
    preferred_version: str | None = None,
    cache_roots: list[Path] | None = None,
) -> dict[str, Any]:
    """Resolve active keyless browser binary honoring override, config, and safe v146 fallback."""
    override = (os.environ.get("DUZK_BINARY_PATH") or os.environ.get("CLOAKBROWSER_BINARY_PATH") or "").strip()
    if override and Path(override).is_file():
        parent_name = Path(override).parent.name
        inferred_kind = "fingerprint_chromium" if "fingerprint-chromium" in parent_name else DEFAULT_ENGINE_KIND
        ver = parent_name.replace("fingerprint-chromium-", "").replace("chromium-", "").replace("-pro", "")
        return {
            "installed": True,
            "kind": inferred_kind,
            "version": ver or "custom",
            "binary_path": str(Path(override).resolve()),
            "cache_dir": str(Path(override).resolve().parent),
            "keyless": True,
            "label": "Custom Local Engine",
            "tier": "keyless",
            "platform": "windows-x64" if platform.system() == "Windows" else platform.system().lower(),
        }

    base = dict(info or {})
    if base.get("installed") and base.get("binary_path") and Path(str(base["binary_path"])).is_file():
        base.setdefault("kind", DEFAULT_ENGINE_KIND)
        base.setdefault("keyless", True)
        base.setdefault("tier", "keyless")
        return base

    cfg = load_engine_config()
    want_kind = preferred_kind or cfg.get("preferred_kind") or DEFAULT_ENGINE_KIND
    want_ver = (preferred_version if preferred_version is not None else cfg.get("preferred_version") or "").strip()
    installs = list_installed_engines(cache_roots=cache_roots)

    chosen: EngineInstall | None = None
    for item in installs:
        if item.kind == want_kind and (not want_ver or item.version == want_ver):
            chosen = item
            break
    if chosen is None and installs:
        # Prefer full-featured Chromium 146 Offline first, then other Chromium adapters before Camoufox.
        priority = {
            CloakLegacy146Adapter.kind: 0,
            FingerprintChromiumAdapter.kind: 1,
            CamoufoxSlotAdapter.kind: 2,
        }
        chosen = min(installs, key=lambda i: priority.get(i.kind, 9))

    if chosen is None:
        return {
            "installed": False,
            "kind": want_kind,
            "version": "",
            "binary_path": "",
            "cache_dir": "",
            "keyless": True,
            "tier": "keyless",
            "label": get_adapter(want_kind).label,
            "platform": "windows-x64" if platform.system() == "Windows" else platform.system().lower(),
            "error": "Chưa tìm thấy lõi Chromium cục bộ trong DuzkBrowserData/cache hoặc CloakBrowserData/cache.",
        }

    return {
        "installed": True,
        "kind": chosen.kind,
        "version": chosen.version,
        "core_version": chosen.core_version or chosen.version,
        "binary_path": chosen.binary_path,
        "cache_dir": chosen.cache_dir,
        "label": chosen.label,
        "keyless": True,
        "tier": "keyless",
        "platform": "windows-x64" if platform.system() == "Windows" else platform.system().lower(),
    }


def _pick_windows_zip_asset(assets: list[dict[str, Any]]) -> dict[str, Any] | None:
    best: dict[str, Any] | None = None
    for asset in assets:
        name = str(asset.get("name") or "").lower()
        if not name.endswith(".zip"):
            continue
        if "win" in name and ("64" in name or "x64" in name):
            return asset
        if "win" in name and best is None:
            best = asset
    return best


def _extract_asset_sha256(chosen: dict[str, Any], assets: list[dict[str, Any]]) -> str:
    digest = str(chosen.get("digest") or "")
    if digest.lower().startswith("sha256:"):
        return digest.split(":", 1)[1].strip().lower()
    del assets
    return ""


def _validate_download_url(url: str) -> None:
    parsed = urlparse((url or "").strip())
    if parsed.scheme.lower() != "https" or not parsed.netloc:
        raise ValueError(f"URL tải engine không hợp lệ (chỉ chấp nhận HTTPS): {url!r}")


def _safe_extract_zip(zip_path: Path, extract_dir: Path) -> None:
    dest_resolved = extract_dir.resolve()
    with zipfile.ZipFile(zip_path, "r") as zf:
        for member in zf.infolist():
            member_path = (dest_resolved / member.filename).resolve()
            if member_path != dest_resolved and dest_resolved not in member_path.parents:
                raise RuntimeError(f"Phát hiện đường dẫn nguy hiểm trong archive: {member.filename}")
        zf.extractall(dest_resolved)


def _locate_chrome_payload_dir(extract_dir: Path) -> Path | None:
    if _find_exe_in_dir(extract_dir) is not None:
        return extract_dir
    for sub in extract_dir.iterdir():
        if sub.is_dir() and _find_exe_in_dir(sub) is not None:
            return sub
    return None


def _rename_with_retry(src: Path, dst: Path) -> None:
    import time

    for attempt in range(_TRANSIENT_RENAME_ATTEMPTS):
        try:
            os.replace(src, dst)
            return
        except OSError:
            if attempt == _TRANSIENT_RENAME_ATTEMPTS - 1:
                raise
            time.sleep(_TRANSIENT_RENAME_DELAY)
