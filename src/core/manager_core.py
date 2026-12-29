from __future__ import annotations

import base64
import csv
import ctypes
import hashlib
import hmac
import io
import json
import math
import os
import re
import secrets
import shutil
import socket
import tempfile
import sys
import threading
import time
import uuid
import zipfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import suppress
from ctypes import wintypes
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote, unquote, urlparse

from xlsx_lite import read_dicts as read_xlsx_dicts
from xlsx_lite import write_table as write_xlsx_table


APP_VERSION = "7.0.0"

import account_vault
import duzk_engine
import fingerprint_pool as _fp_pool


def _resolve_app_root() -> Path:
    for env_name in ("DUZK_APP_DIR", "CLOAKBROWSER_APP_DIR"):
        if os.environ.get(env_name):
            return Path(os.environ[env_name]).resolve()

    base = Path(__file__).resolve().parent
    for candidate in (base, base.parent, base.parent.parent):
        if (candidate / "data").exists() or (candidate / "duzk_engine").exists():
            return candidate

    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        for candidate in [exe_dir.parent.parent, exe_dir.parent, exe_dir]:
            if (candidate / "data").exists():
                return candidate

    for candidate in [
        Path("D:/VIBECODE/DuzkBrowser"),
        Path("D:/VIBECODE/CloakBrowserApp"),
        Path("D:/DuzkBrowser"),
        Path("D:/CloakBrowserApp"),
    ]:
        if candidate.exists():
            return candidate

    return base


def _resolve_cache_root(app_root: Path) -> Path:
    for env_name in ("DUZK_CACHE_DIR", "CLOAKBROWSER_CACHE_DIR"):
        env_cache = os.environ.get(env_name)
        if env_cache and Path(env_cache).exists():
            return Path(env_cache).resolve()
    for candidate in duzk_engine.default_cache_roots(app_root):
        if candidate.exists():
            return candidate
    return app_root / "engines"


def _resolve_cloak_source(app_root: Path) -> Path:
    for candidate in [
        app_root / "archive" / "cloakbrowser-upstream",
        app_root.parent / "CloakBrowser",
        Path("D:/VIBECODE/CloakBrowser"),
        Path("D:/CloakBrowser"),
    ]:
        if candidate.exists():
            return candidate
    return app_root / "archive" / "cloakbrowser-upstream"


APP_ROOT = _resolve_app_root()
EXTENSIONS_ROOT = APP_ROOT / "extensions"
COOKIES_EXTENSION_DIR = EXTENSIONS_ROOT / "cookies-manager"
# "Urban Browser Guard" (Urban VPN) used to be bundled and attached to every profile.
# It reads all pages and was publicly reported for harvesting AI chats: never load it.
BLOCKED_EXTENSION_IDS = frozenset({"almalgbpmcfpdaopimbdchdliminoign"})
DATA_ROOT = APP_ROOT / "data"
os.environ.setdefault("DUZK_DATA_DIR", str(DATA_ROOT))
PROFILE_ROOT = DATA_ROOT / "profiles"
TRASH_ROOT = DATA_ROOT / "trash"
BACKUP_ROOT = DATA_ROOT / "backups"
BACKUP_INDEX_FILE = BACKUP_ROOT / "backup-index.json"
AUTO_BACKUP_ROOT = BACKUP_ROOT / "config-snapshots"
BROWSER_UPDATE_ROOT = BACKUP_ROOT / "browser-updates"
EXPORT_ROOT = DATA_ROOT / "exports"
CONFIG_FILE = DATA_ROOT / "profiles.json"
PROXY_FILE = DATA_ROOT / "proxies.json"
TEMPLATE_FILE = DATA_ROOT / "templates.json"
AUDIT_FILE = DATA_ROOT / "activity.jsonl"
RUNTIME_FILE = DATA_ROOT / "runtime-session.json"
DEFAULT_BOOKMARKS_FILE = DATA_ROOT / "default-bookmarks.json"
CACHE_ROOT = _resolve_cache_root(APP_ROOT)
duzk_fonts_dir = DATA_ROOT / "fonts"

DEFAULT_HOME = "https://www.google.com"

BUILTIN_DEFAULT_BOOKMARKS = [
    {"name": "Gmail", "url": "https://mail.google.com/"},
    {"name": "Facebook", "url": "https://www.facebook.com/"},
    {"name": "Instagram", "url": "https://www.instagram.com/"},
    {"name": "Threads", "url": "https://www.threads.net/"},
    {"name": "Meta AI", "url": "https://www.meta.ai/"},
    {"name": "2FA Live", "url": "https://2fa.live/"},
    {"name": "YouTube", "url": "https://www.youtube.com/"},
    {"name": "TikTok", "url": "https://www.tiktok.com/"},
    {"name": "Google", "url": "https://www.google.com/"},
    {"name": "Whoer (Kiểm tra IP & WebRTC)", "url": "https://whoer.net/"},
    {"name": "BrowserScan (Kiểm tra Fingerprint)", "url": "https://www.browserscan.net/"},
    {"name": "IPHey (Độ tin cậy trình duyệt)", "url": "https://iphey.com/"},
]


def _merge_creator_bookmarks() -> None:
    try:
        from warmup_presets import CREATOR_BOOKMARKS
    except Exception:
        return
    existing_urls = {
        str(item.get("url") or "").rstrip("/").lower()
        for item in BUILTIN_DEFAULT_BOOKMARKS
    }
    for item in CREATOR_BOOKMARKS:
        url = str(item.get("url") or "").strip()
        norm_url = url.rstrip("/").lower()
        if url and norm_url not in existing_urls:
            BUILTIN_DEFAULT_BOOKMARKS.append(dict(item))
            existing_urls.add(norm_url)


_merge_creator_bookmarks()

os.environ["DUZK_CACHE_DIR"] = str(CACHE_ROOT)
os.environ["CLOAKBROWSER_CACHE_DIR"] = str(CACHE_ROOT)


COUNTRY_LOCALE = {
    "VN": "vi-VN",
    "US": "en-US",
    "GB": "en-GB",
    "SG": "en-SG",
    "AU": "en-AU",
    "CA": "en-CA",
    "DE": "de-DE",
    "FR": "fr-FR",
    "JP": "ja-JP",
    "KR": "ko-KR",
    "TH": "th-TH",
    "ID": "id-ID",
    "MY": "ms-MY",
    "PH": "en-PH",
}


BUILTIN_TEMPLATES = [
    {
        "id": "general",
        "name": "Trình duyệt chung",
        "platform": "Khác",
        "home_url": DEFAULT_HOME,
        "group": "Cá nhân",
        "tags": ["chung"],
    },
    {
        "id": "google",
        "name": "Google / Gmail",
        "platform": "Google",
        "home_url": "https://accounts.google.com",
        "group": "Google",
        "tags": ["google"],
    },
    {
        "id": "facebook",
        "name": "Facebook",
        "platform": "Facebook",
        "home_url": "https://www.facebook.com",
        "group": "Mạng xã hội",
        "tags": ["facebook"],
    },
    {
        "id": "tiktok",
        "name": "TikTok Web",
        "platform": "TikTok",
        "home_url": "https://www.tiktok.com",
        "group": "Mạng xã hội",
        "tags": ["tiktok"],
    },
    {
        "id": "shopee",
        "name": "Shopee",
        "platform": "Shopee",
        "home_url": "https://shopee.vn",
        "group": "Thương mại điện tử",
        "tags": ["shopee"],
    },
]


def _merge_social_templates() -> None:
    try:
        from warmup_presets import SOCIAL_TEMPLATES
    except Exception:
        return
    existing_ids = {str(item.get("id") or "") for item in BUILTIN_TEMPLATES}
    for tpl in SOCIAL_TEMPLATES:
        tpl_id = str(tpl.get("id") or "")
        if tpl_id and tpl_id not in existing_ids:
            BUILTIN_TEMPLATES.append(dict(tpl))
            existing_ids.add(tpl_id)


_merge_social_templates()


class DATA_BLOB(ctypes.Structure):
    _fields_ = [
        ("cbData", wintypes.DWORD),
        ("pbData", ctypes.POINTER(ctypes.c_byte)),
    ]


def _blob(data: bytes):
    buffer = ctypes.create_string_buffer(data)
    return DATA_BLOB(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_byte))), buffer


def protect_secret(value: str) -> str:
    if not value:
        return ""
    if os.name != "nt":
        return base64.b64encode(value.encode("utf-8")).decode("ascii")
    in_blob, keepalive = _blob(value.encode("utf-8"))
    out_blob = DATA_BLOB()
    ok = ctypes.windll.crypt32.CryptProtectData(
        ctypes.byref(in_blob),
        "DuzkBrowser Manager secret",
        None,
        None,
        None,
        0,
        ctypes.byref(out_blob),
    )
    if not ok:
        raise ctypes.WinError()
    try:
        return base64.b64encode(ctypes.string_at(out_blob.pbData, out_blob.cbData)).decode("ascii")
    finally:
        ctypes.windll.kernel32.LocalFree(out_blob.pbData)
        del keepalive


def unprotect_secret(value: str) -> str:
    if not value:
        return ""
    encrypted = base64.b64decode(value.encode("ascii"))
    if os.name != "nt":
        return encrypted.decode("utf-8")
    in_blob, keepalive = _blob(encrypted)
    out_blob = DATA_BLOB()
    ok = ctypes.windll.crypt32.CryptUnprotectData(
        ctypes.byref(in_blob),
        None,
        None,
        None,
        None,
        0,
        ctypes.byref(out_blob),
    )
    if not ok:
        raise ctypes.WinError()
    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData).decode("utf-8")
    finally:
        ctypes.windll.kernel32.LocalFree(out_blob.pbData)
        del keepalive


PORTABLE_SECRET_FIELDS = ("proxy_password", "account_password", "account_2fa_secret")


def reveal_secret(value: str) -> str:
    """Decrypt a stored secret, or return "" when this Windows account cannot open it.

    Legacy plaintext is returned unchanged. Ciphertext is never returned: callers would
    otherwise type or display it as if it were the password.
    """
    if not value:
        return ""
    try:
        return unprotect_secret(value)
    except Exception:
        return "" if account_vault.is_encrypted_secret(value) else value


def export_portable_secrets(profile: dict) -> None:
    """Replace machine-bound ciphertext in ``profile`` with ``*_plain`` fields (in place)."""
    for field in PORTABLE_SECRET_FIELDS:
        stored = str(profile.pop(field, "") or "")
        plain = reveal_secret(stored)
        if stored and not plain:
            raise ValueError(
                f"Không giải mã được '{field}' trên máy này. Hãy nhập lại trong hồ sơ rồi backup."
            )
        profile[f"{field}_plain"] = plain


def restore_portable_secrets(profile: dict) -> None:
    """Re-encrypt ``*_plain`` fields for this machine (in place).

    Backups made before account secrets were portable still hold the source machine's
    ciphertext; it is kept when readable here, otherwise cleared and reported.
    """
    lost: list[str] = []
    for field in PORTABLE_SECRET_FIELDS:
        key = f"{field}_plain"
        if key in profile:
            profile[field] = protect_secret(str(profile.pop(key) or ""))
        elif profile.get(field) and not reveal_secret(str(profile[field])):
            profile[field] = ""
            lost.append(field)
    if lost:
        profile["last_error"] = (
            "Backup cũ tạo từ máy khác, không giải mã được: " + ", ".join(lost) + ". Hãy nhập lại."
        )


def ensure_dirs() -> None:
    for folder in (
        APP_ROOT,
        DATA_ROOT,
        PROFILE_ROOT,
        TRASH_ROOT,
        BACKUP_ROOT,
        AUTO_BACKUP_ROOT,
        BROWSER_UPDATE_ROOT,
        EXPORT_ROOT,
        CACHE_ROOT,
    ):
        folder.mkdir(parents=True, exist_ok=True)


def normalize_url(value: str) -> str:
    value = value.strip()
    if not value:
        return DEFAULT_HOME
    if "://" not in value:
        value = "https://" + value
    parsed = urlparse(value)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError("Địa chỉ trang bắt đầu không hợp lệ.")
    return value


def safe_launch_urls(values: list | None) -> list[str]:
    """Keep only http(s)/about:blank URLs so a stored value cannot become a Chromium flag."""
    urls: list[str] = []
    for value in values or []:
        text = str(value or "").strip()
        if not text:
            continue
        if text.lower() == "about:blank":
            urls.append("about:blank")
            continue
        with suppress(ValueError):
            urls.append(normalize_url(text))
    return urls or [DEFAULT_HOME]


def normalize_proxy_server(value: str) -> str:
    value = value.strip()
    if not value:
        return ""
    if "://" not in value:
        value = "http://" + value
    parsed = urlparse(value)
    if parsed.scheme not in {"http", "https", "socks5"} or not parsed.hostname:
        raise ValueError("Proxy phải có dạng host:port, http://host:port hoặc socks5://host:port.")
    if parsed.username or parsed.password:
        raise ValueError("Hãy nhập tài khoản và mật khẩu proxy ở hai ô riêng.")
    try:
        _ = parsed.port
    except ValueError as exc:
        raise ValueError("Cổng proxy không hợp lệ.") from exc
    return value


def build_proxy(item: dict) -> str | None:
    server = item.get("proxy_server", "").strip()
    if not server:
        return None
    username = item.get("proxy_username", "").strip()
    if not username:
        return server
    password = unprotect_secret(item.get("proxy_password", ""))
    parsed = urlparse(server)
    auth = quote(username, safe="")
    if password:
        auth += ":" + quote(password, safe="")
    host = parsed.hostname or ""
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    if parsed.port:
        host += f":{parsed.port}"
    return f"{parsed.scheme}://{auth}@{host}"


def mask_proxy(server: str) -> str:
    if not server:
        return "Không dùng"
    parsed = urlparse(server)
    host = parsed.hostname or server
    return f"{host}:{parsed.port}" if parsed.port else host


def profile_folder(profile_id: str) -> Path:
    try:
        normalized = str(uuid.UUID(profile_id))
    except (ValueError, AttributeError) as exc:
        raise ValueError("Mã hồ sơ không hợp lệ.") from exc
    return PROFILE_ROOT / normalized


def load_default_bookmarks() -> list[dict]:
    if not DEFAULT_BOOKMARKS_FILE.exists():
        save_default_bookmarks(BUILTIN_DEFAULT_BOOKMARKS)
        return [dict(item) for item in BUILTIN_DEFAULT_BOOKMARKS]
    try:
        data = json.loads(DEFAULT_BOOKMARKS_FILE.read_text(encoding="utf-8"))
        if isinstance(data, list):
            return data
    except (OSError, ValueError, json.JSONDecodeError):
        pass
    return [dict(item) for item in BUILTIN_DEFAULT_BOOKMARKS]


def save_default_bookmarks(bookmarks: list[dict]) -> None:
    ensure_dirs()
    temp = DEFAULT_BOOKMARKS_FILE.with_suffix(".tmp")
    cleaned: list[dict] = []
    for item in bookmarks:
        name = str(item.get("name", "")).strip()
        url = str(item.get("url", "")).strip()
        if url:
            if not (url.startswith("http://") or url.startswith("https://")):
                url = "https://" + url
            cleaned.append({"name": name or url, "url": url})
    temp.write_text(json.dumps(cleaned, ensure_ascii=False, indent=2), encoding="utf-8")
    temp.replace(DEFAULT_BOOKMARKS_FILE)


