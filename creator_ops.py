"""Creator Operations Engine for DuzkBrowser.

Covers 4 core workflows for managing Facebook, TikTok, YouTube, Content, and Affiliate ops:
1. Auto-Warmup Daily Scheduler, Warmup Log Store, Checkpoint/Restriction Detector,
   and Platform/Tag Auto-Sync from detected_accounts.
2. Multi-Channel Content Publisher helper (Facebook, TikTok Studio, YouTube Studio)
   combining Spintax captions, per-profile tracked Affiliate URLs, and Playwright CDP
   pre-fill for fast review-and-post.
3. Multi-Account Affiliate & Seeding Campaign Manager with an append-only anti-duplicate
   ledger and CSV/XLSX reporting.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
import copy
import csv
from datetime import datetime, timedelta
import hashlib
import inspect
import json
import math
import os
from pathlib import Path
import random
import re
import tempfile
import threading
import time
import uuid
from typing import Any, Callable

import content_affiliate
import manager_core as core
from xlsx_lite import write_table as write_xlsx_table


# ---------------------------------------------------------------------------
# 1. Checkpoint / Logout / Restriction Detection
# ---------------------------------------------------------------------------

_CHECKPOINT_URL_PATTERNS: tuple[tuple[str, str, str], ...] = (
    ("facebook.com/checkpoint", "Checkpoint", "URL checkpoint Facebook"),
    ("facebook.com/login", "Chưa đăng nhập", "Chuyển hướng về trang đăng nhập Facebook"),
    ("facebook.com/disabled", "Die", "Tài khoản Facebook bị vô hiệu hóa"),
    ("facebook.com/suspended", "Die", "Tài khoản Facebook bị đình chỉ"),
    ("tiktok.com/login", "Chưa đăng nhập", "Chuyển hướng về trang đăng nhập TikTok"),
    ("accounts.google.com/v3/signin", "Chưa đăng nhập", "Yêu cầu đăng nhập lại Google/YouTube"),
    ("accounts.google.com/signin", "Chưa đăng nhập", "Yêu cầu đăng nhập lại Google/YouTube"),
    ("accounts.google.com/ServiceLogin", "Chưa đăng nhập", "Yêu cầu đăng nhập lại Google/YouTube"),
    ("accounts.google.com/disabled", "Die", "Tài khoản Google bị vô hiệu hóa"),
    ("shopee.vn/buyer/login", "Chưa đăng nhập", "Yêu cầu đăng nhập lại Shopee"),
    ("instagram.com/accounts/login", "Chưa đăng nhập", "Chuyển hướng về đăng nhập Instagram"),
    ("instagram.com/challenge", "Checkpoint", "Instagram yêu cầu xác minh (challenge)"),
)

_TEXT_SIGNALS: tuple[tuple[str, str, str], ...] = (
    ("we suspended your account", "Die", "Tài khoản bị đình chỉ"),
    ("your account has been disabled", "Die", "Tài khoản bị vô hiệu hóa"),
    ("tài khoản của bạn đã bị vô hiệu hóa", "Die", "Tài khoản bị vô hiệu hóa"),
    ("tài khoản của bạn đã bị khóa", "Checkpoint", "Tài khoản bị khóa / checkpoint"),
    ("we locked your account", "Checkpoint", "Tài khoản bị khóa / checkpoint"),
    ("confirm your identity", "Checkpoint", "Yêu cầu xác minh danh tính"),
    ("xác nhận danh tính của bạn", "Checkpoint", "Yêu cầu xác minh danh tính"),
    ("enter the login code", "Checkpoint", "Yêu cầu mã xác minh đăng nhập"),
    ("account is currently suspended", "Die", "Tài khoản đang bị đình chỉ"),
    ("permanently banned", "Die", "Tài khoản bị cấm vĩnh viễn"),
    ("account restricted", "Hạn chế", "Tài khoản bị hạn chế tính năng"),
    ("tài khoản bị hạn chế", "Hạn chế", "Tài khoản bị hạn chế tính năng"),
    ("temporarily blocked", "Hạn chế", "Tạm thời bị chặn thao tác"),
    ("tạm thời bị chặn", "Hạn chế", "Tạm thời bị chặn thao tác"),
    ("verify to continue", "Checkpoint", "Yêu cầu xác minh/CAPTCHA"),
)


def audit_ip_isolation(
    profiles: list[dict[str, Any]],
    proxies: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Audit IP/proxy sharing risk across a batch of profiles before seeding or warmup."""
    proxy_map = {str(p.get("id") or ""): p for p in (proxies or []) if isinstance(p, dict)}
    buckets: dict[str, list[str]] = {}
    direct_names: list[str] = []

    for prof in profiles or []:
        if not isinstance(prof, dict):
            continue
        pname = str(prof.get("name") or prof.get("id") or "Hồ sơ")
        pid = str(prof.get("proxy_id") or "").strip()
        pserver = str(prof.get("proxy_server") or "").strip()
        if pid and pid in proxy_map:
            px = proxy_map[pid]
            ip = str((px.get("health") or {}).get("ip") or "").strip()
            key = f"IP {ip}" if ip else f"Proxy {px.get('name') or pid}"
            buckets.setdefault(key, []).append(pname)
        elif pserver:
            buckets.setdefault(f"Proxy {pserver}", []).append(pname)
        else:
            direct_names.append(pname)
            buckets.setdefault("Direct IP (Không Proxy)", []).append(pname)

    shared_groups = [
        {"group": key, "count": len(names), "profiles": names}
        for key, names in buckets.items()
        if len(names) >= 2
    ]
    shared_groups.sort(key=lambda item: item["count"], reverse=True)

    total = len([p for p in (profiles or []) if isinstance(p, dict)])
    if len(direct_names) >= 2 or any(g["count"] >= 3 for g in shared_groups):
        risk = "high"
    elif shared_groups or (total >= 1 and len(direct_names) == total):
        risk = "medium"
    else:
        risk = "ok"

    if risk == "ok":
        summary = f"An toàn IP: {total}/{total} hồ sơ dùng proxy tách biệt."
    elif len(direct_names) >= 2:
        summary = f"Rủi ro cao: {len(direct_names)}/{total} hồ sơ dùng chung IP trực tiếp (chưa gắn Proxy)."
    elif shared_groups:
        top = shared_groups[0]
        summary = f"Cảnh báo trùng IP: {top['count']} hồ sơ dùng chung {top['group']}."
    else:
        summary = f"Lưu ý: {len(direct_names)} hồ sơ chưa có Proxy."

    return {
        "risk_level": risk,
        "total": total,
        "direct_count": len(direct_names),
        "proxied_count": max(0, total - len(direct_names)),
        "shared_groups": shared_groups,
        "summary": summary,
    }


def detect_account_health_from_page(
    url: str,
    title: str = "",
    body_text: str = "",
    platform: str = "",
) -> dict[str, Any]:
    """Classify account health from live page URL, title, and visible body text."""
    url_low = str(url or "").strip().lower()
    combined_text = f"{title or ''}\n{body_text or ''}".lower()

    signals: list[str] = []
    detected_status = "Live"
    reason = "Hoạt động bình thường"

    # Priority order: Die > Checkpoint > Hạn chế > Chưa đăng nhập > Live
    priority = {"Live": 0, "Chưa đăng nhập": 1, "Hạn chế": 2, "Checkpoint": 3, "Die": 4}

    def _consider(status: str, msg: str) -> None:
        nonlocal detected_status, reason
        signals.append(msg)
        if priority.get(status, 0) > priority.get(detected_status, 0):
            detected_status = status
            reason = msg

    for pattern, st, msg in _CHECKPOINT_URL_PATTERNS:
        if pattern in url_low:
            _consider(st, msg)

    for phrase, st, msg in _TEXT_SIGNALS:
        if phrase in combined_text:
            _consider(st, msg)

    # Map "Chưa đăng nhập" to Checkpoint or keep distinct for callers
    suggested_account_status = (
        "Checkpoint" if detected_status == "Chưa đăng nhập" else detected_status
    )
    return {
        "status": detected_status,
        "suggested_account_status": suggested_account_status,
        "reason": reason,
        "signals": signals,
        "url": str(url or ""),
        "platform": str(platform or ""),
        "checked_at": datetime.now().isoformat(timespec="seconds"),
    }


def check_page_health_playwright(page: Any, platform: str = "") -> dict[str, Any]:
    """Inspect a live Playwright Page and return account health verdict."""
    url = ""
    title = ""
    body_text = ""
    with suppress(Exception):
        url = str(page.url or "")
    with suppress(Exception):
        title = str(page.title() or "")
    with suppress(Exception):
        body_text = str(
            page.evaluate("() => (document.body ? document.body.innerText.slice(0, 2500) : '')") or ""
        )
    return detect_account_health_from_page(url, title, body_text, platform=platform)


# ---------------------------------------------------------------------------
# 2. Auto-Sync Platform & Tags from detected_accounts
# ---------------------------------------------------------------------------

_PLATFORM_DISPLAY_MAP: dict[str, str] = {
    "facebook": "Facebook",
    "tiktok": "TikTok",
    "youtube": "YouTube",
    "shopee": "Shopee",
    "google": "Google",
    "instagram": "Instagram",
    "threads": "Threads",
}

_PLATFORM_PRIORITY: tuple[str, ...] = (
    "facebook",
    "tiktok",
    "youtube",
    "shopee",
    "instagram",
    "threads",
    "google",
)


