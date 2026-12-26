"""Channel Analytics & KPI Engine for CloakBrowserApp.

Zero-Tkinter core module for collecting, storing, summarizing, and exporting
channel KPI metrics across Facebook, TikTok Studio, and YouTube Studio.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
import csv
from datetime import datetime
import json
import math
import os
from pathlib import Path
import re
import tempfile
import threading
import uuid
from typing import Any, Callable

import creator_ops
import manager_core as core
from xlsx_lite import write_table as write_xlsx_table


# ---------------------------------------------------------------------------
# 1. Metric Number Parsing (EN + VN suffixes, comma/dot formatting)
# ---------------------------------------------------------------------------

_SUFFIX_MULTIPLIERS: dict[str, int] = {
    "k": 1_000,
    "thousand": 1_000,
    "n": 1_000,
    "nghìn": 1_000,
    "nghin": 1_000,
    "ngàn": 1_000,
    "ngan": 1_000,
    "m": 1_000_000,
    "mn": 1_000_000,
    "million": 1_000_000,
    "tr": 1_000_000,
    "triệu": 1_000_000,
    "trieu": 1_000_000,
    "b": 1_000_000_000,
    "bn": 1_000_000_000,
    "billion": 1_000_000_000,
    "tỷ": 1_000_000_000,
    "tỉ": 1_000_000_000,
    "ty": 1_000_000_000,
    "ti": 1_000_000_000,
}

_SUFFIX_ALT = (
    r"triệu|trieu|nghìn|nghin|ngàn|ngan|billion|million|thousand"
    r"|tỷ|tỉ|ty|ti|tr\.?|bn|mn|k|m|b|n\.?"
)

_PARSE_METRIC_RE = re.compile(
    rf"^(?P<sign>[+-])?(?P<num>\d+(?:[., ]\d+)*)(?:[ \t]*(?P<suf>{_SUFFIX_ALT}))?$",
    re.IGNORECASE,
)

_THOUSANDS_GROUP_COMMA_RE = re.compile(r"^\d{1,3}(?:,\d{3})+$")
_THOUSANDS_GROUP_DOT_RE = re.compile(r"^\d{1,3}(?:\.\d{3})+$")
_THOUSANDS_GROUP_SPACE_RE = re.compile(r"^\d{1,3}(?: \d{3})+$")


def parse_metric_number(raw: Any) -> int | None:
    """Parse integers, formatted numbers, and EN/VN abbreviated metrics to int.

    Supports integers, floats, comma/dot/space grouped numbers (e.g. ``1,234``,
    ``1.234.567``), English suffixes (``1.2K``, ``3.5M``, ``1B``), and
    Vietnamese suffixes (``1,2 N``, ``1,2 nghìn``, ``1,5 Tr``, ``1,5 triệu``,
    ``2,3 tỷ``). Returns ``None`` on unparseable input.
    """
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, int):
        return raw
    if isinstance(raw, float):
        if math.isnan(raw) or math.isinf(raw):
            return None
        return int(round(raw))

    text = str(raw).replace("\u00a0", " ").replace("\u202f", " ").strip()
    if not text:
        return None
    # Collapse repeated internal spaces
    text = re.sub(r"[ \t]+", " ", text)

    match = _PARSE_METRIC_RE.match(text)
    if not match:
        return None

    sign = -1 if match.group("sign") == "-" else 1
    num_str = match.group("num")
    suf_raw = (match.group("suf") or "").strip().rstrip(".").lower()
    multiplier = _SUFFIX_MULTIPLIERS.get(suf_raw, 1) if suf_raw else 1

    # Normalize space-grouped thousands like "1 234 567"
    if " " in num_str:
        if _THOUSANDS_GROUP_SPACE_RE.match(num_str):
            num_str = num_str.replace(" ", "")
        else:
            return None

    has_comma = "," in num_str
    has_dot = "." in num_str

    if has_comma and has_dot:
        # Whichever separator appears last is the decimal separator.
        if num_str.rfind(",") > num_str.rfind("."):
            normalized = num_str.replace(".", "").replace(",", ".")
        else:
            normalized = num_str.replace(",", "")
    elif has_comma:
        if multiplier > 1:
            if num_str.count(",") == 1:
                normalized = num_str.replace(",", ".")
            else:
                normalized = num_str.replace(",", "")
        elif _THOUSANDS_GROUP_COMMA_RE.match(num_str):
            normalized = num_str.replace(",", "")
        elif num_str.count(",") == 1:
            normalized = num_str.replace(",", ".")
        else:
            return None
    elif has_dot:
        if multiplier > 1:
            if num_str.count(".") == 1:
                normalized = num_str
            else:
                normalized = num_str.replace(".", "")
        elif _THOUSANDS_GROUP_DOT_RE.match(num_str):
            normalized = num_str.replace(".", "")
        elif num_str.count(".") == 1:
            normalized = num_str
        else:
            return None
    else:
        normalized = num_str

    try:
        value = float(normalized) * multiplier
    except ValueError:
        return None

    if math.isnan(value) or math.isinf(value):
        return None
    return sign * int(round(value))


# ---------------------------------------------------------------------------
# 2. Platform Normalization & Heuristic Text Extractor
# ---------------------------------------------------------------------------

CHANNEL_STUDIO_URLS: dict[str, str] = {
    "TikTok": "https://www.tiktok.com/tiktokstudio",
    "YouTube": "https://studio.youtube.com/",
    "Facebook": "https://www.facebook.com/",
}


def normalize_platform_name(platform: str) -> str:
    low = str(platform or "").strip().lower()
    if not low:
        return ""
    if "tiktok" in low:
        return "TikTok"
    if "youtube" in low or low == "yt":
        return "YouTube"
    if "facebook" in low or low == "fb":
        return "Facebook"
    return str(platform).strip()


_INLINE_NUM_PATTERN = (
    r"(?P<val>"
    r"[+-]?(?:\d{1,3}(?:[.,]\d{3})+|\d+(?:[.,]\d+)?)"
    rf"(?:[ \t]*(?:{_SUFFIX_ALT}))?"
    r")(?![A-Za-zÀ-ỹ0-9])"
)

_STANDALONE_NUM_RE = re.compile(rf"^\s*{_INLINE_NUM_PATTERN}\s*$", re.IGNORECASE)

_PLATFORM_METRIC_LABELS: dict[str, dict[str, tuple[str, ...]]] = {
    "TikTok": {
        "followers": (
            "total followers",
            "followers",
            "tổng số người theo dõi",
            "người theo dõi",
            "follower",
        ),
        "views": (
            "video views",
            "lượt xem video",
            "total views",
            "views",
            "lượt xem",
            "profile views",
            "lượt xem hồ sơ",
        ),
        "likes": (
            "total likes",
            "likes",
            "lượt thích",
            "thích",
        ),
        "videos": (
            "total videos",
            "videos",
            "posts",
            "video",
            "bài đăng",
        ),
    },
    "YouTube": {
        "followers": (
            "current subscribers",
            "số người đăng ký hiện tại",
            "subscribers",
            "subscriber",
            "người đăng ký",
        ),
        "views": (
            "total views",
            "channel views",
            "views",
            "lượt xem",
        ),
        "likes": (
            "total likes",
            "likes",
            "lượt thích",
        ),
        "videos": (
            "total videos",
            "videos",
            "uploads",
            "video đã tải lên",
            "video",
        ),
    },
    "Facebook": {
        "followers": (
            "followers",
            "follower",
            "người theo dõi",
            "lượt theo dõi",
        ),
        "views": (
            "video views",
            "lượt xem video",
            "views",
            "lượt xem",
            "post reach",
            "reach",
            "người tiếp cận",
            "lượt tiếp cận",
        ),
        "likes": (
            "page likes",
            "likes",
            "lượt thích trang",
            "lượt thích",
            "thích",
        ),
        "videos": (
            "videos",
            "reels",
            "posts",
            "video",
            "thước phim",
            "bài viết",
        ),
    },
}

_GENERIC_METRIC_LABELS: dict[str, tuple[str, ...]] = {
    "followers": ("current subscribers", "subscribers", "followers", "người đăng ký", "người theo dõi"),
    "views": ("video views", "lượt xem video", "views", "lượt xem", "reach", "lượt tiếp cận"),
    "likes": ("likes", "lượt thích"),
    "videos": ("videos", "posts", "reels", "video", "bài đăng", "bài viết"),
}


def _strip_parentheticals(line: str) -> str:
    return re.sub(r"\([^)]*\)", " ", line)


def _extract_single_metric(lines: list[str], labels: tuple[str, ...]) -> int | None:
    """Try each label in priority order using label-first, value-first, and multiline rules."""
    for label in labels:
        escaped = re.escape(label)
        # 1) Same-line label before value: "Followers: 1.2K", "Views (28 days): 45.6K"
        label_first_re = re.compile(
            rf"(?<![A-Za-zÀ-ỹ0-9]){escaped}(?![A-Za-zÀ-ỹ0-9])"
            rf"(?:[ \t]*\([^)]*\))?"
            rf"[ \t]*[:\-–—=|]?[ \t]*{_INLINE_NUM_PATTERN}",
            re.IGNORECASE,
        )
        # 2) Same-line value before label: "12,5 N người theo dõi", "1.2K followers"
        value_first_re = re.compile(
            rf"(?<![A-Za-zÀ-ỹ0-9]){_INLINE_NUM_PATTERN}[ \t]+"
            rf"{escaped}(?![A-Za-zÀ-ỹ0-9])",
            re.IGNORECASE,
        )
        # 3) Label-only line followed by standalone numeric value on the next line
        label_line_re = re.compile(
            rf"^\s*{escaped}(?:\s*\([^)]*\))?\s*[:\-–—]?\s*$",
            re.IGNORECASE,
        )

        # Pass A: exact multiline label header -> next non-empty line is a metric number
        for idx, line in enumerate(lines):
            cleaned = _strip_parentheticals(line).strip()
            if label_line_re.match(line) or label_line_re.match(cleaned):
                for look_ahead in range(idx + 1, min(idx + 3, len(lines))):
                    candidate = lines[look_ahead].strip()
                    if not candidate:
                        continue
                    m_num = _STANDALONE_NUM_RE.match(candidate)
                    if m_num:
                        parsed = parse_metric_number(m_num.group("val"))
                        if parsed is not None:
                            return parsed
                    break

        # Pass B: same-line label before value
        for line in lines:
            m = label_first_re.search(line)
            if m:
                parsed = parse_metric_number(m.group("val"))
                if parsed is not None:
                    return parsed

        # Pass C: same-line value before label
        for line in lines:
            m = value_first_re.search(line)
            if m:
                parsed = parse_metric_number(m.group("val"))
                if parsed is not None:
                    return parsed

    return None


def extract_metrics_from_text(platform: str, text: str, url: str = "") -> dict[str, int | None]:
    """Heuristically extract channel KPIs from TikTok Studio, YouTube Studio, or Facebook text.

    Returns ``{"followers": int|None, "views": int|None, "likes": int|None, "videos": int|None}``.
    """
    canonical = normalize_platform_name(platform)
    if not canonical and url:
        canonical = normalize_platform_name(url)

    label_map = _PLATFORM_METRIC_LABELS.get(canonical, _GENERIC_METRIC_LABELS)
    raw_text = str(text or "").replace("\u00a0", " ").replace("\u202f", " ")
    lines = [line.strip() for line in raw_text.splitlines() if line.strip()]
    if not lines:
        return {"followers": None, "views": None, "likes": None, "videos": None}

    return {
        "followers": _extract_single_metric(lines, label_map["followers"]),
        "views": _extract_single_metric(lines, label_map["views"]),
        "likes": _extract_single_metric(lines, label_map["likes"]),
        "videos": _extract_single_metric(lines, label_map["videos"]),
    }


# ---------------------------------------------------------------------------
# 3. Atomic Channel Metrics Store
# ---------------------------------------------------------------------------

def _atomic_write_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".metrics_", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
        os.replace(tmp_name, path)
    except Exception:
        with suppress(OSError):
            os.unlink(tmp_name)
        raise


def _coerce_optional_metric(value: Any) -> int | None:
    if value is None:
        return None
    return parse_metric_number(value)


def _compute_delta(latest: int | None, previous: int | None) -> int | None:
    if latest is None or previous is None:
        return None
    return latest - previous


class ChannelMetricsStore:
    """Thread-safe, atomic JSON store for channel KPI snapshots."""

    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(path) if path else (core.DATA_ROOT / "channel_metrics.json")
        self._lock = threading.RLock()
        self.snapshots: list[dict[str, Any]] = []
        self.load()

    def load(self) -> list[dict[str, Any]]:
        with self._lock:
            if not self.path.exists():
                self.snapshots = []
                return []
            try:
                raw = json.loads(self.path.read_text(encoding="utf-8"))
                items = raw.get("snapshots", []) if isinstance(raw, dict) else []
                self.snapshots = [dict(item) for item in items if isinstance(item, dict)]
            except Exception:
                self.snapshots = []
            return list(self.snapshots)

    def save(self) -> None:
        with self._lock:
            _atomic_write_json(self.path, {"version": 1, "snapshots": self.snapshots})

    def record_snapshot(
        self,
        *,
        profile_id: str,
        profile_name: str,
        platform: str,
        url: str = "",
        followers: int | str | None = None,
        views: int | str | None = None,
        likes: int | str | None = None,
        videos: int | str | None = None,
        health_status: str = "Live",
        raw_metrics: dict[str, Any] | None = None,
        timestamp: str | None = None,
    ) -> dict[str, Any]:
        ts = str(timestamp).strip() if timestamp else datetime.now().isoformat(timespec="seconds")
        record: dict[str, Any] = {
            "id": str(uuid.uuid4()),
            "timestamp": ts,
            "profile_id": str(profile_id or "").strip(),
            "profile_name": str(profile_name or "").strip(),
            "platform": str(platform or "").strip(),
            "url": str(url or "").strip(),
            "followers": _coerce_optional_metric(followers),
            "views": _coerce_optional_metric(views),
            "likes": _coerce_optional_metric(likes),
            "videos": _coerce_optional_metric(videos),
            "health_status": str(health_status or "Live").strip(),
            "raw_metrics": dict(raw_metrics) if isinstance(raw_metrics, dict) else {},
        }
        with self._lock:
            self.snapshots.append(record)
            self.save()
        return dict(record)

    def list_snapshots(
        self,
        *,
        profile_id: str = "",
        platform: str = "",
        limit: int = 500,
    ) -> list[dict[str, Any]]:
        pid_filter = str(profile_id or "").strip()
        plat_filter = normalize_platform_name(platform).lower() if str(platform or "").strip() else ""
        with self._lock:
            indexed = list(enumerate(self.snapshots))
        filtered: list[tuple[int, dict[str, Any]]] = []
        for idx, snap in indexed:
            if pid_filter and str(snap.get("profile_id") or "") != pid_filter:
                continue
            if plat_filter:
                snap_plat = normalize_platform_name(str(snap.get("platform") or "")).lower()
                if snap_plat != plat_filter and str(snap.get("platform") or "").strip().lower() != plat_filter:
                    continue
            filtered.append((idx, snap))

        filtered.sort(key=lambda pair: (str(pair[1].get("timestamp") or ""), pair[0]), reverse=True)
        max_items = max(0, int(limit))
        return [dict(snap) for _, snap in filtered[:max_items]]

    def summarize_channels(self) -> list[dict[str, Any]]:
        """Return latest snapshot per (profile_id, platform) with deltas vs previous snapshot."""
        with self._lock:
            indexed = list(enumerate(self.snapshots))

        groups: dict[tuple[str, str], list[tuple[int, dict[str, Any]]]] = {}
        for idx, snap in indexed:
            pid = str(snap.get("profile_id") or "")
            plat_key = normalize_platform_name(str(snap.get("platform") or "")).lower()
            groups.setdefault((pid, plat_key), []).append((idx, snap))

        summaries: list[tuple[str, int, dict[str, Any]]] = []
        for items in groups.values():
            items.sort(key=lambda pair: (str(pair[1].get("timestamp") or ""), pair[0]))
            latest_idx, latest = items[-1]
            prev = items[-2][1] if len(items) >= 2 else None

            summary = dict(latest)
            summary["delta_followers"] = _compute_delta(
                latest.get("followers"),
                prev.get("followers") if prev else None,
            )
            summary["delta_views"] = _compute_delta(
                latest.get("views"),
                prev.get("views") if prev else None,
            )
            summary["delta_likes"] = _compute_delta(
                latest.get("likes"),
                prev.get("likes") if prev else None,
            )
            summary["snapshot_count"] = len(items)
            summary["previous_timestamp"] = str(prev.get("timestamp") or "") if prev else ""
            summaries.append((str(latest.get("timestamp") or ""), latest_idx, summary))

        summaries.sort(key=lambda item: (item[0], item[1]), reverse=True)
        return [item[2] for item in summaries]

    def export_report(
        self,
        output_path: str | Path,
        *,
        platform: str = "",
        include_history: bool = False,
    ) -> dict[str, Any]:
        """Export channel analytics summary (or snapshot history) to CSV or XLSX."""
        target = Path(output_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        plat_filter = normalize_platform_name(platform).lower() if str(platform or "").strip() else ""

        if include_history:
            rows = self.list_snapshots(platform=platform, limit=50000)
            headers = [
                "timestamp",
                "profile_id",
                "profile_name",
                "platform",
                "health_status",
                "followers",
                "views",
                "likes",
                "videos",
                "url",
            ]
        else:
            rows = self.summarize_channels()
            if plat_filter:
                rows = [
                    r
                    for r in rows
                    if normalize_platform_name(str(r.get("platform") or "")).lower() == plat_filter
                    or str(r.get("platform") or "").strip().lower() == plat_filter
                ]
            headers = [
                "timestamp",
                "profile_id",
                "profile_name",
                "platform",
                "health_status",
                "followers",
                "delta_followers",
                "views",
                "delta_views",
                "likes",
                "delta_likes",
                "videos",
                "url",
            ]

        table_rows = [
            ["" if r.get(h) is None else str(r.get(h)) for h in headers]
            for r in rows
        ]

        if target.suffix.lower() == ".xlsx":
            write_xlsx_table(target, headers, table_rows, sheet_name="ChannelAnalytics")
        else:
            with target.open("w", encoding="utf-8-sig", newline="") as fh:
                writer = csv.writer(fh)
                writer.writerow(headers)
                writer.writerows(table_rows)

        return {"ok": True, "path": str(target), "rows": len(table_rows)}


# ---------------------------------------------------------------------------
# 4. Playwright CDP Channel Metrics Collector
# ---------------------------------------------------------------------------

_MAX_CAPTURED_RESPONSES = 40
_MAX_CAPTURED_BYTES = 262_144
_METRIC_FIELDS = ("followers", "views", "likes", "videos")


def _coerce_metric_int(value: Any) -> int | None:
    """Convert raw numeric or formatted metric values into non-negative integers."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        if value < 0:
            return None
        return int(round(value))
    text = str(value).strip()
    if not text:
        return None
    parsed = parse_metric_number(text)
    if parsed is None or parsed < 0:
        return None
    return parsed