def sync_profile_bookmarks(
    folder: Path,
    bookmarks: list[dict] | None = None,
    *,
    show_bar: bool = True,
) -> None:
    """Inject/merge bookmarks and enable bookmark bar in a profile folder."""
    target_bookmarks = bookmarks if bookmarks is not None else load_default_bookmarks()
    if not target_bookmarks:
        return

    default_dir = folder / "Default"
    default_dir.mkdir(parents=True, exist_ok=True)
    bm_file = default_dir / "Bookmarks"

    now_timestamp = str(int(time.time() * 1000000) + 11644473600000000)
    data = None
    if bm_file.exists():
        try:
            data = json.loads(bm_file.read_text(encoding="utf-8"))
        except (OSError, ValueError, json.JSONDecodeError):
            data = None

    if not isinstance(data, dict) or "roots" not in data:
        data = {
            "checksum": "",
            "roots": {
                "bookmark_bar": {
                    "children": [],
                    "date_added": now_timestamp,
                    "date_modified": now_timestamp,
                    "id": "1",
                    "name": "Bookmarks bar",
                    "type": "folder",
                },
                "other": {
                    "children": [],
                    "date_added": now_timestamp,
                    "date_modified": "0",
                    "id": "2",
                    "name": "Other bookmarks",
                    "type": "folder",
                },
                "synced": {
                    "children": [],
                    "date_added": now_timestamp,
                    "date_modified": "0",
                    "id": "3",
                    "name": "Mobile bookmarks",
                    "type": "folder",
                },
            },
            "version": 1,
        }

    bar = data.setdefault("roots", {}).setdefault("bookmark_bar", {})
    children = bar.setdefault("children", [])

    existing_urls = {
        str(child.get("url", "")).rstrip("/").lower()
        for child in children
        if isinstance(child, dict)
    }

    max_id = 3
    for child in children:
        if isinstance(child, dict):
            try:
                cid = int(child.get("id", 0))
                if cid > max_id:
                    max_id = cid
            except (ValueError, TypeError):
                pass

    changed = False
    for item in target_bookmarks:
        name = str(item.get("name", "")).strip()
        url = str(item.get("url", "")).strip()
        if not url:
            continue
        if not (url.startswith("http://") or url.startswith("https://")):
            url = "https://" + url
        clean_url = url.rstrip("/").lower()
        if clean_url not in existing_urls:
            max_id += 1
            children.append(
                {
                    "date_added": now_timestamp,
                    "date_last_used": "0",
                    "guid": str(uuid.uuid4()),
                    "id": str(max_id),
                    "name": name or url,
                    "type": "url",
                    "url": url,
                }
            )
            existing_urls.add(clean_url)
            changed = True

    if changed or not bm_file.exists():
        temp_bm = bm_file.with_suffix(".tmp")
        temp_bm.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        temp_bm.replace(bm_file)

    if show_bar:
        pref_file = default_dir / "Preferences"
        pref_data = {}
        if pref_file.exists():
            try:
                pref_data = json.loads(pref_file.read_text(encoding="utf-8"))
            except (OSError, ValueError, json.JSONDecodeError):
                pref_data = {}
        if not isinstance(pref_data, dict):
            pref_data = {}
        bar_pref = pref_data.setdefault("bookmark_bar", {})
        if bar_pref.get("show_on_all_tabs") is not True:
            bar_pref["show_on_all_tabs"] = True
            temp_pref = pref_file.with_suffix(".tmp")
            temp_pref.write_text(json.dumps(pref_data, ensure_ascii=False, indent=2), encoding="utf-8")
            temp_pref.replace(pref_file)


def sync_all_profiles_bookmarks(store: ProfileStore, bookmarks: list[dict] | None = None) -> int:
    """Sync default bookmarks across all profile folders."""
    count = 0
    target_bookmarks = bookmarks if bookmarks is not None else load_default_bookmarks()
    for prof in store.profiles:
        folder = profile_folder(prof["id"])
        folder.mkdir(parents=True, exist_ok=True)
        prof_bookmarks = prof.get("bookmarks") or target_bookmarks
        sync_profile_bookmarks(folder, prof_bookmarks)
        count += 1
    return count


def new_seed() -> int:
    return secrets.randbelow(90_000) + 10_000


def secure_browser_args(
    seed: int,
    profile: dict | None = None,
    *,
    engine_kind: str | None = None,
    binary_version: str | None = None,
) -> list[str]:
    """Build deterministic keyless engine fingerprint flags without disabling Chromium sandbox."""
    if not isinstance(seed, int) or not 10_000 <= seed <= 99_999:
        raise ValueError("Fingerprint seed không hợp lệ.")
    if engine_kind is None or binary_version is None:
        info = resolve_browser_binary()
        engine_kind = engine_kind or str(info.get("kind") or duzk_engine.DEFAULT_ENGINE_KIND)
        binary_version = binary_version if binary_version is not None else str(
            info.get("core_version") or info.get("version") or ""
        )
    adapter = duzk_engine.get_adapter(engine_kind)
    fonts_dir = DATA_ROOT / "fonts"
    return adapter.build_fingerprint_args(
        seed,
        profile,
        binary_version=str(binary_version or ""),
        fonts_dir=fonts_dir if fonts_dir.is_dir() else None,
    )


def default_extension_paths() -> list[str]:
    return [str(COOKIES_EXTENSION_DIR)] if COOKIES_EXTENSION_DIR.is_dir() else []


def is_blocked_extension(path: str | Path) -> bool:
    """Match a blocked extension ID in any path segment (Windows or POSIX separators)."""
    parts = re.split(r"[\\/]+", str(path).lower())
    return any(part in BLOCKED_EXTENSION_IDS for part in parts)


def launch_extension_paths(profile: dict) -> list[str]:
    """Return the profile's existing extension folders, excluding blocked ones."""
    return [
        str(Path(path))
        for path in (profile.get("extensions") or [])
        if path and not is_blocked_extension(path) and Path(path).is_dir()
    ]


def build_profile_launch_kwargs(
    profile: dict,
    proxy: str | None,
    *,
    headless: bool,
    debug_port: int | None = None,
) -> dict[str, Any]:
    """Single source of truth for opening a saved profile through DuzkEngine.

    Every launch path must use this, so that one profile always presents one identity.
    """
    auto_geo = bool(proxy and profile.get("auto_geo", True))
    humanize_mode = str(profile.get("humanize_mode") or "default").strip().lower()
    humanize = humanize_mode in ("default", "careful")
    seed = profile.get("fingerprint_seed")
    has_seed = isinstance(seed, int) and 10_000 <= seed <= 99_999
    # Without a valid seed the engine keeps a per-folder one instead (stealth_args).
    args = list(secure_browser_args(seed, profile)) if has_seed else []
    if debug_port:
        args.extend(
            [f"--remote-debugging-port={int(debug_port)}", "--remote-debugging-address=127.0.0.1"]
        )
    return {
        "headless": bool(headless),
        "proxy": proxy,
        "geoip": auto_geo,
        "geoip_strict": False,
        "stealth_args": not has_seed,
        "chromium_sandbox": True,
        "locale": None if auto_geo else (profile.get("locale") or "vi-VN"),
        "timezone": None if auto_geo else (profile.get("timezone") or "Asia/Ho_Chi_Minh"),
        "viewport": None,
        "humanize": humanize,
        "human_preset": humanize_mode if humanize else "default",
        "extension_paths": launch_extension_paths(profile) or None,
        "args": args,
        "profile": profile,
        **_fp_pool.get_runtime_context_kwargs(profile),
    }


def profile_workflow_variables(
    profile: dict, variables: dict[str, Any] | None = None
) -> dict[str, Any]:
    """Return workflow variables plus the profile's 2FA secret and current OTP."""
    merged = dict(variables or {})
    secret = str(merged.get("account_2fa_secret") or "").strip() or reveal_secret(
        str(profile.get("account_2fa_secret") or "").strip()
    )
    if secret:
        merged["account_2fa_secret"] = secret
        with suppress(ValueError):
            merged.setdefault("otp", account_vault.generate_totp(secret)[0])
    return merged


def attach_cookies_extension_to_profiles(store: "ProfileStore") -> int:
    """Ensure the built-in Cookies Manager extension is attached to every profile."""
    if not COOKIES_EXTENSION_DIR.is_dir():
        return 0
    ext_path = str(COOKIES_EXTENSION_DIR)
    ext_norm = os.path.normcase(os.path.abspath(ext_path))
    updated = 0
    for prof in store.profiles:
        exts = list(prof.get("extensions") or [])
        existing_norms = {os.path.normcase(os.path.abspath(p)) for p in exts if p}
        if ext_norm not in existing_norms:
            exts.append(ext_path)
            prof["extensions"] = exts
            updated += 1
    if updated:
        store.save()
    return updated


def default_profile() -> dict:
    return {
        "name": "",
        "platform": "Khác",
        "group": "Cá nhân",
        "tags": [],
        "notes": "",
        "home_url": DEFAULT_HOME,
        "start_pages": [],
        "proxy_id": "",
        "proxy_server": "",
        "proxy_username": "",
        "proxy_password": "",
        "auto_geo": True,
        "locale": "vi-VN",
        "timezone": "Asia/Ho_Chi_Minh",
        "fingerprint_seed": new_seed(),
        "pinned": False,
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "last_opened_at": "",
        "last_closed_at": "",
        "last_error": "",
        "health": {},
        "extensions": default_extension_paths(),
        "bookmarks": [],
        "pin_hash": "",
        "last_ip_change_at": "",
        "persona": "windows",
        "portable_cookies": True,
        "windows_font_metrics": True,
        "transparent_proxy": False,
        "allow_3p_cookies": False,
        "fp_gpu_vendor": "",
        "fp_gpu_renderer": "",
        "fp_hardware_concurrency": "",
        "fp_device_memory": "",
        "fp_screen_width": "",
        "fp_screen_height": "",
        "fp_webrtc_ip": "",
        "fp_location": "",
        "fp_noise": False,
        "fp_brand": "",
        "fp_brand_version": "",
        "fp_platform_version": "",
        "fp_storage_quota": "",
        "fp_taskbar_height": "",
        "fp_fonts_dir": "",
        "fp_color_scheme": "auto",
        "fp_dpr": "",
        "fp_webrtc_policy": "default",
        "fp_accept_lang": "",
        "device_mode": "desktop",
        "mobile_preset": "",
        "humanize_mode": "default",
        "account_username": "",
        "account_email": "",
        "account_password": "",
        "account_2fa_secret": "",
        "account_recovery_email": "",
        "account_status": "Đang nuôi",
        "channel_url": "",
        "last_warmed_at": "",
        "detected_accounts": {},
        "detected_summary": "",
        "detected_searchable": "",
        "detected_at": "",
    }


