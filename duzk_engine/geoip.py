# Adapted from CloakBrowser (MIT License, Copyright (c) 2026 CloakHQ) for DuzkBrowser.
"""Offline GeoIP (GeoLite2-City.mmdb) & CGNAT-safe exit-IP resolution for DuzkBrowser."""

from __future__ import annotations

import ipaddress
import logging
import math
import os
import socket
import tempfile
import threading
import time
from pathlib import Path
from urllib.parse import urlparse

logger = logging.getLogger("duzkbrowser.geoip")

GEOIP_DB_URL = "https://github.com/P3TERX/GeoLite.mmdb/raw/download/GeoLite2-City.mmdb"
GEOIP_DB_FILENAME = "GeoLite2-City.mmdb"
GEOIP_UPDATE_INTERVAL = 30 * 86_400
DEFAULT_GEOIP_TIMEOUT_SECONDS = 20.0
GEOIP_TIMEOUT_ENV = "DUZK_GEOIP_TIMEOUT_SECONDS"

_GEOIP_DOWNLOAD_LOCK = threading.Lock()
_IP_ECHO_URLS = (
    "https://api.ipify.org",
    "https://checkip.amazonaws.com",
    "https://ifconfig.me/ip",
)

COUNTRY_LOCALE_MAP: dict[str, str] = {
    "US": "en-US", "GB": "en-GB", "AU": "en-AU", "CA": "en-CA", "NZ": "en-NZ",
    "IE": "en-IE", "ZA": "en-ZA", "SG": "en-SG",
    "DE": "de-DE", "AT": "de-AT", "CH": "de-CH",
    "FR": "fr-FR", "BE": "fr-BE",
    "ES": "es-ES", "MX": "es-MX", "AR": "es-AR", "CO": "es-CO", "CL": "es-CL",
    "BR": "pt-BR", "PT": "pt-PT",
    "IT": "it-IT", "NL": "nl-NL",
    "JP": "ja-JP", "KR": "ko-KR", "CN": "zh-CN", "TW": "zh-TW", "HK": "zh-HK",
    "RU": "ru-RU", "UA": "uk-UA", "PL": "pl-PL", "CZ": "cs-CZ", "RO": "ro-RO",
    "IL": "he-IL", "TR": "tr-TR", "SA": "ar-SA", "AE": "ar-AE", "EG": "ar-EG",
    "IN": "hi-IN", "ID": "id-ID", "PH": "en-PH",
    "TH": "th-TH", "VN": "vi-VN", "MY": "ms-MY",
    "SE": "sv-SE", "NO": "nb-NO", "DK": "da-DK", "FI": "fi-FI",
    "GR": "el-GR", "HU": "hu-HU", "BG": "bg-BG",
    "SI": "sl-SI", "SK": "sk-SK", "HR": "hr-HR", "RS": "sr-RS", "LT": "lt-LT",
    "LV": "lv-LV", "EE": "et-EE", "IS": "is-IS", "LU": "fr-LU", "MT": "en-MT",
    "CY": "el-CY", "MD": "ro-MD", "BY": "ru-BY", "GE": "ka-GE", "AL": "sq-AL",
    "MK": "mk-MK", "BA": "bs-BA",
    "PE": "es-PE", "VE": "es-VE", "EC": "es-EC", "UY": "es-UY", "CR": "es-CR",
    "DO": "es-DO", "GT": "es-GT", "BO": "es-BO", "PY": "es-PY",
    "PK": "en-PK", "BD": "bn-BD", "LK": "si-LK", "KZ": "ru-KZ", "IR": "fa-IR",
    "IQ": "ar-IQ", "JO": "ar-JO", "LB": "ar-LB", "KW": "ar-KW", "QA": "ar-QA",
    "OM": "ar-OM", "BH": "ar-BH",
    "NG": "en-NG", "KE": "en-KE", "MA": "fr-MA", "DZ": "ar-DZ", "TN": "ar-TN",
    "GH": "en-GH",
    "AM": "hy-AM", "AZ": "az-AZ", "UZ": "uz-UZ", "KG": "ky-KG", "TJ": "tg-TJ",
    "TM": "tk-TM",
    "ME": "sr-ME", "XK": "sq-XK", "LI": "de-LI", "MC": "fr-MC", "AD": "ca-AD",
    "MM": "my-MM", "KH": "km-KH", "LA": "lo-LA", "MN": "mn-MN", "BN": "ms-BN",
    "MO": "zh-MO",
    "YE": "ar-YE", "SY": "ar-SY", "PS": "ar-PS", "LY": "ar-LY",
    "ET": "am-ET", "TZ": "sw-TZ", "UG": "en-UG", "SN": "fr-SN", "CI": "fr-CI",
    "CM": "fr-CM", "AO": "pt-AO", "MZ": "pt-MZ", "ZM": "en-ZM", "ZW": "en-ZW",
    "HN": "es-HN", "NI": "es-NI", "SV": "es-SV", "PA": "es-PA", "JM": "en-JM",
    "TT": "en-TT", "PR": "es-PR", "SC": "en-SC",
}


