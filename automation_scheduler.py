"""Generic Automation Scheduler & Pure-Python 5-Field Cron Matcher for DuzkBrowser.

Supports trigger types:
- ``daily``: run once per calendar day at ``HH:MM``
- ``interval_minutes``: run every N minutes
- ``weekdays``: run on selected weekdays (0=Mon..6=Sun) at ``HH:MM``
- ``cron``: standard 5-field cron expression (``min hour dom month dow``)

Supports target types:
- ``workflow``
- ``campaign``
- ``cookie_robot``
- ``analytics_collect``
"""

from __future__ import annotations

import copy
from contextlib import suppress
from datetime import datetime
import json
import os
from pathlib import Path
import re
import tempfile
import threading
from typing import Any
import uuid

import manager_core as core


TRIGGER_TYPES: tuple[str, ...] = ("daily", "interval_minutes", "weekdays", "cron")
TARGET_TYPES: tuple[str, ...] = ("workflow", "campaign", "cookie_robot", "analytics_collect")

_CRON_MACROS: dict[str, str] = {
    "@yearly": "0 0 1 1 *",
    "@annually": "0 0 1 1 *",
    "@monthly": "0 0 1 * *",
    "@weekly": "0 0 * * 0",
    "@daily": "0 0 * * *",
    "@midnight": "0 0 * * *",
    "@hourly": "0 * * * *",
}

_MONTH_NAMES: dict[str, int] = {
    "jan": 1,
    "feb": 2,
    "mar": 3,
    "apr": 4,
    "may": 5,
    "jun": 6,
    "jul": 7,
    "aug": 8,
    "sep": 9,
    "oct": 10,
    "nov": 11,
    "dec": 12,
}

_WEEKDAY_NAMES: dict[str, int] = {
    "sun": 0,
    "mon": 1,
    "tue": 2,
    "wed": 3,
    "thu": 4,
    "fri": 5,
    "sat": 6,
}

_PYTHON_WEEKDAY_NAMES: dict[str, int] = {
    "mon": 0,
    "monday": 0,
    "tue": 1,
    "tuesday": 1,
    "wed": 2,
    "wednesday": 2,
    "thu": 3,
    "thursday": 3,
    "fri": 4,
    "friday": 4,
    "sat": 5,
    "saturday": 5,
    "sun": 6,
    "sunday": 6,
}


def _atomic_write_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".sched_", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
        os.replace(tmp_name, path)
    except Exception:
        with suppress(OSError):
            os.unlink(tmp_name)
        raise


def _parse_cron_atom(token: str, min_val: int, max_val: int, names: dict[str, int] | None) -> int:
    clean = token.strip().lower()
    if names and clean in names:
        return names[clean]
    if not re.fullmatch(r"\d+", clean):
        raise ValueError(f"Invalid cron token: {token!r}")
    val = int(clean)
    if val < min_val or val > max_val:
        raise ValueError(f"Cron value {val} out of range [{min_val}, {max_val}]")
    return val


def _parse_cron_field(
    field_expr: str,
    min_val: int,
    max_val: int,
    *,
    names: dict[str, int] | None = None,
    wrap_seven_to_zero: bool = False,
) -> set[int]:
    raw = str(field_expr or "").strip()
    if not raw:
        raise ValueError("Empty cron field")

    values: set[int] = set()
    for part in raw.split(","):
        part = part.strip()
        if not part:
            raise ValueError(f"Invalid empty list item in cron field: {field_expr!r}")

        step = 1
        base = part
        if "/" in part:
            pieces = part.split("/")
            if len(pieces) != 2 or not pieces[1].strip():
                raise ValueError(f"Invalid step syntax in cron field: {part!r}")
            base, step_str = pieces[0].strip(), pieces[1].strip()
            if not re.fullmatch(r"\d+", step_str):
                raise ValueError(f"Invalid step number in cron field: {part!r}")
            step = int(step_str)
            if step <= 0:
                raise ValueError(f"Cron step must be >= 1: {part!r}")

        if base == "*":
            start, end = min_val, max_val
        elif "-" in base:
            bounds = base.split("-")
            if len(bounds) != 2:
                raise ValueError(f"Invalid range syntax in cron field: {part!r}")
            start = _parse_cron_atom(bounds[0], min_val, max_val, names)
            end = _parse_cron_atom(bounds[1], min_val, max_val, names)
            if start > end:
                raise ValueError(f"Cron range start > end in {part!r}")
        else:
            start = _parse_cron_atom(base, min_val, max_val, names)
            end = max_val if "/" in part else start

        for num in range(start, end + 1, step):
            values.add(0 if (wrap_seven_to_zero and num == 7) else num)

    if not values:
        raise ValueError(f"Cron field matched no values: {field_expr!r}")
    return values