def _walk_json_dicts(payload: Any, *, max_nodes: int = 1500):
    """Yield dict nodes breadth-first from a JSON structure with a node cap."""
    queue: list[Any] = [payload]
    visited = 0
    while queue and visited < max_nodes:
        current = queue.pop(0)
        visited += 1
        if isinstance(current, dict):
            yield current
            for v in current.values():
                if isinstance(v, (dict, list)):
                    queue.append(v)
        elif isinstance(current, list):
            for item in current:
                if isinstance(item, (dict, list)):
                    queue.append(item)


def _pick_metric_from_dict(node: dict[str, Any], keys: tuple[str, ...]) -> int | None:
    """Return the first non-negative integer found under candidate keys in a dict."""
    for key in keys:
        if key in node:
            val = _coerce_metric_int(node.get(key))
            if val is not None:
                return val
    return None


def _extract_metrics_by_key_map(
    payload: Any,
    key_map: dict[str, tuple[str, ...]],
) -> dict[str, int | None]:
    """Scan JSON dicts using a per-platform field-key mapping."""
    result: dict[str, int | None] = {field: None for field in _METRIC_FIELDS}
    for node in _walk_json_dicts(payload):
        for field in _METRIC_FIELDS:
            keys = key_map.get(field) or ()
            val = _pick_metric_from_dict(node, keys)
            if val is not None:
                prev = result[field]
                if prev is None or val > prev:
                    result[field] = val
    return result


