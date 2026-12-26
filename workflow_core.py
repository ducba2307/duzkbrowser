from __future__ import annotations

import copy
import csv
import json
import os
import random
import re
import tempfile
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import suppress
from datetime import datetime
from pathlib import Path
from typing import Any, Callable


SUPPORTED_ACTIONS = (
    "goto",
    "wait",
    "click",
    "type",
    "scroll",
    "press",
    "screenshot",
    "eval_js",
    "wait_for_selector",
    "click_human",
    "type_human",
    "if_exists",
    "loop",
    "random_wait",
    "random_scroll",
    "random_goto",
    # Wave 3 actions
    "select_option",
    "upload_file",
    "wait_for_network_idle",
    "switch_tab",
    "extract_schema",
    "assert_health",
    "if_url_contains",
    "retry",
    "fill_2fa",
)

_VAR_PATTERN = re.compile(r"\{\{\s*([a-zA-Z0-9_.-]+)\s*\}\}")


def _require_non_empty_str(step: dict[str, Any], field: str, action: str, index: int) -> str:
    if field not in step or step[field] is None:
        raise ValueError(f"Step {index} ({action}): missing required field '{field}'")
    value = str(step[field]).strip()
    if not value:
        raise ValueError(f"Step {index} ({action}): field '{field}' must not be empty")
    return value


def _require_number(
    step: dict[str, Any],
    field: str,
    action: str,
    index: int,
    *,
    non_negative: bool = False,
) -> float:
    if field not in step or step[field] is None or isinstance(step[field], bool):
        raise ValueError(f"Step {index} ({action}): missing or invalid numeric field '{field}'")
    try:
        num = float(step[field])
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Step {index} ({action}): field '{field}' must be numeric") from exc
    if non_negative and num < 0:
        raise ValueError(f"Step {index} ({action}): field '{field}' must be >= 0")
    return num


