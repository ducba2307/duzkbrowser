"""Offline & CDP Account Discovery for DuzkBrowser Chromium profiles.

Scans read-only copies of Chromium profile artifacts (Network/Cookies metadata,
History titles/URLs, Preferences, and Login Data usernames — never passwords or
secret session tokens) to identify which accounts are logged into each profile.
"""

from __future__ import annotations

import base64
from collections import Counter
from contextlib import suppress
from datetime import datetime
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import tempfile
from typing import Any


_EMAIL_RE = re.compile(r"([a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,})")
_TIKTOK_HANDLE_RE = re.compile(r"tiktok\.com/@([A-Za-z0-9_.]{2,32})", re.IGNORECASE)
_TIKTOK_TITLE_HANDLE_RE = re.compile(r"(?:^|[\s(|])@([A-Za-z0-9_.]{2,32})(?=$|[\s)|\-–—·,])")
_YT_HANDLE_RE = re.compile(r"youtube\.com/@([A-Za-z0-9_.-]{2,40})", re.IGNORECASE)
_YT_CHANNEL_RE = re.compile(r"studio\.youtube\.com/channel/(UC[A-Za-z0-9_-]{10,40})", re.IGNORECASE)
_SHOPEE_SHOP_URL_RE = re.compile(r"shopee\.vn/shop/([A-Za-z0-9_.-]{2,48})", re.IGNORECASE)
_SHOPEE_AT_URL_RE = re.compile(r"shopee\.vn/@([A-Za-z0-9_.-]{2,48})", re.IGNORECASE)
_SHOPEE_TITLE_HANDLE_RE = re.compile(r"(?:^|[\s(|])@([A-Za-z0-9_.-]{2,40})(?=$|[\s)|\-–—·,])")
_FB_NUMERIC_ID_RE = re.compile(r"^\d{5,25}$")
_FB_SLUG_URL_RE = re.compile(r"facebook\.com/(?!reel/|watch/|fxauth/|oidc/|login|recover|checkpoint|groups/|events/|marketplace/|gaming/|bookmarks|friends|notifications|messages|settings|help|policies|privacy)([A-Za-z0-9.]{3,50})/?$", re.IGNORECASE)

_GENERIC_FB_TITLES = {
    "facebook",
    "meta",
    "log in to facebook",
    "login with facebook",
    "log in or sign up",
    "facebook – log in or sign up",
    "facebook - log in or sign up",
    "đăng nhập facebook",
    "đăng nhập hoặc đăng ký",
    "account settings",
    "cài đặt tài khoản",
    "accounts center",
    "trung tâm tài khoản",
    "settings",
    "cài đặt",
    "discover",
    "khám phá",
    "friends",
    "bạn bè",
    "lời mời kết bạn",
    "friend requests",
    "groups",
    "nhóm",
    "marketplace",
    "home",
    "trang chủ",
    "saved",
    "đã lưu",
    "memories",
    "kỷ niệm",
    "events",
    "sự kiện",
    "gaming",
    "video",
    "videos",
    "pages",
    "trang",
    "search",
    "tìm kiếm",
    "watch",
    "reels",
    "facebook watch",
    "messenger",
    "notification",
    "notifications",
    "thông báo",
    "bookmarks",
    "feeds",
    "bảng feed",
    "meta business suite",
    "business suite",
    "ads manager",
    "trình quản lý quảng cáo",
    "help center",
    "trung tâm trợ giúp",
    "privacy center",
    "trung tâm quyền riêng tư",
    "meta ai",
    "meta for developers",
    "instagram",
    "threads",
    "whatsapp",
    "checkpoint",
}