def extract_tiktok_metrics_from_json(payload: Any) -> dict[str, int | None]:
    """Extract followers, views, likes, and videos from TikTok Studio JSON responses."""
    key_map = {
        "followers": (
            "followerCount",
            "follower_count",
            "followers_count",
            "fans",
            "fansCount",
            "follower",
        ),
        "views": (
            "video_views",
            "videoViews",
            "total_views",
            "totalViews",
            "playCount",
            "play_count",
            "viewCount",
            "view_count",
            "profile_views",
            "pv",
        ),
        "likes": (
            "heartCount",
            "heart_count",
            "heart",
            "diggCount",
            "digg_count",
            "likeCount",
            "like_count",
            "likes",
        ),
        "videos": (
            "videoCount",
            "video_count",
            "aweme_count",
            "post_count",
            "videos",
        ),
    }
    return _extract_metrics_by_key_map(payload, key_map)


def extract_youtube_metrics_from_json(payload: Any) -> dict[str, int | None]:
    """Extract channel metrics from YouTube Studio JSON API responses."""
    key_map = {
        "followers": (
            "subscriberCount",
            "subscribersCount",
            "totalSubscribers",
            "subscriber_count",
            "subscribers",
        ),
        "views": (
            "viewCount",
            "viewsCount",
            "totalViews",
            "view_count",
            "views",
        ),
        "likes": (
            "likeCount",
            "likesCount",
            "totalLikes",
            "like_count",
            "likes",
        ),
        "videos": (
            "videoCount",
            "videosCount",
            "totalVideos",
            "video_count",
            "videos",
        ),
    }
    return _extract_metrics_by_key_map(payload, key_map)