def validate_workflow_steps(steps: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Validate and normalize a list of workflow step dictionaries.

    Raises ValueError if steps is not a list, any step is not a dict,
    an action is unsupported, or required fields are missing/invalid.
    """
    if not isinstance(steps, list):
        raise ValueError("steps must be a list of step dictionaries")

    normalized: list[dict[str, Any]] = []
    for idx, raw_step in enumerate(steps):
        if not isinstance(raw_step, dict):
            raise ValueError(f"Step {idx}: expected dict, got {type(raw_step).__name__}")

        action_raw = raw_step.get("action")
        if action_raw is None:
            raise ValueError(f"Step {idx}: missing required field 'action'")
        action = str(action_raw).strip().lower()
        if action not in SUPPORTED_ACTIONS:
            raise ValueError(
                f"Step {idx}: unsupported action {action!r}. "
                f"Supported: {', '.join(SUPPORTED_ACTIONS)}"
            )

        if action == "goto":
            step_out: dict[str, Any] = {
                "action": "goto",
                "url": _require_non_empty_str(raw_step, "url", action, idx),
            }
        elif action == "wait":
            step_out = {
                "action": "wait",
                "seconds": _require_number(raw_step, "seconds", action, idx, non_negative=True),
            }
        elif action == "click":
            step_out = {
                "action": "click",
                "selector": _require_non_empty_str(raw_step, "selector", action, idx),
            }
        elif action == "type":
            selector = _require_non_empty_str(raw_step, "selector", action, idx)
            if "text" not in raw_step or raw_step["text"] is None:
                raise ValueError(f"Step {idx} (type): missing required field 'text'")
            step_out = {
                "action": "type",
                "selector": selector,
                "text": str(raw_step["text"]),
            }
        elif action == "scroll":
            delta_y = _require_number(raw_step, "delta_y", action, idx)
            step_out = {
                "action": "scroll",
                "delta_y": int(delta_y) if delta_y.is_integer() else delta_y,
            }
        elif action == "press":
            step_out = {
                "action": "press",
                "key": _require_non_empty_str(raw_step, "key", action, idx),
            }
        elif action == "screenshot":
            step_out = {
                "action": "screenshot",
                "filename": _require_non_empty_str(raw_step, "filename", action, idx),
            }
        elif action == "eval_js":
            step_out = {
                "action": "eval_js",
                "script": _require_non_empty_str(raw_step, "script", action, idx),
            }
        elif action == "wait_for_selector":
            step_out = {
                "action": "wait_for_selector",
                "selector": _require_non_empty_str(raw_step, "selector", action, idx),
            }
            if "timeout_ms" in raw_step and raw_step["timeout_ms"] not in (None, ""):
                timeout_ms = _require_number(raw_step, "timeout_ms", action, idx, non_negative=True)
                step_out["timeout_ms"] = int(timeout_ms) if timeout_ms.is_integer() else timeout_ms
        elif action == "click_human":
            step_out = {
                "action": "click_human",
                "selector": _require_non_empty_str(raw_step, "selector", action, idx),
            }
        elif action == "type_human":
            selector = _require_non_empty_str(raw_step, "selector", action, idx)
            if "text" not in raw_step or raw_step["text"] is None:
                raise ValueError(f"Step {idx} (type_human): missing required field 'text'")
            step_out = {
                "action": "type_human",
                "selector": selector,
                "text": str(raw_step["text"]),
            }
            if "delay_ms" in raw_step and raw_step["delay_ms"] not in (None, ""):
                delay_ms = _require_number(raw_step, "delay_ms", action, idx, non_negative=True)
                step_out["delay_ms"] = int(delay_ms) if delay_ms.is_integer() else delay_ms
        elif action == "if_exists":
            selector = _require_non_empty_str(raw_step, "selector", action, idx)
            nested = raw_step.get("steps")
            if not isinstance(nested, list) or not nested:
                raise ValueError(f"Step {idx} (if_exists): 'steps' must be a non-empty list")
            step_out = {
                "action": "if_exists",
                "selector": selector,
                "steps": validate_workflow_steps(nested),
            }
            if raw_step.get("else_steps") is not None:
                if not isinstance(raw_step["else_steps"], list):
                    raise ValueError(f"Step {idx} (if_exists): 'else_steps' must be a list")
                step_out["else_steps"] = validate_workflow_steps(raw_step["else_steps"])
        elif action == "loop":
            count_val = _require_number(raw_step, "count", action, idx, non_negative=True)
            count_int = int(count_val)
            if count_int < 1 or count_int > 1000:
                raise ValueError(f"Step {idx} (loop): 'count' must be between 1 and 1000")
            nested = raw_step.get("steps")
            if not isinstance(nested, list) or not nested:
                raise ValueError(f"Step {idx} (loop): 'steps' must be a non-empty list")
            step_out = {
                "action": "loop",
                "count": count_int,
                "steps": validate_workflow_steps(nested),
            }
        elif action == "random_wait":
            min_s = _require_number(raw_step, "min_seconds", action, idx, non_negative=True)
            max_s = _require_number(raw_step, "max_seconds", action, idx, non_negative=True)
            if max_s < min_s:
                raise ValueError(f"Step {idx} (random_wait): 'max_seconds' must be >= 'min_seconds'")
            step_out = {
                "action": "random_wait",
                "min_seconds": min_s,
                "max_seconds": max_s,
            }
        elif action == "random_scroll":
            min_y = _require_number(raw_step, "min_y", action, idx)
            max_y = _require_number(raw_step, "max_y", action, idx)
            if max_y < min_y:
                raise ValueError(f"Step {idx} (random_scroll): 'max_y' must be >= 'min_y'")
            step_out = {
                "action": "random_scroll",
                "min_y": int(min_y) if min_y.is_integer() else min_y,
                "max_y": int(max_y) if max_y.is_integer() else max_y,
            }
        elif action == "random_goto":
            urls_raw = raw_step.get("urls")
            if not isinstance(urls_raw, list) or not urls_raw:
                raise ValueError(f"Step {idx} (random_goto): 'urls' must be a non-empty list")
            cleaned_urls = [str(u).strip() for u in urls_raw if str(u or "").strip()]
            if not cleaned_urls:
                raise ValueError(f"Step {idx} (random_goto): 'urls' must contain at least one URL")
            step_out = {
                "action": "random_goto",
                "urls": cleaned_urls,
            }
        elif action == "select_option":
            selector = _require_non_empty_str(raw_step, "selector", action, idx)
            step_out = {"action": "select_option", "selector": selector}
            if raw_step.get("value") is not None and str(raw_step.get("value")).strip() != "":
                step_out["value"] = str(raw_step["value"])
            elif raw_step.get("label") is not None and str(raw_step.get("label")).strip() != "":
                step_out["label"] = str(raw_step["label"])
            elif raw_step.get("index") is not None and not isinstance(raw_step.get("index"), bool):
                idx_val = _require_number(raw_step, "index", action, idx, non_negative=True)
                step_out["index"] = int(idx_val)
            else:
                raise ValueError(f"Step {idx} (select_option): require 'value', 'label', or 'index'")
        elif action == "upload_file":
            selector = str(raw_step.get("selector") or "input[type='file']").strip()
            raw_files = raw_step.get("file_paths")
            if raw_files is None and raw_step.get("file_path") is not None:
                raw_files = [raw_step.get("file_path")]
            if isinstance(raw_files, str):
                raw_files = [raw_files]
            if not isinstance(raw_files, list) or not raw_files:
                raise ValueError(f"Step {idx} (upload_file): 'file_paths' must be a non-empty list")
            cleaned_files = [str(f).strip() for f in raw_files if str(f or "").strip()]
            if not cleaned_files:
                raise ValueError(f"Step {idx} (upload_file): 'file_paths' must not be empty")
            step_out = {
                "action": "upload_file",
                "selector": selector or "input[type='file']",
                "file_paths": cleaned_files,
            }
        elif action == "wait_for_network_idle":
            step_out = {"action": "wait_for_network_idle"}
            t_ms = 10_000
            if raw_step.get("timeout_ms") not in (None, ""):
                t_ms = int(_require_number(raw_step, "timeout_ms", action, idx, non_negative=True))
            i_ms = 500
            if raw_step.get("idle_ms") not in (None, ""):
                i_ms = max(50, int(_require_number(raw_step, "idle_ms", action, idx, non_negative=True)))
            step_out["timeout_ms"] = t_ms
            step_out["idle_ms"] = i_ms
        elif action == "switch_tab":
            step_out = {"action": "switch_tab"}
            has_target = False
            if raw_step.get("tab_index") not in (None, ""):
                t_idx = int(_require_number(raw_step, "tab_index", action, idx, non_negative=True))
                step_out["tab_index"] = t_idx
                has_target = True
            url_sub = str(raw_step.get("url_contains") or "").strip()
            if url_sub:
                step_out["url_contains"] = url_sub
                has_target = True
            if not has_target:
                raise ValueError(f"Step {idx} (switch_tab): require 'tab_index' or 'url_contains'")
        elif action == "extract_schema":
            from duzk_engine import aria_snapshot as aria_snap

            schema = raw_step.get("schema")
            if not isinstance(schema, dict):
                raise ValueError(f"Step {idx} (extract_schema): 'schema' must be an object")
            ok_schema, schema_err = aria_snap.validate_extract_schema(schema)
            if not ok_schema:
                raise ValueError(f"Step {idx} (extract_schema): {schema_err}")
            step_out = {"action": "extract_schema", "schema": copy.deepcopy(schema)}
            if raw_step.get("save_as"):
                step_out["save_as"] = str(raw_step["save_as"]).strip()
        elif action == "assert_health":
            step_out = {
                "action": "assert_health",
                "platform": str(raw_step.get("platform") or "").strip(),
            }
        elif action == "if_url_contains":
            substring = _require_non_empty_str(raw_step, "substring", action, idx)
            nested = raw_step.get("steps")
            if not isinstance(nested, list) or not nested:
                raise ValueError(f"Step {idx} (if_url_contains): 'steps' must be a non-empty list")
            step_out = {
                "action": "if_url_contains",
                "substring": substring,
                "steps": validate_workflow_steps(nested),
            }
            if raw_step.get("else_steps") is not None:
                if not isinstance(raw_step["else_steps"], list):
                    raise ValueError(f"Step {idx} (if_url_contains): 'else_steps' must be a list")
                step_out["else_steps"] = validate_workflow_steps(raw_step["else_steps"])
        elif action == "retry":
            attempts_val = _require_number(raw_step, "attempts", action, idx, non_negative=True)
            attempts_int = int(attempts_val)
            if attempts_int < 1 or attempts_int > 10:
                raise ValueError(f"Step {idx} (retry): 'attempts' must be between 1 and 10")
            nested = raw_step.get("steps")
            if not isinstance(nested, list) or not nested:
                raise ValueError(f"Step {idx} (retry): 'steps' must be a non-empty list")
            delay_s = 1.0
            if raw_step.get("delay_sec") not in (None, ""):
                delay_s = _require_number(raw_step, "delay_sec", action, idx, non_negative=True)
            step_out = {
                "action": "retry",
                "attempts": attempts_int,
                "delay_sec": delay_s,
                "steps": validate_workflow_steps(nested),
            }
        elif action == "fill_2fa":
            selector = str(raw_step.get("selector") or "").strip() or (
                'input[name="approvals_code"], input[autocomplete="one-time-code"], '
                'input[name*="code" i], input[name*="otp" i], input[inputmode="numeric"]'
            )
            step_out = {
                "action": "fill_2fa",
                "selector": selector,
                "secret": str(raw_step.get("secret") or "").strip(),
                "press_enter": bool(raw_step.get("press_enter", False)),
                "submit_selector": str(raw_step.get("submit_selector") or "").strip(),
            }
        else:  # pragma: no cover - guarded by SUPPORTED_ACTIONS check
            raise ValueError(f"Step {idx}: unsupported action {action!r}")

        normalized.append(step_out)

    return normalized


def builtin_presets() -> list[dict[str, Any]]:
    """Return ready-to-use built-in workflow preset templates (core + social warm-up)."""
    presets = [
        {
            "id": "preset-ip-fingerprint",
            "name": "Kiểm tra IP & Fingerprint",
            "description": "Mở trang kiểm tra IP/WebRTC/Fingerprint và chụp ảnh kết quả.",
            "builtin": True,
            "created_at": "2026-01-01T00:00:00",
            "steps": [
                {"action": "goto", "url": "https://browserleaks.com/ip"},
                {"action": "wait", "seconds": 3},
                {"action": "scroll", "delta_y": 400},
                {"action": "wait", "seconds": 1},
                {"action": "screenshot", "filename": "ip_fingerprint_check.png"},
            ],
        },
        {
            "id": "preset-google-warmup",
            "name": "Làm ấm Google Search",
            "description": "Truy cập Google, tìm kiếm từ khóa tự nhiên và cuộn trang để làm ấm profile.",
            "builtin": True,
            "created_at": "2026-01-01T00:00:00",
            "steps": [
                {"action": "goto", "url": "https://www.google.com"},
                {"action": "wait", "seconds": 2},
                {"action": "type", "selector": "textarea[name='q']", "text": "tin tức công nghệ hôm nay"},
                {"action": "press", "key": "Enter"},
                {"action": "wait", "seconds": 3},
                {"action": "scroll", "delta_y": 600},
                {"action": "wait", "seconds": 2},
                {"action": "scroll", "delta_y": 500},
            ],
        },
        {
            "id": "preset-webpage-screenshot",
            "name": "Chụp ảnh trang web",
            "description": "Đi tới URL chỉ định, chờ tải trang, cuộn nhẹ và lưu ảnh chụp màn hình.",
            "builtin": True,
            "created_at": "2026-01-01T00:00:00",
            "steps": [
                {"action": "goto", "url": "https://example.com"},
                {"action": "wait", "seconds": 2},
                {"action": "eval_js", "script": "document.title"},
                {"action": "screenshot", "filename": "webpage_capture.png"},
            ],
        },
        {
            "id": "preset-cookie-robot-vn",
            "name": "Cookie Robot VN (Pre-Login)",
            "description": "Nuôi cookie tự nhiên trên các trang tin tức & TMĐT Việt Nam (VnExpress, TuoiTre, Wikipedia, Tiki) trước khi đăng nhập tài khoản.",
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
            "description": "Nuôi cookie quốc tế tự nhiên (Wikipedia EN, BBC, Reddit, Amazon) kèm tự động bấm đồng ý cookie banner trước khi đăng nhập.",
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
                    "steps": [{"action": "click_human", "selector": "button:has-text('Accept'), button:has-text('I agree'), button[id*='accept' i]"}],
                },
                {"action": "random_scroll", "min_y": 400, "max_y": 900},
                {"action": "goto", "url": "https://www.reddit.com"},
                {"action": "random_wait", "min_seconds": 1.5, "max_seconds": 3.5},
            ],
        },
    ]
    for preset in presets:
        preset["steps"] = validate_workflow_steps(preset["steps"])

    from warmup_presets import social_warmup_presets

    seen_ids = {str(p.get("id") or "") for p in presets}
    for sp in social_warmup_presets():
        sp_id = str(sp.get("id") or "")
        if sp_id and sp_id not in seen_ids:
            presets.append(sp)
            seen_ids.add(sp_id)

    return presets


class WorkflowStore:
    """JSON-backed store for user-created workflow templates."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self._lock = threading.RLock()
        self.workflows: list[dict[str, Any]] = []
        self.load()

    @staticmethod
    def builtin_presets() -> list[dict[str, Any]]:
        return builtin_presets()

    def load(self) -> list[dict[str, Any]]:
        with self._lock:
            if not self.path.exists():
                self.workflows = []
                return []
            raw = self.path.read_text(encoding="utf-8").strip()
            if not raw:
                self.workflows = []
                return []
            data = json.loads(raw)
            items = data.get("workflows", []) if isinstance(data, dict) else data
            if not isinstance(items, list):
                raise ValueError("Invalid workflow store format: expected list or {'workflows': [...]}")
            loaded: list[dict[str, Any]] = []
            for item in items:
                if not isinstance(item, dict):
                    continue
                loaded.append(self._normalize_record(item))
            self.workflows = loaded
            return self.list()

    def save(self) -> None:
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            payload = {"workflows": self.workflows}
            fd, tmp_path = tempfile.mkstemp(
                prefix=".workflows_",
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

    def _normalize_record(self, item: dict[str, Any]) -> dict[str, Any]:
        wf_id = str(item.get("id") or "").strip() or f"wf-{uuid.uuid4().hex[:10]}"
        name = str(item.get("name") or "").strip()
        if not name:
            raise ValueError("Workflow name must not be empty")
        description = str(item.get("description") or "").strip()
        steps = validate_workflow_steps(item.get("steps", []))
        created_at = str(item.get("created_at") or "").strip() or datetime.now().isoformat(timespec="seconds")
        return {
            "id": wf_id,
            "name": name,
            "description": description,
            "steps": steps,
            "created_at": created_at,
        }

    def list(self) -> list[dict[str, Any]]:
        with self._lock:
            return copy.deepcopy(self.workflows)

    def get(self, workflow_id: str) -> dict[str, Any] | None:
        with self._lock:
            for wf in self.workflows:
                if wf["id"] == workflow_id:
                    return copy.deepcopy(wf)
            return None

    def create(
        self,
        name: str,
        steps: list[dict[str, Any]],
        description: str = "",
        workflow_id: str | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            record = self._normalize_record(
                {
                    "id": workflow_id,
                    "name": name,
                    "description": description,
                    "steps": steps,
                    "created_at": datetime.now().isoformat(timespec="seconds"),
                }
            )
            if any(wf["id"] == record["id"] for wf in self.workflows):
                raise ValueError(f"Workflow id already exists: {record['id']!r}")
            self.workflows.append(record)
            self.save()
            return copy.deepcopy(record)

    def update(
        self,
        workflow_id: str,
        *,
        name: str | None = None,
        description: str | None = None,
        steps: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            for idx, wf in enumerate(self.workflows):
                if wf["id"] == workflow_id:
                    candidate = copy.deepcopy(wf)
                    if name is not None:
                        candidate["name"] = name
                    if description is not None:
                        candidate["description"] = description
                    if steps is not None:
                        candidate["steps"] = steps
                    normalized = self._normalize_record(candidate)
                    self.workflows[idx] = normalized
                    self.save()
                    return copy.deepcopy(normalized)
            raise KeyError(f"Workflow not found: {workflow_id!r}")

    def delete(self, workflow_id: str) -> bool:
        with self._lock:
            before = len(self.workflows)
            self.workflows = [wf for wf in self.workflows if wf["id"] != workflow_id]
            if len(self.workflows) == before:
                return False
            self.save()
            return True


def _emit_log(on_log: Callable[[str], None] | None, message: str) -> None:
    if on_log is not None:
        with suppress(Exception):
            on_log(message)


def _resolve_screenshot_path(filename: str, screenshot_dir: str | Path | None) -> str:
    if screenshot_dir is not None:
        base_dir = Path(screenshot_dir)
        base_dir.mkdir(parents=True, exist_ok=True)
        safe_name = Path(filename).name
        return str(base_dir / safe_name)
    out_path = Path(filename)
    if out_path.parent != Path("."):
        out_path.parent.mkdir(parents=True, exist_ok=True)
    return str(out_path)


def substitute_variables(value: str, variables: dict[str, Any] | None) -> str:
    """Replace {{key}} placeholders in *value* using *variables*."""
    if not variables or "{{" not in value:
        return value

    def _replace(match: re.Match[str]) -> str:
        key = match.group(1)
        if key in variables and variables[key] is not None:
            return str(variables[key])
        return match.group(0)

    return _VAR_PATTERN.sub(_replace, value)


def load_variables_file(path: str | Path) -> list[dict[str, str]]:
    """Load variable rows from a CSV or JSON file for workflow substitution."""
    file_path = Path(path)
    if not file_path.is_file():
        raise FileNotFoundError(f"Variables file not found: {file_path}")
    suffix = file_path.suffix.lower()
    if suffix == ".json":
        data = json.loads(file_path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return [{str(k): "" if v is None else str(v) for k, v in data.items()}]
        if isinstance(data, list):
            rows: list[dict[str, str]] = []
            for item in data:
                if isinstance(item, dict):
                    rows.append({str(k): "" if v is None else str(v) for k, v in item.items()})
            return rows
        raise ValueError("JSON variables file must contain an object or list of objects")
    if suffix == ".csv":
        with file_path.open("r", encoding="utf-8-sig", newline="") as fh:
            reader = csv.DictReader(fh)
            return [
                {str(k): "" if v is None else str(v) for k, v in row.items() if k is not None}
                for row in reader
            ]
    raise ValueError("Unsupported variables file format (use .csv or .json)")


def _selector_exists(page: Any, selector: str) -> bool:
    if hasattr(page, "query_selector"):
        try:
            return page.query_selector(selector) is not None
        except Exception:
            pass
    if hasattr(page, "locator"):
        try:
            return int(page.locator(selector).count()) > 0
        except Exception:
            pass
    return False


def _human_click(page: Any, selector: str) -> None:
    if hasattr(page, "hover"):
        with suppress(Exception):
            page.hover(selector)
            time.sleep(random.uniform(0.03, 0.09))
    page.click(selector)


def _human_type(page: Any, selector: str, text: str, delay_ms: float = 65) -> None:
    if hasattr(page, "click"):
        with suppress(Exception):
            page.click(selector)
    if hasattr(page, "type"):
        try:
            page.type(selector, text, delay=delay_ms)
            return
        except TypeError:
            page.type(selector, text)
            return
    page.fill(selector, text)


def execute_playwright_workflow(
    page: Any,
    steps: list[dict[str, Any]],
    on_log: Callable[[str], None] | None = None,
    stop_event: Any = None,
    screenshot_dir: str | Path | None = None,
    variables: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Execute validated workflow steps sequentially on a Playwright Page."""
    normalized_steps = validate_workflow_steps(steps)
    total = len(normalized_steps)
    completed = 0
    screenshots: list[str] = []
    extracted_items: list[dict[str, Any]] = []
    active_page = page

    def _sleep_cancelable(seconds: float) -> bool:
        if seconds <= 0:
            return False
        if stop_event is not None:
            return bool(stop_event.wait(seconds))
        time.sleep(seconds)
        return False

    for idx, step in enumerate(normalized_steps, start=1):
        if stop_event is not None and stop_event.is_set():
            _emit_log(on_log, f"Workflow stopped before step {idx}/{total}")
            return {
                "ok": False,
                "stopped": True,
                "completed": completed,
                "total": total,
                "screenshots": screenshots,
                "error": "Workflow stopped by user",
            }

        action = step["action"]
        _emit_log(on_log, f"[{idx}/{total}] Running {action}")

        try:
            if action == "goto":
                active_page.goto(substitute_variables(step["url"], variables))
            elif action == "wait":
                if _sleep_cancelable(float(step["seconds"])):
                    _emit_log(on_log, f"Workflow stopped during wait at step {idx}/{total}")
                    return {
                        "ok": False,
                        "stopped": True,
                        "completed": completed,
                        "total": total,
                        "screenshots": screenshots,
                        "error": "Workflow stopped by user",
                    }
            elif action == "click":
                active_page.click(substitute_variables(step["selector"], variables))
            elif action == "type":
                active_page.fill(
                    substitute_variables(step["selector"], variables),
                    substitute_variables(step["text"], variables),
                )
            elif action == "scroll":
                active_page.mouse.wheel(0, step["delta_y"])
            elif action == "press":
                active_page.keyboard.press(substitute_variables(step["key"], variables))
            elif action == "screenshot":
                out_path = _resolve_screenshot_path(
                    substitute_variables(step["filename"], variables), screenshot_dir
                )
                active_page.screenshot(path=out_path)
                screenshots.append(out_path)
            elif action == "eval_js":
                active_page.evaluate(substitute_variables(step["script"], variables))
            elif action == "wait_for_selector":
                sel = substitute_variables(step["selector"], variables)
                timeout_ms = step.get("timeout_ms", 10_000)
                if hasattr(active_page, "wait_for_selector"):
                    active_page.wait_for_selector(sel, timeout=timeout_ms)
                else:
                    # Fallback for simple mocks
                    _selector_exists(active_page, sel)
            elif action == "click_human":
                _human_click(active_page, substitute_variables(step["selector"], variables))
            elif action == "type_human":
                _human_type(
                    active_page,
                    substitute_variables(step["selector"], variables),
                    substitute_variables(step["text"], variables),
                    delay_ms=float(step.get("delay_ms", 65)),
                )
            elif action == "select_option":
                sel = substitute_variables(step["selector"], variables)
                loc = active_page.locator(sel).first if hasattr(active_page, "locator") else active_page
                if "value" in step:
                    opt_val = substitute_variables(step["value"], variables)
                    if hasattr(loc, "select_option"):
                        loc.select_option(value=opt_val)
                    else:
                        active_page.select_option(sel, value=opt_val)
                elif "label" in step:
                    opt_lbl = substitute_variables(step["label"], variables)
                    if hasattr(loc, "select_option"):
                        loc.select_option(label=opt_lbl)
                    else:
                        active_page.select_option(sel, label=opt_lbl)
                else:
                    opt_idx = int(step["index"])
                    if hasattr(loc, "select_option"):
                        loc.select_option(index=opt_idx)
                    else:
                        active_page.select_option(sel, index=opt_idx)
            elif action == "upload_file":
                sel = substitute_variables(step["selector"], variables)
                resolved_files = [
                    substitute_variables(fp, variables) for fp in (step.get("file_paths") or [])
                ]
                for fp in resolved_files:
                    if not Path(fp).is_file():
                        raise FileNotFoundError(f"Upload file not found: {fp}")
                files_arg: Any = resolved_files if len(resolved_files) > 1 else resolved_files[0]
                if hasattr(active_page, "locator"):
                    active_page.locator(sel).first.set_input_files(files_arg)
                else:
                    active_page.set_input_files(sel, files_arg)
            elif action == "wait_for_network_idle":
                from duzk_engine import aria_snapshot as aria_snap

                t_ms = int(step.get("timeout_ms") or 10_000)
                i_ms = int(step.get("idle_ms") or 500)
                if hasattr(active_page, "on") and hasattr(active_page, "remove_listener"):
                    aria_snap.wait_for_network_idle_page(active_page, timeout_ms=t_ms, idle_ms=i_ms)
                elif hasattr(active_page, "wait_for_load_state"):
                    with suppress(Exception):
                        active_page.wait_for_load_state("networkidle", timeout=t_ms)
            elif action == "switch_tab":
                ctx = getattr(active_page, "context", None)
                pages = list(getattr(ctx, "pages", None) or []) if ctx is not None else []
                if not pages:
                    raise RuntimeError("No tabs available in browser context")
                chosen = None
                if step.get("url_contains"):
                    needle = substitute_variables(step["url_contains"], variables).lower()
                    for candidate in pages:
                        if needle in str(getattr(candidate, "url", "") or "").lower():
                            chosen = candidate
                            break
                    if chosen is None:
                        raise RuntimeError(f"No tab URL matching {needle!r}")
                else:
                    t_idx = int(step.get("tab_index") or 0)
                    if not 0 <= t_idx < len(pages):
                        raise IndexError(f"tab_index {t_idx} out of range (tabs={len(pages)})")
                    chosen = pages[t_idx]
                with suppress(Exception):
                    chosen.bring_to_front()
                active_page = chosen
            elif action == "extract_schema":
                from duzk_engine import aria_snapshot as aria_snap

                raw_aria = ""
                if hasattr(active_page, "locator"):
                    root_loc = active_page.locator(":root")
                    if hasattr(root_loc, "aria_snapshot"):
                        raw_aria = str(root_loc.aria_snapshot() or "")
                _, refs = aria_snap.annotate_aria_snapshot(raw_aria)
                extracted = aria_snap.extract_deterministic(step["schema"], refs)
                extracted_items.append(
                    {
                        "url": str(getattr(active_page, "url", "") or ""),
                        "save_as": str(step.get("save_as") or f"step_{idx}"),
                        "data": extracted,
                    }
                )
            elif action == "assert_health":
                import creator_ops

                health = creator_ops.check_page_health_playwright(
                    active_page, platform=str(step.get("platform") or "")
                )
                status_val = str(health.get("status") or "Live")
                if status_val in ("Checkpoint", "Die", "Chưa đăng nhập", "Bị hạn chế"):
                    raise RuntimeError(f"Account {status_val}: {health.get('reason') or ''}".strip())
            elif action == "fill_2fa":
                import account_vault

                raw_sec = substitute_variables(str(step.get("secret") or ""), variables).strip()
                if not raw_sec and isinstance(variables, dict):
                    raw_sec = str(
                        variables.get("account_2fa_secret")
                        or variables.get("totp_secret")
                        or ""
                    ).strip()
                if not raw_sec:
                    raise ValueError("fill_2fa: hồ sơ chưa cấu hình 2FA secret.")
                otp_code, _rem = account_vault.generate_totp(raw_sec)
                sel = substitute_variables(step["selector"], variables)
                _human_type(active_page, sel, otp_code, delay_ms=55)
                submit_sel = substitute_variables(str(step.get("submit_selector") or ""), variables).strip()
                if submit_sel:
                    _human_click(active_page, submit_sel)
                elif step.get("press_enter"):
                    if hasattr(active_page, "keyboard") and hasattr(active_page.keyboard, "press"):
                        active_page.keyboard.press("Enter")
                    elif hasattr(active_page, "press"):
                        active_page.press(sel, "Enter")
                if on_log:
                    on_log(f"[{idx}/{total}] fill_2fa -> đã điền mã OTP 6 số vào {sel}")
            elif action == "if_exists":
                sel = substitute_variables(step["selector"], variables)
                branch = step["steps"] if _selector_exists(active_page, sel) else step.get("else_steps", [])
                if branch:
                    sub_res = execute_playwright_workflow(
                        active_page,
                        branch,
                        on_log=on_log,
                        stop_event=stop_event,
                        screenshot_dir=screenshot_dir,
                        variables=variables,
                    )
                    screenshots.extend(sub_res.get("screenshots", []))
                    if sub_res.get("extracted"):
                        extracted_items.extend(sub_res["extracted"])
                    if not sub_res.get("ok"):
                        return {
                            "ok": False,
                            "stopped": sub_res.get("stopped", False),
                            "completed": completed,
                            "total": total,
                            "screenshots": screenshots,
                            "error": sub_res.get("error", "if_exists branch failed"),
                        }
            elif action == "if_url_contains":
                needle = substitute_variables(step["substring"], variables).lower()
                cur_url = str(getattr(active_page, "url", "") or "").lower()
                branch = step["steps"] if needle in cur_url else step.get("else_steps", [])
                if branch:
                    sub_res = execute_playwright_workflow(
                        active_page,
                        branch,
                        on_log=on_log,
                        stop_event=stop_event,
                        screenshot_dir=screenshot_dir,
                        variables=variables,
                    )
                    screenshots.extend(sub_res.get("screenshots", []))
                    if sub_res.get("extracted"):
                        extracted_items.extend(sub_res["extracted"])
                    if not sub_res.get("ok"):
                        return {
                            "ok": False,
                            "stopped": sub_res.get("stopped", False),
                            "completed": completed,
                            "total": total,
                            "screenshots": screenshots,
                            "error": sub_res.get("error", "if_url_contains branch failed"),
                        }
            elif action == "loop":
                for iteration in range(1, int(step["count"]) + 1):
                    loop_vars = dict(variables or {})
                    loop_vars["loop_index"] = iteration
                    sub_res = execute_playwright_workflow(
                        active_page,
                        step["steps"],
                        on_log=on_log,
                        stop_event=stop_event,
                        screenshot_dir=screenshot_dir,
                        variables=loop_vars,
                    )
                    screenshots.extend(sub_res.get("screenshots", []))
                    if sub_res.get("extracted"):
                        extracted_items.extend(sub_res["extracted"])
                    if not sub_res.get("ok"):
                        return {
                            "ok": False,
                            "stopped": sub_res.get("stopped", False),
                            "completed": completed,
                            "total": total,
                            "screenshots": screenshots,
                            "error": sub_res.get("error", f"loop iteration {iteration} failed"),
                        }
            elif action == "retry":
                attempts = int(step["attempts"])
                delay_sec = float(step.get("delay_sec") or 0.0)
                last_err = "Retry attempts exhausted"
                sub_ok = False
                for attempt in range(1, attempts + 1):
                    sub_res = execute_playwright_workflow(
                        active_page,
                        step["steps"],
                        on_log=on_log,
                        stop_event=stop_event,
                        screenshot_dir=screenshot_dir,
                        variables=variables,
                    )
                    screenshots.extend(sub_res.get("screenshots", []))
                    if sub_res.get("extracted"):
                        extracted_items.extend(sub_res["extracted"])
                    if sub_res.get("ok"):
                        sub_ok = True
                        break
                    if sub_res.get("stopped"):
                        return {
                            "ok": False,
                            "stopped": True,
                            "completed": completed,
                            "total": total,
                            "screenshots": screenshots,
                            "error": sub_res.get("error", "Workflow stopped by user"),
                        }
                    last_err = str(sub_res.get("error") or last_err)
                    if attempt < attempts and _sleep_cancelable(delay_sec):
                        return {
                            "ok": False,
                            "stopped": True,
                            "completed": completed,
                            "total": total,
                            "screenshots": screenshots,
                            "error": "Workflow stopped by user",
                        }
                if not sub_ok:
                    raise RuntimeError(last_err)
            elif action == "random_wait":
                seconds = random.uniform(float(step["min_seconds"]), float(step["max_seconds"]))
                if _sleep_cancelable(seconds):
                    _emit_log(on_log, f"Workflow stopped during random_wait at step {idx}/{total}")
                    return {
                        "ok": False,
                        "stopped": True,
                        "completed": completed,
                        "total": total,
                        "screenshots": screenshots,
                        "error": "Workflow stopped by user",
                    }
            elif action == "random_scroll":
                total_y = random.uniform(float(step["min_y"]), float(step["max_y"]))
                chunks = random.randint(2, 4)
                chunk_y = total_y / chunks
                for _ in range(chunks):
                    active_page.mouse.wheel(0, round(chunk_y, 1))
                    if _sleep_cancelable(random.uniform(0.08, 0.22)):
                        return {
                            "ok": False,
                            "stopped": True,
                            "completed": completed,
                            "total": total,
                            "screenshots": screenshots,
                            "error": "Workflow stopped by user",
                        }
            elif action == "random_goto":
                chosen_url = random.choice(step["urls"])
                active_page.goto(substitute_variables(chosen_url, variables))
        except Exception as exc:
            _emit_log(on_log, f"[{idx}/{total}] Failed {action}: {exc}")
            return {
                "ok": False,
                "completed": completed,
                "total": total,
                "screenshots": screenshots,
                "error": str(exc),
            }

        completed += 1
        _emit_log(on_log, f"[{idx}/{total}] Completed {action}")

    result_payload: dict[str, Any] = {
        "ok": True,
        "completed": completed,
        "total": total,
        "screenshots": screenshots,
    }
    if extracted_items:
        result_payload["extracted"] = extracted_items
    return result_payload


def run_batch_workflow(
    profile_ids: list[str],
    steps: list[dict[str, Any]],
    worker_fn: Callable[[str, list[dict[str, Any]], dict[str, Any] | None], dict[str, Any]],
    *,
    variables_rows: list[dict[str, Any]] | None = None,
    max_concurrency: int = 2,
    stop_event: Any = None,
) -> dict[str, Any]:
    """Run a validated workflow across multiple profiles with bounded concurrency."""
    validated = validate_workflow_steps(steps)
    ids = [pid for pid in profile_ids if pid]
    if not ids:
        return {"ok": True, "total": 0, "succeeded": 0, "failed": 0, "results": {}}

    concurrency = max(1, int(max_concurrency))
    results: dict[str, dict[str, Any]] = {}

    def _run_one(index: int, pid: str) -> tuple[str, dict[str, Any]]:
        if stop_event is not None and stop_event.is_set():
            return pid, {"ok": False, "stopped": True, "error": "Batch stopped by user"}
        row_vars = None
        if variables_rows:
            row_vars = variables_rows[index % len(variables_rows)]
        try:
            res = worker_fn(pid, copy.deepcopy(validated), row_vars)
            return pid, res if isinstance(res, dict) else {"ok": bool(res)}
        except Exception as exc:
            return pid, {"ok": False, "error": str(exc)}

    with ThreadPoolExecutor(max_workers=min(concurrency, len(ids))) as pool:
        futures = [pool.submit(_run_one, idx, pid) for idx, pid in enumerate(ids)]
        for fut in as_completed(futures):
            pid, res = fut.result()
            results[pid] = res

    succeeded = sum(1 for r in results.values() if r.get("ok"))
    failed = len(results) - succeeded
    return {
        "ok": failed == 0,
        "total": len(ids),
        "succeeded": succeeded,
        "failed": failed,
        "results": results,
    }


def resolve_workflow_or_preset(
    target_id: str,
    workflow_store: WorkflowStore | None = None,
) -> dict[str, Any] | None:
    """Look up a workflow or built-in preset by ID across WorkflowStore and presets."""
    clean_id = str(target_id or "").strip()
    if not clean_id:
        return None
    if workflow_store is not None:
        found = workflow_store.get(clean_id)
        if found is not None:
            return found
    for preset in builtin_presets():
        if str(preset.get("id") or "") == clean_id:
            return copy.deepcopy(preset)
    with suppress(Exception):
        import warmup_presets

        for preset in warmup_presets.cookie_robot_presets():
            if str(preset.get("id") or "") == clean_id:
                return copy.deepcopy(preset)
    return None