def _compile_cron_expression(expr: str) -> tuple[str, set[int], set[int], set[int], set[int], set[int], bool, bool]:
    raw = str(expr or "").strip()
    if not raw:
        raise ValueError("Cron expression must not be empty")
    expanded = _CRON_MACROS.get(raw.lower(), raw)
    fields = expanded.split()
    if len(fields) != 5:
        raise ValueError(f"Cron expression must have 5 fields (got {len(fields)}): {expr!r}")

    min_f, hour_f, dom_f, month_f, dow_f = fields
    minutes = _parse_cron_field(min_f, 0, 59)
    hours = _parse_cron_field(hour_f, 0, 23)
    doms = _parse_cron_field(dom_f, 1, 31)
    months = _parse_cron_field(month_f, 1, 12, names=_MONTH_NAMES)
    dows = _parse_cron_field(dow_f, 0, 7, names=_WEEKDAY_NAMES, wrap_seven_to_zero=True)
    return (
        " ".join(fields),
        minutes,
        hours,
        doms,
        months,
        dows,
        dom_f.strip() != "*",
        dow_f.strip() != "*",
    )


def validate_cron_expression(expr: str) -> str:
    """Validate a 5-field cron expression and return normalized whitespace-joined string."""
    normalized, *_ = _compile_cron_expression(expr)
    return normalized


def cron_matches(expr: str, dt: datetime) -> bool:
    """Return True if *dt* matches the 5-field cron expression *expr*."""
    _, minutes, hours, doms, months, dows, dom_restricted, dow_restricted = _compile_cron_expression(expr)
    if dt.minute not in minutes or dt.hour not in hours or dt.month not in months:
        return False

    # Cron Sunday=0, Monday=1..Saturday=6 (Python weekday(): Mon=0..Sun=6)
    cron_dow = (dt.weekday() + 1) % 7
    dom_ok = dt.day in doms
    dow_ok = cron_dow in dows

    # Standard Vixie-cron rule: when both DOM and DOW are restricted, either matching qualifies.
    if dom_restricted and dow_restricted:
        return dom_ok or dow_ok
    return dom_ok and dow_ok


def _normalize_hhmm(raw_time: Any, default: str = "09:00") -> str:
    text = str(raw_time if raw_time is not None else "").strip()
    if not text:
        return default
    parts = text.split(":")
    if len(parts) != 2 or not (parts[0].strip().isdigit() and parts[1].strip().isdigit()):
        raise ValueError(f"Invalid HH:MM time: {raw_time!r}")
    hh = int(parts[0].strip())
    mm = int(parts[1].strip())
    if not (0 <= hh <= 23 and 0 <= mm <= 59):
        raise ValueError(f"Time out of range HH:MM: {raw_time!r}")
    return f"{hh:02d}:{mm:02d}"