_FB_NOISE_SUBSTRINGS = (
    "đăng nhập",
    "đăng ký",
    "log in",
    "login with facebook",
    "account settings",
    "cài đặt tài khoản",
    "accounts center",
    "trung tâm tài khoản",
    "meta business",
    "meta for developers",
    "meta ai",
    "search results",
    "kết quả tìm kiếm",
    "ads manager",
    "trình quản lý quảng cáo",
    "help center",
    "trung tâm trợ giúp",
    "privacy",
    "quyền riêng tư",
    "checkpoint",
    "recover",
)

_GENERIC_TIKTOK_TITLES = {
    "tiktok",
    "tiktok studio",
    "tiktok shop",
    "tiktok shop seller center",
    "tiktok shop affiliate",
    "seller center",
    "creator center",
    "home",
    "trang chủ",
    "dashboard",
    "tổng quan",
    "analytics",
    "phân tích",
    "upload",
    "tải lên",
    "posts",
    "bài đăng",
    "orders",
    "đơn hàng",
    "products",
    "sản phẩm",
    "affiliate",
    "login",
    "log in",
    "đăng nhập",
}

_GENERIC_SHOPEE_TITLES = {
    "shopee",
    "shopee việt nam",
    "shopee viet nam",
    "shopee affiliate",
    "shopee affiliate program",
    "shopee affiliate program | shopee vietnam",
    "shopee vietnam",
    "affiliate",
    "affiliate marketing",
    "kênh người bán",
    "shopee seller center",
    "seller center",
    "trang chủ",
    "home",
    "dashboard",
    "tổng quan",
    "offers",
    "offer",
    "hoa hồng",
    "chiến dịch",
    "báo cáo",
    "reports",
    "sản phẩm",
    "products",
    "đơn hàng",
    "orders",
    "tài chính",
    "finance",
    "giỏ hàng",
    "cart",
    "thanh toán",
    "checkout",
    "thông báo",
    "notifications",
    "login",
    "log in",
    "đăng nhập",
}

_SHOPEE_GENERIC_URL_SLUGS = {
    "list",
    "search",
    "category",
    "mall",
    "flash_sale",
    "cart",
    "checkout",
}


