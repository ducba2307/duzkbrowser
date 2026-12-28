# Adapted from CloakBrowser (MIT License, Copyright (c) 2026 CloakHQ) for DuzkBrowser.
"""Keyless Playwright persistent/standalone Chromium launcher for DuzkBrowser."""

from __future__ import annotations

import asyncio
import logging
import os
import platform
import secrets
import threading
import time
import uuid
from contextlib import suppress
from pathlib import Path
from typing import Any
from urllib.parse import quote, unquote, urlparse, urlunparse

from .engines import CloakLegacy146Adapter, get_adapter, proxy_privacy_args, resolve_browser_binary
from .geoip import resolve_proxy_exit_ip, resolve_proxy_geo_with_ip

logger = logging.getLogger("duzkbrowser.launcher")

IGNORE_DEFAULT_ARGS = ["--enable-automation", "--enable-unsafe-swiftshader"]
SEED_MIN, SEED_MAX = 10_000, 99_999
PRIMARY_SEED_FILE = ".duzkbrowser-seed"
LEGACY_SEED_FILE = ".cloakbrowser-seed"

_real_sleep = time.sleep
_SLEEP_PUMP_MIN_S = 0.1
_sleep_owners: dict[int, list[Any]] = {}
_VIEWPORT_UNSET = object()


def _pumping_sleep(seconds: float) -> None:
    owners = _sleep_owners.get(threading.get_ident())
    if owners and isinstance(seconds, (int, float)) and seconds >= _SLEEP_PUMP_MIN_S:
        owner = owners[-1]
        try:
            owner._sync(asyncio.sleep(seconds))
            return
        except Exception as exc:
            logger.debug("time.sleep fallback to real sleep: %s", exc)
            _untrack_sleep_owner(owner)
    _real_sleep(seconds)


def _track_sleep_owner(owner: Any) -> None:
    _sleep_owners.setdefault(threading.get_ident(), []).append(owner)
    if time.sleep is _real_sleep:
        time.sleep = _pumping_sleep


def _untrack_sleep_owner(owner: Any) -> None:
    for tid, owners in list(_sleep_owners.items()):
        owners[:] = [o for o in owners if o is not owner]
        if not owners:
            del _sleep_owners[tid]
    if not _sleep_owners and time.sleep is _pumping_sleep:
        time.sleep = _real_sleep


def pump_session(context: Any, stop_event: threading.Event, seconds: float = 0.6) -> bool:
    """Wait while delivering Playwright events; return False once the session is over.

    Playwright's sync API only processes "page closed" events while it is being driven,
    so waiting on ``stop_event`` alone never notices that the user closed the window.
    Must be called from the thread that launched ``context``.
    """
    deadline = time.monotonic() + seconds
    while not stop_event.is_set():
        try:
            if not context.pages:
                return False
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return True
            context._sync(asyncio.sleep(min(0.2, remaining)))
        except Exception as exc:
            logger.debug("Phiên trình duyệt đã kết thúc: %s", exc)
            return False
    return False


def _read_seed_file(path: Path) -> int | None:
    try:
        data = path.read_bytes()
        for _ in range(20):
            if data:
                break
            time.sleep(0.05)
            data = path.read_bytes()
    except FileNotFoundError:
        return None
    text = data.strip()
    if text.isdigit() and text.isascii() and SEED_MIN <= int(text) <= SEED_MAX:
        return int(text)
    with suppress(FileNotFoundError):
        path.unlink()
    return None


