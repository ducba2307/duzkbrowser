from __future__ import annotations

import copy
import json
import os
import random
import re
import tempfile
import threading
import unicodedata
import uuid
from contextlib import suppress
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse


CONTENT_PLATFORMS: tuple[str, ...] = ("Facebook", "TikTok", "YouTube", "Chung")
AFFILIATE_NETWORKS: tuple[str, ...] = (
    "Shopee",
    "TikTok Shop",
    "Amazon",
    "AccessTrade",
    "Khác",
)

_NETWORK_ALIASES: dict[str, str] = {
    "tiktokshop": "TikTok Shop",
    "tiktok_shop": "TikTok Shop",
    "tiktok-shop": "TikTok Shop",
    "khac": "Khác",
}

_VAR_PATTERN = re.compile(r"\{\{\s*([a-zA-Z0-9_.-]+)\s*\}\}")


def slugify(text: str) -> str:
    """Convert arbitrary text (including Vietnamese diacritics) into a URL-safe slug."""
    if not text:
        return ""
    normalized = str(text).strip().replace("đ", "d").replace("Đ", "D")
    decomposed = unicodedata.normalize("NFKD", normalized)
    ascii_text = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    lowered = ascii_text.lower()
    slug = re.sub(r"[^a-z0-9]+", "-", lowered).strip("-")
    return slug


def _validate_http_url(url: str) -> str:
    """Validate that *url* uses http:// or https:// and includes a network host."""
    if not isinstance(url, str):
        raise ValueError("base_url must be a string")
    cleaned = url.strip()
    if not cleaned.lower().startswith(("http://", "https://")):
        raise ValueError(f"Invalid URL (must start with http:// or https://): {url!r}")
    parsed = urlparse(cleaned)
    if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc:
        raise ValueError(f"Invalid HTTP(S) URL: {url!r}")
    return cleaned


def _normalize_metadata(raw: Any) -> dict[str, Any]:
    """Validate and copy optional structured metadata dictionary."""
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ValueError("metadata must be a dictionary")
    return copy.deepcopy(raw)


def _normalize_choice(
    value: Any,
    allowed: tuple[str, ...],
    default: str,
    field_name: str,
    aliases: dict[str, str] | None = None,
) -> str:
    raw = str(value or "").strip()
    if not raw:
        return default
    lowered = raw.lower()
    for option in allowed:
        if option.lower() == lowered:
            return option
    if aliases and lowered in aliases:
        return aliases[lowered]
    raise ValueError(
        f"Invalid {field_name} {raw!r}. Allowed values: {', '.join(allowed)}"
    )


def _substitute_variables(text: str, variables: dict[str, Any] | None) -> str:
    if not variables or "{{" not in text:
        return text

    def _replace(match: re.Match[str]) -> str:
        key = match.group(1)
        if key in variables and variables[key] is not None:
            return str(variables[key])
        return match.group(0)

    return _VAR_PATTERN.sub(_replace, text)


def _resolve_spintax(text: str, rng: random.Random) -> str:
    if "{" not in text:
        return text

    out: list[str] = []
    i = 0
    n = len(text)

    while i < n:
        var_match = _VAR_PATTERN.match(text, i)
        if var_match:
            out.append(var_match.group(0))
            i = var_match.end()
            continue

        if text[i] != "{":
            out.append(text[i])
            i += 1
            continue

        # Scan for the matching '}' at depth 1, splitting top-level '|' options.
        depth = 1
        j = i + 1
        current: list[str] = []
        options: list[str] = []
        matched = False

        while j < n:
            inner_var = _VAR_PATTERN.match(text, j)
            if inner_var:
                current.append(inner_var.group(0))
                j = inner_var.end()
                continue

            ch = text[j]
            if ch == "{":
                depth += 1
                current.append(ch)
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    options.append("".join(current))
                    matched = True
                    j += 1
                    break
                current.append(ch)
            elif ch == "|" and depth == 1:
                options.append("".join(current))
                current = []
            else:
                current.append(ch)
            j += 1

        if not matched:
            # Unclosed '{': emit literally and keep scanning so valid inner blocks still work.
            out.append("{")
            i += 1
            continue

        if len(options) > 1:
            chosen = rng.choice(options)
            out.append(_resolve_spintax(chosen, rng))
        else:
            out.append("{" + _resolve_spintax(options[0], rng) + "}")
        i = j

    return "".join(out)