class JsonStore:
    def __init__(self, path: Path, key: str):
        self.path = path
        self.key = key
        self.items: list[dict] = []
        self.recovery_event: dict = {}
        self.load()

    def _read_items(self, path: Path) -> list[dict]:
        payload = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(payload, dict) or not isinstance(payload.get(self.key, []), list):
            raise ValueError(f"File {path.name} không đúng cấu trúc.")
        return payload.get(self.key, [])

    def load(self) -> None:
        if not self.path.exists():
            self.items = []
            return
        try:
            self.items = self._read_items(self.path)
            return
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            corrupt_copy = self.path.with_suffix(f".corrupt-{int(time.time())}.json")
            with suppress(OSError):
                shutil.copy2(self.path, corrupt_copy)
            backup = self.path.with_suffix(".bak")
            try:
                self.items = self._read_items(backup)
                temp = self.path.with_suffix(".recovered.tmp")
                temp.write_text(
                    json.dumps(
                        {"version": 2, self.key: self.items},
                        ensure_ascii=False,
                        indent=2,
                    ),
                    encoding="utf-8",
                )
                temp.replace(self.path)
                self.recovery_event = {
                    "status": "restored",
                    "file": self.path.name,
                    "backup": str(backup),
                    "corrupt_copy": str(corrupt_copy),
                    "error": str(exc),
                }
            except (OSError, ValueError, json.JSONDecodeError) as backup_exc:
                self.items = []
                self.recovery_event = {
                    "status": "empty",
                    "file": self.path.name,
                    "backup": str(backup),
                    "corrupt_copy": str(corrupt_copy),
                    "error": f"{exc}; backup: {backup_exc}",
                }

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if self.path.exists():
            try:
                self._read_items(self.path)
                shutil.copy2(self.path, self.path.with_suffix(".bak"))
            except (OSError, ValueError, json.JSONDecodeError):
                pass
        temp = self.path.with_suffix(".tmp")
        temp.write_text(
            json.dumps({"version": 2, self.key: self.items}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        temp.replace(self.path)

    def get(self, item_id: str) -> dict | None:
        return next((item for item in self.items if item.get("id") == item_id), None)

    def remove(self, item_id: str) -> dict | None:
        item = self.get(item_id)
        if item:
            self.items = [entry for entry in self.items if entry.get("id") != item_id]
            self.save()
        return item


class RuntimeJournal:
    """Small atomic journal used to detect an interrupted manager session."""

    def __init__(self, path: Path = RUNTIME_FILE):
        self.path = path
        self.lock = threading.Lock()
        self.state = {
            "version": 1,
            "clean_shutdown": True,
            "active_profile_ids": [],
            "updated_at": "",
        }
        self._load()

    def _load(self) -> None:
        if not self.path.exists():
            return
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(payload, dict):
                self.state.update(payload)
        except (OSError, json.JSONDecodeError):
            self.state = {
                "version": 1,
                "clean_shutdown": True,
                "active_profile_ids": [],
                "updated_at": "",
            }

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.state["updated_at"] = datetime.now().isoformat(timespec="seconds")
        temp = self.path.with_suffix(".tmp")
        temp.write_text(
            json.dumps(self.state, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        temp.replace(self.path)

    def begin_session(self) -> list[str]:
        with self.lock:
            active = self.state.get("active_profile_ids", [])
            interrupted = (
                [str(item) for item in active if item]
                if self.state.get("clean_shutdown") is False and isinstance(active, list)
                else []
            )
            self.state = {
                "version": 1,
                "clean_shutdown": False,
                "active_profile_ids": [],
                "updated_at": "",
            }
            self._save()
            return list(dict.fromkeys(interrupted))

    def mark_active(self, profile_id: str) -> None:
        if not profile_id:
            return
        with self.lock:
            active = list(self.state.get("active_profile_ids", []))
            if profile_id not in active:
                active.append(profile_id)
            self.state["clean_shutdown"] = False
            self.state["active_profile_ids"] = active
            self._save()

    def mark_inactive(self, profile_id: str) -> None:
        with self.lock:
            self.state["active_profile_ids"] = [
                item
                for item in self.state.get("active_profile_ids", [])
                if item != profile_id
            ]
            self._save()

    def mark_clean(self) -> None:
        with self.lock:
            self.state["clean_shutdown"] = True
            self.state["active_profile_ids"] = []
            self._save()


class ProfileStore(JsonStore):
    def __init__(self, path: Path = CONFIG_FILE):
        super().__init__(path, "profiles")

    def load(self) -> None:
        super().load()
        self.profiles = self.items
        if self._migrate():
            self.save()

    def _migrate(self) -> bool:
        changed = False
        defaults = default_profile()
        seen_seeds: set[int] = set()
        for profile in self.items:
            for key, value in defaults.items():
                if key not in profile:
                    profile[key] = value.copy() if isinstance(value, list | dict) else value
                    changed = True
            seed = profile.get("fingerprint_seed")
            if not isinstance(seed, int) or seed < 10_000 or seed > 99_999 or seed in seen_seeds:
                seed = new_seed()
                while seed in seen_seeds:
                    seed = new_seed()
                profile["fingerprint_seed"] = seed
                changed = True
            seen_seeds.add(seed)
            extensions = profile.get("extensions") or []
            allowed = [path for path in extensions if not is_blocked_extension(path)]
            if len(allowed) != len(extensions):
                profile["extensions"] = allowed
                changed = True
            if isinstance(profile.get("tags"), str):
                profile["tags"] = [tag.strip() for tag in profile["tags"].split(",") if tag.strip()]
                changed = True
        self.profiles = self.items
        return changed

    def save(self) -> None:
        self.items = self.profiles
        super().save()

    def get(self, profile_id: str) -> dict | None:
        return next((item for item in self.profiles if item.get("id") == profile_id), None)

    def upsert(self, data: dict) -> dict:
        existing = self.get(data.get("id", ""))
        if existing:
            immutable_seed = existing["fingerprint_seed"]
            existing.update(data)
            existing["fingerprint_seed"] = immutable_seed
            result = existing
        else:
            result = default_profile()
            result.update(data)
            result["id"] = str(uuid.uuid4())
            result["fingerprint_seed"] = new_seed()
            used = {item.get("fingerprint_seed") for item in self.profiles}
            while result["fingerprint_seed"] in used:
                result["fingerprint_seed"] = new_seed()
            self.profiles.append(result)
        self.save()
        return result

    def clone_config(self, profile_id: str) -> dict:
        source = self.get(profile_id)
        if not source:
            raise ValueError("Không tìm thấy hồ sơ để nhân bản.")
        copied = {
            key: value
            for key, value in source.items()
            if key
            not in {
                "id",
                "fingerprint_seed",
                "created_at",
                "last_opened_at",
                "last_closed_at",
                "last_error",
                "health",
                "account_username",
                "account_email",
                "account_password",
                "account_2fa_secret",
                "account_recovery_email",
                "last_warmed_at",
                "detected_accounts",
                "detected_summary",
                "detected_searchable",
                "detected_at",
            }
        }
        copied["name"] = f"{source.get('name', 'Hồ sơ')} - bản sao"
        copied["pinned"] = False
        return self.upsert(copied)

    def create_many(self, records: list[dict]) -> list[dict]:
        created: list[dict] = []
        used_seeds = {item.get("fingerprint_seed") for item in self.profiles}
        for data in records:
            profile = default_profile()
            profile.update(data)
            profile.pop("id", None)
            profile["id"] = str(uuid.uuid4())
            profile["fingerprint_seed"] = new_seed()
            while profile["fingerprint_seed"] in used_seeds:
                profile["fingerprint_seed"] = new_seed()
            used_seeds.add(profile["fingerprint_seed"])
            self.profiles.append(profile)
            created.append(profile)
        if created:
            self.save()
        return created

    def bulk_update_metadata(
        self,
        profile_ids: list[str],
        *,
        group: str | None = None,
        add_tags: list[str] | None = None,
        apply_proxy: bool = False,
        proxy_id: str = "",
        pinned: bool | None = None,
    ) -> list[dict]:
        selected = set(profile_ids)
        updated: list[dict] = []
        for profile in self.profiles:
            if profile.get("id") not in selected:
                continue
            original_seed = profile.get("fingerprint_seed")
            if group is not None:
                profile["group"] = group.strip() or "Cá nhân"
            if add_tags:
                existing = [str(tag).strip() for tag in profile.get("tags", []) if str(tag).strip()]
                known = {tag.casefold() for tag in existing}
                for tag in add_tags:
                    value = str(tag).strip()
                    if value and value.casefold() not in known:
                        existing.append(value)
                        known.add(value.casefold())
                profile["tags"] = existing
            if apply_proxy:
                profile["proxy_id"] = proxy_id
            if pinned is not None:
                profile["pinned"] = pinned
            profile["fingerprint_seed"] = original_seed
            updated.append(profile)
        if updated:
            self.save()
        return updated

    def remove(self, profile_id: str) -> dict | None:
        profile = self.get(profile_id)
        if profile:
            self.profiles = [item for item in self.profiles if item.get("id") != profile_id]
            self.save()
        return profile


class ProxyStore(JsonStore):
    def __init__(self, path: Path = PROXY_FILE):
        super().__init__(path, "proxies")

    def load(self) -> None:
        super().load()
        self.proxies = self.items

    def save(self) -> None:
        self.items = self.proxies
        super().save()

    def upsert(self, data: dict) -> dict:
        existing = self.get(data.get("id", ""))
        if existing:
            existing.update(data)
            result = existing
        else:
            result = {
                "id": str(uuid.uuid4()),
                "name": "",
                "proxy_server": "",
                "proxy_username": "",
                "proxy_password": "",
                "health": {},
                "created_at": datetime.now().isoformat(timespec="seconds"),
                **data,
            }
            self.proxies.append(result)
        self.save()
        return result

    def remove(self, proxy_id: str) -> dict | None:
        item = super().remove(proxy_id)
        self.proxies = self.items
        return item

    def import_csv(self, path: Path) -> tuple[int, list[str]]:
        count = 0
        errors: list[str] = []
        with path.open("r", encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle)
            for row_number, row in enumerate(reader, start=2):
                try:
                    server = normalize_proxy_server(row.get("proxy", "") or row.get("server", ""))
                    if not server:
                        raise ValueError("thiếu proxy")
                    self.upsert(
                        {
                            "name": (row.get("name") or f"Proxy {row_number}").strip(),
                            "proxy_server": server,
                            "proxy_username": (row.get("username") or "").strip(),
                            "proxy_password": protect_secret(row.get("password") or ""),
                        }
                    )
                    count += 1
                except Exception as exc:
                    errors.append(f"Dòng {row_number}: {exc}")
        return count, errors


def _validate_profile_rows(
    rows,
    proxies: list[dict],
    existing_names: set[str] | None = None,
    limit: int = 500,
) -> tuple[list[dict], list[str]]:
    valid: list[dict] = []
    errors: list[str] = []
    seen_names = {name.strip().casefold() for name in (existing_names or set()) if name.strip()}
    proxy_by_name = {
        str(item.get("name", "")).strip().casefold(): item["id"]
        for item in proxies
        if str(item.get("name", "")).strip()
    }
    proxy_by_id = {str(item.get("id", "")): item["id"] for item in proxies}

    for row_number, row in enumerate(rows, start=2):
        if row_number > limit + 1:
            errors.append(f"Chỉ nhập tối đa {limit} hồ sơ mỗi lần.")
            break
        try:
            name = (row.get("name") or row.get("ten_ho_so") or "").strip()
            if not name:
                raise ValueError("thiếu cột name hoặc tên hồ sơ")
            normalized_name = name.casefold()
            if normalized_name in seen_names:
                raise ValueError("tên hồ sơ bị trùng")

            home_value = row.get("home_url") or row.get("trang_bat_dau") or DEFAULT_HOME
            home_url = normalize_url(home_value)
            start_value = row.get("start_pages") or row.get("trang_mo_them") or ""
            start_pages = [normalize_url(value) for value in start_value.split(";") if value.strip()]
            tags_value = row.get("tags") or ""
            tags = [tag.strip() for tag in tags_value.replace(";", ",").split(",") if tag.strip()]

            proxy_value = (
                row.get("proxy_name") or row.get("proxy") or row.get("ten_proxy") or ""
            ).strip()
            proxy_id = ""
            if proxy_value:
                proxy_id = proxy_by_id.get(proxy_value) or proxy_by_name.get(proxy_value.casefold()) or ""
                if not proxy_id:
                    raise ValueError(f"không tìm thấy proxy “{proxy_value}” trong Proxy Manager")

            pinned_value = (row.get("pinned") or row.get("ghim") or "").strip().casefold()
            pinned = pinned_value in {"1", "true", "yes", "y", "co", "có"}
            data = {
                "name": name,
                "platform": (row.get("platform") or row.get("nen_tang") or "Khác").strip() or "Khác",
                "group": (row.get("group") or row.get("nhom") or "Cá nhân").strip() or "Cá nhân",
                "tags": tags,
                "notes": (row.get("notes") or row.get("ghi_chu") or "").strip(),
                "home_url": home_url,
                "start_pages": start_pages,
                "proxy_id": proxy_id,
                "auto_geo": True,
                "pinned": pinned,
            }
            valid.append({"row": row_number, "data": data})
            seen_names.add(normalized_name)
        except Exception as exc:
            errors.append(f"Dòng {row_number}: {exc}")
    return valid, errors


def parse_profile_file(
    path: Path,
    proxies: list[dict],
    existing_names: set[str] | None = None,
    limit: int = 500,
) -> tuple[list[dict], list[str]]:
    suffix = path.suffix.lower()
    if suffix == ".xlsx":
        rows = read_xlsx_dicts(path, limit=limit)
    elif suffix == ".csv":
        with path.open("r", encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle)
            if not reader.fieldnames:
                return [], ["File CSV không có dòng tiêu đề."]
            rows = list(reader)
    else:
        raise ValueError("Chỉ hỗ trợ file .xlsx hoặc .csv.")
    return _validate_profile_rows(rows, proxies, existing_names, limit)


def parse_profile_csv(
    path: Path,
    proxies: list[dict],
    existing_names: set[str] | None = None,
    limit: int = 500,
) -> tuple[list[dict], list[str]]:
    """Backward-compatible CSV entry point used by older tests."""
    return parse_profile_file(path, proxies, existing_names, limit)


def export_profile_inventory(
    path: Path,
    profiles: list[dict],
    proxies: list[dict],
) -> int:
    proxy_by_id = {item.get("id"): item for item in proxies}
    fields = [
        "name",
        "platform",
        "group",
        "tags",
        "home_url",
        "start_pages",
        "proxy_name",
        "proxy_address",
        "auto_geo",
        "locale",
        "timezone",
        "pinned",
        "created_at",
        "last_opened_at",
        "notes",
    ]
    records: list[dict] = []
    for profile in profiles:
        proxy = proxy_by_id.get(profile.get("proxy_id"), {})
        server = proxy.get("proxy_server") or profile.get("proxy_server", "")
        records.append(
            {
                    "name": profile.get("name", ""),
                    "platform": profile.get("platform", ""),
                    "group": profile.get("group", ""),
                    "tags": ", ".join(profile.get("tags", [])),
                    "home_url": profile.get("home_url", ""),
                    "start_pages": "; ".join(profile.get("start_pages", [])),
                    "proxy_name": proxy.get("name", ""),
                    "proxy_address": mask_proxy(server),
                    "auto_geo": "yes" if profile.get("auto_geo", True) else "no",
                    "locale": profile.get("locale", ""),
                    "timezone": profile.get("timezone", ""),
                    "pinned": "yes" if profile.get("pinned") else "no",
                    "created_at": profile.get("created_at", ""),
                    "last_opened_at": profile.get("last_opened_at", ""),
                    "notes": profile.get("notes", ""),
            }
        )
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.suffix.lower() == ".xlsx":
        write_xlsx_table(path, fields, [[record.get(field, "") for field in fields] for record in records])
    elif path.suffix.lower() == ".csv":
        with path.open("w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=fields)
            writer.writeheader()
            writer.writerows(records)
    else:
        raise ValueError("Chỉ hỗ trợ file .xlsx hoặc .csv.")
    return len(profiles)


def create_profile_template_xlsx(path: Path) -> None:
    headers = ["name", "platform", "group", "tags", "home_url", "start_pages", "proxy_name", "pinned", "notes"]
    example = ["Gmail cá nhân", "Google", "Cá nhân", "email, chính", "https://accounts.google.com", "https://mail.google.com", "", "yes", "Mỗi dòng tạo một hồ sơ mới"]
    write_xlsx_table(path, headers, [example], sheet_name="Nhap ho so")


def parse_safe_workflow(text: str, max_steps: int = 20) -> tuple[list[dict], list[str]]:
    """Parse a small Vietnamese, single-profile, non-engagement workflow language."""
    forbidden = (
        "đăng bài", "like", "thích bài", "follow", "theo dõi", "bình luận",
        "comment", "nhắn tin", "message", "nuôi nick", "captcha", "đăng nhập hàng loạt",
    )
    lowered = text.casefold()
    if any(term in lowered for term in forbidden):
        return [], ["Quy trình chứa thao tác tương tác hàng loạt/đăng nội dung không được hỗ trợ."]
    steps: list[dict] = []
    errors: list[str] = []
    lines = [part.strip() for part in re.split(r"[\n;]+", text) if part.strip()]
    for line_number, line in enumerate(lines, start=1):
        if len(steps) >= max_steps:
            errors.append(f"Chỉ cho phép tối đa {max_steps} bước.")
            break
        normalized = line.casefold()
        url_match = re.search(r"https?://[^\s]+", line)
        if normalized.startswith(("mở ", "mo ")) and url_match:
            try:
                steps.append({"action": "open_url", "url": normalize_url(url_match.group(0)), "label": f"Mở {url_match.group(0)}"})
            except ValueError as exc:
                errors.append(f"Dòng {line_number}: {exc}")
        elif normalized.startswith(("chờ ", "cho ")):
            match = re.search(r"\d+", normalized)
            seconds = min(60, max(1, int(match.group(0)))) if match else 3
            steps.append({"action": "wait", "seconds": seconds, "label": f"Chờ {seconds} giây"})
        elif normalized.startswith(("cuộn xuống", "cuon xuong")):
            match = re.search(r"\d+", normalized)
            pixels = min(5000, max(200, int(match.group(0)))) if match else 700
            steps.append({"action": "scroll", "pixels": pixels, "label": f"Cuộn xuống {pixels}px"})
        elif normalized in {"quay lại", "quay lai", "trở lại", "tro lai"}:
            steps.append({"action": "back", "label": "Quay lại trang trước"})
        else:
            errors.append(f"Dòng {line_number}: chưa hiểu lệnh “{line}”.")
    if not steps and not errors:
        errors.append("Hãy nhập ít nhất một bước.")
    return steps, errors


_audit_lock = threading.Lock()
_audit_actor = ""


def set_audit_actor(actor: str) -> None:
    global _audit_actor
    _audit_actor = actor[:80]


def audit(
    action: str,
    *,
    profile_id: str = "",
    profile_name: str = "",
    detail: str = "",
    status: str = "ok",
    actor: str = "",
) -> None:
    """Append a privacy-minimal local activity event.

    Never pass passwords, cookie values, full proxy credentials, or page content.
    """
    ensure_dirs()
    event = {
        "time": datetime.now().isoformat(timespec="seconds"),
        "action": action[:80],
        "profile_id": profile_id,
        "profile_name": profile_name[:160],
        "detail": detail[:500],
        "status": status[:30],
        "actor": (actor or _audit_actor)[:80],
    }
    with _audit_lock:
        rotate_jsonl_if_needed(AUDIT_FILE)
        with AUDIT_FILE.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(event, ensure_ascii=False) + "\n")


def read_audit(limit: int = 500) -> list[dict]:
    if not AUDIT_FILE.exists():
        return []
    try:
        lines = AUDIT_FILE.read_text(encoding="utf-8").splitlines()[-max(1, limit) :]
    except OSError:
        return []
    events: list[dict] = []
    for line in lines:
        try:
            item = json.loads(line)
            if isinstance(item, dict):
                events.append(item)
        except json.JSONDecodeError:
            continue
    return list(reversed(events))


def hash_profile_pin(pin: str) -> str:
    if not pin.isdigit() or len(pin) < 4 or len(pin) > 12:
        raise ValueError("PIN phải gồm 4–12 chữ số.")
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(pin.encode("utf-8"), salt=salt, n=2**14, r=8, p=1, dklen=32)
    return "scrypt$" + base64.b64encode(salt).decode("ascii") + "$" + base64.b64encode(digest).decode("ascii")


def verify_profile_pin(pin: str, encoded: str) -> bool:
    if not encoded:
        return True
    try:
        algorithm, salt_value, digest_value = encoded.split("$", 2)
        if algorithm != "scrypt":
            return False
        salt = base64.b64decode(salt_value)
        expected = base64.b64decode(digest_value)
        actual = hashlib.scrypt(
            pin.encode("utf-8"), salt=salt, n=2**14, r=8, p=1, dklen=len(expected)
        )
        return hmac.compare_digest(actual, expected)
    except (ValueError, TypeError):
        return False


def apply_proxy_health(item: dict, result: dict) -> dict:
    previous_ip = item.get("health", {}).get("ip", "")
    current_ip = result.get("ip", "")
    result = dict(result)
    result["previous_ip"] = previous_ip
    result["ip_changed"] = bool(previous_ip and current_ip and previous_ip != current_ip)
    if result["ip_changed"]:
        result["ip_changed_at"] = datetime.now().isoformat(timespec="seconds")
    item["health"] = result
    return result


def duplicate_proxy_profiles(
    profile: dict,
    profiles: list[dict],
    proxy_store: ProxyStore,
) -> list[str]:
    proxy_item = resolve_profile_proxy(profile, proxy_store)
    identity = profile.get("proxy_id") or proxy_item.get("proxy_server", "")
    if not identity:
        return []
    names = []
    for other in profiles:
        if other.get("id") == profile.get("id"):
            continue
        other_proxy = resolve_profile_proxy(other, proxy_store)
        other_identity = other.get("proxy_id") or other_proxy.get("proxy_server", "")
        if other_identity == identity:
            names.append(other.get("name", "Hồ sơ khác"))
    return names


def move_profile_to_trash(profile: dict) -> Path:
    folder = profile_folder(profile["id"])
    destination = TRASH_ROOT / f"{datetime.now():%Y%m%d-%H%M%S}-{profile['id']}"
    destination.mkdir(parents=True, exist_ok=False)
    (destination / ".trash-profile.json").write_text(
        json.dumps(
            {
                "deleted_at": datetime.now().isoformat(timespec="seconds"),
                "profile": profile,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    if folder.exists():
        data_destination = destination / "profile"
        shutil.move(str(folder), str(data_destination))
    return destination


def list_trash() -> list[dict]:
    ensure_dirs()
    items: list[dict] = []
    for folder in sorted(TRASH_ROOT.iterdir(), reverse=True):
        if not folder.is_dir():
            continue
        metadata = folder / ".trash-profile.json"
        if not metadata.exists():
            continue
        try:
            payload = json.loads(metadata.read_text(encoding="utf-8"))
            profile = payload.get("profile", {})
            if isinstance(profile, dict) and profile.get("id"):
                items.append(
                    {
                        "folder": str(folder),
                        "deleted_at": payload.get("deleted_at", ""),
                        "profile": profile,
                    }
                )
        except (OSError, json.JSONDecodeError):
            continue
    return items


def _validated_trash_folder(folder_value: str) -> Path:
    folder = Path(folder_value).resolve()
    root = TRASH_ROOT.resolve()
    if folder.parent != root or not folder.is_dir():
        raise ValueError("Thư mục thùng rác không hợp lệ.")
    return folder


def restore_from_trash(folder_value: str, store: ProfileStore) -> dict:
    folder = _validated_trash_folder(folder_value)
    payload = json.loads((folder / ".trash-profile.json").read_text(encoding="utf-8"))
    profile = payload.get("profile")
    if not isinstance(profile, dict) or not profile.get("id"):
        raise ValueError("Hồ sơ trong thùng rác bị thiếu metadata.")
    if store.get(profile["id"]):
        raise ValueError("Hồ sơ này đã tồn tại trong danh sách hiện tại.")
    destination = profile_folder(profile["id"])
    if destination.exists():
        raise ValueError("Thư mục hồ sơ đích đã tồn tại.")
    source = folder / "profile"
    if source.exists():
        shutil.move(str(source), str(destination))
    else:
        destination.mkdir(parents=True)
    store.profiles.append(profile)
    store._migrate()
    store.save()
    shutil.rmtree(folder)
    return profile


def purge_trash_item(folder_value: str) -> None:
    folder = _validated_trash_folder(folder_value)
    shutil.rmtree(folder)


def create_config_snapshot(retention: int = 14, force: bool = False) -> Path | None:
    """Create a daily metadata snapshot; cookies/profile data remain in manual backups."""
    ensure_dirs()
    today_prefix = datetime.now().strftime("%Y%m%d")
    existing_today = sorted(AUTO_BACKUP_ROOT.glob(f"config-{today_prefix}-*.zip"))
    if existing_today and not force:
        return None
    destination = AUTO_BACKUP_ROOT / f"config-{today_prefix}-{datetime.now():%H%M%S}.zip"
    with zipfile.ZipFile(destination, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for path in (CONFIG_FILE, PROXY_FILE):
            if path.exists():
                archive.write(path, path.name)
        archive.writestr(
            "snapshot.json",
            json.dumps(
                {
                    "app_version": APP_VERSION,
                    "created_at": datetime.now().isoformat(timespec="seconds"),
                    "scope": "configuration-only",
                },
                ensure_ascii=False,
                indent=2,
            ),
        )
    snapshots = sorted(AUTO_BACKUP_ROOT.glob("config-*.zip"), reverse=True)
    for old in snapshots[max(1, retention) :]:
        with suppress(OSError):
            old.unlink()
    return destination


def list_config_snapshots() -> list[Path]:
    ensure_dirs()
    return sorted(AUTO_BACKUP_ROOT.glob("config-*.zip"), reverse=True)


def data_health_report(
    store: ProfileStore,
    proxy_store: ProxyStore,
    *,
    profile_root: Path | None = None,
    snapshot_root: Path | None = None,
    data_root: Path | None = None,
    now: datetime | None = None,
) -> dict:
    """Inspect local metadata without reading cookies or website content."""
    profile_root = Path(profile_root or PROFILE_ROOT)
    snapshot_root = Path(snapshot_root or AUTO_BACKUP_ROOT)
    data_root = Path(data_root or DATA_ROOT)
    now = now or datetime.now()
    issues: list[dict] = []
    known_ids: set[str] = set()
    names: dict[str, list[str]] = {}
    seeds: dict[int, list[str]] = {}
    proxy_ids = {str(item.get("id", "")) for item in proxy_store.proxies}

    def add(
        code: str,
        severity: str,
        message: str,
        *,
        profile_id: str = "",
        profile_name: str = "",
        repairable: bool = False,
    ) -> None:
        issues.append(
            {
                "code": code,
                "severity": severity,
                "message": message,
                "profile_id": profile_id,
                "profile_name": profile_name,
                "repairable": repairable,
            }
        )

    for profile in store.profiles:
        profile_id = str(profile.get("id", ""))
        profile_name = str(profile.get("name", "") or "Hồ sơ chưa đặt tên")
        try:
            normalized_id = str(uuid.UUID(profile_id))
        except (ValueError, AttributeError):
            add(
                "invalid_profile_id",
                "critical",
                "Mã hồ sơ không hợp lệ; cần khôi phục từ backup hoặc thùng rác.",
                profile_id=profile_id,
                profile_name=profile_name,
            )
            continue
        known_ids.add(normalized_id)
        folder = profile_root / normalized_id
        if not folder.is_dir():
            add(
                "missing_profile_folder",
                "warning",
                "Thiếu thư mục dữ liệu hồ sơ; có thể tạo lại thư mục trống an toàn.",
                profile_id=normalized_id,
                profile_name=profile_name,
                repairable=True,
            )
        proxy_id = str(profile.get("proxy_id", ""))
        if proxy_id and proxy_id not in proxy_ids:
            add(
                "missing_proxy_reference",
                "warning",
                "Hồ sơ đang tham chiếu một proxy không còn tồn tại.",
                profile_id=normalized_id,
                profile_name=profile_name,
                repairable=True,
            )
        names.setdefault(profile_name.strip().casefold(), []).append(normalized_id)
        seed = profile.get("fingerprint_seed")
        if not isinstance(seed, int) or not 10_000 <= seed <= 99_999:
            add(
                "invalid_fingerprint_seed",
                "critical",
                "Fingerprint seed không hợp lệ; không tự sửa để tránh đổi danh tính hồ sơ.",
                profile_id=normalized_id,
                profile_name=profile_name,
            )
        else:
            seeds.setdefault(seed, []).append(normalized_id)
            if folder.is_dir():
                for seed_fname in (".duzkbrowser-seed", ".cloakbrowser-seed"):
                    seed_file = folder / seed_fname
                    if seed_file.is_file():
                        with suppress(OSError):
                            raw_seed = seed_file.read_text(encoding="ascii", errors="ignore").strip()
                            if raw_seed.isdigit() and int(raw_seed) != seed:
                                add(
                                    "seed_file_drift",
                                    "warning",
                                    f"{seed_fname} ({raw_seed}) khác với metadata ({seed}); giữ nguyên metadata để tránh đổi fingerprint.",
                                    profile_id=normalized_id,
                                    profile_name=profile_name,
                                )
                        break

        for ext_item in (profile.get("extensions") or []):
            ext_str = str(ext_item or "").strip()
            if ext_str and ("/" in ext_str or "\\" in ext_str) and not Path(ext_str).exists():
                add(
                    "broken_extension_path",
                    "warning",
                    f"Extension đường dẫn không còn tồn tại: {ext_str}",
                    profile_id=normalized_id,
                    profile_name=profile_name,
                )

    for normalized_name, profile_ids in names.items():
        if normalized_name and len(profile_ids) > 1:
            add(
                "duplicate_profile_name",
                "warning",
                f"Có {len(profile_ids)} hồ sơ trùng tên; nên đổi tên để tránh thao tác nhầm.",
                profile_id=profile_ids[0],
                profile_name=next(
                    (
                        str(item.get("name", ""))
                        for item in store.profiles
                        if str(item.get("id", "")) == profile_ids[0]
                    ),
                    "",
                ),
            )
    for seed, profile_ids in seeds.items():
        if len(profile_ids) > 1:
            add(
                "duplicate_fingerprint_seed",
                "critical",
                f"Có {len(profile_ids)} hồ sơ dùng chung fingerprint seed {seed}; không tự đổi seed.",
                profile_id=profile_ids[0],
            )

    if profile_root.exists():
        for folder in profile_root.iterdir():
            if not folder.is_dir() or folder.name in known_ids:
                continue
            try:
                uuid.UUID(folder.name)
            except ValueError:
                continue
            add(
                "orphan_profile_folder",
                "warning",
                f"Thư mục hồ sơ {folder.name} không còn trong danh sách; dữ liệu được giữ nguyên.",
            )

    snapshots = sorted(snapshot_root.glob("config-*.zip"), reverse=True) if snapshot_root.exists() else []
    snapshot_age_days: float | None = None
    if snapshots:
        snapshot_age_days = max(
            0.0,
            (now - datetime.fromtimestamp(snapshots[0].stat().st_mtime)).total_seconds()
            / 86400,
        )
        if snapshot_age_days > 2:
            add(
                "stale_config_snapshot",
                "warning",
                f"Snapshot cấu hình gần nhất đã {snapshot_age_days:.1f} ngày.",
                repairable=True,
            )
    else:
        add(
            "missing_config_snapshot",
            "warning",
            "Chưa có snapshot cấu hình.",
            repairable=True,
        )

    disk_free_gb = 0.0
    with suppress(OSError):
        disk_free_gb = round(shutil.disk_usage(data_root).free / (1024**3), 1)
    if disk_free_gb and disk_free_gb < 1:
        add("disk_space_critical", "critical", f"Ổ dữ liệu chỉ còn {disk_free_gb} GB.")
    elif disk_free_gb and disk_free_gb < 3:
        add("disk_space_low", "warning", f"Ổ dữ liệu chỉ còn {disk_free_gb} GB.")

    screenshots_bytes = 0
    screenshots_dir = data_root / "screenshots"
    if screenshots_dir.is_dir():
        with suppress(OSError):
            for fp in screenshots_dir.rglob("*"):
                if fp.is_file():
                    screenshots_bytes += fp.stat().st_size
    screenshots_mb = round(screenshots_bytes / (1024 * 1024), 2)
    if screenshots_mb > 200.0:
        add(
            "screenshot_bloat",
            "warning",
            f"Thư mục screenshots đang chiếm {screenshots_mb:.1f} MB (> 200 MB).",
        )

    with suppress(OSError):
        for jsonl_file in data_root.glob("*.jsonl"):
            if jsonl_file.is_file() and jsonl_file.stat().st_size > 50 * 1024 * 1024:
                size_mb = round(jsonl_file.stat().st_size / (1024 * 1024), 1)
                add(
                    "jsonl_log_bloat",
                    "warning",
                    f"File log {jsonl_file.name} khá lớn ({size_mb} MB).",
                )

    critical = sum(item["severity"] == "critical" for item in issues)
    warnings = sum(item["severity"] == "warning" for item in issues)
    repairable = sum(bool(item["repairable"]) for item in issues)
    return {
        "status": "critical" if critical else ("warning" if warnings else "healthy"),
        "profiles": len(store.profiles),
        "issues": issues,
        "critical": critical,
        "warnings": warnings,
        "repairable": repairable,
        "disk_free_gb": disk_free_gb,
        "screenshots_mb": screenshots_mb,
        "latest_snapshot": str(snapshots[0]) if snapshots else "",
        "snapshot_age_days": snapshot_age_days,
    }


def repair_data_health(
    report: dict,
    store: ProfileStore,
    *,
    profile_root: Path | None = None,
    snapshot_creator=None,
) -> dict:
    """Apply only reversible metadata/folder repairs from a prior health report."""
    profile_root = Path(profile_root or PROFILE_ROOT)
    snapshot_creator = snapshot_creator or (lambda: create_config_snapshot(force=True))
    snapshot = snapshot_creator()
    repaired: list[dict] = []
    changed_metadata = False

    for issue in report.get("issues", []):
        if not issue.get("repairable"):
            continue
        code = issue.get("code")
        profile_id = str(issue.get("profile_id", ""))
        if code == "missing_profile_folder":
            try:
                normalized_id = str(uuid.UUID(profile_id))
            except ValueError:
                continue
            (profile_root / normalized_id).mkdir(parents=True, exist_ok=True)
            repaired.append(issue)
        elif code == "missing_proxy_reference":
            profile = store.get(profile_id)
            if profile and profile.get("proxy_id"):
                profile["proxy_id"] = ""
                changed_metadata = True
                repaired.append(issue)
        elif code in {"missing_config_snapshot", "stale_config_snapshot"}:
            repaired.append(issue)

    if changed_metadata:
        store.save()
    return {
        "snapshot": str(snapshot) if snapshot else "",
        "repaired": repaired,
        "count": len(repaired),
    }


def parse_proxy_lines(raw_text: str) -> list[dict[str, str]]:
    """Parse bulk proxy lines (host:port, host:port:user:pass, or URL) into normalized dicts."""
    items: list[dict[str, str]] = []
    for raw_line in str(raw_text or "").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        server = ""
        username = ""
        password = ""
        if "://" in line:
            parsed = urlparse(line)
            if not parsed.hostname or not parsed.port:
                continue
            scheme = (parsed.scheme or "http").lower()
            server = f"{scheme}://{parsed.hostname}:{parsed.port}"
            username = unquote(parsed.username or "")
            password = unquote(parsed.password or "")
        else:
            parts = line.split(":")
            if len(parts) == 2 and parts[1].isdigit():
                server = f"http://{parts[0].strip()}:{parts[1].strip()}"
            elif len(parts) >= 4 and parts[1].isdigit():
                server = f"http://{parts[0].strip()}:{parts[1].strip()}"
                username = parts[2].strip()
                password = ":".join(parts[3:]).strip()
            else:
                norm = normalize_proxy_server(line)
                if norm:
                    server = norm
        if server:
            items.append(
                {
                    "proxy_server": server,
                    "proxy_username": username,
                    "proxy_password": password,
                }
            )
    return items


def bulk_assign_proxies(
    profile_store: "ProfileStore",
    proxy_store: "ProxyStore",
    raw_lines: str = "",
    *,
    profile_ids: list[str] | None = None,
    strategy: str = "one_to_one",
    overwrite: bool = False,
) -> dict[str, Any]:
    """Import optional proxy lines and assign proxies 1-1 or round-robin across target profiles."""
    created_proxies: list[dict[str, Any]] = []
    if str(raw_lines or "").strip():
        parsed = parse_proxy_lines(raw_lines)
        existing_by_key = {
            (str(p.get("proxy_server") or ""), str(p.get("proxy_username") or "")): p
            for p in proxy_store.proxies
        }
        for item in parsed:
            key = (item["proxy_server"], item["proxy_username"])
            if key in existing_by_key:
                created_proxies.append(existing_by_key[key])
            else:
                rec = proxy_store.upsert(
                    {
                        "name": f"Proxy #{len(proxy_store.proxies) + 1}",
                        "proxy_server": item["proxy_server"],
                        "proxy_username": item["proxy_username"],
                        "proxy_password": protect_secret(item["proxy_password"]) if item["proxy_password"] else "",
                    }
                )
                existing_by_key[key] = rec
                created_proxies.append(rec)

    pool = created_proxies if created_proxies else list(proxy_store.proxies)
    if not pool:
        return {"ok": False, "imported": 0, "assigned": 0, "skipped": 0, "error": "Chưa có proxy hợp lệ để gán."}

    pid_filter = set(profile_ids) if profile_ids else None
    targets = [
        p
        for p in profile_store.profiles
        if (pid_filter is None or p.get("id") in pid_filter)
        and (overwrite or not str(p.get("proxy_id") or "").strip())
    ]

    used_ids = {str(p.get("proxy_id") or "") for p in profile_store.profiles if str(p.get("proxy_id") or "").strip()}
    available = [px for px in pool if str(px.get("id") or "") not in used_ids] if strategy == "one_to_one" else list(pool)

    assigned = 0
    for idx, prof in enumerate(targets):
        if strategy == "one_to_one":
            if idx >= len(available):
                break
            chosen = available[idx]
        else:
            chosen = pool[idx % len(pool)]
        prof["proxy_id"] = chosen["id"]
        assigned += 1

    if assigned:
        profile_store.save()
    return {
        "ok": True,
        "imported": len(created_proxies),
        "assigned": assigned,
        "skipped": max(0, len(targets) - assigned),
        "total_targets": len(targets),
    }


def resolve_profile_proxy(profile: dict, proxy_store: ProxyStore | None = None) -> dict:
    proxy_id = profile.get("proxy_id", "")
    if proxy_id and proxy_store:
        proxy = proxy_store.get(proxy_id)
        if proxy:
            return proxy
    return profile


def test_proxy(item: dict, timeout: float = 15.0) -> dict:
    """Check a proxy through public no-key geo endpoints."""
    import httpx

    proxy = build_proxy(item)
    if not proxy:
        raise ValueError("Hồ sơ chưa có proxy.")
    started = time.perf_counter()
    errors: list[str] = []
    payload: dict | None = None
    providers = (
        "https://ipapi.co/json/",
        "https://ipwho.is/",
    )
    for url in providers:
        try:
            with httpx.Client(proxy=proxy, timeout=timeout, follow_redirects=True) as client:
                response = client.get(url, headers={"User-Agent": "DuzkBrowserManager/7"})
                response.raise_for_status()
                candidate = response.json()
            if url.startswith("https://ipwho.is") and candidate.get("success") is False:
                raise RuntimeError(candidate.get("message") or "dịch vụ IP từ chối")
            payload = candidate
            break
        except Exception as exc:
            errors.append(str(exc))
    if payload is None:
        raise RuntimeError("Proxy không kết nối được: " + " | ".join(errors[-2:]))

    latency_ms = round((time.perf_counter() - started) * 1000)
    country_code = (
        payload.get("country_code")
        or payload.get("country_code2")
        or payload.get("country_code_iso3", "")[:2]
        or ""
    ).upper()
    timezone_value = payload.get("timezone")
    if isinstance(timezone_value, dict):
        timezone_value = timezone_value.get("id", "")
    ip_addr = str(payload.get("ip") or payload.get("query") or "")
    isp_name = str(
        payload.get("org")
        or payload.get("isp")
        or (payload.get("connection") or {}).get("isp", "")
        or ""
    )
    reputation_info: dict = {}
    conn_type = str((payload.get("connection") or {}).get("type") or "").strip().lower()
    sec_info = payload.get("security") if isinstance(payload.get("security"), dict) else {}
    if ip_addr and duzk_engine.is_non_global_ip(ip_addr):
        raise RuntimeError(f"Proxy trả về IP không hợp lệ/nội bộ (CGNAT/LAN): {ip_addr}")
    if ip_addr:
        with suppress(Exception):
            with httpx.Client(proxy=proxy, timeout=min(timeout, 8.0), follow_redirects=True) as rep_client:
                rep_resp = rep_client.get(
                    f"https://ipwho.is/{ip_addr}",
                    headers={"User-Agent": "DuzkBrowserManager/7"},
                )
                if rep_resp.status_code == 200:
                    rep_data = rep_resp.json()
                    if rep_data.get("success", True):
                        reputation_info = rep_data
    rep_conn = reputation_info.get("connection") if isinstance(reputation_info.get("connection"), dict) else {}
    rep_sec = reputation_info.get("security") if isinstance(reputation_info.get("security"), dict) else {}
    asn_type = str(rep_conn.get("type") or conn_type).lower()
    is_hosting = bool(sec_info.get("hosting") or rep_sec.get("hosting") or asn_type in ("hosting", "datacenter"))
    is_proxy_flag = bool(sec_info.get("proxy") or rep_sec.get("proxy") or sec_info.get("vpn") or rep_sec.get("vpn"))
    is_mobile_ip = bool(sec_info.get("mobile") or rep_sec.get("mobile") or asn_type in ("cellular", "mobile"))
    if not isp_name and rep_conn:
        isp_name = str(rep_conn.get("isp") or rep_conn.get("org") or "")
    if is_hosting or is_proxy_flag:
        reputation = "datacenter"
    elif is_mobile_ip:
        reputation = "mobile"
    else:
        reputation = "clean"

    result = {
        "ok": True,
        "checked_at": datetime.now().isoformat(timespec="seconds"),
        "latency_ms": latency_ms,
        "ip": ip_addr,
        "country": payload.get("country_name") or payload.get("country") or "",
        "country_code": country_code,
        "city": payload.get("city", ""),
        "timezone": timezone_value or "",
        "latitude": payload.get("latitude") if payload.get("latitude") is not None else payload.get("lat", ""),
        "longitude": payload.get("longitude") if payload.get("longitude") is not None else payload.get("lon", ""),
        "suggested_locale": COUNTRY_LOCALE.get(country_code, ""),
        "isp": isp_name,
        "hosting": is_hosting,
        "proxy_detected": is_proxy_flag,
        "mobile_ip": is_mobile_ip,
        "reputation": reputation,
        "error": "",
    }
    return result


def test_proxies_batch(
    items: list[dict],
    *,
    max_workers: int = 4,
    tester=None,
    on_result=None,
) -> dict:
    check = tester or test_proxy
    worker_count = max(1, min(int(max_workers), 8, len(items) or 1))
    summary = {"total": len(items), "ok": 0, "failed": 0}
    if not items:
        return summary

    def run(item: dict) -> tuple[str, dict]:
        try:
            return item["id"], check(item)
        except Exception as exc:
            return item["id"], {
                "ok": False,
                "checked_at": datetime.now().isoformat(timespec="seconds"),
                "error": str(exc),
            }

    with ThreadPoolExecutor(max_workers=worker_count, thread_name_prefix="proxy-health") as pool:
        futures = [pool.submit(run, item) for item in items]
        for future in as_completed(futures):
            item_id, result = future.result()
            if result.get("ok"):
                summary["ok"] += 1
            else:
                summary["failed"] += 1
            if on_result:
                on_result(item_id, result, dict(summary))
    return summary


def geo_warnings(profile: dict, health: dict) -> list[str]:
    warnings: list[str] = []
    if not health.get("ok"):
        return ["Proxy chưa được kiểm tra hoặc đang lỗi."]
    if health.get("reputation") == "datacenter":
        warnings.append("IP proxy bị gắn cờ Datacenter/Hosting (dễ gây checkpoint FB/TikTok).")
    if not profile.get("auto_geo", True):
        expected_timezone = health.get("timezone")
        expected_locale = health.get("suggested_locale")
        if expected_timezone and profile.get("timezone") != expected_timezone:
            warnings.append(
                f"Múi giờ hồ sơ ({profile.get('timezone')}) khác proxy ({expected_timezone})."
            )
        if expected_locale and profile.get("locale") != expected_locale:
            warnings.append(
                f"Ngôn ngữ hồ sơ ({profile.get('locale')}) khác gợi ý ({expected_locale})."
            )
    return warnings


def fingerprint_consistency_report(profiles: list[dict], proxies: list[dict]) -> dict:
    """Report deterministic configuration consistency without claiming anonymity."""
    proxy_by_id = {item.get("id"): item for item in proxies}
    seeds: dict[int, list[str]] = {}
    items: list[dict] = []
    for profile in profiles:
        seed = profile.get("fingerprint_seed")
        valid_seed = isinstance(seed, int) and 10_000 <= seed <= 99_999
        if valid_seed:
            seeds.setdefault(seed, []).append(profile.get("id", ""))
        proxy = proxy_by_id.get(profile.get("proxy_id"), {})
        health = proxy.get("health", {}) if proxy else {}
        geo_ready = bool(
            not proxy
            or (
                profile.get("auto_geo", True)
                and health.get("ok")
                and health.get("timezone")
                and health.get("suggested_locale")
            )
        )
        coordinates = ""
        if health.get("latitude") not in (None, "") and health.get("longitude") not in (None, ""):
            coordinates = f"{health.get('latitude')}, {health.get('longitude')}"
        try:
            folder_ready = profile_folder(profile.get("id", "")).is_dir()
        except ValueError:
            folder_ready = False
        items.append(
            {
                "id": profile.get("id", ""),
                "name": profile.get("name", ""),
                "seed": seed,
                "seed_valid": valid_seed,
                "folder_ready": folder_ready,
                "proxy_name": proxy.get("name", ""),
                "proxy_ip": health.get("ip", ""),
                "timezone": health.get("timezone", ""),
                "locale": health.get("suggested_locale", ""),
                "coordinates": coordinates,
                "geo_ready": geo_ready,
            }
        )
    duplicate_ids = {profile_id for ids in seeds.values() if len(ids) > 1 for profile_id in ids}
    try:
        import fingerprint_pool as _fp_pool
    except Exception:
        _fp_pool = None
    profile_by_id = {p.get("id", ""): p for p in profiles}
    for item in items:
        item["seed_unique"] = item["id"] not in duplicate_ids
        uniq = (
            _fp_pool.check_profile_uniqueness(profile_by_id.get(item["id"], {}), profiles)
            if _fp_pool is not None
            else {"status": "ok", "score": 100, "warnings": []}
        )
        item["uniqueness_status"] = uniq["status"]
        item["uniqueness_score"] = uniq["score"]
        item["uniqueness_warnings"] = uniq["warnings"]
        item["ok"] = bool(
            item["seed_valid"]
            and item["seed_unique"]
            and item["folder_ready"]
            and item["geo_ready"]
            and uniq["status"] == "ok"
        )
    return {
        "total": len(items),
        "ok": sum(1 for item in items if item["ok"]),
        "warnings": sum(1 for item in items if not item["ok"]),
        "items": items,
        "note": (
            "Báo cáo xác minh cấu hình cố định và tính nhất quán cục bộ; "
            "không phải cam kết ẩn danh hoặc vượt hệ thống chống gian lận."
        ),
    }


def tile_cloak_windows(max_windows: int = 20) -> dict:
    """Tile visible DuzkBrowser top-level windows on the current Windows desktop."""
    if os.name != "nt":
        return {"count": 0, "error": "Tính năng xếp lưới chỉ hỗ trợ Windows."}
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    handles: list[int] = []

    def process_path(hwnd: int) -> str:
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        process = kernel32.OpenProcess(0x1000, False, pid.value)
        if not process:
            return ""
        try:
            size = wintypes.DWORD(32768)
            buffer = ctypes.create_unicode_buffer(size.value)
            if kernel32.QueryFullProcessImageNameW(process, 0, buffer, ctypes.byref(size)):
                return buffer.value
            return ""
        finally:
            kernel32.CloseHandle(process)

    callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    @callback_type
    def enum_window(hwnd, _lparam):
        if not user32.IsWindowVisible(hwnd) or user32.IsIconic(hwnd):
            return True
        class_name = ctypes.create_unicode_buffer(128)
        user32.GetClassNameW(hwnd, class_name, len(class_name))
        if class_name.value != "Chrome_WidgetWin_1":
            return True
        executable = process_path(hwnd).replace("/", "\\").casefold()
        cache_markers = [
            str(p).replace("/", "\\").casefold()
            for p in [CACHE_ROOT, *duzk_engine.default_cache_roots(APP_ROOT)]
        ]
        if any(m in executable for m in cache_markers) or "duzkbrowser" in executable or "cloakbrowser" in executable or "fingerprint-chromium" in executable:
            handles.append(hwnd)
        return len(handles) < max(1, min(int(max_windows), 20))

    user32.EnumWindows(enum_window, 0)
    if not handles:
        return {"count": 0, "error": "Không tìm thấy cửa sổ DuzkBrowser đang hiển thị."}
    work = wintypes.RECT()
    if not user32.SystemParametersInfoW(48, 0, ctypes.byref(work), 0):
        work.left, work.top = 0, 0
        work.right, work.bottom = user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)
    count = len(handles)
    columns = min(5, max(1, math.ceil(math.sqrt(count * 16 / 9))))
    rows = math.ceil(count / columns)
    width = max(320, (work.right - work.left) // columns)
    height = max(240, (work.bottom - work.top) // rows)
    for index, hwnd in enumerate(handles):
        column, row = index % columns, index // columns
        user32.SetWindowPos(hwnd, 0, work.left + column * width, work.top + row * height, width, height, 0x0004)
    return {"count": count, "columns": columns, "rows": rows, "error": ""}


def preflight_profile(
    profile: dict,
    proxies: list[dict],
    all_profiles: list[dict],
    *,
    system_info: dict | None = None,
    now: datetime | None = None,
) -> dict:
    """Run read-only consistency checks before a profile is opened."""
    issues: list[dict] = []

    def add(level: str, code: str, message: str) -> None:
        issues.append({"level": level, "code": code, "message": message})

    seed = profile.get("fingerprint_seed")
    if not isinstance(seed, int) or not 10_000 <= seed <= 99_999:
        add("critical", "fingerprint_seed", "Fingerprint seed không hợp lệ.")

    if system_info is not None:
        binary = system_info.get("binary", {})
        if not binary.get("installed"):
            add("critical", "chromium_missing", "Chromium chưa sẵn sàng.")
        bin_kind = str(binary.get("kind") or "").strip()
        bin_ver = str(binary.get("core_version") or binary.get("version") or "").strip()
        prof_brand = str(profile.get("fp_brand") or "").strip().lower()
        prof_brand_ver = str(profile.get("fp_brand_version") or "").strip()
        if bin_ver and prof_brand_ver and prof_brand_ver.lower() != "auto" and prof_brand in ("", "chrome", "edge"):
            bin_head = bin_ver.split(".", 1)[0]
            prof_head = prof_brand_ver.split(".", 1)[0]
            if bin_head.isdigit() and prof_head.isdigit() and abs(int(bin_head) - int(prof_head)) >= 4:
                add(
                    "warning",
                    "brand_version_drift",
                    f"fp_brand_version ({prof_brand_ver}) lệch so với lõi Chromium ({bin_ver}).",
                )
        if bin_kind == "fingerprint_chromium":
            caps = duzk_engine.engine_capabilities(bin_kind, with_runtime_bridge=True)
            ignored_parts: list[str] = []
            if not caps.get("webrtc_ip") and str(profile.get("fp_webrtc_ip") or "").strip():
                ignored_parts.append("WebRTC IP")
            if not caps.get("fonts_dir") and str(profile.get("fp_fonts_dir") or "").strip():
                ignored_parts.append("Custom Fonts Dir")
            if ignored_parts:
                add(
                    "warning",
                    "engine_capability_gap",
                    "Engine Fingerprint-Chromium không hỗ trợ C++ flag cho "
                    + ", ".join(ignored_parts)
                    + " (GPU/Screen/Taskbar/Quota/Canvas đã được DuzkEngine v2 Runtime Bridge tự bù).",
                )
            else:
                add(
                    "info",
                    "engine_runtime_bridge_active",
                    "Đang chạy DuzkEngine v2 Hybrid (Fingerprint-Chromium + Runtime Bridge GPU/Screen/Quota/Canvas).",
                )
        if prof_brand in ("opera", "brave"):
            add(
                "info",
                "brand_client_hints_note",
                f"Brand '{profile.get('fp_brand')}' không tự thêm tên vào Sec-CH-UA trên Chromium; nên ưu tiên Chrome/Edge để khớp 100% Client Hints.",
            )
        if float(system_info.get("disk_free_gb", 0) or 0) < 1:
            add("warning", "disk_low", "Ổ dữ liệu còn dưới 1 GB.")
        resources = system_info.get("resources", {})
        available_gb = float(resources.get("available_gb", 0) or 0)
        if resources and available_gb < 0.8:
            add("critical", "memory_critical", "RAM trống dưới 0,8 GB.")
        elif resources and available_gb < 2:
            add("warning", "memory_low", "RAM trống dưới 2 GB.")

    custom_fonts = str(profile.get("fp_fonts_dir") or profile.get("fonts_dir") or "").strip()
    if custom_fonts and not Path(custom_fonts).is_dir():
        add("warning", "missing_fonts_dir", f"Thư mục font riêng không tồn tại: {custom_fonts}")

    proxy_id = profile.get("proxy_id", "")
    proxy = next((item for item in proxies if item.get("id") == proxy_id), None)
    if proxy_id and not proxy:
        add("critical", "proxy_missing", "Proxy đã gán không còn trong Proxy Manager.")
    else:
        proxy_item = proxy or profile
        if build_proxy(proxy_item):
            health = proxy_item.get("health", {})
            if health.get("error") or (
                health.get("checked_at") and health.get("ok") is False
            ):
                add("critical", "proxy_error", "Proxy đang lỗi hoặc không kết nối được.")
            elif not health.get("ok") or not health.get("checked_at"):
                add("warning", "proxy_untested", "Proxy chưa được kiểm tra.")
            else:
                try:
                    checked_at = datetime.fromisoformat(health["checked_at"])
                    age = ((now or datetime.now()) - checked_at).total_seconds()
                    if age > 24 * 3600:
                        add("warning", "proxy_stale", "Kết quả proxy đã quá 24 giờ.")
                except (TypeError, ValueError):
                    add("warning", "proxy_time", "Không đọc được thời gian kiểm tra proxy.")
                if health.get("ip_changed"):
                    add("warning", "ip_changed", "IP proxy đã thay đổi từ lần kiểm tra trước.")
                if health.get("ok") and not health.get("ip") and not str(profile.get("webrtc_ip") or "").strip():
                    add("warning", "webrtc_ip_missing", "Proxy chưa có exit IP để bảo vệ WebRTC.")
                for warning in geo_warnings(profile, health):
                    add("warning", "geo_mismatch", warning)

            if proxy_id:
                proxy_lookup = {item.get("id"): item for item in proxies}
                shared = [
                    item.get("name", "Hồ sơ khác")
                    for item in all_profiles
                    if item.get("id") != profile.get("id")
                    and item.get("proxy_id") == proxy_id
                    and proxy_lookup.get(proxy_id)
                ]
                if shared:
                    add(
                        "warning",
                        "proxy_shared",
                        f"Proxy đang dùng chung với {len(shared)} hồ sơ khác.",
                    )
        else:
            add("info", "direct_ip", "Đang dùng IP trực tiếp; phù hợp khi bạn chủ động chọn cách này.")

    if profile.get("last_error"):
        add("warning", "last_error", f"Lần mở trước có lỗi: {profile['last_error']}")

    critical_count = sum(item["level"] == "critical" for item in issues)
    warning_count = sum(item["level"] == "warning" for item in issues)
    score = max(0, 100 - critical_count * 35 - warning_count * 12)
    if critical_count:
        status = "Không nên mở"
    elif warning_count:
        status = "Cần chú ý"
    else:
        status = "Sẵn sàng"
    visible_issues = [item["message"] for item in issues if item["level"] != "info"]
    summary = "Không phát hiện vấn đề." if not visible_issues else " · ".join(visible_issues[:2])
    if len(visible_issues) > 2:
        summary += f" · +{len(visible_issues) - 2} cảnh báo"
    return {
        "profile_id": profile.get("id", ""),
        "profile_name": profile.get("name", "Chưa đặt tên"),
        "score": score,
        "status": status,
        "issues": issues,
        "summary": summary,
    }


def preflight_profiles(
    profiles: list[dict],
    proxies: list[dict],
    *,
    system_info: dict | None = None,
    now: datetime | None = None,
) -> dict:
    reports = [
        preflight_profile(
            profile,
            proxies,
            profiles,
            system_info=system_info,
            now=now,
        )
        for profile in profiles
    ]
    return {
        "reports": reports,
        "total": len(reports),
        "ready": sum(report["status"] == "Sẵn sàng" for report in reports),
        "attention": sum(report["status"] == "Cần chú ý" for report in reports),
        "blocked": sum(report["status"] == "Không nên mở" for report in reports),
    }


class ProfileLock:
    """OS-backed per-profile lock that is released automatically after a crash."""

    def __init__(self, folder: Path):
        self.path = folder / ".manager.lock"
        self.handle = None

    def acquire(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.handle = self.path.open("a+b")
        self.handle.seek(0)
        if os.name == "nt":
            import msvcrt

            try:
                msvcrt.locking(self.handle.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError as exc:
                self.handle.close()
                self.handle = None
                raise RuntimeError("Hồ sơ đang được sử dụng bởi một tiến trình khác.") from exc
        self.handle.seek(0)
        self.handle.truncate()
        self.handle.write(
            json.dumps(
                {"pid": os.getpid(), "locked_at": datetime.now().isoformat(timespec="seconds")}
            ).encode("utf-8")
        )
        self.handle.flush()

    def release(self) -> None:
        if not self.handle:
            return
        if os.name == "nt":
            import msvcrt

            with suppress(OSError):
                self.handle.seek(0)
                msvcrt.locking(self.handle.fileno(), msvcrt.LK_UNLCK, 1)
        self.handle.close()
        self.handle = None
        with suppress(OSError):
            self.path.unlink()

    def __enter__(self):
        self.acquire()
        return self

    def __exit__(self, _exc_type, _exc, _tb):
        self.release()


class AppInstanceLock(ProfileLock):
    """Prevent two manager windows from editing the same local JSON stores."""

    def __init__(self, path: Path | None = None):
        super().__init__(Path(path or DATA_ROOT / ".manager-instance.lock").parent)
        self.path = Path(path or DATA_ROOT / ".manager-instance.lock")

    def acquire(self) -> None:
        try:
            super().acquire()
        except RuntimeError as exc:
            raise RuntimeError(
                "DuzkBrowser Manager đang mở. Hãy dùng cửa sổ hiện có thay vì chạy thêm một bản."
            ) from exc


def manager_instance_running(data_root: Path | None = None) -> bool:
    """Tell whether a GUI holds the instance lock, without ever taking the lock itself."""
    if os.name != "nt":
        return False
    try:
        with (Path(data_root or DATA_ROOT) / ".manager-instance.lock").open("rb") as handle:
            handle.read(1)
    except PermissionError:  # the byte is range-locked by the running GUI
        return True
    except OSError:
        return False
    return False


# Applies to new backups only; older ones with shorter passwords can still be restored.
MIN_BACKUP_PASSWORD_LEN = 10


def backup_profile(profile: dict, password: str) -> Path:
    if len(password) < MIN_BACKUP_PASSWORD_LEN:
        raise ValueError(f"Mật khẩu backup phải có ít nhất {MIN_BACKUP_PASSWORD_LEN} ký tự.")
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

    folder = profile_folder(profile["id"])
    if not folder.exists():
        folder.mkdir(parents=True)
    profile_copy = json.loads(json.dumps(profile))
    export_portable_secrets(profile_copy)
    with tempfile.TemporaryDirectory(prefix="cbm-backup-", dir=DATA_ROOT) as temp_name:
        archive = Path(temp_name) / "profile.zip"
        with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as zip_handle:
            zip_handle.writestr(
                "manifest.json",
                json.dumps(
                    {
                        "format": 1,
                        "app_version": APP_VERSION,
                        "profile": profile_copy,
                    },
                    ensure_ascii=False,
                ),
            )
            for file_path in folder.rglob("*"):
                if file_path.is_file() and file_path.name != ".manager.lock":
                    zip_handle.write(file_path, Path("profile") / file_path.relative_to(folder))
        raw = archive.read_bytes()

    salt = secrets.token_bytes(16)
    nonce = secrets.token_bytes(12)
    key = Scrypt(salt=salt, length=32, n=2**15, r=8, p=1).derive(password.encode("utf-8"))
    encrypted = AESGCM(key).encrypt(nonce, raw, b"CBM1")
    safe_name = "".join(ch for ch in profile.get("name", "profile") if ch.isalnum() or ch in " -_").strip()
    destination = (
        BACKUP_ROOT
        / f"{safe_name or 'profile'}-{datetime.now():%Y%m%d-%H%M%S-%f}-{profile['id'][:8]}.cbm"
    )
    destination.write_bytes(b"CBM1" + salt + nonce + encrypted)
    register_profile_backup(destination, profile, backup_root=BACKUP_ROOT)
    return destination


def restore_profile_backup(path: Path, password: str, store: ProfileStore) -> dict:
    from cryptography.exceptions import InvalidTag
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

    payload = path.read_bytes()
    if len(payload) < 33 or payload[:4] != b"CBM1":
        raise ValueError("File backup không đúng định dạng DuzkBrowser Manager.")
    salt, nonce, encrypted = payload[4:20], payload[20:32], payload[32:]
    key = Scrypt(salt=salt, length=32, n=2**15, r=8, p=1).derive(password.encode("utf-8"))
    try:
        raw = AESGCM(key).decrypt(nonce, encrypted, b"CBM1")
    except InvalidTag as exc:
        raise ValueError("Mật khẩu backup không đúng hoặc file đã bị thay đổi.") from exc

    with zipfile.ZipFile(io.BytesIO(raw)) as zip_handle:
        manifest = json.loads(zip_handle.read("manifest.json").decode("utf-8"))
        profile = manifest.get("profile")
        if manifest.get("format") != 1 or not isinstance(profile, dict):
            raise ValueError("Backup thiếu thông tin hồ sơ.")
        profile_id = profile.get("id", "")
        if store.get(profile_id):
            raise ValueError("Hồ sơ này đã tồn tại. Hãy xóa bản hiện tại trước khi khôi phục.")
        destination = profile_folder(profile_id)
        destination.mkdir(parents=True, exist_ok=False)
        try:
            root = destination.resolve()
            for member in zip_handle.infolist():
                member_path = Path(member.filename)
                if not member.filename.startswith("profile/") or member.is_dir():
                    continue
                relative = Path(*member_path.parts[1:])
                target = (destination / relative).resolve()
                if root not in target.parents:
                    raise ValueError("Backup chứa đường dẫn không an toàn.")
                target.parent.mkdir(parents=True, exist_ok=True)
                with zip_handle.open(member) as source, target.open("wb") as output:
                    shutil.copyfileobj(source, output)
        except Exception:
            shutil.rmtree(destination, ignore_errors=True)
            raise

    restore_portable_secrets(profile)
    store.profiles.append(profile)
    store._migrate()
    store.save()
    return profile


def _backup_index_path(backup_root: Path, index_file: Path | None = None) -> Path:
    return Path(index_file) if index_file else Path(backup_root) / "backup-index.json"


def _load_backup_index(path: Path) -> list[dict]:
    if not path.exists():
        return []
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        entries = payload.get("backups", []) if isinstance(payload, dict) else []
        return entries if isinstance(entries, list) else []
    except (OSError, json.JSONDecodeError):
        return []


def _save_backup_index(path: Path, entries: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".tmp")
    temp.write_text(
        json.dumps(
            {"version": 1, "backups": entries},
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    temp.replace(path)


_backup_index_lock = threading.Lock()


def register_profile_backup(
    path: Path,
    profile: dict,
    *,
    backup_root: Path | None = None,
    index_file: Path | None = None,
) -> dict:
    backup_root = Path(backup_root or BACKUP_ROOT)
    path = Path(path)
    index_path = _backup_index_path(backup_root, index_file)
    stat = path.stat()
    record = {
        "id": str(uuid.uuid4()),
        "file": path.name,
        "profile_id": str(profile.get("id", "")),
        "profile_name": str(profile.get("name", "")),
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "size": stat.st_size,
        "sha256": sha256_file(path),
        "app_version": APP_VERSION,
    }
    with _backup_index_lock:
        entries = [
            item
            for item in _load_backup_index(index_path)
            if item.get("file") != path.name
        ]
        entries.append(record)
        entries.sort(key=lambda item: str(item.get("created_at", "")), reverse=True)
        _save_backup_index(index_path, entries)
    return record


def backup_records(
    *,
    backup_root: Path | None = None,
    index_file: Path | None = None,
) -> list[dict]:
    backup_root = Path(backup_root or BACKUP_ROOT)
    backup_root.mkdir(parents=True, exist_ok=True)
    index_path = _backup_index_path(backup_root, index_file)
    indexed = {
        str(item.get("file", "")): dict(item)
        for item in _load_backup_index(index_path)
        if item.get("file")
    }
    records: list[dict] = []
    for path in sorted(backup_root.glob("*.cbm"), key=lambda item: item.stat().st_mtime, reverse=True):
        record = indexed.pop(path.name, None) or {
            "id": f"unindexed-{path.name}",
            "file": path.name,
            "profile_id": "",
            "profile_name": "Backup cũ chưa có chỉ mục",
            "created_at": datetime.fromtimestamp(path.stat().st_mtime).isoformat(timespec="seconds"),
            "size": path.stat().st_size,
            "sha256": "",
            "app_version": "",
        }
        record["path"] = str(path)
        record["exists"] = True
        record["status"] = "indexed" if record.get("sha256") else "unindexed"
        records.append(record)
    for record in indexed.values():
        record["path"] = str(backup_root / str(record.get("file", "")))
        record["exists"] = False
        record["status"] = "missing"
        records.append(record)
    return sorted(records, key=lambda item: str(item.get("created_at", "")), reverse=True)


def verify_backup_record(record: dict) -> dict:
    result = dict(record)
    path = Path(str(record.get("path", "")))
    if not path.is_file():
        result.update({"status": "missing", "verified": False, "error": "File không còn tồn tại."})
        return result
    expected = str(record.get("sha256", ""))
    if not expected:
        result.update(
            {
                "status": "unindexed",
                "verified": False,
                "error": "Backup cũ chưa có SHA-256 trong chỉ mục.",
            }
        )
        return result
    actual = sha256_file(path)
    valid = hmac.compare_digest(expected.upper(), actual.upper())
    result.update(
        {
            "actual_sha256": actual,
            "verified": valid,
            "status": "verified" if valid else "mismatch",
            "error": "" if valid else "SHA-256 không khớp; file có thể đã bị thay đổi.",
        }
    )
    return result


def verify_backup_records(records: list[dict], on_result=None) -> dict:
    results: list[dict] = []
    for record in records:
        checked = verify_backup_record(record)
        results.append(checked)
        if on_result:
            on_result(checked)
    return {
        "records": results,
        "total": len(results),
        "verified": sum(item.get("verified") is True for item in results),
        "failed": sum(item.get("status") in {"missing", "mismatch"} for item in results),
        "unindexed": sum(item.get("status") == "unindexed" for item in results),
    }


def backup_coverage(profiles: list[dict], records: list[dict], now: datetime | None = None) -> list[dict]:
    now = now or datetime.now()
    by_profile: dict[str, list[dict]] = {}
    for record in records:
        profile_id = str(record.get("profile_id", ""))
        if profile_id and record.get("exists"):
            by_profile.setdefault(profile_id, []).append(record)
    coverage: list[dict] = []
    for profile in profiles:
        profile_id = str(profile.get("id", ""))
        candidates = sorted(
            by_profile.get(profile_id, []),
            key=lambda item: str(item.get("created_at", "")),
            reverse=True,
        )
        latest = candidates[0] if candidates else None
        age_days: float | None = None
        if latest:
            with suppress(ValueError):
                created = datetime.fromisoformat(str(latest.get("created_at", "")))
                age_days = max(0.0, (now - created).total_seconds() / 86400)
        status = "Chưa sao lưu" if not latest else ("Cũ" if age_days is not None and age_days > 7 else "Đã sao lưu")
        coverage.append(
            {
                "profile_id": profile_id,
                "profile_name": str(profile.get("name", "")),
                "status": status,
                "latest": latest,
                "age_days": age_days,
                "count": len(candidates),
            }
        )
    return coverage


def backup_profiles_batch(profiles: list[dict], password: str, on_result=None) -> dict:
    results: list[dict] = []
    for profile in profiles:
        try:
            path = backup_profile(profile, password)
            result = {
                "profile_id": profile.get("id", ""),
                "profile_name": profile.get("name", ""),
                "path": str(path),
                "ok": True,
                "error": "",
            }
        except Exception as exc:
            result = {
                "profile_id": profile.get("id", ""),
                "profile_name": profile.get("name", ""),
                "path": "",
                "ok": False,
                "error": str(exc),
            }
        results.append(result)
        if on_result:
            on_result(result)
    return {
        "results": results,
        "total": len(results),
        "ok": sum(item["ok"] for item in results),
        "failed": sum(not item["ok"] for item in results),
    }


def resolve_browser_binary(info: dict | None = None) -> dict:
    """Resolve active keyless browser binary via duzk_engine (zero cloakbrowser SDK)."""
    roots = [CACHE_ROOT, *[r for r in duzk_engine.default_cache_roots(APP_ROOT) if r != CACHE_ROOT]]
    return duzk_engine.resolve_browser_binary(info, cache_roots=roots)


def system_diagnostics() -> dict:
    result = {
        "app_version": APP_VERSION,
        "app_brand": "DuzkBrowser",
        "data_root": str(DATA_ROOT),
        "cache_root": str(CACHE_ROOT),
        "source_exists": (APP_ROOT / "duzk_engine").is_dir(),
        "runtime_exists": Path(sys.executable).is_file(),
        "disk_free_gb": 0.0,
        "resources": system_resource_status(),
    }
    with suppress(OSError):
        result["disk_free_gb"] = round(shutil.disk_usage(DATA_ROOT).free / (1024**3), 1)
    result["wrapper_version"] = f"duzk_engine {APP_VERSION}"
    result["binary"] = resolve_browser_binary()
    result["installed_engines"] = [e.to_dict() for e in duzk_engine.list_installed_engines([CACHE_ROOT, *duzk_engine.default_cache_roots(APP_ROOT)])]
    result["engine_config"] = duzk_engine.load_engine_config(DATA_ROOT)
    result["license"] = {
        "keyed": False,
        "mode": "keyless",
        "key_masked": "Độc lập (Không cần Key)",
    }
    return result


def binary_capabilities(diagnostics: dict | None = None) -> dict:
    """Summarize keyless engine adapter tier and verified fingerprint flags."""
    diag = diagnostics if diagnostics is not None else system_diagnostics()
    binary = diag.get("binary", {})
    lic = diag.get("license", {})
    # Respect explicit mock overrides only for backwards-compatible caller diagnostics
    is_pro = bool(lic.get("keyed"))
    engine_kind = str(binary.get("kind") or duzk_engine.DEFAULT_ENGINE_KIND)
    tier = "pro" if is_pro else ("keyless" if binary.get("keyless", True) else "free")
    supported_flags = [
        "--fingerprint",
        "--fingerprint-platform",
        "--fingerprint-platform-version",
        "--fingerprint-brand",
        "--fingerprint-brand-version",
        "--fingerprint-gpu-vendor",
        "--fingerprint-gpu-renderer",
        "--fingerprint-hardware-concurrency",
        "--fingerprint-device-memory",
        "--fingerprint-screen-width",
        "--fingerprint-screen-height",
        "--fingerprint-taskbar-height",
        "--fingerprint-fonts-dir",
        "--fingerprint-webrtc-ip",
        "--fingerprint-location",
        "--fingerprint-noise",
        "--fingerprint-timezone",
        "--fingerprint-locale",
        "--fingerprint-storage-quota",
    ]
    if engine_kind == "fingerprint_chromium":
        supported_flags = [
            "--fingerprint",
            "--fingerprint-platform",
            "--fingerprint-platform-version",
            "--fingerprint-brand",
            "--fingerprint-brand-version",
            "--fingerprint-hardware-concurrency",
            "--fingerprint-memory",
            "--fingerprint-screen-width",
            "--fingerprint-screen-height",
            "--fingerprint-device-scale-factor",
            "--fingerprint-location",
            "--disable-spoofing",
            "--timezone",
            "--lang",
            "--accept-lang",
        ]
    return {
        "tier": tier,
        "is_pro": is_pro,
        "keyless": not is_pro,
        "engine_kind": engine_kind,
        "adapter_label": binary.get("label") or duzk_engine.get_adapter(engine_kind).label,
        "binary_version": binary.get("version") or "unknown",
        "installed": bool(binary.get("installed")),
        "supported_flags": supported_flags,
        "extended_runtime_flags": [
            "--force-dark-mode",
            "--force-device-scale-factor",
            "--force-webrtc-ip-handling-policy",
            "--touch-events",
            "--accept-lang",
        ],
        "free_flags": supported_flags,
        "pro_only_flags": [
            "--fingerprint-portable-cookies",
            "--fingerprint-windows-font-metrics",
            "--fingerprint-transparent-proxy",
            "--fingerprint-allow-3p-cookies",
        ] if is_pro else [],
        "summary": (
            f"DuzkBrowser Độc Lập ({engine_kind} · {binary.get('version') or 'chưa cài'} · Không cần License Key)"
        ),
    }


def startup_readiness(store: ProfileStore, proxy_store: ProxyStore) -> dict:
    """Summarize local launch readiness without opening profiles or reading cookies."""
    diagnostics = system_diagnostics()
    health = data_health_report(store, proxy_store)
    records = backup_records()
    coverage = backup_coverage(store.profiles, records)
    checks: list[dict] = []

    def add(code: str, label: str, status: str, detail: str) -> None:
        checks.append({"code": code, "label": label, "status": status, "detail": detail})

    binary = diagnostics.get("binary", {})
    add(
        "chromium",
        "Chromium",
        "ready" if binary.get("installed") else "critical",
        (
            f"Engine {binary.get('version', 'unknown')} đã sẵn sàng."
            if binary.get("installed")
            else "Chưa tìm thấy Chromium; không thể mở hồ sơ."
        ),
    )
    add(
        "data",
        "Dữ liệu hồ sơ",
        "critical" if health["critical"] else ("warning" if health["warnings"] else "ready"),
        f"{health['critical']} lỗi nghiêm trọng · {health['warnings']} cảnh báo.",
    )
    add(
        "snapshot",
        "Snapshot cấu hình",
        "ready" if health.get("latest_snapshot") else "warning",
        (
            f"Đã có {Path(health['latest_snapshot']).name}."
            if health.get("latest_snapshot")
            else "Chưa có snapshot cấu hình."
        ),
    )
    disk_free = float(diagnostics.get("disk_free_gb", 0) or 0)
    add(
        "disk",
        "Dung lượng ổ dữ liệu",
        "critical" if disk_free and disk_free < 1 else ("warning" if disk_free and disk_free < 3 else "ready"),
        f"Còn {disk_free:.1f} GB trên ổ dữ liệu.",
    )
    unprotected = sum(item["status"] == "Chưa sao lưu" for item in coverage)
    stale = sum(item["status"] == "Cũ" for item in coverage)
    if not store.profiles:
        backup_status = "ready"
        backup_detail = "Chưa có hồ sơ cần backup."
    elif unprotected:
        backup_status = "warning"
        backup_detail = f"{unprotected} hồ sơ chưa từng backup."
    elif stale:
        backup_status = "warning"
        backup_detail = f"{stale} hồ sơ có backup quá 7 ngày."
    else:
        backup_status = "ready"
        backup_detail = "Tất cả hồ sơ có backup gần đây."
    add("backup", "Backup hồ sơ", backup_status, backup_detail)

    recovery_events = [
        event
        for event in (store.recovery_event, proxy_store.recovery_event)
        if event
    ]
    if any(event.get("status") == "empty" for event in recovery_events):
        config_status = "critical"
        config_detail = "Có file cấu hình hỏng và không tìm thấy bản dự phòng hợp lệ."
    elif recovery_events:
        config_status = "warning"
        config_detail = "App vừa tự khôi phục cấu hình từ bản dự phòng."
    else:
        config_status = "ready"
        config_detail = "File cấu hình đọc được bình thường."
    add("config", "Độ bền cấu hình", config_status, config_detail)

    critical = sum(item["status"] == "critical" for item in checks)
    warnings = sum(item["status"] == "warning" for item in checks)
    ready = sum(item["status"] == "ready" for item in checks)
    return {
        "status": "critical" if critical else ("warning" if warnings else "ready"),
        "checks": checks,
        "ready": ready,
        "warnings": warnings,
        "critical": critical,
        "total": len(checks),
        "profiles": len(store.profiles),
        "proxies": len(proxy_store.proxies),
        "backup_files": len(records),
    }


def create_support_bundle(
    store: ProfileStore,
    proxy_store: ProxyStore,
    *,
    export_root: Path | None = None,
) -> Path:
    """Create a privacy-minimal diagnostic ZIP without profile names or browser data."""
    export_root = Path(export_root or EXPORT_ROOT)
    export_root.mkdir(parents=True, exist_ok=True)
    readiness = startup_readiness(store, proxy_store)
    diagnostics = system_diagnostics()
    binary = diagnostics.get("binary", {})
    health = data_health_report(store, proxy_store)
    issue_counts: dict[str, int] = {}
    for issue in health.get("issues", []):
        code = str(issue.get("code", "unknown"))
        issue_counts[code] = issue_counts.get(code, 0) + 1
    events = [
        {
            "time": item.get("time", ""),
            "action": item.get("action", ""),
            "status": item.get("status", ""),
        }
        for item in read_audit(100)
    ]
    payload = {
        "format": 1,
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "privacy": "No cookies, passwords, proxy addresses, profile names, URLs, or website content.",
        "app": {
            "version": APP_VERSION,
            "platform": os.name,
            "data_drive_free_gb": diagnostics.get("disk_free_gb", 0),
            "ram": diagnostics.get("resources", {}),
        },
        "browser": {
            "installed": bool(binary.get("installed")),
            "version": binary.get("version", ""),
            "tier": binary.get("tier", ""),
            "platform": binary.get("platform", ""),
        },
        "counts": {
            "profiles": len(store.profiles),
            "proxies": len(proxy_store.proxies),
            "backup_files": len(backup_records()),
        },
        "readiness": {
            "status": readiness["status"],
            "ready": readiness["ready"],
            "warnings": readiness["warnings"],
            "critical": readiness["critical"],
            "checks": readiness["checks"],
        },
        "data_health": {
            "status": health["status"],
            "critical": health["critical"],
            "warnings": health["warnings"],
            "issue_counts": issue_counts,
        },
        "recent_events": events,
    }
    destination = export_root / f"support-bundle-{datetime.now():%Y%m%d-%H%M%S}.zip"
    with zipfile.ZipFile(destination, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(
            "diagnostics.json",
            json.dumps(payload, ensure_ascii=False, indent=2),
        )
        archive.writestr(
            "README.txt",
            (
                "DuzkBrowser Manager support bundle\n"
                "Gói này không chứa cookie, mật khẩu, địa chỉ proxy, tên hồ sơ, URL "
                "hoặc nội dung website.\n"
            ),
        )
    return destination


def system_resource_status() -> dict:
    """Return a lightweight local RAM snapshot without third-party packages."""
    result = {
        "total_gb": 0.0,
        "available_gb": 0.0,
        "used_percent": 0.0,
        "cpu_count": os.cpu_count() or 1,
    }
    if os.name != "nt":
        return result

    class MEMORYSTATUSEX(ctypes.Structure):
        _fields_ = [
            ("dwLength", wintypes.DWORD),
            ("dwMemoryLoad", wintypes.DWORD),
            ("ullTotalPhys", ctypes.c_ulonglong),
            ("ullAvailPhys", ctypes.c_ulonglong),
            ("ullTotalPageFile", ctypes.c_ulonglong),
            ("ullAvailPageFile", ctypes.c_ulonglong),
            ("ullTotalVirtual", ctypes.c_ulonglong),
            ("ullAvailVirtual", ctypes.c_ulonglong),
            ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
        ]

    status = MEMORYSTATUSEX()
    status.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
        return result
    result.update(
        {
            "total_gb": round(status.ullTotalPhys / (1024**3), 1),
            "available_gb": round(status.ullAvailPhys / (1024**3), 1),
            "used_percent": float(status.dwMemoryLoad),
        }
    )
    return result


def resource_guard(
    running_count: int,
    resources: dict | None = None,
) -> dict:
    snapshot = dict(resources or system_resource_status())
    available_gb = float(snapshot.get("available_gb", 0) or 0)
    used_percent = float(snapshot.get("used_percent", 0) or 0)
    recommended = max(1, min(8, int(max(0.0, available_gb - 2.0) / 1.25)))

    if available_gb and (available_gb < 0.8 or used_percent >= 97):
        level = "blocked"
        message = (
            f"RAM chỉ còn {available_gb:.1f} GB. Hãy đóng bớt ứng dụng hoặc hồ sơ trước khi mở thêm."
        )
    elif available_gb and (available_gb < 2 or running_count >= recommended):
        level = "warning"
        message = (
            f"RAM còn {available_gb:.1f} GB; máy nên chạy tối đa khoảng "
            f"{recommended} hồ sơ cùng lúc."
        )
    else:
        level = "ready"
        message = (
            f"RAM trống {available_gb:.1f} GB · khuyến nghị tối đa {recommended} hồ sơ cùng lúc."
        )
    return {
        **snapshot,
        "running_count": max(0, int(running_count)),
        "recommended_profiles": recommended,
        "level": level,
        "message": message,
    }


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest().upper()


def _browser_marker_paths(cache_root: Path, platform_tag: str) -> list[Path]:
    return [
        cache_root / f"latest_version_{platform_tag}",
        cache_root / "latest_version",
    ]


def capture_browser_markers(cache_root: Path, platform_tag: str) -> dict:
    result = {}
    for marker in _browser_marker_paths(cache_root, platform_tag):
        try:
            result[marker.name] = marker.read_text(encoding="utf-8").strip()
        except OSError:
            result[marker.name] = None
    return result


def restore_browser_markers(
    markers: dict,
    cache_root: Path,
    platform_tag: str,
) -> None:
    cache_root.mkdir(parents=True, exist_ok=True)
    for marker in _browser_marker_paths(cache_root, platform_tag):
        value = markers.get(marker.name)
        if value:
            temp = marker.with_suffix(".tmp")
            temp.write_text(str(value), encoding="utf-8")
            temp.replace(marker)
        else:
            with suppress(OSError):
                marker.unlink()


def browser_update_records(root: Path = BROWSER_UPDATE_ROOT) -> list[dict]:
    if not root.exists():
        return []
    records = []
    for path in sorted(root.glob("update-*.json"), reverse=True):
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(record, dict):
                record["_record_path"] = str(path)
                records.append(record)
        except (OSError, json.JSONDecodeError):
            continue
    return records


def _write_browser_update_record(record: dict, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {key: value for key, value in record.items() if key != "_record_path"}
    temp = path.with_suffix(".tmp")
    temp.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    temp.replace(path)
    record["_record_path"] = str(path)


def validate_browser_version(version: str, *, engine_kind: str | None = None) -> dict:
    with tempfile.TemporaryDirectory(prefix="dzb-engine-check-", dir=DATA_ROOT) as temp_name:
        context = duzk_engine.launch_persistent_context(
            temp_name,
            headless=True,
            browser_version=version,
            engine_kind=engine_kind,
            stealth_args=False,
            chromium_sandbox=True,
            locale="vi-VN",
            timezone="Asia/Ho_Chi_Minh",
            args=secure_browser_args(54321),
        )
        try:
            page = context.pages[0] if context.pages else context.new_page()
            page.goto("about:blank", wait_until="domcontentloaded", timeout=15_000)
            webdriver = page.evaluate("navigator.webdriver")
            user_agent = page.evaluate("navigator.userAgent")
            if webdriver is not False:
                raise RuntimeError("Chromium mới không vượt kiểm tra navigator.webdriver.")
        finally:
            context.close()
    return {"ok": True, "webdriver": False, "user_agent": user_agent}


def safe_browser_update(
    *,
    updater=None,
    validator=None,
    info_getter=None,
    cache_root: Path = CACHE_ROOT,
    record_root: Path = BROWSER_UPDATE_ROOT,
) -> dict:
    if info_getter is None:
        info_getter = resolve_browser_binary
    engine_config_before: dict | None = None
    if updater is None:
        engine_config_before = duzk_engine.load_engine_config(DATA_ROOT)
        adapter = duzk_engine.FingerprintChromiumAdapter()

        def _github_updater() -> str:
            releases = adapter.fetch_remote_releases()
            if not releases:
                return ""
            latest = releases[0]
            current = info_getter()
            if current.get("kind") == adapter.kind and current.get("version") == latest.version:
                return ""
            install = adapter.install_release(
                latest, cache_root=cache_root, require_sha256=True
            )
            duzk_engine.save_engine_config(
                {"preferred_kind": install.kind, "preferred_version": install.version},
                DATA_ROOT,
            )
            return install.version

        updater = _github_updater
    check = validator or validate_browser_version

    before = dict(info_getter())
    platform_tag = str(before.get("platform", "windows-x64"))
    binary_before = Path(before.get("binary_path", ""))
    record = {
        "id": str(uuid.uuid4()),
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "status": "preparing",
        "before": {
            **before,
            "sha256": (
                sha256_file(binary_before)
                if binary_before.is_file()
                else ""
            ),
        },
        "after": {},
        "markers_before": capture_browser_markers(cache_root, platform_tag),
        "engine_config_before": engine_config_before,
        "validation": {},
        "error": "",
    }
    record_path = record_root / (
        f"update-{datetime.now():%Y%m%d-%H%M%S}-{record['id'][:8]}.json"
    )
    _write_browser_update_record(record, record_path)

    try:
        new_version = updater()
        if not new_version:
            record["status"] = "up_to_date"
            _write_browser_update_record(record, record_path)
            return record

        after = dict(info_getter())
        binary_after = Path(after.get("binary_path", ""))
        if str(after.get("version")) != str(new_version):
            raise RuntimeError(
                f"Engine tải xong nhưng phiên bản đang chọn là {after.get('version')}."
            )
        if not binary_after.is_file():
            raise RuntimeError("Không tìm thấy chrome.exe của engine mới.")
        after["sha256"] = sha256_file(binary_after)
        record["after"] = after
        record["validation"] = check(str(new_version))
        record["status"] = "verified"
        _write_browser_update_record(record, record_path)
        return record
    except Exception as exc:
        restore_browser_markers(record["markers_before"], cache_root, platform_tag)
        if engine_config_before is not None:
            duzk_engine.save_engine_config(engine_config_before, DATA_ROOT)
        record["status"] = "rolled_back"
        record["error"] = str(exc)
        _write_browser_update_record(record, record_path)
        return record


def rollback_browser_update(
    record: dict,
    *,
    validator=None,
    cache_root: Path = CACHE_ROOT,
) -> dict:
    previous = record.get("before", {})
    version = str(previous.get("version", "")).strip()
    binary = Path(previous.get("binary_path", ""))
    if not version or not binary.is_file():
        raise ValueError("Engine trước đó không còn trên máy nên không thể rollback.")
    expected_hash = str(previous.get("sha256", ""))
    if expected_hash and sha256_file(binary) != expected_hash:
        raise ValueError("Engine trước đó đã thay đổi; dừng rollback để bảo vệ an toàn.")

    check = validator or validate_browser_version
    validation = check(version)
    platform_tag = str(previous.get("platform", "windows-x64"))
    restore_browser_markers(
        record.get("markers_before", {}),
        cache_root,
        platform_tag,
    )
    engine_config = record.get("engine_config_before")
    if isinstance(engine_config, dict):
        duzk_engine.save_engine_config(engine_config, DATA_ROOT)
    record["status"] = "manual_rollback"
    record["rolled_back_at"] = datetime.now().isoformat(timespec="seconds")
    record["rollback_validation"] = validation
    path_value = record.get("_record_path")
    if path_value:
        _write_browser_update_record(record, Path(path_value))
    return record


def parse_cookies_text(raw: str) -> list[dict]:
    """Parse cookies from JSON array/object or Netscape cookies.txt format."""
    text = (raw or "").strip()
    if not text:
        return []
    if text.startswith("[") or text.startswith("{"):
        parsed = json.loads(text)
        items = parsed if isinstance(parsed, list) else parsed.get("cookies", [])
        if not isinstance(items, list):
            raise ValueError("Dữ liệu JSON cookie phải là một mảng.")
        return [item for item in items if isinstance(item, dict)]
    cookies: list[dict] = []
    for line in text.splitlines():
        s = line.strip()
        if not s:
            continue
        http_only = s.startswith("#HttpOnly_")
        if s.startswith("#") and not http_only:
            continue
        clean = s[len("#HttpOnly_"):] if http_only else s
        parts = clean.split("\t")
        if len(parts) < 7:
            continue
        domain, _sub, path, secure_str, exp_str, name = parts[:6]
        value = "\t".join(parts[6:])
        try:
            exp = float(exp_str)
        except ValueError:
            exp = 0.0
        cookies.append(
            {
                "domain": domain,
                "path": path or "/",
                "secure": secure_str.upper() == "TRUE",
                "httpOnly": http_only,
                "expires": exp if exp > 0 else -1,
                "name": name,
                "value": value,
            }
        )
    return cookies


def format_cookies_json(cookies: list[dict]) -> str:
    return json.dumps(cookies, ensure_ascii=False, indent=2)


def format_cookies_netscape(cookies: list[dict]) -> str:
    lines = ["# Netscape HTTP Cookie File", "# Exported by DuzkBrowser Manager"]
    for c in cookies:
        domain = str(c.get("domain", ""))
        if not domain:
            continue
        sub = "TRUE" if domain.startswith(".") else "FALSE"
        path = str(c.get("path") or "/")
        secure = "TRUE" if c.get("secure") else "FALSE"
        raw_exp = c.get("expires", c.get("expirationDate", 0))
        try:
            exp = int(float(raw_exp)) if raw_exp and float(raw_exp) > 0 else 0
        except (TypeError, ValueError):
            exp = 0
        name = str(c.get("name", ""))
        value = str(c.get("value", ""))
        lines.append("\t".join([domain, sub, path, secure, str(exp), name, value]))
    return "\n".join(lines) + "\n"


def normalize_playwright_cookie(cookie: dict) -> dict | None:
    name = str(cookie.get("name", "")).strip()
    domain = str(cookie.get("domain", "")).strip()
    if not name or not domain:
        return None
    item: dict = {
        "name": name,
        "value": str(cookie.get("value", "")),
        "domain": domain,
        "path": str(cookie.get("path") or "/"),
        "secure": bool(cookie.get("secure", False)),
        "httpOnly": bool(cookie.get("httpOnly", False)),
    }
    raw_exp = cookie.get("expires", cookie.get("expirationDate"))
    if raw_exp is not None:
        try:
            exp_val = float(raw_exp)
            if exp_val > 0:
                item["expires"] = exp_val
        except (TypeError, ValueError):
            pass
    raw_ss = str(cookie.get("sameSite", "")).strip().lower()
    if raw_ss == "strict":
        item["sameSite"] = "Strict"
    elif raw_ss in {"none", "no_restriction"}:
        item["sameSite"] = "None"
        item["secure"] = True
    elif raw_ss == "lax":
        item["sameSite"] = "Lax"
    return item


def _launch_cookie_context(profile: dict):
    info = resolve_browser_binary()
    if not info.get("installed"):
        raise RuntimeError("Chưa tìm thấy Chromium; không thể đọc/ghi cookie hồ sơ.")
    folder = profile_folder(profile["id"])
    folder.mkdir(parents=True, exist_ok=True)
    return duzk_engine.launch_persistent_context(
        folder,
        headless=True,
        browser_version=info.get("version") or None,
        engine_kind=info.get("kind") or None,
        stealth_args=False,
        chromium_sandbox=True,
        locale=profile.get("locale") or "vi-VN",
        timezone=profile.get("timezone") or "Asia/Ho_Chi_Minh",
        args=secure_browser_args(profile["fingerprint_seed"], profile),
        profile=profile,
    )


def export_profile_cookies(profile: dict) -> list[dict]:
    with ProfileLock(profile_folder(profile["id"])):
        context = _launch_cookie_context(profile)
        try:
            return list(context.cookies())
        finally:
            context.close()


def import_profile_cookies(profile: dict, raw_text: str) -> dict:
    parsed = parse_cookies_text(raw_text)
    normalized: list[dict] = []
    skipped = 0
    for item in parsed:
        norm = normalize_playwright_cookie(item)
        if norm:
            normalized.append(norm)
        else:
            skipped += 1
    if not normalized:
        raise ValueError("Không tìm thấy cookie hợp lệ trong nội dung nhập.")
    with ProfileLock(profile_folder(profile["id"])):
        context = _launch_cookie_context(profile)
        try:
            context.add_cookies(normalized)
        finally:
            context.close()
    return {"imported": len(normalized), "skipped": skipped}


def export_profile_cookies_cdp(debug_port: int) -> list[dict]:
    """Export cookies from an already-running profile via Playwright CDP."""
    if not debug_port or int(debug_port) <= 0:
        raise ValueError("Hồ sơ không có debug_port để đọc cookie trực tiếp.")
    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        browser = pw.chromium.connect_over_cdp(f"http://127.0.0.1:{int(debug_port)}")
        try:
            contexts = browser.contexts
            if not contexts:
                return []
            return list(contexts[0].cookies())
        finally:
            with suppress(Exception):
                browser.close()


def import_profile_cookies_cdp(debug_port: int, raw_text: str) -> dict:
    """Import cookies into an already-running profile via Playwright CDP."""
    if not debug_port or int(debug_port) <= 0:
        raise ValueError("Hồ sơ không có debug_port để nhập cookie trực tiếp.")
    parsed = parse_cookies_text(raw_text)
    normalized: list[dict] = []
    skipped = 0
    for item in parsed:
        norm = normalize_playwright_cookie(item)
        if norm:
            normalized.append(norm)
        else:
            skipped += 1
    if not normalized:
        raise ValueError("Không tìm thấy cookie hợp lệ trong nội dung nhập.")
    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        browser = pw.chromium.connect_over_cdp(f"http://127.0.0.1:{int(debug_port)}")
        try:
            contexts = browser.contexts
            ctx = contexts[0] if contexts else browser.new_context()
            ctx.add_cookies(normalized)
        finally:
            with suppress(Exception):
                browser.close()
    return {"imported": len(normalized), "skipped": skipped}


def api_config_path() -> Path:
    return DATA_ROOT / "api_config.json"


def load_api_config() -> dict:
    """Load or initialize persisted Local REST API configuration."""
    path = api_config_path()
    default_cfg = {
        "token": secrets.token_urlsafe(32),
        "port": 19995,
        "auto_start": False,
        "allow_pin_locked": False,
    }
    if not path.exists():
        save_api_config(default_cfg)
        return default_cfg
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("Invalid api_config.json")
    except Exception:
        save_api_config(default_cfg)
        return default_cfg

    changed = False
    token = str(data.get("token") or "").strip()
    if not token:
        token = secrets.token_urlsafe(32)
        changed = True
    try:
        port = int(data.get("port", 19995))
        if not (1 <= port <= 65535):
            port = 19995
            changed = True
    except (TypeError, ValueError):
        port = 19995
        changed = True

    cfg = {
        "token": token,
        "port": port,
        "auto_start": bool(data.get("auto_start", False)),
        "allow_pin_locked": bool(data.get("allow_pin_locked", False)),
    }
    if changed or set(cfg.keys()) - set(data.keys()):
        save_api_config(cfg)
    return cfg


def save_api_config(cfg: dict) -> dict:
    path = api_config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    clean = {
        "token": str(cfg.get("token") or "").strip() or secrets.token_urlsafe(32),
        "port": int(cfg.get("port", 19995)),
        "auto_start": bool(cfg.get("auto_start", False)),
        "allow_pin_locked": bool(cfg.get("allow_pin_locked", False)),
    }
    fd, tmp_path = tempfile.mkstemp(prefix=".api_cfg_", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(clean, fh, ensure_ascii=False, indent=2)
        os.replace(tmp_path, path)
    except Exception:
        with suppress(OSError):
            os.unlink(tmp_path)
        raise
    return clean


def rotate_api_token() -> dict:
    cfg = load_api_config()
    cfg["token"] = secrets.token_urlsafe(32)
    return save_api_config(cfg)


def scan_all_profiles_accounts(
    store: ProfileStore,
    profile_ids: list[str] | None = None,
    *,
    profile_root: Path | None = None,
) -> dict:
    """Run offline read-only account discovery across profiles in ``store`` and save."""
    import account_discovery

    base_root = Path(profile_root or PROFILE_ROOT)
    target_set = set(profile_ids) if profile_ids else None
    scanned = 0
    with_accounts = 0
    errors: list[str] = []

    for profile in store.profiles:
        pid = str(profile.get("id", ""))
        if target_set is not None and pid not in target_set:
            continue
        pdir = base_root / pid
        try:
            result = account_discovery.scan_profile_accounts(pdir, profile=profile)
            profile["detected_accounts"] = result.get("detected_accounts", {})
            profile["detected_summary"] = result.get("detected_summary", "")
            profile["detected_searchable"] = result.get("detected_searchable", "")
            profile["detected_at"] = result.get("detected_at", "")
            scanned += 1
            if profile["detected_accounts"]:
                with_accounts += 1
        except Exception as exc:
            errors.append(f"{profile.get('name', pid)}: {exc}")

    if scanned:
        store.save()
    return {
        "scanned": scanned,
        "with_accounts": with_accounts,
        "errors": errors,
    }


def rotate_jsonl_if_needed(
    path: Path | str,
    *,
    max_bytes: int = 5 * 1024 * 1024,
    keep_files: int = 3,
) -> bool:
    """Rotate a JSONL log file when it exceeds ``max_bytes``.

    Shifts ``file.jsonl`` -> ``file.jsonl.1`` -> ... -> ``file.jsonl.<keep_files>``.
    Returns True if rotated, False otherwise.
    """
    target = Path(path)
    try:
        if not target.is_file() or target.stat().st_size < max(1024, int(max_bytes)):
            return False
    except OSError:
        return False

    keep = max(1, int(keep_files))
    for idx in range(keep, 0, -1):
        older = target.with_name(f"{target.name}.{idx}")
        if idx == keep:
            with suppress(OSError):
                if older.exists():
                    older.unlink()
        else:
            newer = target.with_name(f"{target.name}.{idx + 1}")
            if older.exists():
                with suppress(OSError):
                    os.replace(older, newer)
    with suppress(OSError):
        os.replace(target, target.with_name(f"{target.name}.1"))
        return True
    return False


RECLAIMABLE_CACHE_SUBPATHS: tuple[str, ...] = (
    "Default/Cache",
    "Default/Code Cache",
    "Default/GPUCache",
    "Default/DawnCache",
    "Default/DawnGraphiteCache",
    "Default/DawnWebGPUCache",
    "Default/Service Worker/CacheStorage",
    "Default/Service Worker/ScriptCache",
    "GrShaderCache",
    "ShaderCache",
    "GraphiteDawnCache",
    "GPUCache",
    "BrowserMetrics",
    "Crashpad/reports",
)


def _dir_size_and_files(path: Path) -> tuple[int, int]:
    total = 0
    count = 0
    for root, _, files in os.walk(path):
        for fname in files:
            fpath = os.path.join(root, fname)
            with suppress(OSError):
                total += os.path.getsize(fpath)
                count += 1
    return total, count


def clean_profile_caches(
    profile_ids: list[str] | None = None,
    *,
    dry_run: bool = False,
    profile_root: Path | None = None,
) -> dict:
    """Reclaim disposable Chromium cache directories while preserving all sessions.

    Never touches Cookies, Local Storage, IndexedDB, History, Login Data,
    Preferences, Bookmarks, or Extension data. Skips profiles that are locked.
    """
    base_root = Path(profile_root or PROFILE_ROOT)
    if not base_root.exists():
        return {
            "ok": True,
            "dry_run": bool(dry_run),
            "scanned_profiles": 0,
            "cleaned_profiles": 0,
            "skipped_locked": [],
            "reclaimed_bytes": 0,
            "reclaimed_mb": 0.0,
            "removed_files": 0,
            "errors": [],
        }

    target_set = set(profile_ids) if profile_ids else None
    scanned = 0
    cleaned_profiles = 0
    skipped_locked: list[str] = []
    reclaimed_bytes = 0
    removed_files = 0
    errors: list[str] = []

    for pdir in sorted(base_root.iterdir()):
        if not pdir.is_dir():
            continue
        pid = pdir.name
        if target_set is not None and pid not in target_set:
            continue
        scanned += 1

        # Skip if Chrome SingletonLock exists or Manager ProfileLock is busy
        if (pdir / "SingletonLock").exists() or (pdir / "lockfile").exists():
            skipped_locked.append(pid)
            continue

        lock = ProfileLock(pdir)
        acquired = False
        try:
            lock.acquire()
            acquired = True
        except Exception:
            skipped_locked.append(pid)
            continue

        profile_bytes = 0
        profile_files = 0
        try:
            for rel in RECLAIMABLE_CACHE_SUBPATHS:
                sub = pdir / rel
                if not sub.exists():
                    continue
                b, c = _dir_size_and_files(sub)
                if b == 0 and c == 0 and not sub.is_dir():
                    continue
                if dry_run:
                    profile_bytes += b
                    profile_files += c
                else:
                    try:
                        if sub.is_dir():
                            shutil.rmtree(sub)
                        else:
                            sub.unlink()
                        profile_bytes += b
                        profile_files += c
                    except OSError as exc:
                        # Measure what survived so reported bytes match actual freed space
                        rem_b, rem_c = _dir_size_and_files(sub) if sub.exists() else (0, 0)
                        profile_bytes += max(0, b - rem_b)
                        profile_files += max(0, c - rem_c)
                        errors.append(f"{pid}/{rel}: {exc}")
        finally:
            if acquired:
                lock.release()

        if profile_bytes > 0 or profile_files > 0:
            cleaned_profiles += 1
            reclaimed_bytes += profile_bytes
            removed_files += profile_files

    return {
        "ok": True,
        "dry_run": bool(dry_run),
        "scanned_profiles": scanned,
        "cleaned_profiles": cleaned_profiles,
        "skipped_locked": skipped_locked,
        "reclaimed_bytes": reclaimed_bytes,
        "reclaimed_mb": round(reclaimed_bytes / (1024 * 1024), 2),
        "removed_files": removed_files,
        "errors": errors,
    }


def diversify_profiles(
    store: ProfileStore,
    *,
    profile_ids: list[str] | None = None,
    force_duplicates: bool = True,
    force_all: bool = False,
    include_params: bool = True,
    preserve_persona: bool = False,
) -> dict:
    """Assign diverse real-device hardware & runtime parameters across profiles cleanly."""
    import fingerprint_pool as _fp_pool

    targets = {str(pid).strip() for pid in profile_ids if str(pid).strip()} if profile_ids else None
    result = _fp_pool.diversify_profiles_hardware(
        store.profiles,
        force_duplicates=bool(force_duplicates),
        force_all=bool(force_all),
        include_params=bool(include_params),
        preserve_persona=bool(preserve_persona),
        target_ids=targets,
    )
    # Keep Chrome/Edge fp_brand_version aligned with active installed Chromium core version
    info = resolve_browser_binary()
    core_ver = str(info.get("core_version") or info.get("version") or "").strip()
    if core_ver:
        for prof in store.profiles:
            if targets is not None and prof.get("id") not in targets:
                continue
            brand = str(prof.get("fp_brand") or "").strip()
            if brand in ("Chrome", "Edge"):
                aligned = duzk_engine.align_brand_version(brand, str(prof.get("fp_brand_version") or ""), core_ver)
                if aligned:
                    prof["fp_brand_version"] = aligned
    if result.get("updated", 0) > 0:
        store.save()
    return {"ok": True, **result}


def clear_stale_errors(store: ProfileStore) -> int:
    """Clear stale ``last_error`` strings on profiles in ``store`` and save."""
    cleared = 0
    for profile in store.profiles:
        if str(profile.get("last_error") or "").strip():
            profile["last_error"] = ""
            cleared += 1
    if cleared:
        store.save()
    return cleared