def persistent_seed_args(
    user_data_dir: str | os.PathLike,
    stealth_args: bool,
    args: list[str] | None,
) -> list[str] | None:
    """Resolve persistent profile seed favoring .duzkbrowser-seed with .cloakbrowser-seed fallback."""
    if not stealth_args or not user_data_dir:
        return args
    if any(a.split("=", 1)[0] == "--fingerprint" for a in (args or [])):
        return args

    profile = Path(os.fspath(user_data_dir))
    primary = profile / PRIMARY_SEED_FILE
    legacy = profile / LEGACY_SEED_FILE
    seed = _read_seed_file(primary) or _read_seed_file(legacy)
    if seed is None:
        profile.mkdir(parents=True, exist_ok=True)
        seed_val = secrets.randbelow(SEED_MAX - SEED_MIN + 1) + SEED_MIN
        tmp = profile / f"{PRIMARY_SEED_FILE}.{uuid.uuid4().hex}.tmp"
        content = f"{seed_val}\n"
        try:
            with open(tmp, "w", encoding="ascii", newline="\n") as fh:
                fh.write(content)
                fh.flush()
                os.fsync(fh.fileno())
            try:
                os.link(tmp, primary)
            except FileExistsError:
                pass
            except OSError:
                with suppress(FileExistsError):
                    with open(primary, "x", encoding="ascii", newline="\n") as fh:
                        fh.write(content)
        finally:
            with suppress(OSError):
                tmp.unlink()
        seed = _read_seed_file(primary)
        if seed is None:
            raise RuntimeError(f"Không thể tạo seed file tại {primary}")
    return [f"--fingerprint={seed}", *(args or [])]


def _ensure_proxy_scheme(proxy_url: str) -> str:
    return proxy_url if "://" in proxy_url else f"http://{proxy_url}"


def normalize_proxy_url(url: str) -> str:
    """Re-encode username/password credentials safely for Chromium --proxy-server."""
    normalized = _ensure_proxy_scheme(url.strip())
    try:
        parsed = urlparse(normalized)
        _ = parsed.port
    except ValueError:
        return normalized
    if parsed.username is None and parsed.password is None:
        return normalized
    enc_user = quote(unquote(parsed.username or ""), safe="")
    enc_pass = quote(unquote(parsed.password), safe="") if parsed.password is not None else None
    host = parsed.hostname or ""
    if ":" in host:
        host = f"[{host}]"
    userinfo = f"{enc_user}:{enc_pass}@" if enc_pass is not None else (f"{enc_user}@" if enc_user else "")
    netloc = f"{userinfo}{host}" + (f":{parsed.port}" if parsed.port is not None else "")
    return urlunparse((parsed.scheme, netloc, parsed.path, parsed.params, parsed.query, parsed.fragment))


def resolve_proxy_config(proxy: str | dict[str, Any] | None) -> tuple[dict[str, Any], list[str]]:
    """Convert proxy string/dict into Playwright kwargs and/or native Chromium flags."""
    if not proxy:
        return {}, []
    if isinstance(proxy, dict):
        server = str(proxy.get("server") or "").strip()
        if not server:
            return {}, []
        user = str(proxy.get("username") or "")
        password = str(proxy.get("password") or "")
        bypass = str(proxy.get("bypass") or "").strip()
        is_socks = server.lower().startswith(("socks5://", "socks5h://"))
        if is_socks or user:
            parsed = urlparse(_ensure_proxy_scheme(server))
            host = parsed.hostname or ""
            if ":" in host:
                host = f"[{host}]"
            auth = ""
            if user:
                enc_u = quote(user, safe="")
                enc_p = quote(password, safe="") if password else None
                auth = f"{enc_u}:{enc_p}@" if enc_p is not None else f"{enc_u}@"
            netloc = f"{auth}{host}" + (f":{parsed.port}" if parsed.port is not None else "")
            flag_url = urlunparse((parsed.scheme, netloc, parsed.path, "", "", ""))
            extra = [f"--proxy-server={flag_url}"]
            if bypass:
                extra.append(f"--proxy-bypass-list={bypass}")
            return {}, extra
        return {"proxy": proxy}, []

    raw = str(proxy).strip()
    if raw.lower().startswith(("socks5://", "socks5h://")) or "@" in raw:
        return {}, [f"--proxy-server={normalize_proxy_url(raw)}"]
    return {"proxy": {"server": _ensure_proxy_scheme(raw)}}, []