def get_geoip_dir() -> Path:
    """Return DuzkBrowser GeoIP cache folder inside data/geoip."""
    env_dir = os.environ.get("DUZK_GEOIP_DIR", "").strip()
    if env_dir:
        return Path(env_dir)
    app_root = Path(__file__).resolve().parent.parent
    return app_root / "data" / "geoip"


def is_non_global_ip(ip: str) -> bool:
    """Return True if *ip* is private, loopback, link-local, or CGNAT (not globally routable)."""
    try:
        return not ipaddress.ip_address(ip).is_global
    except ValueError:
        return True


def resolve_proxy_geo_with_ip(
    proxy_url: str | None,
    *,
    timeout: float | None = None,
) -> tuple[str | None, str | None, str | None]:
    """Resolve (timezone, locale, exit_ip) via proxy HTTPS echo + local GeoLite2-City.mmdb."""
    try:
        import geoip2.database
    except ImportError as exc:
        raise ImportError("Thiếu gói geoip2 để tra múi giờ/locale từ GeoLite2-City.mmdb.") from exc

    db_path = ensure_geoip_db()
    effective_timeout = _get_geoip_timeout_seconds() if timeout is None else max(float(timeout), 0.1)
    deadline = time.monotonic() + effective_timeout if effective_timeout > 0 else None

    ip = _resolve_exit_ip(proxy_url, deadline=deadline)
    if ip is None and proxy_url and not _deadline_expired(deadline):
        candidate = _resolve_proxy_ip(proxy_url)
        if candidate and not is_non_global_ip(candidate):
            ip = candidate
    if ip is None:
        if _deadline_expired(deadline):
            raise RuntimeError(f"GeoIP tra IP thoát quá thời gian ({effective_timeout:.1f}s).")
        raise RuntimeError("Không xác định được IP thoát của proxy.")
    if db_path is None:
        raise RuntimeError("Không thể tải hoặc mở GeoLite2-City.mmdb.")

    try:
        with geoip2.database.Reader(str(db_path)) as reader:
            resp = reader.city(ip)
            timezone = resp.location.time_zone
            country = resp.country.iso_code
            locale = COUNTRY_LOCALE_MAP.get(country, "en-US") if country else "en-US"
            return timezone, locale, ip
    except Exception as exc:
        raise RuntimeError(f"Tra GeoLite2 cho IP {ip} thất bại: {exc}") from exc


def resolve_proxy_exit_ip(
    proxy_url: str | None,
    *,
    timeout: float | None = None,
) -> str | None:
    """Resolve egress IP without touching GeoLite2 database."""
    effective_timeout = _get_geoip_timeout_seconds() if timeout is None else max(float(timeout), 0.1)
    deadline = time.monotonic() + effective_timeout if effective_timeout > 0 else None
    ip = _resolve_exit_ip(proxy_url, deadline=deadline)
    if ip is None and proxy_url and not _deadline_expired(deadline):
        candidate = _resolve_proxy_ip(proxy_url)
        if candidate and not is_non_global_ip(candidate):
            ip = candidate
    return ip


