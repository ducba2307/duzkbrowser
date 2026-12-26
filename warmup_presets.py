from __future__ import annotations

import copy
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import suppress
from datetime import datetime, timezone
from pathlib import Path
import re
from typing import Any, Callable
import urllib.parse

from workflow_core import validate_workflow_steps


SOCIAL_TEMPLATES: list[dict[str, Any]] = [
    {
        "id": "youtube_studio",
        "name": "YouTube / Shorts Studio",
        "platform": "YouTube",
        "home_url": "https://studio.youtube.com",
        "group": "YouTube",
        "tags": ["youtube", "content"],
    },
    {
        "id": "tiktok_studio",
        "name": "TikTok Studio & Shop",
        "platform": "TikTok",
        "home_url": "https://www.tiktok.com/tiktokstudio",
        "group": "TikTok",
        "tags": ["tiktok", "affiliate"],
    },
    {
        "id": "facebook_business",
        "name": "Facebook Business & Reels",
        "platform": "Facebook",
        "home_url": "https://business.facebook.com",
        "group": "Facebook",
        "tags": ["facebook", "reels"],
    },
    {
        "id": "shopee_affiliate",
        "name": "Shopee Affiliate Hub",
        "platform": "Shopee",
        "home_url": "https://affiliate.shopee.vn",
        "group": "Affiliate",
        "tags": ["affiliate", "shopee"],
    },
]


CREATOR_BOOKMARKS: list[dict[str, str]] = [
    {"name": "YouTube Studio", "url": "https://studio.youtube.com/"},
    {"name": "TikTok Studio", "url": "https://www.tiktok.com/tiktokstudio"},
    {"name": "TikTok Shop Seller VN", "url": "https://seller-vn.tiktok.com/"},
    {"name": "Facebook Business Suite", "url": "https://business.facebook.com/"},
    {"name": "Facebook Ads Manager", "url": "https://adsmanager.facebook.com/"},
    {"name": "Shopee Affiliate", "url": "https://affiliate.shopee.vn/"},
    {"name": "Canva", "url": "https://www.canva.com/"},
    {"name": "CapCut Web", "url": "https://www.capcut.com/"},
]