def sync_platforms_from_detected_accounts(
    store: core.ProfileStore,
    *,
    profile_ids: list[str] | None = None,
    overwrite_existing: bool = False,
) -> dict[str, Any]:
    """Update profile.platform and platform tags based on detected_accounts."""
    target_set = set(profile_ids) if profile_ids else None
    updated_count = 0
    details: list[dict[str, Any]] = []

    for profile in store.profiles:
        pid = str(profile.get("id") or "")
        if target_set is not None and pid not in target_set:
            continue
        detected = profile.get("detected_accounts")
        if not isinstance(detected, dict) or not detected:
            continue

        active_keys = [
            k.lower()
            for k, v in detected.items()
            if isinstance(v, dict) and (v.get("logged_in") or v.get("identifier") or v.get("uid"))
        ]
        if not active_keys:
            continue

        # Pick primary platform by priority
        chosen_key = next((k for k in _PLATFORM_PRIORITY if k in active_keys), active_keys[0])
        chosen_platform = _PLATFORM_DISPLAY_MAP.get(chosen_key, chosen_key.capitalize())

        changed = False
        current_platform = str(profile.get("platform") or "").strip()
        if overwrite_existing or not current_platform or current_platform.lower() in ("khác", "other"):
            if current_platform != chosen_platform:
                profile["platform"] = chosen_platform
                changed = True

        # Add clean platform tags without duplicating existing ones
        existing_tags = [str(t).strip() for t in (profile.get("tags") or []) if str(t).strip()]
        seen_cf = {t.casefold() for t in existing_tags}
        for key in active_keys:
            tag_name = _PLATFORM_DISPLAY_MAP.get(key, key.capitalize())
            if tag_name.casefold() not in seen_cf:
                existing_tags.append(tag_name)
                seen_cf.add(tag_name.casefold())
                changed = True
        if changed:
            profile["tags"] = existing_tags
            updated_count += 1
            details.append(
                {
                    "profile_id": pid,
                    "name": profile.get("name", ""),
                    "platform": profile["platform"],
                    "tags": list(existing_tags),
                }
            )

    if updated_count:
        store.save()
    return {"ok": True, "updated": updated_count, "details": details}


# ---------------------------------------------------------------------------
# 3. Auto-Warmup Daily Scheduler & Daily Warmup Log Store
# ---------------------------------------------------------------------------

def _atomic_write_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".ops_", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
        os.replace(tmp_name, path)
    except Exception:
        with suppress(OSError):
            os.unlink(tmp_name)
        raise


DEFAULT_WARMUP_SCHEDULE: dict[str, Any] = {
    "enabled": False,
    "daily_time": "09:00",
    "max_profiles_per_run": 6,
    "concurrency": 2,
    "headless": False,
    "platform_filter": "Tất cả nền tảng",
    "auto_check_checkpoint": True,
    "last_run_date": "",
    "last_run_at": "",
    "last_summary": "",
}