def render_spintax(
    text: str,
    variables: dict[str, Any] | None = None,
    rng: random.Random | int | None = None,
) -> str:
    """Resolve nested/flat ``{a|b|c}`` spintax blocks and replace ``{{key}}`` variables."""
    if not isinstance(text, str):
        raise TypeError("text must be a string")
    if not text:
        return ""
    if rng is None:
        resolved_rng = random.Random()
    elif isinstance(rng, int):
        resolved_rng = random.Random(rng)
    else:
        resolved_rng = rng

    spun = _resolve_spintax(text, resolved_rng)
    return _substitute_variables(spun, variables)


def build_tracked_affiliate_url(
    base_url: str,
    *,
    profile_name: str = "",
    utm_source: str = "",
    utm_medium: str = "affiliate",
    utm_campaign: str = "",
    sub_id: str = "",
) -> str:
    """Build a tracked affiliate URL preserving existing query params and fragment."""
    cleaned_url = _validate_http_url(base_url)
    parsed = urlparse(cleaned_url)

    profile_slug = slugify(profile_name)
    effective_source = str(utm_source or "").strip() or profile_slug
    effective_sub_id = str(sub_id or "").strip() or profile_slug
    effective_medium = str(utm_medium or "").strip()
    effective_campaign = str(utm_campaign or "").strip()

    tracking_params: dict[str, str] = {}
    if effective_source:
        tracking_params["utm_source"] = effective_source
    if effective_medium:
        tracking_params["utm_medium"] = effective_medium
    if effective_campaign:
        tracking_params["utm_campaign"] = effective_campaign
    if effective_sub_id:
        tracking_params["sub_id"] = effective_sub_id

    existing_params = parse_qsl(parsed.query, keep_blank_values=True)
    merged_params: list[tuple[str, str]] = []
    applied_keys: set[str] = set()

    for key, val in existing_params:
        if key in tracking_params:
            if key not in applied_keys:
                merged_params.append((key, tracking_params[key]))
                applied_keys.add(key)
        else:
            merged_params.append((key, val))

    for key, val in tracking_params.items():
        if key not in applied_keys:
            merged_params.append((key, val))

    encoded_query = urlencode(merged_params)
    return urlunparse(
        (
            parsed.scheme,
            parsed.netloc,
            parsed.path,
            parsed.params,
            encoded_query,
            parsed.fragment,
        )
    )


