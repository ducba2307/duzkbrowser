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
                page.goto(substitute_variables(step["url"], variables))
            elif action == "wait":
                seconds = step["seconds"]
                if stop_event is not None:
                    if stop_event.wait(seconds):
                        _emit_log(on_log, f"Workflow stopped during wait at step {idx}/{total}")
                        return {
                            "ok": False,
                            "stopped": True,
                            "completed": completed,
                            "total": total,
                            "screenshots": screenshots,
                            "error": "Workflow stopped by user",
                        }
                else:
                    time.sleep(seconds)
            elif action == "click":
                page.click(substitute_variables(step["selector"], variables))
            elif action == "type":
                page.fill(
                    substitute_variables(step["selector"], variables),
                    substitute_variables(step["text"], variables),
                )
            elif action == "scroll":
                page.mouse.wheel(0, step["delta_y"])
            elif action == "press":
                page.keyboard.press(substitute_variables(step["key"], variables))
            elif action == "screenshot":
                out_path = _resolve_screenshot_path(
                    substitute_variables(step["filename"], variables), screenshot_dir
                )
                page.screenshot(path=out_path)
                screenshots.append(out_path)
            elif action == "eval_js":
                page.evaluate(substitute_variables(step["script"], variables))
            elif action == "wait_for_selector":
                sel = substitute_variables(step["selector"], variables)
                timeout_ms = step.get("timeout_ms", 10_000)
                if hasattr(page, "wait_for_selector"):
                    page.wait_for_selector(sel, timeout=timeout_ms)
                else:
                    # Fallback for simple mocks
                    _selector_exists(page, sel)
            elif action == "click_human":
                _human_click(page, substitute_variables(step["selector"], variables))
            elif action == "type_human":
                _human_type(
                    page,
                    substitute_variables(step["selector"], variables),
                    substitute_variables(step["text"], variables),
                    delay_ms=float(step.get("delay_ms", 65)),
                )
            elif action == "if_exists":
                sel = substitute_variables(step["selector"], variables)
                branch = step["steps"] if _selector_exists(page, sel) else step.get("else_steps", [])
                if branch:
                    sub_res = execute_playwright_workflow(
                        page,
                        branch,
                        on_log=on_log,
                        stop_event=stop_event,
                        screenshot_dir=screenshot_dir,
                        variables=variables,
                    )
                    screenshots.extend(sub_res.get("screenshots", []))
                    if not sub_res.get("ok"):
                        return {
                            "ok": False,
                            "stopped": sub_res.get("stopped", False),
                            "completed": completed,
                            "total": total,
                            "screenshots": screenshots,
                            "error": sub_res.get("error", "if_exists branch failed"),
                        }
            elif action == "loop":
                for iteration in range(1, int(step["count"]) + 1):
                    loop_vars = dict(variables or {})
                    loop_vars["loop_index"] = iteration
                    sub_res = execute_playwright_workflow(
                        page,
                        step["steps"],
                        on_log=on_log,
                        stop_event=stop_event,
                        screenshot_dir=screenshot_dir,
                        variables=loop_vars,
                    )
                    screenshots.extend(sub_res.get("screenshots", []))
                    if not sub_res.get("ok"):
                        return {
                            "ok": False,
                            "stopped": sub_res.get("stopped", False),
                            "completed": completed,
                            "total": total,
                            "screenshots": screenshots,
                            "error": sub_res.get("error", f"loop iteration {iteration} failed"),
                        }
            elif action == "random_wait":
                seconds = random.uniform(float(step["min_seconds"]), float(step["max_seconds"]))
                if stop_event is not None:
                    if stop_event.wait(seconds):
                        _emit_log(on_log, f"Workflow stopped during random_wait at step {idx}/{total}")
                        return {
                            "ok": False,
                            "stopped": True,
                            "completed": completed,
                            "total": total,
                            "screenshots": screenshots,
                            "error": "Workflow stopped by user",
                        }
                else:
                    time.sleep(seconds)
            elif action == "random_scroll":
                total_y = random.uniform(float(step["min_y"]), float(step["max_y"]))
                chunks = random.randint(2, 4)
                chunk_y = total_y / chunks
                for _ in range(chunks):
                    page.mouse.wheel(0, round(chunk_y, 1))
                    if stop_event is not None:
                        if stop_event.wait(random.uniform(0.08, 0.22)):
                            return {
                                "ok": False,
                                "stopped": True,
                                "completed": completed,
                                "total": total,
                                "screenshots": screenshots,
                                "error": "Workflow stopped by user",
                            }
                    else:
                        time.sleep(random.uniform(0.08, 0.22))
            elif action == "random_goto":
                chosen_url = random.choice(step["urls"])
                page.goto(substitute_variables(chosen_url, variables))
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

    return {
        "ok": True,
        "completed": completed,
        "total": total,
        "screenshots": screenshots,
    }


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