def _extract_proxy_url(proxy: str | dict[str, Any] | None) -> str | None:
    if not proxy:
        return None
    if isinstance(proxy, dict):
        server = str(proxy.get("server") or "").strip()
        if not server:
            return None
        user = str(proxy.get("username") or "")
        password = str(proxy.get("password") or "")
        if not user:
            return _ensure_proxy_scheme(server)
        parsed = urlparse(_ensure_proxy_scheme(server))
        host = parsed.hostname or ""
        if ":" in host:
            host = f"[{host}]"
        auth = f"{quote(user, safe='')}:{quote(password, safe='')}@" if password else f"{quote(user, safe='')}@"
        netloc = f"{auth}{host}" + (f":{parsed.port}" if parsed.port is not None else "")
        return urlunparse((parsed.scheme, netloc, parsed.path, "", "", ""))
    return normalize_proxy_url(str(proxy))


def maybe_resolve_geoip(
    geoip: bool,
    proxy: str | dict[str, Any] | None,
    timezone: str | None,
    locale: str | None,
    args: list[str] | None = None,
    *,
    strict: bool = False,
    timeout: float | None = None,
) -> tuple[str | None, str | None, str | None]:
    """Resolve timezone, locale, and WebRTC exit_ip from proxy IP when geoip is enabled."""
    if not geoip:
        return timezone, locale, None

    if timezone is None:
        timezone = _get_flag_value(args, "--fingerprint-timezone", "--timezone")
    if locale is None:
        locale = _get_flag_value(args, "--lang", "--fingerprint-locale")

    proxy_url = _extract_proxy_url(proxy) if proxy else None
    if timezone is not None and locale is not None:
        if not proxy_url:
            return timezone, locale, None
        try:
            exit_ip = resolve_proxy_exit_ip(proxy_url, timeout=timeout)
        except Exception as exc:
            if strict:
                raise
            logger.warning("Không lấy được WebRTC exit IP từ proxy: %s", exc)
            exit_ip = None
        return timezone, locale, exit_ip

    try:
        geo_tz, geo_locale, exit_ip = resolve_proxy_geo_with_ip(proxy_url, timeout=timeout)
        return timezone or geo_tz, locale or geo_locale, exit_ip
    except Exception as exc:
        if strict:
            raise
        logger.warning("Auto GeoIP bỏ qua do lỗi tra cứu (%s); giữ timezone/locale hồ sơ.", exc)
        return timezone, locale, None


def _get_flag_value(args: list[str] | None, *names: str) -> str | None:
    if not args:
        return None
    for arg in args:
        for name in names:
            prefix = f"{name}="
            if arg.startswith(prefix):
                return arg.split("=", 1)[1]
    return None


def _append_webrtc_exit_ip(args: list[str] | None, exit_ip: str | None) -> list[str]:
    result = list(args or [])
    if exit_ip and not any(a.startswith("--fingerprint-webrtc-ip") for a in result):
        result.append(f"--fingerprint-webrtc-ip={exit_ip}")
    return result


def build_args(
    stealth_args: bool,
    extra_args: list[str] | None,
    *,
    engine_kind: str = CloakLegacy146Adapter.kind,
    timezone: str | None = None,
    locale: str | None = None,
    headless: bool = True,
    extension_paths: list[str] | None = None,
    start_maximized: bool = False,
) -> list[str]:
    """Assemble deduplicated Chromium arguments with loopback CDP safety."""
    seen: dict[str, str] = {}
    adapter = get_adapter(engine_kind)

    if stealth_args:
        seed = secrets.randbelow(SEED_MAX - SEED_MIN + 1) + SEED_MIN
        for arg in adapter.build_fingerprint_args(seed):
            seen[arg.split("=", 1)[0]] = arg

    if not headless or platform.system() == "Windows":
        seen["--ignore-gpu-blocklist"] = "--ignore-gpu-blocklist"

    if platform.system() == "Windows":
        # Prevent Chromium 150+ AutoDeElevate from spawning a detached child and exiting parent 0.
        existing_df = seen.get("--disable-features", "")
        if existing_df:
            feats = [f.strip() for f in existing_df.split("=", 1)[-1].split(",") if f.strip()]
            if "AutoDeElevate" not in feats:
                feats.append("AutoDeElevate")
            seen["--disable-features"] = f"--disable-features={','.join(feats)}"
        else:
            seen["--disable-features"] = "--disable-features=AutoDeElevate"
        seen.setdefault("--edge-skip-compat-layer-relaunch", "--edge-skip-compat-layer-relaunch")

    if extra_args:
        for arg in extra_args:
            key = arg.split("=", 1)[0]
            seen[key] = arg

    for flag in adapter.build_locale_timezone_args(locale, timezone):
        key = flag.split("=", 1)[0]
        if key == "--accept-lang" and key in seen:
            continue
        seen[key] = flag

    if extension_paths:
        abs_paths = [os.path.abspath(p) for p in extension_paths]
        ext_val = ",".join(abs_paths)
        seen["--load-extension"] = f"--load-extension={ext_val}"
        seen["--disable-extensions-except"] = f"--disable-extensions-except={ext_val}"

    if "--remote-debugging-port" in seen:
        seen.setdefault("--remote-debugging-address", "--remote-debugging-address=127.0.0.1")

    if start_maximized and not any(
        k in seen for k in ("--start-maximized", "--window-size", "--window-position")
    ):
        seen["--start-maximized"] = "--start-maximized"

    return list(seen.values())