def extract_facebook_metrics_from_json(payload: Any) -> dict[str, int | None]:
    """Extract creator/page KPIs from Meta/Facebook Studio JSON responses."""
    key_map = {
        "followers": (
            "followers_count",
            "follower_count",
            "page_followers",
            "fan_count",
            "followersCount",
        ),
        "views": (
            "video_views",
            "post_views",
            "media_views",
            "views_count",
            "view_count",
            "impressions",
            "videoViews",
        ),
        "likes": (
            "likes_count",
            "like_count",
            "reactions_count",
            "reaction_count",
            "page_likes",
            "likesCount",
        ),
        "videos": (
            "video_count",
            "videos_count",
            "reels_count",
            "post_count",
            "videoCount",
        ),
    }
    return _extract_metrics_by_key_map(payload, key_map)


_JSON_EXTRACTORS = {
    "TikTok": extract_tiktok_metrics_from_json,
    "YouTube": extract_youtube_metrics_from_json,
    "Facebook": extract_facebook_metrics_from_json,
}


def extract_metrics_from_captured_payloads(
    platform: str,
    payloads: list[Any],
) -> dict[str, int | None]:
    """Aggregate channel KPIs across captured JSON API responses for a platform."""
    canonical = normalize_platform_name(platform)
    extractor = _JSON_EXTRACTORS.get(canonical)
    aggregated: dict[str, int | None] = {field: None for field in _METRIC_FIELDS}
    if not extractor or not payloads:
        return aggregated

    for payload in payloads:
        candidate = extractor(payload)
        for field in _METRIC_FIELDS:
            val = candidate.get(field)
            if val is not None:
                prev = aggregated[field]
                if prev is None or val > prev:
                    aggregated[field] = val
    return aggregated


