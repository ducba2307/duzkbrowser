from __future__ import annotations

import copy
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import suppress
from datetime import datetime, timezone
from typing import Any, Callable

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