class _BaseAtomicStore:
    """Thread-safe atomic JSON store for list-of-dicts collections."""

    def __init__(self, path: str | Path, *, root_key: str) -> None:
        self.path = Path(path)
        self._root_key = root_key
        self._lock = threading.RLock()
        self._items: list[dict[str, Any]] = []
        self.load()

    def _normalize_record(self, item: dict[str, Any]) -> dict[str, Any]:
        raise NotImplementedError

    def load(self) -> list[dict[str, Any]]:
        with self._lock:
            if not self.path.exists():
                self._items = []
                return []
            raw = self.path.read_text(encoding="utf-8").strip()
            if not raw:
                self._items = []
                return []
            payload = json.loads(raw)
            if not isinstance(payload, dict) or not isinstance(payload.get(self._root_key), list):
                raise ValueError(
                    f"Invalid {self.path.name} format: expected object with list under '{self._root_key}'"
                )
            loaded: list[dict[str, Any]] = []
            for entry in payload[self._root_key]:
                if isinstance(entry, dict):
                    loaded.append(self._normalize_record(entry))
            self._items = loaded
            return copy.deepcopy(self._items)

    def save(self) -> None:
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            payload = {self._root_key: self._items}
            fd, tmp_path = tempfile.mkstemp(
                prefix=f".{self._root_key}_",
                suffix=".tmp",
                dir=str(self.path.parent),
            )
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    json.dump(payload, fh, ensure_ascii=False, indent=2)
                os.replace(tmp_path, self.path)
            except Exception:
                with suppress(OSError):
                    os.unlink(tmp_path)
                raise

    def get(self, item_id: str) -> dict[str, Any] | None:
        with self._lock:
            for item in self._items:
                if item.get("id") == item_id:
                    return copy.deepcopy(item)
            return None

    def _filter_items(self, field: str = "", value: str = "") -> list[dict[str, Any]]:
        with self._lock:
            needle = str(value or "").strip().lower()
            if not needle:
                return copy.deepcopy(self._items)
            return [
                copy.deepcopy(item)
                for item in self._items
                if str(item.get(field) or "").strip().lower() == needle
            ]

    def upsert(self, data: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(data, dict):
            raise TypeError("data must be a dictionary")
        with self._lock:
            item_id = str(data.get("id") or "").strip()
            if item_id:
                for idx, existing in enumerate(self._items):
                    if existing.get("id") == item_id:
                        merged = {**existing, **data}
                        if not str(data.get("created_at") or "").strip():
                            merged["created_at"] = existing.get("created_at")
                        normalized = self._normalize_record(merged)
                        self._items[idx] = normalized
                        self.save()
                        return copy.deepcopy(normalized)

            normalized = self._normalize_record(data)
            self._items.append(normalized)
            self.save()
            return copy.deepcopy(normalized)

    def remove(self, item_id: str) -> bool:
        with self._lock:
            before = len(self._items)
            self._items = [item for item in self._items if item.get("id") != item_id]
            if len(self._items) == before:
                return False
            self.save()
            return True


class ContentStore(_BaseAtomicStore):
    """Atomic JSON store for reusable social content templates."""

    def __init__(self, path: str | Path) -> None:
        super().__init__(path, root_key="contents")

    @property
    def contents(self) -> list[dict[str, Any]]:
        return self._items

    def _normalize_record(self, item: dict[str, Any]) -> dict[str, Any]:
        item_id = str(item.get("id") or "").strip() or str(uuid.uuid4())
        title = str(item.get("title") or "").strip()
        if not title:
            raise ValueError("Content title must not be empty")
        platform = _normalize_choice(
            item.get("platform"),
            CONTENT_PLATFORMS,
            default="Chung",
            field_name="platform",
        )
        caption_template = str(item.get("caption_template") or "")
        raw_hashtags = item.get("hashtags")
        if isinstance(raw_hashtags, (list, tuple)):
            hashtags = " ".join(str(tag).strip() for tag in raw_hashtags if str(tag).strip())
        else:
            hashtags = str(raw_hashtags or "").strip()
        media_folder = str(item.get("media_folder") or "").strip()
        notes = str(item.get("notes") or "").strip()
        metadata = _normalize_metadata(item.get("metadata"))
        created_at = (
            str(item.get("created_at") or "").strip()
            or datetime.now().isoformat(timespec="seconds")
        )
        return {
            "id": item_id,
            "title": title,
            "platform": platform,
            "caption_template": caption_template,
            "hashtags": hashtags,
            "media_folder": media_folder,
            "notes": notes,
            "metadata": metadata,
            "created_at": created_at,
        }

    def list_items(self, platform: str = "") -> list[dict[str, Any]]:
        return self._filter_items("platform", platform)


class AffiliateLinkStore(_BaseAtomicStore):
    """Atomic JSON store for affiliate offers and tracking link configs."""

    def __init__(self, path: str | Path) -> None:
        super().__init__(path, root_key="links")

    @property
    def links(self) -> list[dict[str, Any]]:
        return self._items

    def _normalize_record(self, item: dict[str, Any]) -> dict[str, Any]:
        item_id = str(item.get("id") or "").strip() or str(uuid.uuid4())
        name = str(item.get("name") or "").strip()
        if not name:
            raise ValueError("Affiliate link name must not be empty")
        network = _normalize_choice(
            item.get("network"),
            AFFILIATE_NETWORKS,
            default="Khác",
            field_name="network",
            aliases=_NETWORK_ALIASES,
        )
        base_url = _validate_http_url(str(item.get("base_url") or ""))
        default_utm_campaign = str(item.get("default_utm_campaign") or "").strip()
        commission_note = str(item.get("commission_note") or "").strip()
        metadata = _normalize_metadata(item.get("metadata"))
        created_at = (
            str(item.get("created_at") or "").strip()
            or datetime.now().isoformat(timespec="seconds")
        )
        return {
            "id": item_id,
            "name": name,
            "network": network,
            "base_url": base_url,
            "default_utm_campaign": default_utm_campaign,
            "commission_note": commission_note,
            "metadata": metadata,
            "created_at": created_at,
        }

    def list_items(self, network: str = "") -> list[dict[str, Any]]:
        return self._filter_items("network", network)