_RAW_SOCIAL_PRESETS: list[dict[str, Any]] = [
    {
        "id": "preset-social-facebook-warmup",
        "name": "Facebook Warm-up Tự nhiên",
        "description": "Lướt Newsfeed và Reels tự nhiên trên Facebook với thời gian nghỉ ngẫu nhiên.",
        "platform": "Facebook",
        "builtin": True,
        "created_at": "2026-01-01T00:00:00",
        "steps": [
            {"action": "goto", "url": "https://www.facebook.com/"},
            {"action": "random_wait", "min_seconds": 3, "max_seconds": 6},
            {
                "action": "loop",
                "count": 4,
                "steps": [
                    {"action": "random_scroll", "min_y": 420, "max_y": 880},
                    {"action": "random_wait", "min_seconds": 3, "max_seconds": 7},
                ],
            },
            {"action": "goto", "url": "https://www.facebook.com/reel/"},
            {"action": "random_wait", "min_seconds": 4, "max_seconds": 7},
            {
                "action": "loop",
                "count": 4,
                "steps": [
                    {"action": "press", "key": "ArrowDown"},
                    {"action": "random_wait", "min_seconds": 5, "max_seconds": 12},
                ],
            },
        ],
    },
    {
        "id": "preset-social-facebook-newbie",
        "name": "Facebook Nick mới (An toàn 1-3 ngày)",
        "description": "Nuôi nhẹ nhàng cho nick mới: chỉ cuộn Newsfeed và xem Watch, không nhảy nhiều tab.",
        "platform": "Facebook",
        "builtin": True,
        "created_at": "2026-01-01T00:00:00",
        "steps": [
            {"action": "goto", "url": "https://www.facebook.com/"},
            {"action": "random_wait", "min_seconds": 4, "max_seconds": 8},
            {
                "action": "loop",
                "count": 5,
                "steps": [
                    {"action": "random_scroll", "min_y": 320, "max_y": 680},
                    {"action": "random_wait", "min_seconds": 4, "max_seconds": 10},
                ],
            },
            {"action": "goto", "url": "https://www.facebook.com/watch/"},
            {"action": "random_wait", "min_seconds": 8, "max_seconds": 15},
            {"action": "random_scroll", "min_y": 350, "max_y": 650},
        ],
    },
    {
        "id": "preset-social-facebook-business",
        "name": "Facebook Business & Reels Check",
        "description": "Mở Meta Business Suite kiểm tra trạng thái tài khoản & trang, chụp ảnh lưu vết.",
        "platform": "Facebook",
        "builtin": True,
        "created_at": "2026-01-01T00:00:00",
        "steps": [
            {"action": "goto", "url": "https://business.facebook.com/"},
            {"action": "random_wait", "min_seconds": 4, "max_seconds": 7},
            {"action": "random_scroll", "min_y": 300, "max_y": 600},
            {"action": "random_wait", "min_seconds": 2, "max_seconds": 4},
            {"action": "screenshot", "filename": "fb_business_check.png"},
        ],
    },
    {
        "id": "preset-social-tiktok-warmup",
        "name": "TikTok Warm-up For You",
        "description": "Xem luồng For You trên TikTok, giữ watch-time ngẫu nhiên và chuyển video bằng ArrowDown.",
        "platform": "TikTok",
        "builtin": True,
        "created_at": "2026-01-01T00:00:00",
        "steps": [
            {"action": "goto", "url": "https://www.tiktok.com/foryou"},
            {"action": "random_wait", "min_seconds": 4, "max_seconds": 7},
            {
                "action": "loop",
                "count": 6,
                "steps": [
                    {"action": "press", "key": "ArrowDown"},
                    {"action": "random_wait", "min_seconds": 6, "max_seconds": 14},
                ],
            },
            {"action": "random_scroll", "min_y": 240, "max_y": 480},
            {"action": "random_wait", "min_seconds": 2, "max_seconds": 4},
        ],
    },
    {
        "id": "preset-social-tiktok-explore",
        "name": "TikTok Explore (Nuôi tệp đề xuất)",
        "description": "Lướt mục Khám phá trên TikTok giúp tài khoản nhận diện sở thích tự nhiên.",
        "platform": "TikTok",
        "builtin": True,
        "created_at": "2026-01-01T00:00:00",
        "steps": [
            {"action": "goto", "url": "https://www.tiktok.com/explore"},
            {"action": "random_wait", "min_seconds": 4, "max_seconds": 7},
            {
                "action": "loop",
                "count": 4,
                "steps": [
                    {"action": "random_scroll", "min_y": 450, "max_y": 850},
                    {"action": "random_wait", "min_seconds": 3, "max_seconds": 7},
                ],
            },
        ],
    },
    {
        "id": "preset-social-tiktok-studio-check",
        "name": "TikTok Studio Check",
        "description": "Mở TikTok Studio, cuộn xem bảng điều khiển và chụp ảnh trạng thái kênh.",
        "platform": "TikTok",
        "builtin": True,
        "created_at": "2026-01-01T00:00:00",
        "steps": [
            {"action": "goto", "url": "https://www.tiktok.com/tiktokstudio"},
            {"action": "wait", "seconds": 4},
            {"action": "scroll", "delta_y": 400},
            {"action": "wait", "seconds": 2},
            {"action": "screenshot", "filename": "tiktok_studio_check.png"},
        ],
    },
    {
        "id": "preset-social-youtube-warmup",
        "name": "YouTube Warm-up & Shorts",
        "description": "Cuộn trang chủ YouTube và lướt xem YouTube Shorts với nhịp nghỉ ngẫu nhiên.",
        "platform": "YouTube",
        "builtin": True,
        "created_at": "2026-01-01T00:00:00",
        "steps": [
            {"action": "goto", "url": "https://www.youtube.com/"},
            {"action": "random_wait", "min_seconds": 3, "max_seconds": 6},
            {
                "action": "loop",
                "count": 3,
                "steps": [
                    {"action": "random_scroll", "min_y": 450, "max_y": 850},
                    {"action": "random_wait", "min_seconds": 3, "max_seconds": 6},
                ],
            },
            {"action": "goto", "url": "https://www.youtube.com/shorts"},
            {"action": "random_wait", "min_seconds": 4, "max_seconds": 7},
            {
                "action": "loop",
                "count": 5,
                "steps": [
                    {"action": "press", "key": "ArrowDown"},
                    {"action": "random_wait", "min_seconds": 5, "max_seconds": 13},
                ],
            },
        ],
    },
    {
        "id": "preset-social-youtube-studio-check",
        "name": "YouTube Studio Check",
        "description": "Mở YouTube Studio, cuộn xem bảng điều khiển và chụp ảnh trạng thái kênh.",
        "platform": "YouTube",
        "builtin": True,
        "created_at": "2026-01-01T00:00:00",
        "steps": [
            {"action": "goto", "url": "https://studio.youtube.com"},
            {"action": "wait", "seconds": 4},
            {"action": "scroll", "delta_y": 400},
            {"action": "wait", "seconds": 2},
            {"action": "screenshot", "filename": "youtube_studio_check.png"},
        ],
    },
    {
        "id": "preset-social-google-news-trust",
        "name": "Google Trust & Tin tức VN",
        "description": "Nuôi độ tin cậy cookie Google trước khi login MXH bằng đọc báo & tìm kiếm tự nhiên.",
        "platform": "Google",
        "builtin": True,
        "created_at": "2026-01-01T00:00:00",
        "steps": [
            {"action": "goto", "url": "https://www.google.com/"},
            {"action": "random_wait", "min_seconds": 2, "max_seconds": 4},
            {
                "action": "random_goto",
                "urls": [
                    "https://vnexpress.net/",
                    "https://tuoitre.vn/",
                    "https://thanhnien.vn/",
                    "https://dantri.com.vn/",
                ],
            },
            {"action": "random_wait", "min_seconds": 3, "max_seconds": 6},
            {
                "action": "loop",
                "count": 3,
                "steps": [
                    {"action": "random_scroll", "min_y": 400, "max_y": 800},
                    {"action": "random_wait", "min_seconds": 3, "max_seconds": 6},
                ],
            },
        ],
    },
    {
        "id": "preset-social-multi-cookie-warmup",
        "name": "Nuôi Cookie Đa nền tảng (Profile Chung)",
        "description": "Dành cho hồ sơ 'Khác': đi qua Google, YouTube và trang tin tức để tạo lịch sử tự nhiên.",
        "platform": "Khác",
        "builtin": True,
        "created_at": "2026-01-01T00:00:00",
        "steps": [
            {"action": "goto", "url": "https://www.google.com/"},
            {"action": "random_wait", "min_seconds": 2, "max_seconds": 5},
            {
                "action": "random_goto",
                "urls": [
                    "https://vnexpress.net/",
                    "https://www.youtube.com/",
                    "https://www.wikipedia.org/",
                ],
            },
            {"action": "random_wait", "min_seconds": 3, "max_seconds": 6},
            {"action": "random_scroll", "min_y": 400, "max_y": 800},
            {"action": "goto", "url": "https://www.youtube.com/shorts"},
            {"action": "random_wait", "min_seconds": 4, "max_seconds": 8},
            {"action": "press", "key": "ArrowDown"},
            {"action": "random_wait", "min_seconds": 4, "max_seconds": 9},
        ],
    },
    {
        "id": "preset-social-shopee-affiliate",
        "name": "Shopee Affiliate & Check IP",
        "description": "Mở Shopee Affiliate kiểm tra chiến dịch kết hợp kiểm tra độ tin cậy trình duyệt IPHey.",
        "platform": "Shopee",
        "builtin": True,
        "created_at": "2026-01-01T00:00:00",
        "steps": [
            {"action": "goto", "url": "https://affiliate.shopee.vn/"},
            {"action": "random_wait", "min_seconds": 3, "max_seconds": 6},
            {"action": "random_scroll", "min_y": 350, "max_y": 700},
            {"action": "goto", "url": "https://iphey.com/"},
            {"action": "wait", "seconds": 5},
            {"action": "screenshot", "filename": "affiliate_iphey_check.png"},
        ],
    },
    {
        "id": "preset-social-instagram-threads",
        "name": "Instagram & Threads Warm-up",
        "description": "Lướt bảng tin Instagram và Threads nhẹ nhàng với độ trễ ngẫu nhiên.",
        "platform": "Facebook",
        "builtin": True,
        "created_at": "2026-01-01T00:00:00",
        "steps": [
            {"action": "goto", "url": "https://www.instagram.com/"},
            {"action": "random_wait", "min_seconds": 4, "max_seconds": 7},
            {
                "action": "loop",
                "count": 3,
                "steps": [
                    {"action": "random_scroll", "min_y": 400, "max_y": 750},
                    {"action": "random_wait", "min_seconds": 3, "max_seconds": 7},
                ],
            },
            {"action": "goto", "url": "https://www.threads.net/"},
            {"action": "random_wait", "min_seconds": 4, "max_seconds": 7},
            {"action": "random_scroll", "min_y": 400, "max_y": 750},
        ],
    },
]