def _dpapi_unprotect_bytes(raw: bytes) -> bytes | None:
    if os.name != "nt" or not raw:
        return None
    import ctypes
    from ctypes import wintypes

    class DATA_BLOB(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    buf = ctypes.create_string_buffer(raw, len(raw))
    blob_in = DATA_BLOB(len(raw), buf)
    blob_out = DATA_BLOB()
    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    if not crypt32.CryptUnprotectData(
        ctypes.byref(blob_in),
        None,
        None,
        None,
        None,
        0x01,
        ctypes.byref(blob_out),
    ):
        return None
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        kernel32.LocalFree(blob_out.pbData)


def _load_os_crypt_key(profile_root: Path) -> bytes | None:
    local_state = profile_root / "Local State"
    if not local_state.is_file():
        return None
    try:
        data = json.loads(local_state.read_text(encoding="utf-8", errors="ignore"))
        enc_b64 = data.get("os_crypt", {}).get("encrypted_key")
        if not enc_b64:
            return None
        raw = base64.b64decode(enc_b64)
        if not raw.startswith(b"DPAPI"):
            return None
        return _dpapi_unprotect_bytes(raw[5:])
    except Exception:
        return None


def _decrypt_public_id_cookie(enc_val: bytes, plain_val: str, aes_key: bytes | None) -> str:
    """Decrypt ONLY v10/v11 Chromium cookie value for public numeric user IDs (e.g. FB c_user)."""
    if plain_val and _FB_NUMERIC_ID_RE.fullmatch(plain_val.strip()):
        return plain_val.strip()
    if not enc_val or not aes_key:
        return ""
    if enc_val[:3] in (b"v10", b"v11") and len(enc_val) > 3 + 12 + 16:
        try:
            from cryptography.hazmat.primitives.ciphers.aead import AESGCM

            nonce = enc_val[3:15]
            ciphertext = enc_val[15:]
            raw_plain = AESGCM(aes_key).decrypt(nonce, ciphertext, None)
            # Chromium >=130 prepends 32-byte SHA256(host_key) in some versions; extract trailing digits safely
            decoded = raw_plain.decode("utf-8", errors="ignore").strip()
            match = re.search(r"(\d{5,25})$", decoded)
            if match:
                return match.group(1)
        except Exception:
            return ""
    return ""


def _copy_sqlite_readonly(src: Path, tmp_dir: Path, name: str) -> sqlite3.Connection | None:
    if not src.is_file():
        return None
    dest = tmp_dir / name
    try:
        shutil.copy2(src, dest)
        # Copy WAL/SHM if present for fresher uncommitted rows
        for suffix in ("-wal", "-shm"):
            side = Path(str(src) + suffix)
            if side.is_file():
                with suppress(OSError):
                    shutil.copy2(side, Path(str(dest) + suffix))
        return sqlite3.connect(f"file:{dest}?mode=ro", uri=True)
    except Exception:
        return None


def _clean_portal_title_candidate(
    title: str,
    *,
    affixes: tuple[str, ...],
    generic_titles: set[str],
) -> str:
    """Strip portal branding affixes and return a non-generic account/shop name."""
    t = str(title or "").strip()
    if not t:
        return ""
    t = re.sub(r"^\(\d+\+?\)\s*", "", t)
    for affix in affixes:
        low = t.lower()
        aff_low = affix.lower()
        if low.endswith(aff_low):
            t = t[: -len(affix)].strip(" |·-–—")
        elif low.startswith(aff_low):
            t = t[len(affix) :].strip(" |·-–—")
    t = re.sub(r"^(?:shop|store|account|tài khoản)\s*:\s*", "", t, flags=re.IGNORECASE).strip()
    if not t or len(t) > 48:
        return ""
    low_t = t.lower()
    if low_t in generic_titles or "đăng nhập" in low_t or "log in" in low_t or "sign in" in low_t:
        return ""
    return t


def _extract_tiktok_portal_identity(url: str, title: str) -> tuple[str, bool]:
    """Extract TikTok Studio or TikTok Shop Seller handle/name from History URL/title.

    Returns ``(handle_or_name, is_shop_portal)``.
    """
    u_low = str(url or "").lower()
    if "tiktok.com" not in u_low:
        return "", False

    is_studio = "tiktokstudio" in u_low or "studio.tiktok.com" in u_low
    is_shop_portal = any(
        host in u_low
        for host in (
            "seller-vn.tiktok.com",
            "seller.tiktok.com",
            "affiliate.tiktok.com",
            "affiliate-vn.tiktok.com",
            "affiliate.tiktokshop.com",
        )
    )
    # Check explicit @handle in title only on TikTok Studio / Shop / Affiliate portals
    m_at = _TIKTOK_TITLE_HANDLE_RE.search(str(title or ""))
    if m_at and (is_studio or is_shop_portal):
        return "@" + m_at.group(1), is_shop_portal

    if not (is_studio or is_shop_portal):
        return "", False

    cleaned = _clean_portal_title_candidate(
        title,
        affixes=(
            "| TikTok Studio",
            "- TikTok Studio",
            "· TikTok Studio",
            "TikTok Studio |",
            "TikTok Studio -",
            "| TikTok Shop Seller Center",
            "- TikTok Shop Seller Center",
            "TikTok Shop Seller Center -",
            "TikTok Shop Seller Center |",
            "| TikTok Shop Affiliate",
            "- TikTok Shop Affiliate",
            "TikTok Shop Affiliate -",
            "| TikTok Shop",
            "- TikTok Shop",
            "TikTok Shop -",
            "| Seller Center",
            "- Seller Center",
            "| TikTok",
            "- TikTok",
        ),
        generic_titles=_GENERIC_TIKTOK_TITLES,
    )
    return cleaned, is_shop_portal


def _extract_shopee_identity(url: str, title: str, *, has_shopee_cookie: bool) -> tuple[str, bool]:
    """Extract Shopee Affiliate or Seller handle/shop from History URL/title.

    Returns ``(identifier, is_authenticated_portal)``.
    """
    u = str(url or "")
    u_low = u.lower()
    if "shopee." not in u_low:
        return "", False

    is_portal = any(
        host in u_low
        for host in (
            "affiliate.shopee.",
            "banhang.shopee.",
            "seller.shopee.",
        )
    )

    m_at_url = _SHOPEE_AT_URL_RE.search(u)
    if m_at_url and (is_portal or has_shopee_cookie):
        return "@" + m_at_url.group(1), is_portal

    m_shop_url = _SHOPEE_SHOP_URL_RE.search(u)
    if m_shop_url and (is_portal or has_shopee_cookie):
        slug = m_shop_url.group(1).strip()
        if slug.lower() not in _SHOPEE_GENERIC_URL_SLUGS:
            return slug, is_portal

    if not is_portal:
        return "", False

    m_at_title = _SHOPEE_TITLE_HANDLE_RE.search(str(title or ""))
    if m_at_title:
        return "@" + m_at_title.group(1), True

    cleaned = _clean_portal_title_candidate(
        title,
        affixes=(
            "| Shopee Affiliate Program",
            "- Shopee Affiliate Program",
            "| Shopee Affiliate",
            "- Shopee Affiliate",
            "Shopee Affiliate |",
            "Shopee Affiliate -",
            "| Kênh Người Bán",
            "- Kênh Người Bán",
            "Kênh Người Bán |",
            "Kênh Người Bán -",
            "| Shopee Seller Center",
            "- Shopee Seller Center",
            "Shopee Seller Center |",
            "Shopee Seller Center -",
            "| Shopee Việt Nam",
            "- Shopee Việt Nam",
            "| Shopee",
            "- Shopee",
        ),
        generic_titles=_GENERIC_SHOPEE_TITLES,
    )
    return cleaned, True


def _extract_fb_title_name(title: str) -> str:
    t = str(title or "").strip()
    if not t:
        return ""
    # Strip notification prefix like "(3) Name | Facebook" or "Name - Facebook"
    t = re.sub(r"^\(\d+\+?\)\s*", "", t)
    for sep in (" | Facebook", " - Facebook", " | Meta", " - Meta", " · Facebook"):
        if t.lower().endswith(sep.lower()):
            t = t[: -len(sep)].strip()
    t = t.strip(" |·-–—")
    low = t.lower()
    if not t or low in _GENERIC_FB_TITLES or any(sub in low for sub in _FB_NOISE_SUBSTRINGS):
        return ""
    if "facebook" in low and len(t) <= 14:
        return ""
    if len(t) > 48:
        return ""
    return t


def _build_summary_and_searchable(
    accounts: dict[str, dict[str, Any]],
    manual_profile: dict[str, Any] | None = None,
) -> tuple[str, str]:
    parts: list[str] = []
    search_tokens: list[str] = []
    order = (
        ("facebook", "FB"),
        ("tiktok", "TT"),
        ("youtube", "YT"),
        ("google", "GG"),
        ("instagram", "IG"),
        ("threads", "TH"),
        ("shopee", "SP"),
    )
    for key, tag in order:
        info = accounts.get(key)
        if not info or not info.get("logged_in"):
            continue
        ident = str(info.get("identifier") or "").strip()
        uid = str(info.get("uid") or "").strip()
        if ident and uid and ident != uid:
            parts.append(f"{tag}: {ident} ({uid})")
        elif ident:
            parts.append(f"{tag}: {ident}")
        elif uid:
            parts.append(f"{tag}: {uid}")
        else:
            parts.append(f"{tag} (đã login)")

        search_tokens.extend(
            [
                key,
                tag,
                ident,
                uid,
                str(info.get("email") or ""),
                str(info.get("handle") or ""),
                str(info.get("shop_handle") or ""),
            ]
        )

    if manual_profile:
        for f in ("account_username", "account_email", "channel_url"):
            val = str(manual_profile.get(f) or "").strip()
            if val:
                search_tokens.append(val)

    summary = " · ".join(parts) if parts else "Chưa phát hiện"
    searchable = " ".join(tok for tok in search_tokens if tok).lower()
    return summary, searchable


def scan_profile_accounts(
    profile_dir: str | Path,
    *,
    profile: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Scan Chromium profile directory read-only and summarize detected logged-in accounts."""
    root = Path(profile_dir)
    default_dir = root / "Default"
    accounts: dict[str, dict[str, Any]] = {}

    if not default_dir.is_dir():
        summary, searchable = _build_summary_and_searchable(accounts, profile)
        return {
            "detected_accounts": accounts,
            "detected_summary": summary,
            "detected_searchable": searchable,
            "detected_at": datetime.now().isoformat(timespec="seconds"),
        }

    aes_key = _load_os_crypt_key(root)

    with tempfile.TemporaryDirectory(prefix="cbm-scan-") as tmp:
        tmp_path = Path(tmp)

        # 1. Cookies DB (presence + public numeric user IDs only)
        con_cookies = _copy_sqlite_readonly(default_dir / "Network" / "Cookies", tmp_path, "Cookies.db")
        if con_cookies is not None:
            try:
                rows = con_cookies.execute(
                    "SELECT host_key, name, value, encrypted_value FROM cookies"
                ).fetchall()
                host_names: dict[str, set[str]] = {}
                fb_c_user = ""
                ig_ds_user = ""
                for host, name, val, enc_val in rows:
                    h = str(host or "").lower()
                    n = str(name or "")
                    host_names.setdefault(h, set()).add(n)
                    if "facebook.com" in h and n == "c_user" and not fb_c_user:
                        fb_c_user = _decrypt_public_id_cookie(bytes(enc_val or b""), str(val or ""), aes_key)
                    elif "instagram.com" in h and n == "ds_user_id" and not ig_ds_user:
                        ig_ds_user = _decrypt_public_id_cookie(bytes(enc_val or b""), str(val or ""), aes_key)

                def _has_cookie(domain_sub: str, required_any: tuple[str, ...]) -> bool:
                    for h, names in host_names.items():
                        if domain_sub in h and any(req in names for req in required_any):
                            return True
                    return False

                if _has_cookie("facebook.com", ("c_user", "xs")):
                    accounts["facebook"] = {
                        "logged_in": True,
                        "uid": fb_c_user,
                        "identifier": fb_c_user,
                        "source": "cookies",
                    }
                if _has_cookie("tiktok.com", ("sessionid", "sid_tt", "uid_tt", "ttwid")):
                    # Only mark logged_in on real session cookies; ttwid alone can be anonymous
                    if _has_cookie("tiktok.com", ("sessionid", "sid_tt", "uid_tt", "sessionid_ss", "uid_tt_ss")):
                        accounts["tiktok"] = {"logged_in": True, "identifier": "", "source": "cookies"}
                if _has_cookie("google.com", ("SID", "HSID", "APISID", "__Secure-1PSID")):
                    accounts["google"] = {"logged_in": True, "identifier": "", "source": "cookies"}
                if _has_cookie("youtube.com", ("SID", "HSID", "SAPISID", "__Secure-1PSID")):
                    accounts["youtube"] = {"logged_in": True, "identifier": "", "source": "cookies"}
                if _has_cookie("instagram.com", ("ds_user_id", "sessionid")):
                    accounts["instagram"] = {
                        "logged_in": True,
                        "uid": ig_ds_user,
                        "identifier": ig_ds_user,
                        "source": "cookies",
                    }
                if _has_cookie("threads.net", ("ds_user_id", "sessionid")):
                    accounts["threads"] = {"logged_in": True, "identifier": "", "source": "cookies"}
                if _has_cookie("shopee.vn", ("SPC_U", "SPC_EC")):
                    accounts["shopee"] = {"logged_in": True, "identifier": "", "source": "cookies"}
            except Exception:
                pass
            finally:
                con_cookies.close()

        # 2. Preferences (account_info emails if synced)
        prefs_file = default_dir / "Preferences"
        if prefs_file.is_file():
            with suppress(Exception):
                pj = json.loads(prefs_file.read_text(encoding="utf-8", errors="ignore"))
                for acc in pj.get("account_info") or []:
                    if isinstance(acc, dict) and acc.get("email"):
                        email = str(acc["email"]).strip()
                        accounts.setdefault("google", {"logged_in": True, "source": "preferences"})
                        accounts["google"]["identifier"] = email
                        accounts["google"]["email"] = email
                        break

        # 3. History DB (Gmail email in mail.google.com title, TikTok @handle, YT @handle/channel, FB page/name)
        con_hist = _copy_sqlite_readonly(default_dir / "History", tmp_path, "History.db")
        if con_hist is not None:
            try:
                hist_rows = con_hist.execute(
                    "SELECT url, title, visit_count FROM urls ORDER BY last_visit_time DESC LIMIT 400"
                ).fetchall()
                tt_handles: Counter[str] = Counter()
                tt_shop_handles: Counter[str] = Counter()
                sp_handles: Counter[str] = Counter()
                yt_handles: Counter[str] = Counter()
                fb_names: Counter[str] = Counter()
                gmail_emails: Counter[str] = Counter()
                has_shopee_cookie = "shopee" in accounts

                for url, title, visits in hist_rows:
                    u = str(url or "")
                    t = str(title or "")
                    weight = max(1, int(visits or 1))

                    if "mail.google.com" in u:
                        for em in _EMAIL_RE.findall(t):
                            gmail_emails[em.lower()] += weight

                    m_tt = _TIKTOK_HANDLE_RE.search(u)
                    if m_tt:
                        handle = "@" + m_tt.group(1)
                        tt_handles[handle] += weight
                    else:
                        tt_portal_id, is_tt_shop = _extract_tiktok_portal_identity(u, t)
                        if tt_portal_id:
                            if tt_portal_id.startswith("@"):
                                tt_handles[tt_portal_id] += weight
                            if is_tt_shop:
                                tt_shop_handles[tt_portal_id] += weight
                            elif not tt_portal_id.startswith("@"):
                                tt_handles[tt_portal_id] += weight

                    sp_id, sp_from_portal = _extract_shopee_identity(
                        u,
                        t,
                        has_shopee_cookie=has_shopee_cookie,
                    )
                    if sp_id and (sp_from_portal or has_shopee_cookie):
                        sp_handles[sp_id] += weight

                    m_yt = _YT_HANDLE_RE.search(u)
                    if m_yt:
                        yt_handles["@" + m_yt.group(1)] += weight
                    else:
                        m_yt_ch = _YT_CHANNEL_RE.search(u)
                        if m_yt_ch and not yt_handles:
                            yt_handles[m_yt_ch.group(1)] += 1

                    if "facebook.com" in u and not any(
                        seg in u.lower()
                        for seg in ("/groups/", "/friends", "/search/", "/marketplace/", "/watch/", "/reel/", "/events/", "/gaming/", "/settings", "/help/", "/policies/", "/business/")
                    ):
                        fb_name = _extract_fb_title_name(t)
                        if fb_name:
                            fb_names[fb_name] += weight

                if gmail_emails:
                    top_email = gmail_emails.most_common(1)[0][0]
                    accounts.setdefault("google", {"logged_in": True, "source": "history"})
                    if not accounts["google"].get("identifier"):
                        accounts["google"]["identifier"] = top_email
                        accounts["google"]["email"] = top_email
                    if "youtube" in accounts and not accounts["youtube"].get("identifier"):
                        accounts["youtube"]["identifier"] = top_email
                        accounts["youtube"]["email"] = top_email

                if tt_handles or tt_shop_handles:
                    accounts.setdefault("tiktok", {"logged_in": True, "source": "history"})
                    if tt_handles:
                        at_only = [(h, c) for h, c in tt_handles.items() if h.startswith("@")]
                        top_tt = (
                            max(at_only, key=lambda pair: pair[1])[0]
                            if at_only
                            else tt_handles.most_common(1)[0][0]
                        )
                        accounts["tiktok"]["handle"] = top_tt
                        if not accounts["tiktok"].get("identifier"):
                            accounts["tiktok"]["identifier"] = top_tt
                    if tt_shop_handles:
                        top_tt_shop = tt_shop_handles.most_common(1)[0][0]
                        accounts["tiktok"]["shop_handle"] = top_tt_shop
                        if not accounts["tiktok"].get("identifier"):
                            accounts["tiktok"]["identifier"] = top_tt_shop

                if sp_handles:
                    top_sp = sp_handles.most_common(1)[0][0]
                    accounts.setdefault("shopee", {"logged_in": True, "source": "history"})
                    accounts["shopee"]["handle"] = top_sp
                    if not accounts["shopee"].get("identifier"):
                        accounts["shopee"]["identifier"] = top_sp

                if yt_handles:
                    top_yt = yt_handles.most_common(1)[0][0]
                    accounts.setdefault("youtube", {"logged_in": True, "source": "history"})
                    accounts["youtube"]["identifier"] = top_yt

                if fb_names and "facebook" in accounts:
                    top_fb = fb_names.most_common(1)[0][0]
                    accounts["facebook"]["identifier"] = top_fb
            except Exception:
                pass
            finally:
                con_hist.close()

        # 4. Login Data (ONLY origin_url + username_value, NEVER password_value)
        con_logins = _copy_sqlite_readonly(default_dir / "Login Data", tmp_path, "Logins.db")
        if con_logins is not None:
            try:
                login_rows = con_logins.execute(
                    "SELECT origin_url, username_value FROM logins WHERE username_value != ''"
                ).fetchall()
                for origin, uname in login_rows:
                    orig_l = str(origin or "").lower()
                    u_val = str(uname or "").strip()
                    if not u_val:
                        continue
                    for dom, key in (
                        ("facebook.com", "facebook"),
                        ("tiktok.com", "tiktok"),
                        ("google.com", "google"),
                        ("youtube.com", "youtube"),
                        ("instagram.com", "instagram"),
                        ("shopee.vn", "shopee"),
                    ):
                        if dom in orig_l:
                            accounts.setdefault(key, {"logged_in": True, "source": "login_data"})
                            if not accounts[key].get("identifier"):
                                accounts[key]["identifier"] = u_val
            except Exception:
                pass
            finally:
                con_logins.close()

    # Merge any manually entered account info from profile metadata without overwriting detected values
    if profile:
        manual_user = str(profile.get("account_username") or profile.get("account_email") or "").strip()
        plat = str(profile.get("platform") or "").strip().lower()
        if manual_user and plat in accounts and not accounts[plat].get("identifier"):
            accounts[plat]["identifier"] = manual_user

    summary, searchable = _build_summary_and_searchable(accounts, profile)
    return {
        "detected_accounts": accounts,
        "detected_summary": summary,
        "detected_searchable": searchable,
        "detected_at": datetime.now().isoformat(timespec="seconds"),
    }


def deep_probe_profile_accounts(
    profile: dict[str, Any],
    *,
    profile_dir: str | Path,
    debug_port: int | None = None,
    proxy: str | None = None,
    browser_version: str | None = None,
    args: list[str] | None = None,
) -> dict[str, Any]:
    """Probe live Chromium cookies via CDP (or temporary headless launch) for accurate UIDs."""
    # Start with offline scan so History handles/emails are preserved
    result = scan_profile_accounts(profile_dir, profile=profile)
    accounts = result["detected_accounts"]

    from playwright.sync_api import sync_playwright

    cookies: list[dict[str, Any]] = []
    if debug_port:
        with sync_playwright() as pw:
            browser = pw.chromium.connect_over_cdp(f"http://127.0.0.1:{int(debug_port)}")
            if browser.contexts:
                cookies = list(browser.contexts[0].cookies())
    else:
        from duzk_engine import launch_persistent_context

        folder = Path(profile_dir)
        folder.mkdir(parents=True, exist_ok=True)
        ctx = launch_persistent_context(
            folder,
            headless=True,
            browser_version=browser_version,
            proxy=proxy,
            stealth_args=False,
            chromium_sandbox=True,
            locale=profile.get("locale") or "vi-VN",
            timezone=profile.get("timezone") or "Asia/Ho_Chi_Minh",
            args=args or [],
        )
        try:
            cookies = list(ctx.cookies())
        finally:
            ctx.close()

    for c in cookies:
        dom = str(c.get("domain") or "").lower()
        name = str(c.get("name") or "")
        val = str(c.get("value") or "").strip()
        if "facebook.com" in dom and name == "c_user" and _FB_NUMERIC_ID_RE.fullmatch(val):
            accounts.setdefault("facebook", {"logged_in": True, "source": "cdp"})
            accounts["facebook"]["uid"] = val
            if not accounts["facebook"].get("identifier"):
                accounts["facebook"]["identifier"] = val
        elif "instagram.com" in dom and name == "ds_user_id" and _FB_NUMERIC_ID_RE.fullmatch(val):
            accounts.setdefault("instagram", {"logged_in": True, "source": "cdp"})
            accounts["instagram"]["uid"] = val
            if not accounts["instagram"].get("identifier"):
                accounts["instagram"]["identifier"] = val
        elif "tiktok.com" in dom and name in ("sessionid", "sid_tt", "uid_tt", "sessionid_ss", "uid_tt_ss"):
            accounts.setdefault("tiktok", {"logged_in": True, "source": "cdp"})
        elif "google.com" in dom and name in ("SID", "HSID"):
            accounts.setdefault("google", {"logged_in": True, "source": "cdp"})
        elif "youtube.com" in dom and name in ("SID", "HSID", "SAPISID"):
            accounts.setdefault("youtube", {"logged_in": True, "source": "cdp"})
        elif "shopee.vn" in dom and name in ("SPC_U", "SPC_EC"):
            accounts.setdefault("shopee", {"logged_in": True, "source": "cdp"})

    summary, searchable = _build_summary_and_searchable(accounts, profile)
    result["detected_accounts"] = accounts
    result["detected_summary"] = summary
    result["detected_searchable"] = searchable
    result["detected_at"] = datetime.now().isoformat(timespec="seconds")
    return result


def format_profile_name_with_accounts(profile: dict[str, Any]) -> str:
    """Build an updated profile name appending the primary detected account identifier."""
    base_name = str(profile.get("name") or "Hồ sơ").strip()
    if " — " in base_name:
        base_name = base_name.split(" — ", 1)[0].strip()

    accounts = profile.get("detected_accounts") or {}
    preferred_order = ("facebook", "tiktok", "youtube", "google", "instagram", "shopee")
    chosen = ""
    for key in preferred_order:
        info = accounts.get(key)
        if isinstance(info, dict) and info.get("logged_in"):
            ident = str(info.get("identifier") or info.get("uid") or "").strip()
            if ident:
                chosen = ident
                break
    if not chosen:
        chosen = str(profile.get("account_username") or profile.get("account_email") or "").strip()
    if not chosen:
        return str(profile.get("name") or base_name)
    return f"{base_name} — {chosen[:36]}"