def _resolve_context_kwargs(
    user_agent: str | None,
    viewport: Any,
    color_scheme: str | None,
    kwargs: dict[str, Any],
) -> dict[str, Any]:
    out: dict[str, Any] = {}
    if user_agent:
        out["user_agent"] = user_agent
    if viewport is _VIEWPORT_UNSET or viewport is None:
        out["no_viewport"] = True
    else:
        out["viewport"] = viewport
    scheme = str(color_scheme or "").strip().lower()
    if scheme in ("light", "dark", "no-preference"):
        out["color_scheme"] = scheme
    clean_kwargs = dict(kwargs)
    raw_dpr = clean_kwargs.get("device_scale_factor")
    if raw_dpr in (None, "", 0, "0"):
        clean_kwargs.pop("device_scale_factor", None)
    else:
        with suppress(TypeError, ValueError):
            dpr_val = float(raw_dpr)
            if 0.5 <= dpr_val <= 4.0:
                clean_kwargs["device_scale_factor"] = dpr_val
            else:
                clean_kwargs.pop("device_scale_factor", None)
    out.update(clean_kwargs)
    if "no_viewport" in clean_kwargs and "viewport" in out:
        out.pop("viewport", None)
    if out.get("no_viewport"):
        out.pop("device_scale_factor", None)
    return out


def build_launch_options(
    *,
    headless: bool = True,
    proxy: str | dict[str, Any] | None = None,
    args: list[str] | None = None,
    stealth_args: bool = True,
    timezone: str | None = None,
    locale: str | None = None,
    geoip: bool = False,
    geoip_strict: bool = False,
    extension_paths: list[str] | None = None,
    browser_version: str | None = None,
    engine_kind: str | None = None,
    _suppress_maximize: bool = False,
    **kwargs: Any,
) -> dict[str, Any]:
    """Compose complete Playwright launch kwargs using DuzkBrowser keyless engine."""
    info = resolve_browser_binary(
        preferred_kind=engine_kind,
        preferred_version=browser_version,
    )
    if not info.get("installed") or not info.get("binary_path"):
        raise RuntimeError(info.get("error") or "Chưa tìm thấy lõi Chromium cục bộ.")

    active_kind = str(info.get("kind") or CloakLegacy146Adapter.kind)
    timezone, locale, exit_ip = maybe_resolve_geoip(
        geoip,
        proxy,
        timezone,
        locale,
        args,
        strict=geoip_strict,
    )
    proxy_kwargs, proxy_extra = resolve_proxy_config(proxy)
    merged_args = (
        _append_webrtc_exit_ip(args, exit_ip) + proxy_extra + proxy_privacy_args(active_kind, proxy)
    )

    chrome_args = build_args(
        stealth_args,
        merged_args,
        engine_kind=active_kind,
        timezone=timezone,
        locale=locale,
        headless=headless,
        extension_paths=extension_paths,
        start_maximized=not _suppress_maximize,
    )
    # Remove --no-sandbox if caller asked explicitly for chromium_sandbox=True
    if kwargs.get("chromium_sandbox"):
        chrome_args = [a for a in chrome_args if a != "--no-sandbox"]

    return {
        "executable_path": str(info["binary_path"]),
        "headless": headless,
        "args": chrome_args,
        "ignore_default_args": IGNORE_DEFAULT_ARGS,
        **proxy_kwargs,
        **kwargs,
    }