def _merge_network_and_text_metrics(
    net_metrics: dict[str, int | None],
    text_metrics: dict[str, Any],
) -> tuple[dict[str, int | None], str]:
    """Prefer structured network metrics per field and fall back to DOM text regex."""
    merged: dict[str, int | None] = {}
    used_network = False
    used_text = False
    for field in _METRIC_FIELDS:
        net_val = net_metrics.get(field)
        text_val = text_metrics.get(field)
        if net_val is not None:
            merged[field] = net_val
            used_network = True
        else:
            merged[field] = text_val
            if text_val is not None:
                used_text = True

    if used_network and used_text:
        source = "mixed"
    elif used_network:
        source = "network_json"
    else:
        source = "dom_text_fallback"
    return merged, source


def collect_channel_metrics_via_cdp(
    *,
    profile: dict[str, Any],
    platform: str,
    debug_port: int | None = None,
    ws_endpoint: str | None = None,
    timeout_ms: int = 30000,
) -> dict[str, Any]:
    """Connect via CDP, capture Studio JSON responses passively, and fall back to DOM text."""
    import json as _json
    from playwright.sync_api import sync_playwright

    endpoint = str(ws_endpoint or "").strip() or (
        f"http://127.0.0.1:{int(debug_port)}" if debug_port else ""
    )
    if not endpoint:
        raise ValueError("Missing debug_port or ws_endpoint for running browser profile.")

    canonical_platform = normalize_platform_name(platform)
    target_url = CHANNEL_STUDIO_URLS.get(canonical_platform)
    if not target_url:
        raise ValueError(
            f"Unsupported analytics platform: {platform!r}. "
            f"Expected one of: {', '.join(CHANNEL_STUDIO_URLS)}."
        )

    health: dict[str, Any] = {}
    body_text = ""
    final_url = target_url
    captured_payloads: list[Any] = []

    def _on_response(response: Any) -> None:
        if len(captured_payloads) >= _MAX_CAPTURED_RESPONSES:
            return
        try:
            status = int(getattr(response, "status", 200) or 200)
            if status >= 400:
                return
            headers = getattr(response, "headers", None) or {}
            ctype = str(headers.get("content-type", "") if isinstance(headers, dict) else "").lower()
            resp_url = str(getattr(response, "url", "") or "").lower()
            looks_json = (
                "json" in ctype
                or "graphql" in resp_url
                or "/api/" in resp_url
                or "analytics" in resp_url
                or "studio" in resp_url
            )
            if not looks_json:
                return
            raw_len = headers.get("content-length") if isinstance(headers, dict) else None
            if raw_len is not None and str(raw_len).isdigit() and int(raw_len) > _MAX_CAPTURED_BYTES:
                return
            raw_text = response.text()
            if not isinstance(raw_text, str) or not raw_text.strip():
                return
            if len(raw_text.encode("utf-8", errors="ignore")) > _MAX_CAPTURED_BYTES:
                return
            parsed = _json.loads(raw_text)
            if isinstance(parsed, (dict, list)):
                captured_payloads.append(parsed)
        except Exception:
            return

    with sync_playwright() as pw:
        browser = pw.chromium.connect_over_cdp(endpoint)
        ctx = browser.contexts[0] if browser.contexts else browser.new_context()
        page = ctx.new_page()
        try:
            with suppress(Exception):
                page.on("response", _on_response)
            page.goto(target_url, wait_until="domcontentloaded", timeout=int(timeout_ms))
            page.wait_for_timeout(2500)
            final_url = str(page.url or target_url)
            health = creator_ops.check_page_health_playwright(page, platform=canonical_platform)
            with suppress(Exception):
                body_text = str(
                    page.evaluate("() => (document.body ? document.body.innerText : '')") or ""
                )
        finally:
            with suppress(Exception):
                page.remove_listener("response", _on_response)
            with suppress(Exception):
                page.close()

    net_metrics = extract_metrics_from_captured_payloads(canonical_platform, captured_payloads)
    text_metrics = extract_metrics_from_text(canonical_platform, body_text, url=final_url)
    metrics, metric_source = _merge_network_and_text_metrics(net_metrics, text_metrics)
    return {
        "ok": True,
        "timestamp": datetime.now().isoformat(timespec="seconds"),
        "profile_id": str(profile.get("id") or "").strip(),
        "profile_name": str(profile.get("name") or "").strip(),
        "platform": canonical_platform,
        "url": final_url,
        "followers": metrics["followers"],
        "views": metrics["views"],
        "likes": metrics["likes"],
        "videos": metrics["videos"],
        "health_status": str(health.get("status") or "Live"),
        "health": health,
        "raw_metrics": {
            "source": metric_source,
            "network_responses_captured": len(captured_payloads),
            "network_metrics": net_metrics,
            "extracted": metrics,
            "text_fallback": text_metrics,
            "target_url": target_url,
            "text_length": len(body_text),
        },
    }