class WarmupScheduleStore:
    """Persists daily auto-warmup schedule settings in data/warmup_schedule.json."""

    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(path) if path else (core.DATA_ROOT / "warmup_schedule.json")
        self._lock = threading.RLock()

    def load(self) -> dict[str, Any]:
        with self._lock:
            cfg = dict(DEFAULT_WARMUP_SCHEDULE)
            if not self.path.exists():
                return cfg
            try:
                raw = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    cfg.update(raw)
            except Exception:
                pass
            return cfg

    def save(self, updates: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            cfg = self.load()
            for key in DEFAULT_WARMUP_SCHEDULE:
                if key in updates:
                    cfg[key] = updates[key]
            # Validate HH:MM
            t_str = str(cfg.get("daily_time") or "09:00").strip()
            try:
                hh, mm = [int(p) for p in t_str.split(":", 1)]
                if not (0 <= hh <= 23 and 0 <= mm <= 59):
                    raise ValueError
                cfg["daily_time"] = f"{hh:02d}:{mm:02d}"
            except Exception:
                cfg["daily_time"] = "09:00"
            cfg["enabled"] = bool(cfg.get("enabled", False))
            cfg["headless"] = bool(cfg.get("headless", False))
            cfg["auto_check_checkpoint"] = bool(cfg.get("auto_check_checkpoint", True))
            cfg["max_profiles_per_run"] = max(1, min(50, int(cfg.get("max_profiles_per_run") or 6)))
            cfg["concurrency"] = max(1, min(4, int(cfg.get("concurrency") or 2)))
            _atomic_write_json(self.path, cfg)
            return cfg

    def is_due(self, now: datetime | None = None) -> bool:
        cfg = self.load()
        if not cfg.get("enabled"):
            return False
        current = now or datetime.now()
        today = current.strftime("%Y-%m-%d")
        if str(cfg.get("last_run_date") or "") == today:
            return False
        hh, mm = [int(p) for p in str(cfg.get("daily_time") or "09:00").split(":", 1)]
        target = current.replace(hour=hh, minute=mm, second=0, microsecond=0)
        return current >= target

    def mark_ran(self, summary: str = "", now: datetime | None = None) -> dict[str, Any]:
        current = now or datetime.now()
        return self.save(
            {
                "last_run_date": current.strftime("%Y-%m-%d"),
                "last_run_at": current.isoformat(timespec="seconds"),
                "last_summary": str(summary or ""),
            }
        )


class WarmupLogStore:
    """Append-only daily warm-up & health-check history in data/warmup_logs.jsonl."""

    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(path) if path else (core.DATA_ROOT / "warmup_logs.jsonl")
        self._lock = threading.RLock()

    def append(
        self,
        *,
        profile_id: str,
        profile_name: str,
        platform: str,
        preset_name: str,
        status: str,
        health_status: str = "Live",
        detail: str = "",
        timestamp: str | None = None,
    ) -> dict[str, Any]:
        entry = {
            "timestamp": timestamp or datetime.now().isoformat(timespec="seconds"),
            "date": (timestamp or datetime.now().isoformat(timespec="seconds"))[:10],
            "profile_id": str(profile_id),
            "profile_name": str(profile_name),
            "platform": str(platform),
            "preset_name": str(preset_name),
            "status": str(status),
            "health_status": str(health_status),
            "detail": str(detail),
        }
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            core.rotate_jsonl_if_needed(self.path)
            with self.path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
        return entry

    def list_logs(self, *, date: str = "", limit: int = 100) -> list[dict[str, Any]]:
        if not self.path.exists():
            return []
        rows: list[dict[str, Any]] = []
        with self._lock:
            for line in self.path.read_text(encoding="utf-8", errors="ignore").splitlines():
                line = line.strip()
                if not line:
                    continue
                with suppress(json.JSONDecodeError):
                    obj = json.loads(line)
                    if date and obj.get("date") != date:
                        continue
                    rows.append(obj)
        rows.reverse()
        return rows[: max(1, int(limit))]

    def daily_summary(self, date: str | None = None) -> dict[str, Any]:
        target_date = date or datetime.now().strftime("%Y-%m-%d")
        rows = self.list_logs(date=target_date, limit=5000)
        return {
            "date": target_date,
            "total_runs": len(rows),
            "ok": sum(1 for r in rows if r.get("status") == "ok"),
            "failed": sum(1 for r in rows if r.get("status") == "failed"),
            "checkpoints": sum(1 for r in rows if r.get("health_status") in ("Checkpoint", "Die", "Hạn chế")),
        }


# ---------------------------------------------------------------------------
# 4. Multi-Channel Content Publisher (FB / TikTok Studio / YouTube Studio)
# ---------------------------------------------------------------------------

PUBLISHER_DESTINATIONS: dict[str, dict[str, Any]] = {
    "Facebook": {
        "url": "https://www.facebook.com/",
        "open_composer_selectors": [
            'div[role="button"]:has-text("nghĩ gì")',
            'div[role="button"]:has-text("on your mind")',
            'span:has-text("Bạn đang nghĩ gì")',
        ],
        "file_selector": 'input[type="file"]',
        "title_selectors": [],
        "caption_selectors": [
            'div[role="textbox"][contenteditable="true"]',
            'div[aria-label*="nghĩ gì"]',
            'div[aria-label*="on your mind"]',
        ],
        "publish_button_selectors": [
            'div[aria-label="Đăng"][role="button"]',
            'div[aria-label="Post"][role="button"]',
            'button:has-text("Đăng")',
            'button:has-text("Post")',
        ],
        "notes": "Mở Facebook Home; tự bung ô đăng bài, nạp media và điền caption (khuyên đặt link Affiliate xuống Comment đầu).",
    },
    "Facebook Reels": {
        "url": "https://www.facebook.com/reels/create",
        "open_composer_selectors": [],
        "file_selector": 'input[type="file"][accept*="video"], input[type="file"]',
        "title_selectors": [],
        "caption_selectors": [
            'div[role="textbox"][contenteditable="true"]',
            'div[aria-label*="mô tả" i][contenteditable="true"]',
            'div[aria-label*="describe" i][contenteditable="true"]',
        ],
        "publish_button_selectors": [
            'div[aria-label="Đăng"][role="button"]',
            'div[aria-label="Publish"][role="button"]',
            'div[aria-label="Share"][role="button"]',
        ],
        "notes": "Mở Facebook Reels Create; tự nạp video dọc 9:16 và điền caption/hashtag.",
    },
    "TikTok Studio": {
        "url": "https://www.tiktok.com/tiktokstudio/upload",
        "open_composer_selectors": [],
        "file_selector": 'input[type="file"][accept*="video"], input[type="file"]',
        "title_selectors": [],
        "caption_selectors": [
            'div[contenteditable="true"][role="textbox"]',
            'div.public-DraftEditor-content[contenteditable="true"]',
            'div[contenteditable="true"]',
        ],
        "publish_button_selectors": [
            'button[data-e2e="post_video_button"]',
            'button:has-text("Post")',
            'button:has-text("Đăng")',
        ],
        "notes": "Mở TikTok Studio Upload, tự nạp file video và điền caption/hashtag + link Affiliate nếu có.",
    },
    "YouTube Studio": {
        "url": "https://studio.youtube.com/",
        "open_composer_selectors": [
            '#create-icon',
            'ytcp-button#create-icon',
        ],
        "file_selector": 'input[type="file"][name="Filedata"], input[type="file"]',
        "title_selectors": [
            '#title-textarea #textbox',
            'div[aria-label*="Add a title" i]',
            'div[aria-label*="tiêu đề" i]',
        ],
        "caption_selectors": [
            '#description-textarea #textbox',
            'div[aria-label*="description" i]',
            'div[aria-label*="mô tả" i]',
        ],
        "publish_button_selectors": [
            '#done-button',
            'ytcp-button#done-button',
        ],
        "notes": "Mở YouTube Studio; tự nạp video Shorts/thường, điền Tiêu đề + Mô tả (nếu form upload chưa tự mở hãy bấm Tạo -> Tải video lên).",
    },
}


def build_publish_package(
    profile: dict[str, Any],
    *,
    platform: str,
    caption_template: str,
    title_template: str = "",
    affiliate_base_url: str = "",
    affiliate_source: str = "",
    affiliate_sub_id: str = "",
    hashtags: str = "",
    media_paths: list[str] | None = None,
    variables: dict[str, Any] | None = None,
    affiliate_in_comment: bool = False,
    comment_template: str = "",
    rng: random.Random | None = None,
) -> dict[str, Any]:
    """Render Spintax title/caption + per-profile tracked affiliate URL into a ready publish package."""
    plat_key = str(platform or "Facebook").strip()
    if plat_key not in PUBLISHER_DESTINATIONS:
        for k in PUBLISHER_DESTINATIONS:
            if k.lower() == plat_key.lower():
                plat_key = k
                break
        else:
            for k in PUBLISHER_DESTINATIONS:
                if k.lower().startswith(plat_key.lower()):
                    plat_key = k
                    break
            else:
                plat_key = "Facebook"

    pname = str(profile.get("name") or "profile").strip()
    tracked_url = ""
    if str(affiliate_base_url or "").strip():
        tracked_url = content_affiliate.build_tracked_affiliate_url(
            affiliate_base_url,
            profile_name=pname,
            utm_source=affiliate_source or plat_key.lower().replace(" ", "_"),
            sub_id=affiliate_sub_id,
        )

    merged_vars = {
        "profile_name": pname,
        "account_username": str(profile.get("account_username") or ""),
        "affiliate_url": "" if affiliate_in_comment else tracked_url,
        **(variables or {}),
    }
    rendered_title = content_affiliate.render_spintax(title_template, variables=merged_vars, rng=rng).strip()
    rendered_caption = content_affiliate.render_spintax(caption_template, variables=merged_vars, rng=rng).strip()

    first_comment = ""
    if affiliate_in_comment and tracked_url:
        cmt_vars = {**merged_vars, "affiliate_url": tracked_url}
        tpl = str(comment_template or "").strip() or "{Link sản phẩm chính hãng mình để ở đây nhé|Xem chi tiết & săn deal tại đây}: {{affiliate_url}}"
        first_comment = content_affiliate.render_spintax(tpl, variables=cmt_vars, rng=rng).strip()
        if tracked_url not in first_comment:
            first_comment = f"{first_comment} {tracked_url}".strip()
    elif tracked_url and tracked_url not in rendered_caption:
        rendered_caption = f"{rendered_caption}\n\n🔗 {tracked_url}".strip()

    clean_tags = str(hashtags or "").strip()
    if clean_tags and clean_tags not in rendered_caption:
        rendered_caption = f"{rendered_caption}\n{clean_tags}".strip()

    valid_media = [str(Path(m).resolve()) for m in (media_paths or []) if str(m or "").strip() and Path(m).is_file()]
    dest = PUBLISHER_DESTINATIONS[plat_key]

    return {
        "ok": True,
        "platform": plat_key,
        "target_url": dest["url"],
        "profile_id": str(profile.get("id") or ""),
        "profile_name": pname,
        "title": rendered_title,
        "caption": rendered_caption,
        "tracked_url": tracked_url,
        "affiliate_in_comment": bool(affiliate_in_comment),
        "first_comment": first_comment,
        "media_paths": valid_media,
        "notes": dest["notes"],
    }


def build_affiliate_campaign_batch(
    link_record: dict[str, Any],
    profiles: list[dict[str, Any]],
    *,
    platform: str = "Facebook",
    caption_template: str = "",
    hashtags: str = "#affiliate #review #dealhot",
    media_paths: list[str] | None = None,
    affiliate_in_comment: bool = True,
    rng: random.Random | None = None,
) -> list[dict[str, Any]]:
    """Build per-profile publish packages (unique Spintax + UTM sub_id) from a clipped affiliate link."""
    prod_name = str(link_record.get("name") or "Sản phẩm hot").strip()
    base_url = str(link_record.get("base_url") or "").strip()
    tpl = str(caption_template or "").strip() or (
        f"{{Deal hời hôm nay|Gợi ý cực ngon|Review nhanh}} cho anh em đang tìm {prod_name}! "
        + ("{Link mua mình để dưới bình luận nhé 👇|Xem link ưu đãi ở comment đầu 👇}" if affiliate_in_comment else "")
    ).strip()
    out: list[dict[str, Any]] = []
    for prof in profiles or []:
        if not isinstance(prof, dict):
            continue
        out.append(
            build_publish_package(
                prof,
                platform=platform,
                title_template=prod_name[:95],
                caption_template=tpl,
                affiliate_base_url=base_url,
                hashtags=hashtags,
                media_paths=media_paths,
                affiliate_in_comment=affiliate_in_comment,
                rng=rng,
            )
        )
    return out


def fill_rich_editor_playwright(page: Any, locator: Any, text: str) -> bool:
    """Fill Slate/Draft.js/Lexical contenteditable or standard inputs reliably.

    Returns True only when DOM evaluation returns an explicit ``{"ok": True}`` dict
    so mocked Playwright locators cleanly fall back to ``page.keyboard.insert_text``.
    """
    value = str(text or "")
    if not value:
        return True
    try:
        eval_res = locator.evaluate(
            """(el, val) => {
                if (!el) return { ok: false, reason: 'missing_element' };
                const s = String(val || '');
                const editable = !!el.isContentEditable || el.getAttribute('contenteditable') === 'true';
                if (!editable && ('value' in el)) {
                    el.focus();
                    const proto = el.tagName === 'TEXTAREA'
                        ? window.HTMLTextAreaElement?.prototype
                        : window.HTMLInputElement?.prototype;
                    const desc = proto ? Object.getOwnPropertyDescriptor(proto, 'value') : null;
                    if (desc && desc.set) desc.set.call(el, s);
                    else el.value = s;
                    el.dispatchEvent(new InputEvent('input', { bubbles: true, data: s, inputType: 'insertText' }));
                    el.dispatchEvent(new Event('change', { bubbles: true }));
                    return { ok: true, mode: 'native_value', actualLength: String(el.value || '').length };
                }
                el.focus();
                try {
                    const sel = window.getSelection();
                    const range = document.createRange();
                    range.selectNodeContents(el);
                    if (sel) {
                        sel.removeAllRanges();
                        sel.addRange(range);
                    }
                    document.execCommand('insertText', false, s);
                    el.dispatchEvent(new InputEvent('input', { bubbles: true, data: s, inputType: 'insertText' }));
                } catch (err) {
                    return { ok: false, reason: String(err || 'exec_failed') };
                }
                const norm = (t) => String(t || '').replace(/\\s+/g, ' ').trim();
                const actual = norm(el.innerText || el.textContent || '');
                const expected = norm(s);
                const probe = expected.slice(0, Math.min(24, expected.length));
                const verified = !probe || actual.includes(probe);
                return { ok: verified, mode: 'slate_execCommand', verified, actualLength: actual.length };
            }""",
            value,
        )
        return isinstance(eval_res, dict) and eval_res.get("ok") is True
    except Exception:
        return False


def dispatch_pointer_click_playwright(locator: Any) -> bool:
    """Dispatch pointerdown/pointerup/click events for React/Meta synthetic handlers."""
    try:
        eval_res = locator.evaluate(
            """(el) => {
                if (!el) return { ok: false };
                const rect = el.getBoundingClientRect ? el.getBoundingClientRect() : { left: 0, top: 0, width: 0, height: 0 };
                const x = rect.left + rect.width / 2;
                const y = rect.top + rect.height / 2;
                for (const type of ['pointerdown', 'mousedown', 'pointerup', 'mouseup', 'click']) {
                    const Evt = type.startsWith('pointer') ? PointerEvent : MouseEvent;
                    el.dispatchEvent(new Evt(type, { bubbles: true, cancelable: true, clientX: x, clientY: y }));
                }
                return { ok: true };
            }"""
        )
        return isinstance(eval_res, dict) and eval_res.get("ok") is True
    except Exception:
        return False


def prepare_publish_via_cdp(
    *,
    debug_port: int | None = None,
    ws_endpoint: str | None = None,
    package: dict[str, Any],
    timeout_ms: int = 30000,
    auto_publish: bool = False,
    auto_comment_affiliate: bool = False,
) -> dict[str, Any]:
    """Open target creator studio in running browser via CDP, fill media/title/caption & optionally publish."""
    from playwright.sync_api import sync_playwright

    endpoint = ws_endpoint or (f"http://127.0.0.1:{int(debug_port)}" if debug_port else "")
    if not endpoint:
        raise ValueError("Thiếu debug_port hoặc ws_endpoint của hồ sơ đang chạy.")

    plat = str(package.get("platform") or "Facebook")
    dest = PUBLISHER_DESTINATIONS.get(plat, PUBLISHER_DESTINATIONS["Facebook"])
    target_url = str(package.get("target_url") or dest["url"])
    media_paths = list(package.get("media_paths") or [])
    title_text = str(package.get("title") or "").strip()
    caption = str(package.get("caption") or "")
    first_comment = str(package.get("first_comment") or "").strip()

    file_uploaded = False
    title_filled = False
    caption_filled = False
    published = False
    comment_posted = False
    health: dict[str, Any] = {}

    with sync_playwright() as pw:
        browser = pw.chromium.connect_over_cdp(endpoint)
        ctx = browser.contexts[0]
        page = ctx.new_page()
        page.goto(target_url, wait_until="domcontentloaded", timeout=int(timeout_ms))
        import time as _time
        _time.sleep(1.8)

        health = check_page_health_playwright(page, platform=plat)
        if health.get("status") == "Live":
            for open_sel in dest.get("open_composer_selectors") or []:
                try:
                    btn = page.locator(open_sel).first
                    if btn.count() > 0 and btn.is_visible():
                        btn.click(timeout=2500)
                        _time.sleep(1.0)
                        break
                except Exception:
                    continue

            if media_paths:
                with suppress(Exception):
                    f_input = page.locator(dest["file_selector"]).first
                    if f_input.count() > 0:
                        f_input.set_input_files(media_paths if len(media_paths) > 1 else media_paths[0])
                        file_uploaded = True
                        _time.sleep(1.5)

            if title_text:
                for sel in dest.get("title_selectors") or []:
                    try:
                        loc = page.locator(sel).first
                        if loc.count() > 0 and loc.is_visible():
                            loc.click(timeout=3000)
                            if not fill_rich_editor_playwright(page, loc, title_text):
                                page.keyboard.insert_text(title_text)
                            title_filled = True
                            break
                    except Exception:
                        continue

            if caption:
                for sel in dest["caption_selectors"]:
                    try:
                        loc = page.locator(sel).first
                        if loc.count() > 0 and loc.is_visible():
                            loc.click(timeout=3000)
                            if not fill_rich_editor_playwright(page, loc, caption):
                                page.keyboard.insert_text(caption)
                            caption_filled = True
                            break
                    except Exception:
                        continue

            if auto_publish and (caption_filled or file_uploaded):
                for pub_sel in dest.get("publish_button_selectors") or []:
                    try:
                        btn = page.locator(pub_sel).first
                        if btn.count() > 0 and btn.is_visible():
                            btn.click(timeout=3000)
                            _time.sleep(2.5)
                            published = True
                            break
                    except Exception:
                        continue

            if auto_comment_affiliate and published and first_comment:
                for cmt_sel in _resolve_comment_selectors(plat):
                    try:
                        loc = page.locator(cmt_sel).first
                        if loc.count() > 0 and loc.is_visible():
                            loc.click(timeout=3000)
                            if not fill_rich_editor_playwright(page, loc, first_comment):
                                page.keyboard.insert_text(first_comment)
                            page.keyboard.press("Enter")
                            _time.sleep(1.2)
                            comment_posted = True
                            break
                    except Exception:
                        continue
        final_url = page.url

    with suppress(Exception):
        import notifier

        notifier.notify_event(
            "publish",
            f"Đăng bài {plat} — {package.get('profile_name') or ''}",
            f"Trạng thái: {'Đã bấm Đăng' if published else 'Đã nạp sẵn chờ duyệt'} · File: {'OK' if file_uploaded else '—'} · Comment Aff: {'OK' if comment_posted else '—'}",
            level="success" if health.get("status") == "Live" else "warning",
            details={"platform": plat, "published": published, "comment_posted": comment_posted},
        )

    return {
        "ok": True,
        "platform": plat,
        "url": final_url,
        "file_uploaded": file_uploaded,
        "title_filled": title_filled,
        "caption_filled": caption_filled,
        "published": published,
        "comment_posted": comment_posted,
        "first_comment": first_comment,
        "health": health,
        "caption": caption,
        "tracked_url": package.get("tracked_url", ""),
    }


# ---------------------------------------------------------------------------
# 5. Multi-Account Affiliate & Seeding Campaigns + Anti-Duplicate Ledger
# ---------------------------------------------------------------------------

class CampaignStore:
    """Stores seeding/affiliate campaigns in data/campaigns.json."""

    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(path) if path else (core.DATA_ROOT / "campaigns.json")
        self._lock = threading.RLock()
        self.campaigns: list[dict[str, Any]] = []
        self.load()

    def load(self) -> list[dict[str, Any]]:
        with self._lock:
            if not self.path.exists():
                self.campaigns = []
                return []
            try:
                raw = json.loads(self.path.read_text(encoding="utf-8"))
                items = raw.get("campaigns", []) if isinstance(raw, dict) else []
                self.campaigns = [dict(x) for x in items if isinstance(x, dict)]
            except Exception:
                self.campaigns = []
            return list(self.campaigns)

    def save(self) -> None:
        with self._lock:
            _atomic_write_json(self.path, {"version": 1, "campaigns": self.campaigns})

    def get(self, campaign_id: str) -> dict[str, Any] | None:
        with self._lock:
            return next((c for c in self.campaigns if c.get("id") == campaign_id), None)

    def upsert(self, data: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            name = str(data.get("name") or "").strip()
            if not name:
                raise ValueError("Tên chiến dịch không được để trống.")
            targets_raw = data.get("target_urls") or []
            if isinstance(targets_raw, str):
                targets = [u.strip() for u in targets_raw.splitlines() if u.strip()]
            else:
                targets = [str(u).strip() for u in targets_raw if str(u).strip()]
            now = datetime.now().isoformat(timespec="seconds")
            cid = str(data.get("id") or "").strip()
            existing = self.get(cid) if cid else None
            record = {
                "id": existing["id"] if existing else str(uuid.uuid4()),
                "name": name,
                "platform": str(data.get("platform") or "Facebook").strip(),
                "action_type": str(data.get("action_type") or "comment").strip(),
                "target_urls": targets,
                "caption_template": str(data.get("caption_template") or "").strip(),
                "affiliate_base_url": str(data.get("affiliate_base_url") or "").strip(),
                "affiliate_source": str(data.get("affiliate_source") or "").strip(),
                "hashtags": str(data.get("hashtags") or "").strip(),
                "profile_ids": [str(pid) for pid in (data.get("profile_ids") or []) if str(pid).strip()],
                "delay_min_sec": max(1, int(data.get("delay_min_sec") or 5)),
                "delay_max_sec": max(2, int(data.get("delay_max_sec") or 15)),
                "min_interval_seconds": max(0, int(float(data.get("min_interval_seconds") or 0))),
                "max_daily_posts": max(0, int(float(data.get("max_daily_posts") or 0))),
                "created_at": existing["created_at"] if existing else now,
                "updated_at": now,
            }
            if existing:
                existing.update(record)
                out = existing
            else:
                self.campaigns.append(record)
                out = record
            self.save()
            return dict(out)

    def remove(self, campaign_id: str) -> bool:
        with self._lock:
            before = len(self.campaigns)
            self.campaigns = [c for c in self.campaigns if c.get("id") != campaign_id]
            if len(self.campaigns) != before:
                self.save()
                return True
            return False


class CampaignLedger:
    """Append-only anti-duplicate action ledger in data/campaign_history.jsonl."""

    DEFAULT_PROCESSING_TTL_SEC = 600.0

    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(path) if path else (core.DATA_ROOT / "campaign_history.jsonl")
        self._lock = threading.RLock()

    @property
    def state_path(self) -> Path:
        """Companion JSON file storing in-flight PROCESSING / terminal idempotency states."""
        return Path(f"{self.path}.states.json")

    @staticmethod
    def _norm_url(url: str) -> str:
        return str(url or "").strip().rstrip("/").lower()

    @staticmethod
    def generate_idempotency_key(
        profile_id: str,
        target_url: str,
        *,
        campaign_id: str = "",
        scope: str = "seeding",
    ) -> str:
        """Generate deterministic 18-char SHA-256 idempotency key."""
        raw = f"{scope}|{str(campaign_id).strip()}|{str(profile_id).strip()}|{CampaignLedger._norm_url(target_url)}"
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:18]

    def _load_states_locked(self) -> dict[str, dict[str, Any]]:
        if not self.state_path.exists():
            return {}
        with suppress(Exception):
            raw = json.loads(self.state_path.read_text(encoding="utf-8", errors="ignore"))
            if isinstance(raw, dict):
                return {str(k): v for k, v in raw.items() if isinstance(v, dict)}
        return {}

    def _save_states_locked(self, states: dict[str, dict[str, Any]]) -> None:
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        # Keep map bounded without dropping active PROCESSING records.
        if len(states) > 10000:
            active = {k: v for k, v in states.items() if v.get("status") == "PROCESSING"}
            rest = sorted(
                ((k, v) for k, v in states.items() if v.get("status") != "PROCESSING"),
                key=lambda item: float(item[1].get("updated_at") or 0.0),
                reverse=True,
            )[: max(1000, 10000 - len(active))]
            states = {**dict(rest), **active}
        fd, tmp_name = tempfile.mkstemp(prefix=".states_", suffix=".tmp", dir=str(self.state_path.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(states, fh, ensure_ascii=False)
            os.replace(tmp_name, self.state_path)
        finally:
            if os.path.exists(tmp_name):
                with suppress(OSError):
                    os.unlink(tmp_name)

    def latest_states(self) -> dict[str, dict[str, Any]]:
        """Return a snapshot of the idempotency state ledger."""
        with self._lock:
            return {k: dict(v) for k, v in self._load_states_locked().items()}

    def begin_action(
        self,
        profile_id: str,
        target_url: str,
        *,
        campaign_id: str = "",
        platform: str = "",
        processing_ttl_sec: float = DEFAULT_PROCESSING_TTL_SEC,
    ) -> tuple[bool, str]:
        """Atomically reserve an action slot (`PROCESSING`) or report duplicate/in-flight."""
        pid = str(profile_id or "").strip()
        norm_url = self._norm_url(target_url)
        key = self.generate_idempotency_key(pid, norm_url)
        now_ts = time.time()
        with self._lock:
            if self.has_completed(pid, norm_url):
                return False, "already_completed"
            states = self._load_states_locked()
            existing = states.get(key)
            if isinstance(existing, dict):
                prev_status = str(existing.get("status") or "")
                if prev_status == "ok":
                    return False, "already_completed"
                if prev_status == "PROCESSING":
                    age = now_ts - float(existing.get("updated_at") or 0.0)
                    if age < max(1.0, float(processing_ttl_sec)):
                        return False, "in_flight"
            states[key] = {
                "key": key,
                "profile_id": pid,
                "target_url": norm_url,
                "campaign_id": str(campaign_id or ""),
                "platform": str(platform or ""),
                "status": "PROCESSING",
                "updated_at": now_ts,
                "timestamp": datetime.now().isoformat(timespec="seconds"),
            }
            self._save_states_locked(states)
            return True, key

    def complete_action(
        self,
        key: str,
        *,
        status: str,
        error: str = "",
    ) -> None:
        """Mark an idempotency reservation as terminal (`ok` or `failed`)."""
        clean_key = str(key or "").strip()
        if not clean_key:
            return
        with self._lock:
            states = self._load_states_locked()
            rec = dict(states.get(clean_key) or {"key": clean_key})
            rec["status"] = str(status or "failed")
            rec["error"] = str(error or "")
            rec["updated_at"] = time.time()
            rec["timestamp"] = datetime.now().isoformat(timespec="seconds")
            states[clean_key] = rec
            self._save_states_locked(states)

    def check_account_rate_limit(
        self,
        profile_id: str,
        *,
        platform: str = "",
        min_interval_seconds: float = 0.0,
        max_daily_posts: int = 0,
        now: datetime | None = None,
    ) -> tuple[bool, int, str]:
        """Enforce cross-run per-account cooldown interval and daily action cap."""
        interval = max(0.0, float(min_interval_seconds or 0.0))
        daily_cap = max(0, int(max_daily_posts or 0))
        if interval <= 0.0 and daily_cap <= 0:
            return True, 0, "ok"

        pid = str(profile_id or "").strip()
        plat_norm = str(platform or "").strip().lower()
        ref_now = now or datetime.now()
        today_prefix = ref_now.strftime("%Y-%m-%d")

        records = [
            rec
            for rec in self.list_records(limit=50000)
            if rec.get("status") == "ok"
            and str(rec.get("profile_id") or "").strip() == pid
            and (not plat_norm or str(rec.get("platform") or "").strip().lower() == plat_norm)
        ]

        if daily_cap > 0:
            today_count = sum(1 for r in records if str(r.get("timestamp") or "").startswith(today_prefix))
            if today_count >= daily_cap:
                next_day = (ref_now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
                retry_sec = max(1, int(math.ceil((next_day - ref_now).total_seconds())))
                return False, retry_sec, f"Đạt giới hạn {today_count}/{daily_cap} lượt/ngày cho profile"

        if interval > 0.0 and records:
            latest_dt: datetime | None = None
            for rec in records:
                raw_ts = str(rec.get("timestamp") or "").strip()
                if not raw_ts:
                    continue
                with suppress(ValueError):
                    parsed = datetime.fromisoformat(raw_ts)
                    if latest_dt is None or parsed > latest_dt:
                        latest_dt = parsed
            if latest_dt is not None:
                elapsed = (ref_now - latest_dt).total_seconds()
                if elapsed < interval:
                    wait_sec = max(1, int(math.ceil(interval - elapsed)))
                    return False, wait_sec, f"Profile đang cooldown còn {wait_sec}s"

        return True, 0, "ok"

    def list_records(self, *, campaign_id: str = "", limit: int = 2000) -> list[dict[str, Any]]:
        if not self.path.exists():
            return []
        rows: list[dict[str, Any]] = []
        with self._lock:
            for line in self.path.read_text(encoding="utf-8", errors="ignore").splitlines():
                line = line.strip()
                if not line:
                    continue
                with suppress(json.JSONDecodeError):
                    obj = json.loads(line)
                    if campaign_id and obj.get("campaign_id") != campaign_id:
                        continue
                    rows.append(obj)
        rows.reverse()
        return rows[: max(1, int(limit))]

    def has_completed(self, profile_id: str, target_url: str, *, campaign_id: str = "") -> bool:
        norm = self._norm_url(target_url)
        for rec in self.list_records(campaign_id=campaign_id, limit=10000):
            if (
                rec.get("status") == "ok"
                and rec.get("profile_id") == profile_id
                and self._norm_url(rec.get("target_url", "")) == norm
            ):
                return True
        return False

    def record_action(
        self,
        *,
        campaign_id: str,
        campaign_name: str,
        profile_id: str,
        profile_name: str,
        platform: str,
        target_url: str,
        rendered_text: str,
        tracked_url: str = "",
        status: str = "ok",
        error: str = "",
    ) -> dict[str, Any]:
        entry = {
            "timestamp": datetime.now().isoformat(timespec="seconds"),
            "campaign_id": str(campaign_id),
            "campaign_name": str(campaign_name),
            "profile_id": str(profile_id),
            "profile_name": str(profile_name),
            "platform": str(platform),
            "target_url": str(target_url),
            "rendered_text": str(rendered_text),
            "tracked_url": str(tracked_url),
            "status": str(status),
            "error": str(error),
        }
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            core.rotate_jsonl_if_needed(self.path)
            with self.path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
        return entry

    def _completed_pairs_set(self, *, campaign_id: str = "") -> set[tuple[str, str]]:
        """Load completed and active in-flight (profile_id, normalized_url) pairs."""
        pairs = {
            (str(rec.get("profile_id") or ""), self._norm_url(rec.get("target_url", "")))
            for rec in self.list_records(campaign_id=campaign_id, limit=50000)
            if rec.get("status") == "ok"
        }
        now_ts = time.time()
        with self._lock:
            for st in self._load_states_locked().values():
                status = str(st.get("status") or "")
                if status == "ok" or (
                    status == "PROCESSING"
                    and (now_ts - float(st.get("updated_at") or 0.0)) < self.DEFAULT_PROCESSING_TTL_SEC
                ):
                    pid = str(st.get("profile_id") or "")
                    url = self._norm_url(st.get("target_url", ""))
                    if pid and url:
                        pairs.add((pid, url))
        return pairs

    def plan_tasks(
        self,
        campaign: dict[str, Any],
        profiles: list[dict[str, Any]],
        *,
        rng: random.Random | None = None,
    ) -> dict[str, Any]:
        """Generate de-duplicated (profile, target_url, rendered_text, tracked_url) task plan."""
        selected_ids = set(campaign.get("profile_ids") or [])
        eligible = [
            p
            for p in profiles
            if (not selected_ids or p.get("id") in selected_ids)
            and str(p.get("account_status") or "").strip().lower() not in ("checkpoint", "die")
        ]
        targets = [u for u in (campaign.get("target_urls") or []) if str(u).strip()]
        cid = str(campaign.get("id") or "")

        completed_pairs = self._completed_pairs_set()
        tasks: list[dict[str, Any]] = []
        skipped_duplicates = 0
        for prof in eligible:
            pid = str(prof.get("id") or "")
            for url in targets:
                if (pid, self._norm_url(url)) in completed_pairs:
                    skipped_duplicates += 1
                    continue
                pkg = build_publish_package(
                    prof,
                    platform=str(campaign.get("platform") or "Facebook"),
                    caption_template=str(campaign.get("caption_template") or ""),
                    affiliate_base_url=str(campaign.get("affiliate_base_url") or ""),
                    affiliate_source=str(campaign.get("affiliate_source") or ""),
                    hashtags=str(campaign.get("hashtags") or ""),
                    rng=rng,
                )
                tasks.append(
                    {
                        "campaign_id": cid,
                        "campaign_name": str(campaign.get("name") or ""),
                        "profile_id": pid,
                        "profile_name": str(prof.get("name") or ""),
                        "platform": str(campaign.get("platform") or "Facebook"),
                        "target_url": url,
                        "rendered_text": pkg["caption"],
                        "tracked_url": pkg["tracked_url"],
                    }
                )
        return {
            "ok": True,
            "campaign_id": cid,
            "planned_count": len(tasks),
            "skipped_duplicates": skipped_duplicates,
            "tasks": tasks,
        }

    def export_report(self, output_path: str | Path, *, campaign_id: str = "") -> dict[str, Any]:
        """Export campaign history ledger to CSV or XLSX."""
        target = Path(output_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        rows = self.list_records(campaign_id=campaign_id, limit=50000)
        headers = [
            "timestamp",
            "campaign_name",
            "profile_name",
            "platform",
            "target_url",
            "tracked_url",
            "rendered_text",
            "status",
            "error",
        ]
        table_rows = [[str(r.get(h) or "") for h in headers] for r in rows]
        if target.suffix.lower() == ".xlsx":
            write_xlsx_table(target, headers, table_rows, sheet_name="CampaignReport")
        else:
            with target.open("w", encoding="utf-8-sig", newline="") as fh:
                writer = csv.writer(fh)
                writer.writerow(headers)
                writer.writerows(table_rows)
        return {"ok": True, "path": str(target), "rows": len(table_rows)}


# ---------------------------------------------------------------------------
# 6. Automated Seeding & Affiliate Campaign Runner
# ---------------------------------------------------------------------------

COMMENT_INPUT_SELECTORS: dict[str, list[str]] = {
    "Facebook": [
        'div[role="textbox"][contenteditable="true"][aria-label*="bình luận" i]',
        'div[role="textbox"][contenteditable="true"][aria-label*="comment" i]',
        'div[role="textbox"][contenteditable="true"]',
    ],
    "TikTok": [
        'div[data-e2e="comment-input"] div[contenteditable="true"]',
        'div[contenteditable="true"][role="textbox"]',
        'div.public-DraftEditor-content[contenteditable="true"]',
    ],
    "YouTube": [
        '#contenteditable-root[contenteditable="true"]',
        'yt-formatted-string#contenteditable-root',
        'div[aria-label*="comment" i][contenteditable="true"]',
        'div[aria-label*="bình luận" i][contenteditable="true"]',
    ],
}


def _resolve_comment_selectors(platform: str) -> list[str]:
    plat = str(platform or "Facebook").strip()
    if plat in COMMENT_INPUT_SELECTORS:
        return COMMENT_INPUT_SELECTORS[plat]
    plat_low = plat.lower()
    for key, selectors in COMMENT_INPUT_SELECTORS.items():
        if plat_low.startswith(key.lower()) or key.lower() in plat_low:
            return selectors
    return COMMENT_INPUT_SELECTORS["Facebook"]


def execute_seeding_task_cdp(
    *,
    task: dict[str, Any],
    debug_port: int | None = None,
    ws_endpoint: str | None = None,
    auto_submit: bool = False,
    timeout_ms: int = 30000,
) -> dict[str, Any]:
    """Execute a single seeding/comment task in a running browser profile via CDP."""
    from playwright.sync_api import sync_playwright

    endpoint = ws_endpoint or (f"http://127.0.0.1:{int(debug_port)}" if debug_port else "")
    if not endpoint:
        raise ValueError("Thiếu debug_port hoặc ws_endpoint của hồ sơ đang chạy.")

    target_url = str(task.get("target_url") or "").strip()
    if not target_url:
        raise ValueError("Thiếu target_url trong tác vụ seeding.")

    platform = str(task.get("platform") or "Facebook").strip()
    rendered_text = str(task.get("rendered_text") or "")
    selectors = _resolve_comment_selectors(platform)

    comment_filled = False
    submitted = False
    health: dict[str, Any] = {}
    final_url = target_url

    with sync_playwright() as pw:
        browser = pw.chromium.connect_over_cdp(endpoint)
        ctx = browser.contexts[0] if browser.contexts else browser.new_context()
        page = ctx.new_page()
        import time as _time
        try:
            page.goto(target_url, wait_until="domcontentloaded", timeout=int(timeout_ms))
            _time.sleep(1.8)

            health = check_page_health_playwright(page, platform=platform)
            if health.get("status") != "Live":
                return {
                    "ok": False,
                    "health": health,
                    "error": f"Account {health['status']}: {health['reason']}",
                }

            if platform.lower().startswith("youtube"):
                with suppress(Exception):
                    placeholder = page.locator("#simplebox-placeholder, #placeholder-area").first
                    if placeholder.count() > 0 and placeholder.is_visible():
                        placeholder.click(timeout=3000)
                        _time.sleep(0.5)

            for sel in selectors:
                try:
                    loc = page.locator(sel).first
                    if loc.count() > 0 and loc.is_visible():
                        loc.click(timeout=3000)
                        if rendered_text:
                            if not fill_rich_editor_playwright(page, loc, rendered_text):
                                page.keyboard.insert_text(rendered_text)
                        comment_filled = True
                        if auto_submit:
                            clicked_submit = False
                            if platform.lower().startswith("youtube"):
                                with suppress(Exception):
                                    btn = page.locator("#submit-button button, #submit-button").first
                                    if btn.count() > 0 and btn.is_visible():
                                        btn.click(timeout=3000)
                                        clicked_submit = True
                            if not clicked_submit:
                                page.keyboard.press("Enter")
                            _time.sleep(1.5)
                            submitted = True
                        break
                except Exception:
                    continue

            final_url = str(page.url or target_url)
        finally:
            if not auto_submit:
                pass
            with suppress(Exception):
                page.close()

    return {
        "ok": True,
        "url": final_url,
        "comment_filled": comment_filled,
        "submitted": submitted,
        "health": health,
    }


def run_campaign_tasks(
    campaign: dict[str, Any],
    profiles: list[dict[str, Any]],
    *,
    ledger: CampaignLedger,
    runner_fn: Callable[[dict[str, Any]], dict[str, Any]],
    max_concurrent: int = 2,
    min_interval_seconds: float = 0.0,
    max_daily_posts: int = 0,
    stop_event: threading.Event | None = None,
    on_progress: Callable[[dict[str, Any]], None] | None = None,
    sleep_fn: Callable[[float], None] | None = None,
    rng: random.Random | None = None,
) -> dict[str, Any]:
    """Execute planned anti-duplicate campaign tasks with bounded concurrency, jitter, rate limiting, and ledger recording."""
    plan = ledger.plan_tasks(campaign, profiles, rng=rng)
    tasks: list[dict[str, Any]] = list(plan.get("tasks") or [])
    skipped_duplicates = int(plan.get("skipped_duplicates") or 0)
    campaign_id = str(campaign.get("id") or plan.get("campaign_id") or "")
    eff_min_interval = max(0.0, float(min_interval_seconds or campaign.get("min_interval_seconds") or 0.0))
    eff_max_daily = max(0, int(max_daily_posts or campaign.get("max_daily_posts") or 0))
    total = len(tasks)

    if total == 0:
        return {
            "ok": True,
            "campaign_id": campaign_id,
            "total": 0,
            "ok_count": 0,
            "failed_count": 0,
            "skipped_count": 0,
            "skipped_duplicates": skipped_duplicates,
            "results": [],
        }

    workers = max(1, min(4, int(max_concurrent)))
    raw_min = campaign.get("delay_min_sec")
    raw_max = campaign.get("delay_max_sec")
    delay_min = max(0.0, float(5.0 if raw_min is None else raw_min))
    delay_max = max(delay_min, float(15.0 if raw_max is None else raw_max))

    rand = rng if rng is not None else random.Random()
    state_lock = threading.Lock()
    results: list[dict[str, Any] | None] = [None] * total
    counters = {"completed": 0, "ok": 0, "failed": 0, "skipped": 0}

    def _is_stopped() -> bool:
        return bool(stop_event is not None and stop_event.is_set())

    def _wait_jitter(seconds: float) -> None:
        if seconds <= 0:
            return
        if sleep_fn is not None:
            sleep_fn(seconds)
        elif stop_event is not None:
            stop_event.wait(seconds)
        else:
            time.sleep(seconds)

    def _emit_progress(task: dict[str, Any], res: dict[str, Any], outcome: str, idx: int) -> None:
        with state_lock:
            counters["completed"] += 1
            counters[outcome] += 1
            results[idx] = {"task": task, "result": res, "status": outcome}
            payload = {
                "completed": counters["completed"],
                "total": total,
                "ok": counters["ok"],
                "failed": counters["failed"],
                "skipped": counters["skipped"],
                "task": task,
                "result": res,
            }
            if on_progress is not None:
                on_progress(payload)

    def _run_one(idx: int, task: dict[str, Any]) -> None:
        if _is_stopped():
            _emit_progress(task, {"ok": False, "skipped": True, "error": "Stopped"}, "skipped", idx)
            return

        if idx > 0 and delay_max > 0:
            with state_lock:
                delay = rand.uniform(delay_min, delay_max)
            _wait_jitter(delay)
            if _is_stopped():
                _emit_progress(task, {"ok": False, "skipped": True, "error": "Stopped"}, "skipped", idx)
                return

        pid = str(task.get("profile_id") or "")
        plat = str(task.get("platform") or campaign.get("platform") or "Facebook")
        target_url = str(task.get("target_url") or "")

        allowed, retry_sec, rl_reason = ledger.check_account_rate_limit(
            pid,
            platform=plat,
            min_interval_seconds=eff_min_interval,
            max_daily_posts=eff_max_daily,
        )
        if not allowed:
            _emit_progress(
                task,
                {"ok": False, "skipped": True, "rate_limited": True, "retry_after_sec": retry_sec, "error": rl_reason},
                "skipped",
                idx,
            )
            return

        acquired, lock_key_or_reason = ledger.begin_action(
            pid,
            target_url,
            campaign_id=str(task.get("campaign_id") or campaign_id),
            platform=plat,
        )
        if not acquired:
            _emit_progress(
                task,
                {"ok": False, "skipped": True, "duplicate": True, "error": f"Duplicate/in-flight ({lock_key_or_reason})"},
                "skipped",
                idx,
            )
            return

        status = "failed"
        error_msg = "Task failed"
        res: dict[str, Any] = {"ok": False, "error": "Task failed"}
        try:
            raw_res = runner_fn(task)
            res = dict(raw_res) if isinstance(raw_res, dict) else {"ok": bool(raw_res)}
            is_ok = bool(res.get("ok"))
            status = "ok" if is_ok else "failed"
            error_msg = "" if is_ok else str(res.get("error") or "Task failed")
        except Exception as exc:
            res = {"ok": False, "error": str(exc)}
            status = "failed"
            error_msg = str(exc)
        finally:
            ledger.complete_action(lock_key_or_reason, status=status, error=error_msg)

        ledger.record_action(
            campaign_id=str(task.get("campaign_id") or campaign_id),
            campaign_name=str(task.get("campaign_name") or campaign.get("name") or ""),
            profile_id=pid,
            profile_name=str(task.get("profile_name") or ""),
            platform=plat,
            target_url=target_url,
            rendered_text=str(task.get("rendered_text") or ""),
            tracked_url=str(task.get("tracked_url") or ""),
            status=status,
            error=error_msg,
        )
        _emit_progress(task, res, status, idx)

    with ThreadPoolExecutor(max_workers=workers) as executor:
        futures = [executor.submit(_run_one, idx, task) for idx, task in enumerate(tasks)]
        for fut in futures:
            fut.result()

    return {
        "ok": True,
        "campaign_id": campaign_id,
        "total": total,
        "ok_count": counters["ok"],
        "failed_count": counters["failed"],
        "skipped_count": counters["skipped"],
        "skipped_duplicates": skipped_duplicates,
        "results": [r for r in results if r is not None],
    }


# ---------------------------------------------------------------------------
# 7. Generic Automation Schedule Target Dispatcher
# ---------------------------------------------------------------------------

def _invoke_with_accepted_kwargs(fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    """Call *fn* with *args* and only the keyword arguments accepted by its signature."""
    try:
        sig = inspect.signature(fn)
    except (TypeError, ValueError):
        return fn(*args, **kwargs)
    accepts_var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values())
    if accepts_var_kw:
        return fn(*args, **kwargs)
    accepted = {k: v for k, v in kwargs.items() if k in sig.parameters}
    return fn(*args, **accepted)


def _first_positional_param_name(fn: Callable[..., Any]) -> str:
    try:
        sig = inspect.signature(fn)
    except (TypeError, ValueError):
        return ""
    for param in sig.parameters.values():
        if param.kind in (
            inspect.Parameter.POSITIONAL_ONLY,
            inspect.Parameter.POSITIONAL_OR_KEYWORD,
        ):
            return param.name
        if param.kind == inspect.Parameter.VAR_POSITIONAL:
            return ""
    return ""


def _summarize_batch_result(label: str, raw: Any) -> tuple[bool, str, dict[str, Any]]:
    if not isinstance(raw, dict):
        ok_flag = bool(raw)
        return ok_flag, f"{label}: {'OK' if ok_flag else 'failed'}", {"ok": ok_flag, "raw": raw}

    if "failed_count" in raw:
        ok_n = int(raw.get("ok_count") or 0)
        failed_n = int(raw.get("failed_count") or 0)
        total_n = int(raw.get("total") or (ok_n + failed_n))
        is_ok = bool(raw.get("ok", True)) and failed_n == 0
        return is_ok, f"{label}: {ok_n}/{total_n} OK, failed={failed_n}", raw

    if "failed" in raw and isinstance(raw.get("failed"), int) and not isinstance(raw.get("failed"), bool):
        failed_n = int(raw.get("failed") or 0)
        total_n = int(raw.get("total") or 0)
        ok_raw = raw.get("ok")
        ok_n = int(raw.get("succeeded") or 0) if isinstance(ok_raw, bool) else int(ok_raw or 0)
        if total_n == 0:
            is_ok = bool(ok_raw) if isinstance(ok_raw, bool) else True
        else:
            is_ok = failed_n == 0 and (ok_n > 0 or int(raw.get("skipped") or 0) == total_n)
        return is_ok, f"{label}: {ok_n}/{total_n} OK, failed={failed_n}", raw

    is_ok = bool(raw.get("ok", True))
    err = str(raw.get("error") or "")
    msg = f"{label}: {'OK' if is_ok else err or 'failed'}"
    return is_ok, msg, raw


def _run_default_workflow_batch(
    profiles: list[dict[str, Any]],
    steps: list[dict[str, Any]],
    *,
    proxy_store: Any = None,
    variables: dict[str, Any] | None = None,
    variables_rows: list[dict[str, Any]] | None = None,
    max_concurrent: int = 2,
    headless: bool = True,
    stop_event: Any = None,
    on_progress: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    import duzk_engine
    import warmup_presets
    import workflow_core

    validated_steps = workflow_core.validate_workflow_steps(steps)
    indexed_profiles = [(idx, p) for idx, p in enumerate(profiles) if isinstance(p, dict)]
    if not indexed_profiles:
        return {"ok": 0, "failed": 0, "skipped": 0, "total": 0, "stopped": False, "results": []}

    index_map = {str(p.get("id") or f"idx-{idx}"): idx for idx, p in indexed_profiles}

    def _run_one(profile: dict[str, Any]) -> dict[str, Any]:
        pid = str(profile.get("id") or "").strip()
        if not pid:
            return {"ok": False, "error": "Profile missing 'id'"}

        try:
            folder = core.profile_folder(pid)
        except ValueError:
            safe_pid = re.sub(r"[^a-zA-Z0-9._-]+", "_", pid).strip("._") or "default"
            folder = core.PROFILE_ROOT / safe_pid

        folder.mkdir(parents=True, exist_ok=True)
        lock = core.ProfileLock(folder)
        try:
            lock.acquire()
        except Exception as exc:
            return {"ok": False, "skipped": True, "error": str(exc)}

        context = None
        try:
            if stop_event is not None and stop_event.is_set():
                return {"ok": False, "skipped": True, "error": "Stopped before launch"}

            proxy_item = core.resolve_profile_proxy(profile, proxy_store)
            proxy = core.build_proxy(proxy_item)
            auto_geo = bool(proxy and profile.get("auto_geo", True))
            locale = None if auto_geo else (profile.get("locale") or "vi-VN")
            timezone_id = None if auto_geo else (profile.get("timezone") or "Asia/Ho_Chi_Minh")
            extension_paths = [
                str(p)
                for p in (profile.get("extensions") or [])
                if str(p or "").strip() and Path(p).is_dir()
            ]
            seed = profile.get("fingerprint_seed")
            if isinstance(seed, int) and 10_000 <= seed <= 99_999:
                extra_args = list(core.secure_browser_args(seed, profile))
                stealth_args = False
            else:
                extra_args = []
                stealth_args = True

            h_mode = str(profile.get("humanize_mode") or "default").strip().lower()
            use_humanize = h_mode in ("default", "careful")
            context = duzk_engine.launch_persistent_context(
                folder,
                headless=bool(headless),
                proxy=proxy,
                geoip=auto_geo,
                stealth_args=stealth_args,
                chromium_sandbox=True,
                locale=locale,
                timezone=timezone_id,
                viewport=None,
                humanize=use_humanize,
                human_preset=h_mode if use_humanize else "default",
                extension_paths=extension_paths or None,
                args=extra_args,
                profile=profile,
            )
            pages = getattr(context, "pages", None) or []
            page = pages[0] if pages else context.new_page()

            idx = index_map.get(pid, 0)
            row_vars = dict(variables or {})
            if variables_rows:
                row_vars.update(variables_rows[idx % len(variables_rows)])
            row_vars.setdefault("profile_name", str(profile.get("name") or pid))
            row_vars.setdefault("account_username", str(profile.get("account_username") or ""))
            # Inject decrypted 2FA secret / live OTP for fill_2fa & {{otp}} support
            with suppress(Exception):
                import account_vault

                raw_sec = str(profile.get("account_2fa_secret") or "").strip()
                if raw_sec and "account_2fa_secret" not in row_vars:
                    sec = core.unprotect_secret(raw_sec)
                    if sec:
                        row_vars["account_2fa_secret"] = sec
                        otp_val, _rem = account_vault.generate_totp(sec)
                        row_vars.setdefault("otp", otp_val)

            wf_res = workflow_core.execute_playwright_workflow(
                page,
                copy.deepcopy(validated_steps),
                stop_event=stop_event,
                variables=row_vars,
            )
            return {
                "ok": bool(wf_res.get("ok")),
                "stopped": bool(wf_res.get("stopped")),
                "completed": int(wf_res.get("completed") or 0),
                "total": int(wf_res.get("total") or len(validated_steps)),
                "error": str(wf_res.get("error") or ""),
                "workflow_result": wf_res,
            }
        finally:
            if context is not None:
                with suppress(Exception):
                    context.close()
            with suppress(Exception):
                lock.release()

    return warmup_presets.run_warmup_queue(
        [p for _, p in indexed_profiles],
        _run_one,
        max_concurrent=max_concurrent,
        stop_event=stop_event,
        on_progress=on_progress,
    )


def run_scheduled_target(
    schedule: dict[str, Any],
    *,
    store: core.ProfileStore,
    proxy_store: core.ProxyStore | None = None,
    ledger: CampaignLedger | None = None,
    runner_fn: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    workflow_runner_fn: Callable[..., Any] | None = None,
    analytics_fn: Callable[..., Any] | None = None,
    cookie_robot_fn: Callable[..., Any] | None = None,
    campaign_store: CampaignStore | None = None,
    workflow_store: Any = None,
    stop_event: threading.Event | None = None,
    on_progress: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    """Dispatch a due automation schedule to workflow, campaign, cookie_robot, or analytics_collect."""
    import warmup_presets
    import workflow_core

    if not isinstance(schedule, dict):
        raise ValueError("schedule must be a dictionary")

    target_type = str(schedule.get("target_type") or "").strip().lower()
    target_id = str(schedule.get("target_id") or "").strip()
    params = dict(schedule.get("params") or {})
    max_concurrent = max(1, min(4, int(params.get("max_concurrent") or 2)))
    headless = bool(params.get("headless", True))

    all_profiles = list(getattr(store, "profiles", []) or [])
    raw_pids = [str(pid).strip() for pid in (schedule.get("profile_ids") or []) if str(pid).strip()]
    if raw_pids:
        pid_set = set(raw_pids)
        target_profiles = [p for p in all_profiles if str(p.get("id") or "") in pid_set]
    else:
        target_profiles = all_profiles

    if target_type == "workflow":
        raw_steps = params.get("steps")
        wf_name = str(schedule.get("name") or target_id or "Workflow")
        if isinstance(raw_steps, list) and raw_steps:
            steps = workflow_core.validate_workflow_steps(raw_steps)
        else:
            eff_wf_store = workflow_store or workflow_core.WorkflowStore(core.DATA_ROOT / "workflows.json")
            resolved = workflow_core.resolve_workflow_or_preset(target_id, workflow_store=eff_wf_store)
            if resolved is None:
                err = f"Workflow or preset not found: {target_id!r}"
                return {"ok": False, "target_type": target_type, "target_id": target_id, "summary": err, "error": err}
            wf_name = str(resolved.get("name") or wf_name)
            steps = workflow_core.validate_workflow_steps(resolved.get("steps") or [])

        variables = params.get("variables") if isinstance(params.get("variables"), dict) else None
        variables_rows = params.get("variables_rows") if isinstance(params.get("variables_rows"), list) else None

        if workflow_runner_fn is not None:
            first_param = _first_positional_param_name(workflow_runner_fn)
            if first_param in ("profile", "profile_id"):
                def _per_profile_wf(prof: dict[str, Any]) -> Any:
                    arg0: Any = str(prof.get("id") or "") if first_param == "profile_id" else prof
                    return _invoke_with_accepted_kwargs(
                        workflow_runner_fn,
                        arg0,
                        copy.deepcopy(steps),
                        schedule=schedule,
                        params=params,
                        proxy_store=proxy_store,
                        variables=variables,
                        headless=headless,
                        stop_event=stop_event,
                    )

                raw_res = warmup_presets.run_warmup_queue(
                    target_profiles,
                    _per_profile_wf,
                    max_concurrent=max_concurrent,
                    stop_event=stop_event,
                    on_progress=on_progress,
                )
            else:
                raw_res = _invoke_with_accepted_kwargs(
                    workflow_runner_fn,
                    target_profiles,
                    copy.deepcopy(steps),
                    schedule=schedule,
                    params=params,
                    proxy_store=proxy_store,
                    variables=variables,
                    variables_rows=variables_rows,
                    max_concurrent=max_concurrent,
                    headless=headless,
                    stop_event=stop_event,
                    on_progress=on_progress,
                )
        else:
            raw_res = _run_default_workflow_batch(
                target_profiles,
                steps,
                proxy_store=proxy_store,
                variables=variables,
                variables_rows=variables_rows,
                max_concurrent=max_concurrent,
                headless=headless,
                stop_event=stop_event,
                on_progress=on_progress,
            )

        ok_flag, summary, norm_res = _summarize_batch_result(f"Workflow {wf_name}", raw_res)
        with suppress(Exception):
            import notifier

            notifier.notify_event(
                "schedule",
                f"Lịch tự động · {schedule.get('name') or wf_name}",
                summary,
                level="success" if ok_flag else "warning",
                details={"target_type": target_type, "ok": ok_flag},
            )
        return {
            "ok": ok_flag,
            "target_type": target_type,
            "target_id": target_id,
            "summary": summary,
            "result": norm_res,
        }

    if target_type == "campaign":
        campaign = params.get("campaign") if isinstance(params.get("campaign"), dict) else None
        if campaign is None:
            eff_cstore = campaign_store or CampaignStore(core.DATA_ROOT / "campaigns.json")
            campaign = eff_cstore.get(target_id)
        if campaign is None:
            err = f"Campaign not found: {target_id!r}"
            return {"ok": False, "target_type": target_type, "target_id": target_id, "summary": err, "error": err}

        eff_campaign = copy.deepcopy(campaign)
        if raw_pids:
            eff_campaign["profile_ids"] = raw_pids
        eff_ledger = ledger or CampaignLedger(core.DATA_ROOT / "campaign_history.jsonl")

        eff_runner = runner_fn
        if eff_runner is None:
            debug_ports = params.get("debug_ports") if isinstance(params.get("debug_ports"), dict) else {}
            ws_endpoints = params.get("ws_endpoints") if isinstance(params.get("ws_endpoints"), dict) else {}
            auto_submit = bool(params.get("auto_submit", False))

            def _default_campaign_runner(task: dict[str, Any]) -> dict[str, Any]:
                pid = str(task.get("profile_id") or "")
                port = debug_ports.get(pid)
                ws = ws_endpoints.get(pid)
                if not port and not ws:
                    return {
                        "ok": False,
                        "error": f"Thiếu runner_fn hoặc debug_port/ws_endpoint cho hồ sơ {pid}",
                    }
                return execute_seeding_task_cdp(
                    task=task,
                    debug_port=int(port) if port else None,
                    ws_endpoint=str(ws) if ws else None,
                    auto_submit=auto_submit,
                )

            eff_runner = _default_campaign_runner

        raw_res = run_campaign_tasks(
            eff_campaign,
            all_profiles,
            ledger=eff_ledger,
            runner_fn=eff_runner,
            max_concurrent=max_concurrent,
            stop_event=stop_event,
            on_progress=on_progress,
        )
        cname = str(eff_campaign.get("name") or target_id or "Campaign")
        ok_flag, summary, norm_res = _summarize_batch_result(f"Campaign {cname}", raw_res)
        with suppress(Exception):
            import notifier

            notifier.notify_event(
                "campaign",
                f"Chiến dịch · {cname}",
                summary,
                level="success" if ok_flag else "warning",
                details={"target_type": target_type, "ok": ok_flag},
            )
        return {
            "ok": ok_flag,
            "target_type": target_type,
            "target_id": target_id,
            "summary": summary,
            "result": norm_res,
        }

    if target_type == "cookie_robot":
        preset_id = target_id or str(params.get("preset_id") or "")
        custom_urls = params.get("custom_urls")
        target_fn = cookie_robot_fn if cookie_robot_fn is not None else warmup_presets.run_cookie_robot_batch
        raw_res = _invoke_with_accepted_kwargs(
            target_fn,
            target_profiles,
            proxy_store=proxy_store,
            preset_id=preset_id,
            custom_urls=custom_urls,
            max_concurrent=max_concurrent,
            headless=headless,
            stop_event=stop_event,
            on_progress=on_progress,
        )
        ok_flag, summary, norm_res = _summarize_batch_result(
            f"Cookie Robot ({preset_id or 'default'})", raw_res
        )
        return {
            "ok": ok_flag,
            "target_type": target_type,
            "target_id": preset_id,
            "summary": summary,
            "result": norm_res,
        }

    if target_type == "analytics_collect":
        platform = str(params.get("platform") or target_id or "").strip()
        if analytics_fn is not None:
            first_param = _first_positional_param_name(analytics_fn)
            if first_param in ("profile", "profile_id"):
                def _per_profile_analytics(prof: dict[str, Any]) -> Any:
                    arg0: Any = str(prof.get("id") or "") if first_param == "profile_id" else prof
                    return _invoke_with_accepted_kwargs(
                        analytics_fn,
                        arg0,
                        platform=platform or str(prof.get("platform") or ""),
                        schedule=schedule,
                        params=params,
                        store=store,
                        proxy_store=proxy_store,
                    )

                raw_res = warmup_presets.run_warmup_queue(
                    target_profiles,
                    _per_profile_analytics,
                    max_concurrent=max_concurrent,
                    stop_event=stop_event,
                    on_progress=on_progress,
                )
            else:
                raw_res = _invoke_with_accepted_kwargs(
                    analytics_fn,
                    target_profiles,
                    platform=platform,
                    schedule=schedule,
                    params=params,
                    store=store,
                    proxy_store=proxy_store,
                    max_concurrent=max_concurrent,
                    stop_event=stop_event,
                    on_progress=on_progress,
                )
            ok_flag, summary, norm_res = _summarize_batch_result(
                f"Analytics ({platform or 'all'})", raw_res
            )
            return {
                "ok": ok_flag,
                "target_type": target_type,
                "target_id": platform,
                "summary": summary,
                "result": norm_res,
            }

        import analytics_core

        debug_ports = params.get("debug_ports") if isinstance(params.get("debug_ports"), dict) else {}
        ws_endpoints = params.get("ws_endpoints") if isinstance(params.get("ws_endpoints"), dict) else {}
        if not debug_ports and not ws_endpoints:
            err = "Thiếu analytics_fn hoặc debug_ports/ws_endpoints để thu thập KPI kênh."
            return {
                "ok": False,
                "target_type": target_type,
                "target_id": platform,
                "summary": err,
                "error": err,
            }

        metrics_store = analytics_core.ChannelMetricsStore(
            params["metrics_path"] if params.get("metrics_path") else (core.DATA_ROOT / "channel_metrics.json")
        )

        def _collect_one(prof: dict[str, Any]) -> dict[str, Any]:
            pid = str(prof.get("id") or "")
            port = debug_ports.get(pid)
            ws = ws_endpoints.get(pid)
            if not port and not ws:
                return {"ok": False, "skipped": True, "error": f"No active CDP endpoint for {pid}"}
            plat = platform or str(prof.get("platform") or "TikTok")
            collected = analytics_core.collect_channel_metrics_via_cdp(
                profile=prof,
                platform=plat,
                debug_port=int(port) if port else None,
                ws_endpoint=str(ws) if ws else None,
            )
            saved = metrics_store.record_snapshot(
                profile_id=str(collected.get("profile_id") or pid),
                profile_name=str(collected.get("profile_name") or prof.get("name") or pid),
                platform=str(collected.get("platform") or plat),
                url=str(collected.get("url") or ""),
                followers=collected.get("followers"),
                views=collected.get("views"),
                likes=collected.get("likes"),
                videos=collected.get("videos"),
                health_status=str(collected.get("health_status") or "Live"),
                raw_metrics=collected.get("raw_metrics"),
                timestamp=collected.get("timestamp"),
            )
            return {"ok": True, "snapshot": saved}

        raw_res = warmup_presets.run_warmup_queue(
            target_profiles,
            _collect_one,
            max_concurrent=max_concurrent,
            stop_event=stop_event,
            on_progress=on_progress,
        )
        ok_flag, summary, norm_res = _summarize_batch_result(
            f"Analytics ({platform or 'all'})", raw_res
        )
        return {
            "ok": ok_flag,
            "target_type": target_type,
            "target_id": platform,
            "summary": summary,
            "result": norm_res,
        }

    raise ValueError(f"Unsupported schedule target_type: {target_type!r}")