def _normalize_weekdays(raw_days: Any) -> list[int]:
    if raw_days is None or raw_days == "":
        return [0, 1, 2, 3, 4]
    if isinstance(raw_days, str):
        items = [x.strip() for x in raw_days.split(",") if x.strip()]
    elif isinstance(raw_days, (list, tuple, set)):
        items = list(raw_days)
    else:
        raise ValueError("weekdays must be a list of integers (0=Mon..6=Sun) or weekday names")

    out: set[int] = set()
    for item in items:
        if isinstance(item, bool):
            raise ValueError(f"Invalid weekday value: {item!r}")
        if isinstance(item, int):
            if not (0 <= item <= 6):
                raise ValueError(f"Weekday integer must be 0..6 (got {item})")
            out.add(item)
            continue
        text = str(item).strip().lower()
        if text in _PYTHON_WEEKDAY_NAMES:
            out.add(_PYTHON_WEEKDAY_NAMES[text])
        elif re.fullmatch(r"\d+", text):
            val = int(text)
            if not (0 <= val <= 6):
                raise ValueError(f"Weekday integer must be 0..6 (got {val})")
            out.add(val)
        else:
            raise ValueError(f"Invalid weekday value: {item!r}")

    return sorted(out) if out else [0, 1, 2, 3, 4]


def _parse_iso_for_compare(raw: str, ref: datetime) -> datetime | None:
    text = str(raw or "").strip()
    if not text:
        return None
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if ref.tzinfo is None and dt.tzinfo is not None:
        return dt.astimezone().replace(tzinfo=None)
    if ref.tzinfo is not None and dt.tzinfo is None:
        return dt.replace(tzinfo=ref.tzinfo)
    return dt