_PLATFORM_DEFAULT_PRESET_ID: dict[str, str] = {
    "facebook": "preset-social-facebook-warmup",
    "tiktok": "preset-social-tiktok-warmup",
    "youtube": "preset-social-youtube-warmup",
    "google": "preset-social-google-news-trust",
    "shopee": "preset-social-shopee-affiliate",
    "khác": "preset-social-multi-cookie-warmup",
}


def pick_preset_for_profile(
    profile: dict[str, Any],
    presets: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Select the best-matching warm-up preset for a profile based on its platform."""
    pool = presets if presets is not None else social_warmup_presets()
    platform_cf = str(profile.get("platform") or "").strip().casefold()
    target_id = _PLATFORM_DEFAULT_PRESET_ID.get(platform_cf)
    if target_id:
        for item in pool:
            if item.get("id") == target_id:
                return copy.deepcopy(item)
    for item in pool:
        if str(item.get("platform") or "").strip().casefold() == platform_cf:
            return copy.deepcopy(item)
    return copy.deepcopy(pool[0])


def social_warmup_presets() -> list[dict[str, Any]]:
    """Return validated built-in social warm-up and studio check workflow presets."""
    presets = copy.deepcopy(_RAW_SOCIAL_PRESETS)
    for preset in presets:
        preset["steps"] = validate_workflow_steps(preset["steps"])
    return presets


def _parse_warmed_sort_key(value: Any, index: int) -> tuple[int, float, str, int]:
    """Return a deterministic sort key putting never-warmed and oldest timestamps first."""
    raw = str(value or "").strip()
    if not raw:
        return (0, 0.0, "", index)

    iso_candidate = raw[:-1] + "+00:00" if raw.endswith(("Z", "z")) else raw
    try:
        dt = datetime.fromisoformat(iso_candidate)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        else:
            dt = dt.astimezone(timezone.utc)
        return (1, dt.timestamp(), raw, index)
    except ValueError:
        return (2, 0.0, raw, index)


def build_warmup_queue(
    profiles: list[dict[str, Any]],
    *,
    platform_filter: str = "",
    status_filter: str = "",
    exclude_statuses: tuple[str, ...] = ("Checkpoint", "Die"),
) -> list[dict[str, Any]]:
    """Filter and prioritize profiles for warm-up (never-warmed / oldest first)."""
    if not profiles:
        return []

    excluded = {
        str(item).strip().casefold()
        for item in (exclude_statuses or ())
        if str(item).strip()
    }
    platform_target = str(platform_filter or "").strip().casefold()
    status_target = str(status_filter or "").strip().casefold()

    ranked: list[tuple[tuple[int, float, str, int], dict[str, Any]]] = []
    for idx, profile in enumerate(profiles):
        if not isinstance(profile, dict):
            continue

        acc_status = str(profile.get("account_status") or "").strip()
        acc_status_cf = acc_status.casefold()
        if acc_status_cf and acc_status_cf in excluded:
            continue

        if platform_target:
            prof_platform = str(profile.get("platform") or "").strip().casefold()
            if prof_platform != platform_target:
                continue

        if status_target and acc_status_cf != status_target:
            continue

        sort_key = _parse_warmed_sort_key(profile.get("last_warmed_at"), idx)
        ranked.append((sort_key, profile))

    ranked.sort(key=lambda item: item[0])
    return [profile for _, profile in ranked]


def _normalize_runner_outcome(
    index: int,
    profile: dict[str, Any],
    raw_result: Any,
) -> dict[str, Any]:
    base: dict[str, Any] = {
        "index": index,
        "profile_id": str(profile.get("id") or ""),
        "profile_name": str(profile.get("name") or ""),
    }

    if isinstance(raw_result, dict):
        if raw_result.get("skipped"):
            return {
                **base,
                "status": "skipped",
                "ok": False,
                "skipped": True,
                "error": str(raw_result.get("error") or ""),
                "result": raw_result,
            }
        if "ok" in raw_result:
            succeeded = bool(raw_result["ok"])
            return {
                **base,
                "status": "ok" if succeeded else "failed",
                "ok": succeeded,
                "skipped": False,
                "error": "" if succeeded else str(raw_result.get("error") or ""),
                "result": raw_result,
            }
        return {
            **base,
            "status": "ok",
            "ok": True,
            "skipped": False,
            "error": "",
            "result": raw_result,
        }

    if isinstance(raw_result, bool):
        return {
            **base,
            "status": "ok" if raw_result else "failed",
            "ok": raw_result,
            "skipped": False,
            "error": "" if raw_result else "Runner returned False",
            "result": raw_result,
        }

    return {
        **base,
        "status": "ok",
        "ok": True,
        "skipped": False,
        "error": "",
        "result": raw_result,
    }


def run_warmup_queue(
    profiles: list[dict[str, Any]],
    runner_fn: Callable[[dict[str, Any]], Any],
    *,
    max_concurrent: int = 2,
    stop_event: Any = None,
    on_progress: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    """Execute runner_fn(profile) across queued profiles with bounded concurrency."""
    if not callable(runner_fn):
        raise TypeError("runner_fn must be callable")

    queue = [p for p in profiles if isinstance(p, dict)]
    total = len(queue)
    if total == 0:
        return {
            "ok": 0,
            "failed": 0,
            "skipped": 0,
            "total": 0,
            "stopped": bool(stop_event is not None and stop_event.is_set()),
            "results": [],
        }

    concurrency = max(1, min(int(max_concurrent), total))
    ordered_results: list[dict[str, Any] | None] = [None] * total
    ok_count = 0
    failed_count = 0
    skipped_count = 0

    def _run_one(idx: int, profile: dict[str, Any]) -> tuple[int, dict[str, Any], dict[str, Any]]:
        if stop_event is not None and stop_event.is_set():
            return (
                idx,
                profile,
                {
                    "index": idx,
                    "profile_id": str(profile.get("id") or ""),
                    "profile_name": str(profile.get("name") or ""),
                    "status": "skipped",
                    "ok": False,
                    "skipped": True,
                    "error": "Stopped before start",
                    "result": None,
                },
            )
        try:
            raw = runner_fn(profile)
            entry = _normalize_runner_outcome(idx, profile, raw)
        except Exception as exc:
            entry = {
                "index": idx,
                "profile_id": str(profile.get("id") or ""),
                "profile_name": str(profile.get("name") or ""),
                "status": "failed",
                "ok": False,
                "skipped": False,
                "error": str(exc),
                "result": None,
            }
        return idx, profile, entry

    with ThreadPoolExecutor(max_workers=concurrency) as pool:
        futures = [pool.submit(_run_one, idx, prof) for idx, prof in enumerate(queue)]
        for fut in as_completed(futures):
            idx, profile, entry = fut.result()
            ordered_results[idx] = entry
            if entry["status"] == "ok":
                ok_count += 1
            elif entry["status"] == "skipped":
                skipped_count += 1
            else:
                failed_count += 1

            if on_progress is not None:
                with suppress(Exception):
                    on_progress(
                        {
                            "completed": ok_count + failed_count + skipped_count,
                            "total": total,
                            "ok": ok_count,
                            "failed": failed_count,
                            "skipped": skipped_count,
                            "profile": profile,
                            "item": entry,
                        }
                    )

    return {
        "ok": ok_count,
        "failed": failed_count,
        "skipped": skipped_count,
        "total": total,
        "stopped": bool(stop_event is not None and stop_event.is_set()),
        "results": [r for r in ordered_results if r is not None],
    }


_RAW_COOKIE_ROBOT_PRESETS: list[dict[str, Any]] = [
    {
        "id": "preset-cookie-robot-vn",
        "name": "Cookie Robot VN (Pre-Login)",
        "description": "Nuôi cookie tự nhiên trên các trang tin tức & TMĐT Việt Nam (VnExpress, TuoiTre, Wikipedia, Tiki) trước khi đăng nhập tài khoản.",
        "platform": "VN",
        "builtin": True,
        "created_at": "2026-12-25T00:00:00",
        "steps": [
            {"action": "goto", "url": "https://vnexpress.net"},
            {"action": "wait_for_network_idle", "timeout_ms": 8000, "idle_ms": 400},
            {"action": "random_scroll", "min_y": 300, "max_y": 900},
            {"action": "random_wait", "min_seconds": 1.5, "max_seconds": 3.5},
            {"action": "goto", "url": "https://tuoitre.vn"},
            {"action": "wait_for_network_idle", "timeout_ms": 8000, "idle_ms": 400},
            {"action": "random_scroll", "min_y": 300, "max_y": 800},
            {"action": "random_wait", "min_seconds": 1.5, "max_seconds": 3.0},
            {"action": "goto", "url": "https://vi.wikipedia.org/wiki/Trang_Ch%C3%ADnh"},
            {"action": "random_scroll", "min_y": 250, "max_y": 650},
            {"action": "goto", "url": "https://tiki.vn"},
            {"action": "random_wait", "min_seconds": 2.0, "max_seconds": 4.0},
        ],
    },
    {
        "id": "preset-cookie-robot-global",
        "name": "Cookie Robot Global (Pre-Login)",
        "description": "Nuôi cookie quốc tế tự nhiên (Wikipedia EN, BBC, Reddit) kèm tự động bấm đồng ý cookie banner trước khi đăng nhập.",
        "platform": "Global",
        "builtin": True,
        "created_at": "2026-12-25T00:00:00",
        "steps": [
            {"action": "goto", "url": "https://en.wikipedia.org/wiki/Main_Page"},
            {"action": "wait_for_network_idle", "timeout_ms": 8000, "idle_ms": 400},
            {"action": "random_scroll", "min_y": 300, "max_y": 800},
            {"action": "goto", "url": "https://www.bbc.com"},
            {"action": "random_wait", "min_seconds": 1.5, "max_seconds": 3.0},
            {
                "action": "if_exists",
                "selector": "button:has-text('Accept'), button:has-text('I agree'), button[id*='accept' i]",
                "steps": [
                    {
                        "action": "click_human",
                        "selector": "button:has-text('Accept'), button:has-text('I agree'), button[id*='accept' i]",
                    }
                ],
            },
            {"action": "random_scroll", "min_y": 400, "max_y": 900},
            {"action": "goto", "url": "https://www.reddit.com"},
            {"action": "random_wait", "min_seconds": 1.5, "max_seconds": 3.5},
        ],
    },
    {
        "id": "preset-cookie-robot-shopee-creator",
        "name": "Cookie Robot Shopee & Creator Trust",
        "description": "Gói tạo độ tin cậy cookie cho hồ sơ Affiliate / Creator (Google News, VnExpress, Shopee, YouTube).",
        "platform": "Shopee",
        "builtin": True,
        "created_at": "2026-12-25T00:00:00",
        "steps": [
            {"action": "goto", "url": "https://www.google.com/"},
            {"action": "random_wait", "min_seconds": 1.2, "max_seconds": 2.5},
            {"action": "goto", "url": "https://vnexpress.net/"},
            {"action": "wait_for_network_idle", "timeout_ms": 8000, "idle_ms": 400},
            {"action": "random_scroll", "min_y": 300, "max_y": 750},
            {"action": "goto", "url": "https://shopee.vn/"},
            {"action": "wait_for_network_idle", "timeout_ms": 8000, "idle_ms": 400},
            {"action": "random_scroll", "min_y": 320, "max_y": 820},
            {"action": "goto", "url": "https://www.youtube.com/"},
            {"action": "random_wait", "min_seconds": 1.5, "max_seconds": 3.0},
        ],
    },
]


def cookie_robot_presets() -> list[dict[str, Any]]:
    """Return validated Cookie Robot trust packs (VN, Global, Shopee-Creator)."""
    presets = copy.deepcopy(_RAW_COOKIE_ROBOT_PRESETS)
    for preset in presets:
        preset["steps"] = validate_workflow_steps(preset["steps"])
    return presets


def _normalize_cookie_robot_urls(custom_urls: list[str] | str) -> list[str]:
    if isinstance(custom_urls, str):
        raw_items = re.split(r"[\r\n,]+", custom_urls)
    elif isinstance(custom_urls, (list, tuple)):
        raw_items = [str(item or "") for item in custom_urls]
    else:
        raise ValueError("custom_urls must be a list of URLs or string")

    cleaned: list[str] = []
    for raw in raw_items:
        item = raw.strip()
        if not item:
            continue
        parsed = urllib.parse.urlparse(item)
        if parsed.scheme:
            if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc:
                raise ValueError(f"Unsupported or invalid Cookie Robot URL: {item!r}")
            cleaned.append(item)
        else:
            candidate = f"https://{item}"
            parsed2 = urllib.parse.urlparse(candidate)
            if not parsed2.netloc:
                raise ValueError(f"Invalid Cookie Robot URL: {item!r}")
            cleaned.append(candidate)
    if not cleaned:
        raise ValueError("custom_urls must contain at least one valid URL")
    return cleaned


def _build_custom_cookie_robot_steps(urls: list[str]) -> list[dict[str, Any]]:
    steps: list[dict[str, Any]] = []
    for url in urls:
        steps.extend(
            [
                {"action": "goto", "url": url},
                {"action": "wait_for_network_idle", "timeout_ms": 8000, "idle_ms": 400},
                {"action": "random_scroll", "min_y": 280, "max_y": 820},
                {"action": "random_wait", "min_seconds": 1.2, "max_seconds": 3.0},
            ]
        )
    return validate_workflow_steps(steps)


def run_cookie_robot_batch(
    profiles: list[dict[str, Any]],
    *,
    proxy_store: Any = None,
    preset_id: str = "",
    custom_urls: list[str] | str | None = None,
    max_concurrent: int = 2,
    headless: bool = True,
    stop_event: Any = None,
    on_progress: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    """Run Cookie Robot trust-building browsing batch across profiles with ProfileLock and bounded concurrency."""
    import duzk_engine
    import manager_core as core
    import workflow_core

    has_custom_urls = custom_urls is not None and (
        bool(custom_urls.strip()) if isinstance(custom_urls, str) else True
    )
    if has_custom_urls:
        urls = _normalize_cookie_robot_urls(custom_urls)  # type: ignore[arg-type]
        chosen_id = "custom-cookie-robot"
        chosen_name = f"Custom Cookie Robot ({len(urls)} URLs)"
        steps = _build_custom_cookie_robot_steps(urls)
    else:
        presets = cookie_robot_presets()
        pid_clean = str(preset_id or "").strip()
        if not pid_clean:
            chosen = presets[0]
        else:
            chosen = next(
                (p for p in presets if p.get("id") == pid_clean or str(p.get("name") or "").casefold() == pid_clean.casefold()),
                None,
            )
            if chosen is None:
                chosen = next(
                    (p for p in workflow_core.builtin_presets() if p.get("id") == pid_clean),
                    None,
                )
            if chosen is None:
                raise ValueError(f"Unknown Cookie Robot preset: {preset_id!r}")
        chosen_id = str(chosen["id"])
        chosen_name = str(chosen["name"])
        steps = validate_workflow_steps(chosen["steps"])

    queue = [p for p in profiles if isinstance(p, dict)]
    if not queue:
        return {
            "ok": 0,
            "failed": 0,
            "skipped": 0,
            "total": 0,
            "stopped": bool(stop_event is not None and stop_event.is_set()),
            "preset_id": chosen_id,
            "preset_name": chosen_name,
            "results": [],
        }

    def _run_profile(profile: dict[str, Any]) -> dict[str, Any]:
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

            if profile.get("bookmarks"):
                with suppress(Exception):
                    core.sync_profile_bookmarks(folder, profile.get("bookmarks"))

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
            )
            pages = getattr(context, "pages", None) or []
            page = pages[0] if pages else context.new_page()
            wf_vars = {
                "profile_name": str(profile.get("name") or pid),
                "account_username": str(profile.get("account_username") or ""),
            }
            wf_res = workflow_core.execute_playwright_workflow(
                page,
                copy.deepcopy(steps),
                stop_event=stop_event,
                variables=wf_vars,
            )
            cookies_count: int | None = None
            if hasattr(context, "cookies"):
                with suppress(Exception):
                    cookies_count = len(context.cookies())

            return {
                "ok": bool(wf_res.get("ok")),
                "stopped": bool(wf_res.get("stopped")),
                "preset_id": chosen_id,
                "preset_name": chosen_name,
                "completed": int(wf_res.get("completed") or 0),
                "total": int(wf_res.get("total") or len(steps)),
                "cookies_count": cookies_count,
                "error": str(wf_res.get("error") or ""),
                "workflow_result": wf_res,
            }
        finally:
            if context is not None:
                with suppress(Exception):
                    context.close()
            with suppress(Exception):
                lock.release()

    summary = run_warmup_queue(
        queue,
        _run_profile,
        max_concurrent=max_concurrent,
        stop_event=stop_event,
        on_progress=on_progress,
    )
    summary["preset_id"] = chosen_id
    summary["preset_name"] = chosen_name
    return summary