def ensure_geoip_db() -> Path | None:
    """Return path to cached GeoLite2-City.mmdb, downloading once on demand."""
    dest = get_geoip_dir() / GEOIP_DB_FILENAME
    if dest.is_file():
        _maybe_trigger_update(dest)
        return dest

    # Opportunistic zero-network reuse if legacy cache already exists cleanly
    legacy = Path.home() / ".cloakbrowser" / "geoip" / GEOIP_DB_FILENAME
    with _GEOIP_DOWNLOAD_LOCK:
        if dest.is_file():
            return dest
        if legacy.is_file():
            dest.parent.mkdir(parents=True, exist_ok=True)
            tmp_fd, tmp_name = tempfile.mkstemp(dir=dest.parent, suffix=".tmp")
            os.close(tmp_fd)
            Path(tmp_name).write_bytes(legacy.read_bytes())
            os.replace(tmp_name, dest)
            return dest
        try:
            _download_geoip_db(dest)
            return dest
        except Exception as exc:
            logger.warning("Tải GeoLite2-City.mmdb thất bại: %s", exc)
            return None


def _get_geoip_timeout_seconds() -> float:
    raw = os.environ.get(GEOIP_TIMEOUT_ENV, "").strip()
    if not raw:
        return DEFAULT_GEOIP_TIMEOUT_SECONDS
    try:
        val = float(raw)
        if math.isfinite(val) and val > 0:
            return val
    except ValueError:
        pass
    return DEFAULT_GEOIP_TIMEOUT_SECONDS


def _deadline_expired(deadline: float | None) -> bool:
    return deadline is not None and time.monotonic() >= deadline


def _resolve_proxy_ip(proxy_url: str) -> str | None:
    try:
        host = urlparse(proxy_url if "://" in proxy_url else f"http://{proxy_url}").hostname
        if not host:
            return None
        for family in (socket.AF_INET, socket.AF_INET6):
            try:
                socket.inet_pton(family, host)
                return host
            except OSError:
                continue
        results = socket.getaddrinfo(host, None, socket.AF_UNSPEC, socket.SOCK_STREAM)
        return results[0][4][0] if results else None
    except Exception:
        return None


def _resolve_exit_ip(proxy_url: str | None, *, deadline: float | None) -> str | None:
    import httpx

    for url in _IP_ECHO_URLS:
        if _deadline_expired(deadline):
            return None
        remaining = max(0.2, deadline - time.monotonic()) if deadline is not None else 10.0
        req_timeout = min(10.0, remaining)
        try:
            resp = httpx.get(url, proxy=proxy_url or None, timeout=req_timeout)
            resp.raise_for_status()
            ip = resp.text.strip()
            parsed = ipaddress.ip_address(ip)
            if parsed.is_global:
                return ip
        except httpx.UnsupportedProtocol:
            logger.warning("Proxy SOCKS5 cần gói socksio để kiểm tra GeoIP.")
            return None
        except Exception:
            continue
    return None


def _download_geoip_db(dest: Path) -> None:
    import httpx

    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp_fd, tmp_name = tempfile.mkstemp(dir=dest.parent, suffix=".tmp")
    # Close now: if the request fails, Windows cannot delete a file that is still open.
    os.close(tmp_fd)
    tmp_path = Path(tmp_name)
    try:
        with httpx.stream("GET", GEOIP_DB_URL, follow_redirects=True, timeout=300.0) as resp:
            resp.raise_for_status()
            with tmp_path.open("wb") as fh:
                for chunk in resp.iter_bytes(chunk_size=65_536):
                    fh.write(chunk)
        os.replace(tmp_path, dest)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


def _maybe_trigger_update(db_path: Path) -> None:
    try:
        if time.time() - db_path.stat().st_mtime < GEOIP_UPDATE_INTERVAL:
            return
    except OSError:
        return

    def _bg() -> None:
        if not _GEOIP_DOWNLOAD_LOCK.acquire(blocking=False):
            return
        try:
            _download_geoip_db(db_path)
        except Exception:
            logger.debug("Làm mới nền GeoIP thất bại", exc_info=True)
        finally:
            _GEOIP_DOWNLOAD_LOCK.release()

    threading.Thread(target=_bg, daemon=True).start()