class AutomationScheduleStore:
    """JSON-backed store and evaluator for generic DuzkBrowser automation schedules."""

    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(path) if path else (core.DATA_ROOT / "automation_schedules.json")
        self._lock = threading.RLock()
        self.schedules: list[dict[str, Any]] = []
        self.load()

    def load(self) -> list[dict[str, Any]]:
        with self._lock:
            if not self.path.exists():
                self.schedules = []
                return []
            try:
                raw = json.loads(self.path.read_text(encoding="utf-8"))
                items = raw.get("schedules", []) if isinstance(raw, dict) else (raw if isinstance(raw, list) else [])
                loaded: list[dict[str, Any]] = []
                for item in items:
                    if isinstance(item, dict):
                        with suppress(ValueError):
                            loaded.append(self._normalize_record(item))
                self.schedules = loaded
            except Exception:
                self.schedules = []
            return copy.deepcopy(self.schedules)

    def save(self) -> None:
        with self._lock:
            _atomic_write_json(self.path, {"version": 1, "schedules": self.schedules})

    def _normalize_record(
        self,
        data: dict[str, Any],
        *,
        existing: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        name = str(data.get("name") or (existing or {}).get("name") or "").strip()
        if not name:
            raise ValueError("Tên lịch tự động (name) không được để trống.")

        trigger_raw = data.get("trigger_type") if "trigger_type" in data else (existing or {}).get("trigger_type", "daily")
        trigger_type = str(trigger_raw or "daily").strip().lower()
        if trigger_type not in TRIGGER_TYPES:
            raise ValueError(
                f"Unsupported trigger_type {trigger_type!r}. Expected: {', '.join(TRIGGER_TYPES)}"
            )

        target_raw = data.get("target_type") if "target_type" in data else (existing or {}).get("target_type", "workflow")
        target_type = str(target_raw or "").strip().lower()
        if target_type not in TARGET_TYPES:
            raise ValueError(
                f"Unsupported target_type {target_type!r}. Expected: {', '.join(TARGET_TYPES)}"
            )

        raw_time = data.get("daily_time", data.get("time")) if ("daily_time" in data or "time" in data) else (existing or {}).get("daily_time", "09:00")
        daily_time = _normalize_hhmm(raw_time, default="09:00")

        raw_weekdays = data.get("weekdays") if "weekdays" in data else (existing or {}).get("weekdays")
        weekdays = _normalize_weekdays(raw_weekdays)

        raw_interval = data.get("interval_minutes") if "interval_minutes" in data else (existing or {}).get("interval_minutes", 60)
        try:
            interval_minutes = int(raw_interval if raw_interval is not None else 60)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"Invalid interval_minutes: {raw_interval!r}") from exc
        if trigger_type == "interval_minutes" and interval_minutes < 1:
            raise ValueError("interval_minutes must be >= 1")
        interval_minutes = max(1, interval_minutes)

        raw_cron = (
            data.get("cron", data.get("cron_expr", data.get("expression")))
            if any(k in data for k in ("cron", "cron_expr", "expression"))
            else (existing or {}).get("cron", "")
        )
        cron_str = str(raw_cron or "").strip()
        if trigger_type == "cron":
            cron_str = validate_cron_expression(cron_str)
        elif cron_str:
            cron_str = validate_cron_expression(cron_str)

        raw_pids = data.get("profile_ids") if "profile_ids" in data else (existing or {}).get("profile_ids", [])
        if isinstance(raw_pids, str):
            profile_ids = [p.strip() for p in re.split(r"[\r\n,]+", raw_pids) if p.strip()]
        elif isinstance(raw_pids, (list, tuple)):
            profile_ids = [str(p).strip() for p in raw_pids if str(p or "").strip()]
        else:
            profile_ids = []

        raw_params = data.get("params") if "params" in data else (existing or {}).get("params", {})
        params = copy.deepcopy(raw_params) if isinstance(raw_params, dict) else {}

        now_iso = datetime.now().isoformat(timespec="seconds")
        sched_id = str(data.get("id") or (existing or {}).get("id") or "").strip() or f"sched-{uuid.uuid4().hex[:10]}"

        return {
            "id": sched_id,
            "name": name,
            "enabled": bool(data.get("enabled") if "enabled" in data else (existing or {}).get("enabled", True)),
            "trigger_type": trigger_type,
            "daily_time": daily_time,
            "weekdays": weekdays,
            "interval_minutes": interval_minutes,
            "cron": cron_str,
            "target_type": target_type,
            "target_id": str(data.get("target_id") if "target_id" in data else (existing or {}).get("target_id", "")).strip(),
            "profile_ids": profile_ids,
            "params": params,
            "last_run_at": str(data.get("last_run_at") if "last_run_at" in data else (existing or {}).get("last_run_at", "")),
            "last_run_date": str(data.get("last_run_date") if "last_run_date" in data else (existing or {}).get("last_run_date", "")),
            "last_run_minute": str(data.get("last_run_minute") if "last_run_minute" in data else (existing or {}).get("last_run_minute", "")),
            "last_status": str(data.get("last_status") if "last_status" in data else (existing or {}).get("last_status", "")),
            "last_summary": str(data.get("last_summary") if "last_summary" in data else (existing or {}).get("last_summary", "")),
            "run_count": max(0, int(data.get("run_count") if "run_count" in data else (existing or {}).get("run_count", 0) or 0)),
            "created_at": str((existing or {}).get("created_at") or data.get("created_at") or now_iso),
            "updated_at": now_iso,
        }

    def list_schedules(self, *, enabled_only: bool = False, target_type: str = "") -> list[dict[str, Any]]:
        target_filter = str(target_type or "").strip().lower()
        with self._lock:
            out: list[dict[str, Any]] = []
            for item in self.schedules:
                if enabled_only and not item.get("enabled", True):
                    continue
                if target_filter and str(item.get("target_type") or "").strip().lower() != target_filter:
                    continue
                out.append(copy.deepcopy(item))
            return out

    def get(self, schedule_id: str) -> dict[str, Any] | None:
        sid = str(schedule_id or "").strip()
        with self._lock:
            for item in self.schedules:
                if item.get("id") == sid:
                    return copy.deepcopy(item)
            return None

    def upsert(self, data: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(data, dict):
            raise ValueError("Schedule payload must be a dictionary")
        with self._lock:
            sid = str(data.get("id") or "").strip()
            existing_idx = next(
                (idx for idx, item in enumerate(self.schedules) if sid and item.get("id") == sid),
                None,
            )
            existing = self.schedules[existing_idx] if existing_idx is not None else None
            record = self._normalize_record(data, existing=existing)
            if existing_idx is not None:
                self.schedules[existing_idx] = record
            else:
                self.schedules.append(record)
            self.save()
            return copy.deepcopy(record)

    def remove(self, schedule_id: str) -> bool:
        sid = str(schedule_id or "").strip()
        with self._lock:
            before = len(self.schedules)
            self.schedules = [item for item in self.schedules if item.get("id") != sid]
            if len(self.schedules) != before:
                self.save()
                return True
            return False

    def _is_schedule_due(self, sched: dict[str, Any], current: datetime) -> bool:
        if not sched.get("enabled", True):
            return False

        trigger = str(sched.get("trigger_type") or "daily").strip().lower()
        today_str = current.strftime("%Y-%m-%d")
        last_date = str(sched.get("last_run_date") or "").strip()
        last_dt = _parse_iso_for_compare(str(sched.get("last_run_at") or ""), current)
        if not last_date and last_dt is not None:
            last_date = last_dt.strftime("%Y-%m-%d")

        if trigger == "daily":
            if last_date == today_str:
                return False
            hh, mm = [int(p) for p in _normalize_hhmm(sched.get("daily_time")).split(":", 1)]
            target = current.replace(hour=hh, minute=mm, second=0, microsecond=0)
            return current >= target

        if trigger == "weekdays":
            weekdays = set(sched.get("weekdays") or [])
            if current.weekday() not in weekdays:
                return False
            if last_date == today_str:
                return False
            hh, mm = [int(p) for p in _normalize_hhmm(sched.get("daily_time")).split(":", 1)]
            target = current.replace(hour=hh, minute=mm, second=0, microsecond=0)
            return current >= target

        if trigger == "interval_minutes":
            interval_sec = max(1, int(sched.get("interval_minutes") or 60)) * 60
            if last_dt is None:
                return True
            return (current - last_dt).total_seconds() >= interval_sec

        if trigger == "cron":
            expr = str(sched.get("cron") or "").strip()
            if not expr or not cron_matches(expr, current):
                return False
            cur_minute = current.strftime("%Y-%m-%dT%H:%M")
            last_minute = str(sched.get("last_run_minute") or "").strip()
            if not last_minute and last_dt is not None:
                last_minute = last_dt.strftime("%Y-%m-%dT%H:%M")
            return last_minute != cur_minute

        return False

    def evaluate_due(self, now: datetime | None = None) -> list[dict[str, Any]]:
        """Return copies of all enabled schedules that are currently due at *now*."""
        current = now or datetime.now()
        with self._lock:
            due: list[dict[str, Any]] = []
            for item in self.schedules:
                if self._is_schedule_due(item, current):
                    due.append(copy.deepcopy(item))
            return due

    def mark_ran(
        self,
        schedule_id: str,
        summary: str = "",
        status: str = "ok",
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """Record execution metadata for *schedule_id* and persist atomically."""
        sid = str(schedule_id or "").strip()
        current = now or datetime.now()
        with self._lock:
            for item in self.schedules:
                if item.get("id") == sid:
                    item["last_run_at"] = current.isoformat(timespec="seconds")
                    item["last_run_date"] = current.strftime("%Y-%m-%d")
                    item["last_run_minute"] = current.strftime("%Y-%m-%dT%H:%M")
                    item["last_status"] = str(status or "ok")
                    item["last_summary"] = str(summary or "")
                    item["run_count"] = int(item.get("run_count") or 0) + 1
                    item["updated_at"] = current.isoformat(timespec="seconds")
                    self.save()
                    return copy.deepcopy(item)
            raise KeyError(f"Schedule not found: {schedule_id!r}")