def humanize_browser(
    browser: Any,
    human_preset: str = "default",
    human_config: dict[str, Any] | None = None,
) -> None:
    """Apply isolated-world human-like pointer/keyboard behavior to a Playwright Browser."""
    from .human import patch_browser, resolve_config

    cfg = resolve_config(human_preset, human_config)
    patch_browser(browser, cfg)


def humanize_context(
    context: Any,
    human_preset: str = "default",
    human_config: dict[str, Any] | None = None,
) -> None:
    """Apply isolated-world human-like pointer/keyboard behavior to a Playwright BrowserContext."""
    from .human import patch_context, resolve_config

    cfg = resolve_config(human_preset, human_config)
    patch_context(context, cfg)


def launch_persistent_context(
    user_data_dir: str | os.PathLike,
    headless: bool = True,
    proxy: str | dict[str, Any] | None = None,
    args: list[str] | None = None,
    stealth_args: bool = True,
    user_agent: str | None = None,
    viewport: Any = _VIEWPORT_UNSET,
    locale: str | None = None,
    timezone: str | None = None,
    color_scheme: str | None = None,
    geoip: bool = False,
    geoip_strict: bool = False,
    humanize: bool = False,
    human_preset: str = "default",
    human_config: dict[str, Any] | None = None,
    extension_paths: list[str] | None = None,
    browser_version: str | None = None,
    engine_kind: str | None = None,
    profile: dict[str, Any] | None = None,
    **kwargs: Any,
) -> Any:
    """Launch persistent Chromium context cleanly without any third-party SDK or key."""
    from playwright.sync_api import sync_playwright
    from .stealth_runtime import build_stealth_init_script, needs_runtime_bridge

    if "timezone_id" in kwargs:
        timezone = kwargs.pop("timezone_id") if timezone is None else timezone
        kwargs.pop("timezone_id", None)

    resolved_info = resolve_browser_binary(
        preferred_kind=engine_kind,
        preferred_version=browser_version,
    )
    active_kind = str(resolved_info.get("kind") or CloakLegacy146Adapter.kind)

    seed_args = persistent_seed_args(user_data_dir, stealth_args, args)
    opts = build_launch_options(
        headless=headless,
        proxy=proxy,
        args=seed_args,
        stealth_args=stealth_args,
        timezone=timezone,
        locale=locale,
        geoip=geoip,
        geoip_strict=geoip_strict,
        extension_paths=extension_paths,
        browser_version=browser_version,
        engine_kind=engine_kind,
        _suppress_maximize=(viewport is not _VIEWPORT_UNSET or "no_viewport" in kwargs),
        **_resolve_context_kwargs(user_agent, viewport, color_scheme, kwargs),
    )

    pw = sync_playwright().start()
    try:
        context = pw.chromium.launch_persistent_context(
            user_data_dir=os.fspath(user_data_dir),
            **opts,
        )
        if needs_runtime_bridge(active_kind):
            seed_val = 42424
            if isinstance(profile, dict) and isinstance(profile.get("fingerprint_seed"), int):
                seed_val = int(profile["fingerprint_seed"])
            else:
                raw_seed = _get_flag_value(seed_args, "--fingerprint")
                if raw_seed and raw_seed.isdigit():
                    seed_val = int(raw_seed)
            init_script = build_stealth_init_script(seed_val, profile, engine_kind=active_kind)
            if init_script and hasattr(context, "add_init_script"):
                context.add_init_script(init_script)
    except Exception:
        with suppress(Exception):
            pw.stop()
        raise

    original_close = context.close

    def _close_with_cleanup(*, reason: str | None = None) -> None:
        try:
            if reason is None:
                original_close()
            else:
                original_close(reason=reason)
        finally:
            _untrack_sleep_owner(context)
            with suppress(Exception):
                pw.stop()

    context.close = _close_with_cleanup
    _track_sleep_owner(context)

    if humanize:
        humanize_context(context, human_preset=human_preset, human_config=human_config)

    return context