# ---------------------------------------------------------------------------
# 5. Batch Multi-Channel Collection & Portfolio Insights / Alerts Engine
# ---------------------------------------------------------------------------

_ALERT_HEALTH_STATUSES = {
    "checkpoint": ("Checkpoint", "critical"),
    "die": ("Die", "critical"),
    "hạn chế": ("Hạn chế", "warning"),
    "restricted": ("Hạn chế", "warning"),
    "chưa đăng nhập": ("Chưa đăng nhập", "warning"),
}


def _parse_iso_datetime(raw: Any) -> datetime | None:
    text = str(raw or "").strip()
    if not text:
        return None
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is not None:
        dt = dt.astimezone().replace(tzinfo=None)
    return dt


def collect_batch_channel_metrics(
    targets: list[dict[str, Any]],
    *,
    store: ChannelMetricsStore | None = None,
    collector_fn: Callable[..., dict[str, Any]] | None = None,
    endpoint_resolver: Callable[[dict[str, Any]], tuple[int | None, str | None]] | None = None,
    default_platform: str = "",
    max_concurrent: int = 2,
    timeout_ms: int = 30000,
    stop_event: threading.Event | None = None,
    on_progress: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    """Collect channel KPIs across multiple profiles with bounded concurrency and per-target isolation."""
    items = [t for t in (targets or []) if isinstance(t, dict)]
    total = len(items)
    if total == 0:
        return {
            "ok": True,
            "total": 0,
            "ok_count": 0,
            "failed_count": 0,
            "skipped_count": 0,
            "results": [],
            "snapshots": [],
        }

    collector = collector_fn or collect_channel_metrics_via_cdp
    workers = max(1, min(4, int(max_concurrent or 2)))
    state_lock = threading.Lock()
    ordered_results: list[dict[str, Any] | None] = [None] * total
    saved_snapshots: list[dict[str, Any]] = []
    counters = {"completed": 0, "ok": 0, "failed": 0, "skipped": 0}

    def _is_stopped() -> bool:
        return bool(stop_event is not None and stop_event.is_set())

    def _record_outcome(idx: int, outcome_kind: str, payload: dict[str, Any]) -> None:
        with state_lock:
            counters["completed"] += 1
            counters[outcome_kind] += 1
            ordered_results[idx] = payload
            snap = payload.get("snapshot")
            if isinstance(snap, dict):
                saved_snapshots.append(snap)
            if on_progress is not None:
                on_progress(
                    {
                        "completed": counters["completed"],
                        "total": total,
                        "ok": counters["ok"],
                        "failed": counters["failed"],
                        "skipped": counters["skipped"],
                        "profile_id": payload.get("profile_id", ""),
                        "profile_name": payload.get("profile_name", ""),
                        "platform": payload.get("platform", ""),
                        "result": dict(payload),
                    }
                )

    def _run_target(idx: int, raw_target: dict[str, Any]) -> None:
        prof = raw_target.get("profile") if isinstance(raw_target.get("profile"), dict) else raw_target
        pid = str(prof.get("id") or "").strip()
        pname = str(prof.get("name") or pid or "Profile").strip()
        raw_plat = str(raw_target.get("platform") or prof.get("platform") or default_platform or "").strip()
        canonical_plat = normalize_platform_name(raw_plat)

        if _is_stopped():
            _record_outcome(
                idx,
                "skipped",
                {
                    "ok": False,
                    "skipped": True,
                    "profile_id": pid,
                    "profile_name": pname,
                    "platform": canonical_plat or raw_plat,
                    "error": "Stopped",
                },
            )
            return

        if canonical_plat not in CHANNEL_STUDIO_URLS:
            _record_outcome(
                idx,
                "skipped",
                {
                    "ok": False,
                    "skipped": True,
                    "profile_id": pid,
                    "profile_name": pname,
                    "platform": canonical_plat or raw_plat,
                    "error": f"Unsupported analytics platform: {raw_plat or '(empty)'}",
                },
            )
            return

        debug_port = raw_target.get("debug_port")
        ws_endpoint = raw_target.get("ws_endpoint")
        if not debug_port and not ws_endpoint and endpoint_resolver is not None:
            try:
                debug_port, ws_endpoint = endpoint_resolver(prof)
            except Exception as exc:
                _record_outcome(
                    idx,
                    "failed",
                    {
                        "ok": False,
                        "profile_id": pid,
                        "profile_name": pname,
                        "platform": canonical_plat,
                        "error": str(exc),
                    },
                )
                return

        try:
            res = collector(
                profile=prof,
                platform=canonical_plat,
                debug_port=debug_port,
                ws_endpoint=ws_endpoint,
                timeout_ms=int(timeout_ms),
            )
            res_dict = dict(res) if isinstance(res, dict) else {"ok": False, "error": "Invalid collector response"}
        except Exception as exc:
            _record_outcome(
                idx,
                "failed",
                {
                    "ok": False,
                    "profile_id": pid,
                    "profile_name": pname,
                    "platform": canonical_plat,
                    "error": str(exc),
                },
            )
            return

        res_dict.setdefault("profile_id", pid)
        res_dict.setdefault("profile_name", pname)
        res_dict.setdefault("platform", canonical_plat)

        if res_dict.get("ok"):
            if store is not None:
                snap = store.record_snapshot(
                    profile_id=str(res_dict.get("profile_id") or pid),
                    profile_name=str(res_dict.get("profile_name") or pname),
                    platform=str(res_dict.get("platform") or canonical_plat),
                    url=str(res_dict.get("url") or ""),
                    followers=res_dict.get("followers"),
                    views=res_dict.get("views"),
                    likes=res_dict.get("likes"),
                    videos=res_dict.get("videos"),
                    health_status=str(res_dict.get("health_status") or "Live"),
                    raw_metrics=res_dict.get("raw_metrics") if isinstance(res_dict.get("raw_metrics"), dict) else {},
                    timestamp=res_dict.get("timestamp"),
                )
                res_dict["snapshot"] = snap
            _record_outcome(idx, "ok", res_dict)
        else:
            kind = "skipped" if res_dict.get("skipped") else "failed"
            _record_outcome(idx, kind, res_dict)

    with ThreadPoolExecutor(max_workers=workers) as executor:
        futures = [executor.submit(_run_target, idx, target) for idx, target in enumerate(items)]
        for fut in futures:
            fut.result()

    return {
        "ok": True,
        "total": total,
        "ok_count": counters["ok"],
        "failed_count": counters["failed"],
        "skipped_count": counters["skipped"],
        "results": [r for r in ordered_results if r is not None],
        "snapshots": saved_snapshots,
    }


def compute_channel_insights(
    store: ChannelMetricsStore | list[dict[str, Any]] | None,
    profiles: list[dict[str, Any]] | None = None,
    *,
    now: datetime | None = None,
    stale_hours: float = 48.0,
    follower_drop_pct: float = 5.0,
    view_spike_ratio: float = 1.5,
    view_spike_min_delta: int = 1000,
) -> dict[str, Any]:
    """Compute portfolio totals, engagement rates, top movers, and actionable alerts."""
    if isinstance(store, ChannelMetricsStore):
        summaries = store.summarize_channels()
    elif isinstance(store, list):
        summaries = [dict(x) for x in store if isinstance(x, dict)]
    else:
        summaries = []

    ref_now = now or datetime.now()
    if ref_now.tzinfo is not None:
        ref_now = ref_now.astimezone().replace(tzinfo=None)

    profiles_by_id: dict[str, dict[str, Any]] = {
        str(p.get("id") or "").strip(): p
        for p in (profiles or [])
        if isinstance(p, dict) and str(p.get("id") or "").strip()
    }

    total_followers = 0
    total_views = 0
    total_likes = 0
    total_videos = 0
    total_delta_followers = 0
    total_delta_views = 0
    total_delta_likes = 0
    by_platform: dict[str, dict[str, Any]] = {}
    enriched_channels: list[dict[str, Any]] = []
    alerts: list[dict[str, Any]] = []
    flagged_health_pids: set[str] = set()

    for ch in summaries:
        item = dict(ch)
        pid = str(item.get("profile_id") or "").strip()
        pname = str(item.get("profile_name") or pid or "Kênh").strip()
        plat = normalize_platform_name(str(item.get("platform") or "")) or str(item.get("platform") or "Khác")

        followers = item.get("followers")
        views = item.get("views")
        likes = item.get("likes")
        videos = item.get("videos")
        d_followers = item.get("delta_followers")
        d_views = item.get("delta_views")
        d_likes = item.get("delta_likes")

        if followers is not None:
            total_followers += int(followers)
        if views is not None:
            total_views += int(views)
        if likes is not None:
            total_likes += int(likes)
        if videos is not None:
            total_videos += int(videos)
        if d_followers is not None:
            total_delta_followers += int(d_followers)
        if d_views is not None:
            total_delta_views += int(d_views)
        if d_likes is not None:
            total_delta_likes += int(d_likes)

        plat_bucket = by_platform.setdefault(
            plat,
            {
                "platform": plat,
                "channels": 0,
                "followers": 0,
                "views": 0,
                "likes": 0,
                "videos": 0,
                "engagement_rate": 0.0,
            },
        )
        plat_bucket["channels"] += 1
        plat_bucket["followers"] += int(followers or 0)
        plat_bucket["views"] += int(views or 0)
        plat_bucket["likes"] += int(likes or 0)
        plat_bucket["videos"] += int(videos or 0)

        engagement_rate: float | None = None
        engagement_ratio: float | None = None
        if likes is not None and views is not None and int(views) > 0:
            engagement_ratio = round(int(likes) / int(views), 4)
            engagement_rate = round((int(likes) / int(views)) * 100.0, 2)

        avg_views_per_video: float | None = None
        if views is not None and videos is not None and int(videos) > 0:
            avg_views_per_video = round(int(views) / int(videos), 1)

        snap_dt = _parse_iso_datetime(item.get("timestamp"))
        age_hours: float | None = None
        is_stale = False
        if snap_dt is not None:
            age_hours = round((ref_now - snap_dt).total_seconds() / 3600.0, 2)
            if age_hours > float(stale_hours):
                is_stale = True
                alerts.append(
                    {
                        "type": "stale_metrics",
                        "severity": "warning",
                        "profile_id": pid,
                        "profile_name": pname,
                        "platform": plat,
                        "message": f"{pname} ({plat}) chưa cập nhật số liệu {age_hours:.1f}h (ngưỡng {stale_hours:g}h).",
                        "details": {
                            "last_updated": str(item.get("timestamp") or ""),
                            "age_hours": age_hours,
                            "stale_threshold_hours": float(stale_hours),
                        },
                    }
                )

        if d_followers is not None and int(d_followers) < 0 and followers is not None:
            prev_f = int(followers) - int(d_followers)
            drop_pct = (abs(int(d_followers)) / prev_f) * 100.0 if prev_f > 0 else 100.0
            if drop_pct >= float(follower_drop_pct):
                alerts.append(
                    {
                        "type": "follower_drop",
                        "severity": "critical" if drop_pct >= 20.0 else "warning",
                        "profile_id": pid,
                        "profile_name": pname,
                        "platform": plat,
                        "message": f"{pname} ({plat}) giảm {abs(int(d_followers)):,} followers (-{drop_pct:.1f}%).",
                        "details": {
                            "followers": int(followers),
                            "previous_followers": prev_f,
                            "delta_followers": int(d_followers),
                            "drop_pct": round(drop_pct, 2),
                        },
                    }
                )

        if d_views is not None and int(d_views) >= int(view_spike_min_delta) and views is not None:
            prev_v = int(views) - int(d_views)
            ratio = (int(views) / prev_v) if prev_v > 0 else None
            if prev_v <= 0 or (ratio is not None and ratio >= float(view_spike_ratio)):
                alerts.append(
                    {
                        "type": "view_spike",
                        "severity": "info",
                        "profile_id": pid,
                        "profile_name": pname,
                        "platform": plat,
                        "message": f"{pname} ({plat}) tăng vọt +{int(d_views):,} views.",
                        "details": {
                            "views": int(views),
                            "previous_views": prev_v,
                            "delta_views": int(d_views),
                            "ratio": round(ratio, 2) if ratio is not None else None,
                        },
                    }
                )

        prof_record = profiles_by_id.get(pid, {})
        snap_health = str(item.get("health_status") or "").strip()
        prof_health = str(prof_record.get("account_status") or "").strip()
        matched_health = None
        for cand in (snap_health, prof_health):
            cand_low = cand.lower()
            if cand_low in _ALERT_HEALTH_STATUSES:
                matched_health = _ALERT_HEALTH_STATUSES[cand_low]
                break
        if matched_health is not None:
            norm_status, severity = matched_health
            dedup_key = pid or f"{pname}:{plat}"
            if dedup_key not in flagged_health_pids:
                flagged_health_pids.add(dedup_key)
                alerts.append(
                    {
                        "type": "checkpoint_or_die",
                        "severity": severity,
                        "profile_id": pid,
                        "profile_name": pname,
                        "platform": plat,
                        "message": f"{pname} ({plat}) ở trạng thái {norm_status}.",
                        "details": {
                            "health_status": snap_health or norm_status,
                            "account_status": prof_health or norm_status,
                        },
                    }
                )

        item["engagement_rate"] = engagement_rate
        item["engagement_ratio"] = engagement_ratio
        item["avg_views_per_video"] = avg_views_per_video
        item["age_hours"] = age_hours
        item["stale"] = is_stale
        enriched_channels.append(item)

    # Check profiles that are Checkpoint/Die even without analytics snapshots yet
    for pid, prof in profiles_by_id.items():
        if pid in flagged_health_pids:
            continue
        acc_status = str(prof.get("account_status") or "").strip()
        matched = _ALERT_HEALTH_STATUSES.get(acc_status.lower())
        if matched is not None:
            norm_status, severity = matched
            flagged_health_pids.add(pid)
            pname = str(prof.get("name") or pid).strip()
            plat = normalize_platform_name(str(prof.get("platform") or "")) or str(prof.get("platform") or "Khác")
            alerts.append(
                {
                    "type": "checkpoint_or_die",
                    "severity": severity,
                    "profile_id": pid,
                    "profile_name": pname,
                    "platform": plat,
                    "message": f"{pname} ({plat}) ở trạng thái {norm_status}.",
                    "details": {
                        "health_status": norm_status,
                        "account_status": acc_status,
                    },
                }
            )

    for pb in by_platform.values():
        pb["engagement_rate"] = (
            round((pb["likes"] / pb["views"]) * 100.0, 2) if pb["views"] > 0 else 0.0
        )

    portfolio_engagement_rate = (
        round((total_likes / total_views) * 100.0, 2) if total_views > 0 else 0.0
    )

    engagement_rates = sorted(
        [
            {
                "profile_id": ch.get("profile_id", ""),
                "profile_name": ch.get("profile_name", ""),
                "platform": ch.get("platform", ""),
                "engagement_rate": ch["engagement_rate"],
                "engagement_ratio": ch["engagement_ratio"],
                "views": ch.get("views"),
                "likes": ch.get("likes"),
            }
            for ch in enriched_channels
            if ch.get("engagement_rate") is not None
        ],
        key=lambda row: row["engagement_rate"],
        reverse=True,
    )

    movers = {
        "followers_up": sorted(
            [ch for ch in enriched_channels if ch.get("delta_followers") is not None and int(ch["delta_followers"]) > 0],
            key=lambda ch: int(ch["delta_followers"]),
            reverse=True,
        )[:5],
        "followers_down": sorted(
            [ch for ch in enriched_channels if ch.get("delta_followers") is not None and int(ch["delta_followers"]) < 0],
            key=lambda ch: int(ch["delta_followers"]),
        )[:5],
        "views_up": sorted(
            [ch for ch in enriched_channels if ch.get("delta_views") is not None and int(ch["delta_views"]) > 0],
            key=lambda ch: int(ch["delta_views"]),
            reverse=True,
        )[:5],
        "top_engagement": engagement_rates[:5],
    }

    alert_counts = {
        "total": len(alerts),
        "follower_drop": sum(1 for a in alerts if a["type"] == "follower_drop"),
        "view_spike": sum(1 for a in alerts if a["type"] == "view_spike"),
        "checkpoint_or_die": sum(1 for a in alerts if a["type"] == "checkpoint_or_die"),
        "stale_metrics": sum(1 for a in alerts if a["type"] == "stale_metrics"),
        "critical": sum(1 for a in alerts if a["severity"] == "critical"),
        "warning": sum(1 for a in alerts if a["severity"] == "warning"),
        "info": sum(1 for a in alerts if a["severity"] == "info"),
    }

    return {
        "ok": True,
        "generated_at": ref_now.isoformat(timespec="seconds"),
        "totals": {
            "channels_count": len(enriched_channels),
            "followers": total_followers,
            "views": total_views,
            "likes": total_likes,
            "videos": total_videos,
            "delta_followers": total_delta_followers,
            "delta_views": total_delta_views,
            "delta_likes": total_delta_likes,
            "engagement_rate": portfolio_engagement_rate,
        },
        "by_platform": by_platform,
        "channels": enriched_channels,
        "engagement_rates": engagement_rates,
        "movers": movers,
        "alerts": alerts,
        "alert_counts": alert_counts,
    }
